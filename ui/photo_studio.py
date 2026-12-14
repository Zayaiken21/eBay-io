"""
photo_studio.py — cut a product out of its background and place it on a
clean, stock-style canvas for eBay.

Engine
------
Classical computer vision, no AI model and no API key:

1. Background estimate. The outer frame of the photo is sampled in CIELAB
   (perceptually uniform, so "close in colour" means what a person would
   see). Its median is the background; its spread says how plain the backdrop
   is.
2. Seed mask. Pixels near the background colour are marked sure-background,
   pixels far from it probable-foreground, and a central core is forced to
   foreground when the photo has a clear subject in it.
3. GrabCut refines the seed into a boundary that follows edges, not colour
   alone — which is what separates a product from a shadow or a similar
   coloured table.
4. Cleanup. Keep the largest connected blob (dust and stray background
   fragments go), fill holes (a handle or a gap in a bag should not be
   cut out), then feather the edge by a pixel or two so it does not look
   cut with scissors.

Confidence is measured, not assumed. A cutout that covers almost nothing,
almost everything, or touches the frame on every side is flagged, and the UI
keeps the original photo one click away.

Known limits, stated plainly: transparent items (glass, bottles with a clear
body), white products on white backgrounds, and very busy scenes will fail
or come out soft. The flag exists for those cases.
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageFilter, ImageOps

try:
    import cv2
except Exception:  # pragma: no cover - surfaced to the user in the UI
    cv2 = None

try:  # iPhone photos arrive as HEIC from the Photos app.
    from pillow_heif import register_heif_opener

    register_heif_opener()
except Exception:
    pass

# Work at this size for the mask, then scale the mask up. GrabCut is the slow
# step and its boundary is smooth enough that upscaling the mask costs
# nothing visible, while the final composite uses the full-resolution photo.
MASK_LONG_SIDE = 720
MAX_SOURCE_LONG_SIDE = 2400
OUTPUT_SIZE = 1600          # eBay zoom needs >= 1600px on the long side
MAX_DOWNLOAD_BYTES = 15 * 1024 * 1024
ALLOWED_TYPES = ("image/jpeg", "image/png", "image/webp", "image/gif",
                 "image/heic", "image/heif", "image/avif", "image/bmp",
                 "image/tiff")

FRAME_PX = 4                # border thickness sampled for the background
BUSY_SPREAD = 6.0           # backdrop spread above this is busy: use outline method
COLOR_THRESHOLD = 22.0      # LAB distance treated as "background-coloured"

MODES = {
    "white": "Clean white",
    "blur": "Keep scene, blur background",
}


class StudioError(Exception):
    """Raised with a message a seller can act on."""


@dataclass
class Cutout:
    rgb: np.ndarray          # full-resolution RGB source, uint8
    alpha: np.ndarray        # full-resolution alpha, float32 in [0, 1]
    coverage: float          # fraction of frame that is subject
    confidence: str          # "high" | "low"
    note: str                # why, in plain words


# ── Loading ──────────────────────────────────────────────────────────────────

def load_image(data: bytes) -> Image.Image:
    """Decode any supported format, honour EXIF rotation, cap the size."""
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img).convert("RGB")
    except Exception as exc:
        raise StudioError(
            "That file could not be read as an image. Try a JPG or PNG."
        ) from exc

    long_side = max(img.size)
    if long_side > MAX_SOURCE_LONG_SIDE:
        scale = MAX_SOURCE_LONG_SIDE / long_side
        img = img.resize((round(img.width * scale), round(img.height * scale)),
                         Image.LANCZOS)
    return img


def fetch_url(url: str) -> bytes:
    """
    Download a supplier's product image.

    Some suppliers refuse server-side requests. That is reported back as a
    plain message so the seller can save the image and upload it instead,
    rather than the app pretending the photo is unusable.
    """
    import requests

    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/124.0 Safari/537.36"),
        "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
    }
    try:
        with requests.get(url, headers=headers, timeout=20, stream=True) as resp:
            if resp.status_code in (401, 403, 429):
                raise StudioError(
                    "The supplier's site blocked the download. Save the photo "
                    "to your device and add it with the upload box instead."
                )
            resp.raise_for_status()
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip()
            if ctype and not ctype.startswith("image/"):
                raise StudioError("That link is a web page, not an image.")
            buf = io.BytesIO()
            for chunk in resp.iter_content(64 * 1024):
                buf.write(chunk)
                if buf.tell() > MAX_DOWNLOAD_BYTES:
                    raise StudioError("That image is larger than 15 MB.")
            return buf.getvalue()
    except StudioError:
        raise
    except Exception as exc:
        raise StudioError(f"Could not download that image ({exc.__class__.__name__}).") from exc


# ── Cutout ───────────────────────────────────────────────────────────────────

def _background_model(lab: np.ndarray) -> tuple[np.ndarray, float]:
    """
    Per-pixel background colour, modelled as a smooth plane, plus its spread.

    A single median colour fails on a studio gradient: the top of the frame
    and the bottom differ by more than the threshold, so the whole backdrop
    reads as subject. Fitting LAB = a + b*x + c*y to the outer frame follows
    a gradient, and still gives a flat colour for a plain wall.
    """
    h, w = lab.shape[:2]
    f = FRAME_PX
    ys, xs = np.mgrid[0:h, 0:w]
    ring = np.zeros((h, w), bool)
    ring[:f, :] = ring[-f:, :] = True
    ring[:, :f] = ring[:, -f:] = True

    x = xs[ring].astype(np.float64) / max(w - 1, 1)
    y = ys[ring].astype(np.float64) / max(h - 1, 1)
    design = np.stack([np.ones_like(x), x, y], axis=1)
    target = lab[ring].astype(np.float64)

    # Two passes: fit, drop the frame pixels that disagree with the fit
    # (a product touching the edge, a hand, a shadow), refit on the rest.
    keep = np.ones(len(x), bool)
    coeffs = None
    for _ in range(2):
        coeffs, *_ = np.linalg.lstsq(design[keep], target[keep], rcond=None)
        resid = np.linalg.norm(target - design @ coeffs, axis=1)
        keep = resid <= max(np.percentile(resid, 80), 4.0)

    spread = float(np.median(resid[keep]))

    gx = xs.astype(np.float64) / max(w - 1, 1)
    gy = ys.astype(np.float64) / max(h - 1, 1)
    model = (coeffs[0][None, None, :]
             + gx[..., None] * coeffs[1][None, None, :]
             + gy[..., None] * coeffs[2][None, None, :])
    return model.astype(np.float32), spread


def _crop_letterbox(rgb: np.ndarray) -> np.ndarray:
    """
    Remove black bands and viewer chrome around a photo.

    Phone screenshots of photos carry a status bar, a counter overlay and
    black letterbox bands. A row that is almost entirely near-black is chrome.
    The photo is the longest run of rows that is not. The crop is applied only
    when it is clearly the photo: if the run is short, the frame is left alone
    rather than guessed at.
    """
    h = rgb.shape[0]
    dark_frac = (rgb.max(axis=2) < 40).mean(axis=1)
    keep = dark_frac < 0.8
    best_start, best_len, start = 0, 0, None
    for i in range(h + 1):
        ok = i < h and keep[i]
        if ok and start is None:
            start = i
        elif not ok and start is not None:
            if i - start > best_len:
                best_start, best_len = start, i - start
            start = None
    if best_len < 0.5 * h:
        return rgb
    best_end = best_start + best_len
    if best_start == 0 and best_end == h:
        return rgb
    return rgb[best_start:best_end]


def _segment_rect(rgb_small: np.ndarray) -> tuple:
    """
    Two-pass GrabCut from a central rectangle, for busy backdrops.

    Colour seeding confuses a product with a similar-coloured surface. A
    rectangle assumes the product is central, which is how product photos
    are usually framed, and lets GrabCut find the boundary from edges. The
    second pass refines the first, with a thin frame forced to background.
    """
    h, w = rgb_small.shape[:2]
    mask = np.zeros((h, w), np.uint8)
    bgd = np.zeros((1, 65), np.float64)
    fgd = np.zeros((1, 65), np.float64)
    rect = (int(w * 0.05), int(h * 0.05), int(w * 0.90), int(h * 0.90))
    cv2.grabCut(rgb_small, mask, rect, bgd, fgd, 6, cv2.GC_INIT_WITH_RECT)

    m2 = mask.copy()
    m2[:max(1, int(h * 0.02)), :] = 0
    m2[-max(1, int(h * 0.02)):, :] = 0
    m2[:, :max(1, int(w * 0.02))] = 0
    m2[:, -max(1, int(w * 0.02)):] = 0
    m2 = np.where(m2 == cv2.GC_PR_FGD, cv2.GC_PR_FGD,
                  np.where(m2 == cv2.GC_FGD, cv2.GC_FGD, cv2.GC_PR_BGD)).astype(np.uint8)
    cv2.grabCut(rgb_small, m2, None, bgd, fgd, 6, cv2.GC_INIT_WITH_MASK)

    fg = ((m2 == cv2.GC_FGD) | (m2 == cv2.GC_PR_FGD)).astype(np.uint8)
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    fg = _largest_blob(fg)
    return _fill_holes(fg), "Busy backdrop: subject found from its outline."


def _largest_blob(mask: np.ndarray) -> np.ndarray:
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if count <= 1:
        return mask
    biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    return (labels == biggest).astype(np.uint8)


def _fill_holes(mask: np.ndarray) -> np.ndarray:
    h, w = mask.shape
    flood = mask.copy()
    pad = np.zeros((h + 2, w + 2), np.uint8)
    cv2.floodFill(flood, pad, (0, 0), 1)
    holes = (flood == 0).astype(np.uint8)
    return (mask | holes).astype(np.uint8)


def _segment(rgb_small: np.ndarray) -> tuple[np.ndarray, str]:
    """Binary subject mask at mask resolution. Returns (mask, note)."""
    lab = cv2.cvtColor(rgb_small, cv2.COLOR_RGB2LAB).astype(np.float32)
    bg_model, spread = _background_model(lab)
    if spread >= BUSY_SPREAD:
        fg, note = _segment_rect(rgb_small)
        return fg, note
    dist = np.linalg.norm(lab - bg_model, axis=2)

    h, w = dist.shape
    seed = np.full((h, w), cv2.GC_PR_BGD, np.uint8)
    seed[dist > COLOR_THRESHOLD] = cv2.GC_PR_FGD
    seed[dist <= COLOR_THRESHOLD * 0.6] = cv2.GC_BGD

    # A tighter core that is definitely subject, so GrabCut has something to
    # grow from even when the colour test is unsure about the middle.
    ch, cw = int(h * 0.2), int(w * 0.2)
    core = seed[ch:h - ch, cw:w - cw]
    core[dist[ch:h - ch, cw:w - cw] > COLOR_THRESHOLD] = cv2.GC_FGD

    bgd = np.zeros((1, 65), np.float64)
    fgd = np.zeros((1, 65), np.float64)
    try:
        cv2.grabCut(rgb_small, seed, None, bgd, fgd, 4, cv2.GC_INIT_WITH_MASK)
    except cv2.error:
        return (dist > COLOR_THRESHOLD).astype(np.uint8), "Colour-only fallback."

    fg = ((seed == cv2.GC_FGD) | (seed == cv2.GC_PR_FGD)).astype(np.uint8)
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    fg = _largest_blob(fg)
    fg = _fill_holes(fg)

    return fg, "Plain backdrop."


def cut_out(img: Image.Image) -> Cutout:
    if cv2 is None:
        raise StudioError(
            "The cutout engine is not installed. Add opencv-python-headless "
            "to requirements.txt and redeploy."
        )

    rgb = _crop_letterbox(np.asarray(img, dtype=np.uint8))
    h, w = rgb.shape[:2]

    scale = MASK_LONG_SIDE / max(h, w)
    small = cv2.resize(rgb, (round(w * scale), round(h * scale)),
                       interpolation=cv2.INTER_AREA) if scale < 1 else rgb
    small_mask, note = _segment(small)

    full = cv2.resize(small_mask.astype(np.float32), (w, h),
                      interpolation=cv2.INTER_LINEAR)
    binary = (full > 0.5).astype(np.uint8)

    # Feather by about a pixel at this resolution so the edge blends.
    alpha = cv2.GaussianBlur(binary.astype(np.float32), (0, 0), 1.2)
    alpha = np.clip(alpha, 0.0, 1.0)

    coverage = float(binary.mean())
    touches = sum([
        binary[0, :].any(), binary[-1, :].any(),
        binary[:, 0].any(), binary[:, -1].any(),
    ])

    confidence, reasons = "high", []
    if coverage < 0.03:
        confidence = "low"
        reasons.append("the subject is very small, or was not found")
    if coverage > 0.95:
        confidence = "low"
        reasons.append("almost the whole frame was read as subject")
    if touches >= 4:
        confidence = "low"
        reasons.append("the subject runs off every edge of the photo")
    if "Busy" in note:
        # Busy backdrops are segmented by outline, which is less certain than
        # the colour method. Never present these as clean.
        confidence = "low"
        reasons.append("the backdrop is busy, so the edge needs checking")

    return Cutout(
        rgb=rgb,
        alpha=alpha,
        coverage=coverage,
        confidence=confidence,
        note=("; ".join(reasons).capitalize() + "." if reasons
              else "Clean edge detected."),
    )


# ── Composition ──────────────────────────────────────────────────────────────

def _enhance(img: Image.Image) -> Image.Image:
    """
    Light levels and sharpening, so the product reads as a studio shot.

    Contrast is stretched on lightness only. ImageOps.autocontrast works per
    RGB channel, and a strongly coloured product skews the other channels:
    a neutral grey came out teal, which would also tint a white product on
    the white canvas. Stretching L in LAB leaves hue alone.
    """
    arr = np.asarray(img, dtype=np.uint8)
    lab = cv2.cvtColor(arr, cv2.COLOR_RGB2LAB) if cv2 is not None else None
    if lab is not None:
        l = lab[:, :, 0].astype(np.float32)
        lo, hi = np.percentile(l, [0.5, 99.5])
        # Only lift photos that are genuinely flat (washed out, hazy). On a
        # normal photo the darkest percentile is the product's own shadow, so
        # any stretch pushes the product darker — measured at ~25% on a red
        # test product. Normal exposures pass through untouched.
        if 8 < hi - lo < 90:
            stretched = np.clip((l - lo) * (255.0 / (hi - lo)), 0, 255)
            l = l + 0.5 * (stretched - l)
            lab[:, :, 0] = l.astype(np.uint8)
        img = Image.fromarray(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB))
    return img.filter(ImageFilter.UnsharpMask(radius=1.4, percent=60, threshold=2))


def _contact_shadow(size: int, box: tuple[int, int, int, int]) -> Image.Image:
    """A soft ellipse under the product, the way a stock shot grounds it."""
    x0, y0, x1, y1 = box
    layer = Image.new("L", (size, size), 0)
    from PIL import ImageDraw

    draw = ImageDraw.Draw(layer)
    width = x1 - x0
    draw.ellipse(
        (x0 + width * 0.05, y1 - width * 0.04,
         x1 - width * 0.05, y1 + width * 0.06),
        fill=70,
    )
    return layer.filter(ImageFilter.GaussianBlur(size * 0.012))


def compose(cut: Cutout, mode: str = "white", shadow: bool = True,
            margin: float = 0.08) -> Image.Image:
    """Place the cutout on a square 1600px canvas."""
    if mode not in MODES:
        raise StudioError(f"Unknown mode: {mode}")

    src = _enhance(Image.fromarray(cut.rgb))
    alpha_full = Image.fromarray((cut.alpha * 255).astype(np.uint8), mode="L")

    if mode == "blur":
        # Keep the real surroundings, soften them, leave the product sharp.
        # Output stays at the photo's own aspect, capped at OUTPUT_SIZE.
        blurred = src.filter(ImageFilter.GaussianBlur(radius=max(src.size) * 0.02))
        out = Image.composite(src, blurred, alpha_full)
        out.thumbnail((OUTPUT_SIZE, OUTPUT_SIZE), Image.LANCZOS)
        return out.convert("RGB")

    # Clean white: crop to the subject, scale into the margin, centre it.
    bbox = alpha_full.point(lambda v: 255 if v > 8 else 0).getbbox()
    if not bbox:
        raise StudioError("No subject was found in this photo.")
    subject = src.crop(bbox)
    subject_alpha = alpha_full.crop(bbox)

    room = OUTPUT_SIZE * (1 - 2 * margin)
    scale = min(room / subject.width, room / subject.height)
    new_size = (max(1, round(subject.width * scale)),
                max(1, round(subject.height * scale)))
    subject = subject.resize(new_size, Image.LANCZOS)
    subject_alpha = subject_alpha.resize(new_size, Image.LANCZOS)

    canvas = Image.new("RGB", (OUTPUT_SIZE, OUTPUT_SIZE), (255, 255, 255))
    left = (OUTPUT_SIZE - new_size[0]) // 2
    top = (OUTPUT_SIZE - new_size[1]) // 2

    if shadow:
        shade = _contact_shadow(OUTPUT_SIZE,
                                (left, top, left + new_size[0], top + new_size[1]))
        dark = Image.new("RGB", (OUTPUT_SIZE, OUTPUT_SIZE), (40, 40, 40))
        canvas = Image.composite(dark, canvas, shade.point(lambda v: int(v * 0.55)))

    canvas.paste(subject, (left, top), subject_alpha)
    return canvas


# ── Public entry points ──────────────────────────────────────────────────────

def process(data: bytes, mode: str = "white", shadow: bool = True) -> dict:
    """
    Full pipeline for one photo. Returns the JPEG bytes and what was found,
    so the caller can show the result and flag a weak cutout.
    """
    img = load_image(data)
    cut = cut_out(img)
    out = compose(cut, mode=mode, shadow=shadow)

    buf = io.BytesIO()
    out.save(buf, format="JPEG", quality=92, optimize=True, progressive=True)
    jpeg = buf.getvalue()

    return {
        "jpeg": jpeg,
        "digest": hashlib.sha1(jpeg).hexdigest()[:16],
        "confidence": cut.confidence,
        "coverage": round(cut.coverage, 3),
        "note": cut.note,
        "size": out.size,
    }
