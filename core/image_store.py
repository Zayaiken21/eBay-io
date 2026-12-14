"""
image_store.py — where processed product photos live.

Drafts hold a list of image references. Supplier photos are plain http(s)
URLs. Photos the studio has processed are stored here as JPEG files and held
in the draft as "local:<name>.jpg", so a draft never has to carry megabytes
of image data inline.

Two consumers need different things, and this module serves both:
- Display (Streamlit thumbnails, the HTML preview) needs bytes or a data URI,
  because a "local:" reference is not a URL a browser can fetch.
- Publishing to eBay needs a real URL, so the uploader sends the file to
  eBay Picture Services and uses the URL eBay returns.

Storage note: this directory sits on the app's own disk, the same place the
draft file already lives. On Streamlit Cloud that disk is not permanent, so a
rebooted app can lose processed photos. Supplier URLs are unaffected. Moving
this to durable storage is a separate decision, and it is the one to make
before relying on processed photos long-term.
"""

from __future__ import annotations

import base64
import re
from pathlib import Path

IMAGE_DIR = Path("data") / "images"
LOCAL_PREFIX = "local:"
_NAME = re.compile(r"^[a-f0-9]{8,40}\.jpg$")


def is_local(ref: str) -> bool:
    return isinstance(ref, str) and ref.startswith(LOCAL_PREFIX)


def is_remote(ref: str) -> bool:
    return isinstance(ref, str) and ref.startswith(("http://", "https://"))


def save_jpeg(jpeg: bytes, digest: str) -> str:
    """Write a processed photo and return its reference. Idempotent."""
    name = f"{digest}.jpg"
    if not _NAME.match(name):
        raise ValueError("bad image digest")
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    path = IMAGE_DIR / name
    if not path.exists():
        path.write_bytes(jpeg)
    return LOCAL_PREFIX + name


def local_path(ref: str) -> Path:
    if not is_local(ref):
        raise ValueError("not a local image reference")
    name = ref[len(LOCAL_PREFIX):]
    if not _NAME.match(name):
        raise ValueError("bad image reference")
    return IMAGE_DIR / name


def read_bytes(ref: str) -> bytes | None:
    """Bytes for a local reference, or None if the file is gone."""
    try:
        return local_path(ref).read_bytes()
    except (OSError, ValueError):
        return None


def display_src(ref: str) -> str | None:
    """
    Something a browser or st.image can show.

    Remote URLs pass straight through. Local references become a data URI,
    which is fine at thumbnail and preview sizes. Returns None when a local
    file is missing, so the caller can show a placeholder instead of a
    broken image.
    """
    if is_remote(ref):
        return ref
    data = read_bytes(ref)
    if data is None:
        return None
    return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
