"""
Photo Studio page — cut products out of their backgrounds on their own.

The Editor also has the studio, next to each listing photo. This page is for
working on photos before a listing exists: a batch from the camera, or
supplier image links for a dropship product. Results can be downloaded as
JPEGs ready to upload to eBay.
"""

from __future__ import annotations

import streamlit as st

from ui import photo_studio as studio

_RESULTS_KEY = "_photo_studio_results"


def _process_one(name: str, raw: bytes, mode: str, shadow: bool) -> dict:
    try:
        res = studio.process(raw, mode=mode, shadow=shadow)
        return {"name": name, "ok": True, "res": res, "raw": raw}
    except studio.StudioError as exc:
        return {"name": name, "ok": False, "error": str(exc)}
    except Exception as exc:
        return {"name": name, "ok": False,
                "error": f"Could not process this photo ({exc.__class__.__name__})."}


def _render_results(results: list[dict]) -> None:
    if not results:
        st.info("Processed photos will appear here.")
        return

    ok = [r for r in results if r["ok"]]
    st.caption(f"{len(ok)} of {len(results)} processed.")
    if st.button("Clear results", key="ps_clear"):
        st.session_state[_RESULTS_KEY] = []
        st.rerun()

    for i in range(0, len(results), 2):
        cols = st.columns(2, gap="medium")
        for offset, (col, r) in enumerate(zip(cols, results[i:i + 2])):
            with col:
                with st.container(border=True):
                    st.markdown(f"**{r['name']}**")
                    if not r["ok"]:
                        st.error(r["error"])
                        continue
                    res = r["res"]
                    before, after = st.columns(2, gap="small")
                    with before:
                        st.caption("Original")
                        st.image(r["raw"], use_container_width=True)
                    with after:
                        st.caption("Studio")
                        st.image(res["jpeg"], use_container_width=True)
                    if res["confidence"] == "low":
                        st.warning(f"Check this cutout. {res['note']} "
                                   "Keep the original if the edge looks wrong.")
                    else:
                        st.caption(res["note"])
                    stem = "".join(c if c.isalnum() else "-" for c in r["name"].rsplit(".", 1)[0]).strip("-") or "photo"
                    st.download_button(
                        "⬇️ Download JPEG",
                        data=res["jpeg"],
                        file_name=f"{stem}-1600.jpg",
                        mime="image/jpeg",
                        key=f"ps_dl_{i + offset}_{res['digest']}",
                        use_container_width=True,
                    )


def render_photo_studio() -> None:
    st.markdown(
        "<div style='font-size:16px;font-weight:800;margin-bottom:4px;'>📸 Photo Studio</div>"
        "<div class='muted small' style='margin-bottom:14px;'>Cuts the product out of its "
        "background and places it on a stock-style 1600 px square for eBay.</div>",
        unsafe_allow_html=True,
    )

    results = st.session_state.setdefault(_RESULTS_KEY, [])

    with st.container(border=True):
        st.markdown("**1. Choose the look**")
        c_mode, c_shadow = st.columns([3, 2])
        with c_mode:
            mode = st.radio("Background", list(studio.MODES),
                            format_func=lambda k: studio.MODES[k],
                            horizontal=True, key="ps_mode")
        with c_shadow:
            shadow = st.checkbox("Soft shadow under product", value=True, key="ps_shadow")

    with st.container(border=True):
        st.markdown("**2. Add photos from your camera or files**")
        files = st.file_uploader(
            "Photos", type=["jpg", "jpeg", "png", "webp", "heic", "heif"],
            accept_multiple_files=True, label_visibility="collapsed", key="ps_files",
        )
        if files and st.button(f"🪄 Process {len(files)} photo(s)", type="primary",
                               use_container_width=True, key="ps_go_files"):
            with st.spinner("Cutting out products…"):
                new = [_process_one(f.name, f.getvalue(), mode, shadow) for f in files]
            st.session_state[_RESULTS_KEY] = new + results
            st.rerun()

    with st.container(border=True):
        st.markdown("**3. Or paste supplier image links**")
        st.caption("One link per line. Some suppliers block downloads; save those photos "
                   "and add them with the upload box above.")
        urls_text = st.text_area("Image links", height=90, label_visibility="collapsed",
                                 placeholder="https://…/product.jpg", key="ps_urls")
        if st.button("🪄 Fetch and process links", use_container_width=True, key="ps_go_urls"):
            links = [u.strip() for u in urls_text.splitlines() if u.strip().startswith(("http://", "https://"))]
            if not links:
                st.warning("Paste at least one link that starts with https://")
            else:
                new = []
                with st.spinner("Downloading and cutting out products…"):
                    for url in links[:20]:
                        name = url.rsplit("/", 1)[-1].split("?")[0] or url
                        try:
                            raw = studio.fetch_url(url)
                            new.append(_process_one(name, raw, mode, shadow))
                        except studio.StudioError as exc:
                            new.append({"name": name, "ok": False, "error": str(exc)})
                st.session_state[_RESULTS_KEY] = new + results
                st.rerun()

    st.markdown("**Results**")
    _render_results(results)
