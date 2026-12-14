"""
products.py — Pro seller product manager. Per-user, paginated, no item caps.

Auth: owner = st.session_state.client_name (client login) or "ceo" (CEO login),
      matching session.py exactly. Every draft/listing query is scoped to this owner.

Drafts: stored in Supabase via core.draft_store — never a local file, so every
        Streamlit Cloud replica and every redeploy sees the same per-user data.

My Store: pulls LIVE listings directly from eBay's API (not our database) so
          sellers can see and edit what's already posted.

eBay upload: core.ebay_account_store handles token refresh — always fresh,
             never a stale "please sign in" when already connected.
"""

from html import escape
import re
import streamlit as st
import streamlit.components.v1 as components

from ui.scraper         import fetch_product_page, parse_product_html
from ui.ai_rewriter     import rewrite_title, rewrite_description, generate_tags, auto_seo_optimize
from ui import listing_audit
from ui import photo_studio as studio
from core import image_store
from ui.ebay_formatter  import generate_ebay_html, generate_ebay_export
from ui.ebay_uploader   import upload_to_ebay, get_seller_policies, get_account_info, suggest_categories
from ui.ebay_listings   import fetch_my_listings, fetch_inventory_item, delete_ebay_listing
from core.draft_store   import save_draft, load_draft, list_drafts, delete_draft, duplicate_draft

# get_last_error was added to draft_store.py for the Supabase-fallback banner.
# Imported defensively so this page never crashes if an older draft_store.py
# (without this function) is still deployed — it just won't show the banner.
try:
    from core.draft_store import get_last_error
except ImportError:
    def get_last_error():
        return None


# ─── CSS ──────────────────────────────────────────────────────────────────────
CSS = """<style>
*, *::before, *::after { box-sizing: border-box; }

.pro-hero {
background: linear-gradient(135deg, #0053a0 0%, #002d6b 100%);
color: #fff; padding: 28px 34px; border-radius: 14px; margin-bottom: 22px;
display: flex; align-items: center; justify-content: space-between;
flex-wrap: wrap; gap: 16px; box-shadow: 0 4px 24px rgba(0,83,160,0.18);
}
.hero-left h1  { font-size: 26px; font-weight: 800; margin: 0 0 4px; letter-spacing: -0.4px; }
.hero-left p   { opacity: 0.78; font-size: 13px; margin: 0; }
.hero-stats    { display: flex; gap: 28px; }
.hstat         { text-align: center; }
.hstat-num     { font-size: 30px; font-weight: 900; line-height: 1; }
.hstat-lbl     { font-size: 10px; opacity: 0.7; text-transform: uppercase; letter-spacing: 0.08em; margin-top: 2px; }

/* Not flex: the banner is one sentence, and flex made each text run its own
   item, breaking "Connected: <account> - Live - Listings post to this
   account" into ragged columns. */
.acct-banner {
display: block; line-height: 1.5;
background: #f0fff4; border: 1px solid #9ae6b4;
border-radius: 9px; padding: 10px 16px;
font-size: 13px; color: #276749; font-weight: 600; margin-bottom: 16px;
}
.acct-banner.disconnected { background: #fff8f0; border-color: #fbd38d; color: #744210; }

.import-box {
background: linear-gradient(135deg, #f0f6ff 0%, #eaf0fe 100%);
border: 1.5px solid #c3d5f7; border-radius: 12px;
padding: 26px 28px; margin-bottom: 22px;
}
.import-box h3 { margin: 0 0 5px; color: #1a3a6b; font-size: 16px; font-weight: 800; }
.import-box p  { margin: 0 0 16px; color: #4a5568; font-size: 13px; }
.site-pills    { display: flex; flex-wrap: wrap; gap: 6px; }
.site-pill {
background: white; border: 1px solid #d1ddf5; border-radius: 20px;
padding: 3px 11px; font-size: 11px; font-weight: 700; color: #2b5ba8;
}

.draft-row {
background: white; border: 1px solid #e8edf5; border-radius: 12px;
padding: 14px 16px; margin-bottom: 9px;
transition: box-shadow .15s, border-color .15s;
}
.draft-row:hover { box-shadow: 0 3px 16px rgba(0,83,160,.09); border-color: #b8ccf0; }
.draft-title { font-weight: 700; font-size: 14px; color: #1a202c; margin-bottom: 4px; line-height: 1.3; }
.draft-meta  { font-size: 12px; color: #718096; display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }

.badge { display:inline-block; padding:2px 9px; border-radius:20px; font-size:11px; font-weight:700; }
.b-draft    { background:#ebf4ff; color:#2b6cb0; }
.b-ready    { background:#f0fff4; color:#276749; }
.b-live     { background:#fffbeb; color:#92400e; border:1px solid #fbd38d; }
.b-exported { background:#fef3c7; color:#92400e; }
.b-ended    { background:#fee2e2; color:#991b1b; }

.sec-hdr {
font-size: 10px; font-weight: 800; letter-spacing: .12em; text-transform: uppercase;
color: #4a5568; margin: 26px 0 9px; padding-bottom: 6px;
border-bottom: 1.5px solid #e8edf5; display: flex; align-items: center; gap: 7px;
}
.sec-hdr-icon { font-size: 13px; }

.seo-row {
display: flex; align-items: center; gap: 10px;
background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px;
padding: 10px 14px; margin-bottom: 18px;
}
.seo-track { flex: 1; height: 7px; background: #e2e8f0; border-radius: 4px; overflow: hidden; }
.seo-fill  { height: 100%; border-radius: 4px; transition: width .4s ease; }
.seo-label { font-size: 13px; font-weight: 800; min-width: 100px; }
.seo-lbl-txt { font-size: 12px; font-weight: 700; color: #718096; min-width: 70px; }

.chk-row   { display:flex; align-items:center; gap:8px; font-size:13px; padding:4px 0; }
.chk-ok    { color:#276749; font-size:15px; }
.chk-warn  { color:#d97706; font-size:15px; }

.ef-card {
background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px;
padding:12px 14px; margin-bottom:8px;
}
.ef-lbl  { font-size:10px; font-weight:800; color:#718096; text-transform:uppercase; letter-spacing:.08em; margin-bottom:3px; }
.ef-val  { font-size:14px; font-weight:600; color:#1a202c; word-break:break-all; }

.upload-panel {
background: linear-gradient(135deg,#f0fff4 0%,#e6ffee 100%);
border: 1.5px solid #9ae6b4; border-radius: 12px; padding: 22px;
}
.upload-panel h4 { color:#276749; margin:0 0 5px; font-size:15px; font-weight:800; }
.upload-panel p  { color:#4a5568; font-size:13px; margin:0 0 14px; }

.no-connect-panel {
background: #fff8f0; border: 1.5px solid #fbd38d; border-radius: 12px; padding: 22px;
}
.no-connect-panel h4 { color:#92400e; margin:0 0 6px; font-size:15px; font-weight:800; }
.no-connect-panel p  { color:#744210; font-size:13px; margin:0; }

.listing-success {
background: linear-gradient(135deg,#f0fff4,#e6ffee);
border: 2px solid #48bb78; border-radius: 12px;
padding: 22px; text-align: center; margin-top: 16px;
}
.listing-success .ls-id  { font-size: 28px; font-weight: 900; color: #276749; }
.listing-success .ls-sub { font-size: 13px; color: #4a7c59; margin-top: 4px; }

.title-count { font-size: 12px; font-weight: 600; }
.title-ok    { color: #276749; }
.title-warn  { color: #d97706; }
.title-over  { color: #e53e3e; }

/* ── Pagination ── */
.page-info { font-size: 12px; color: #718096; text-align: center; margin: 4px 0; }

/* ── Store listing row ── */
.store-row {
background: white; border: 1px solid #e8edf5; border-radius: 12px;
padding: 12px 16px; margin-bottom: 8px;
}
.store-sku { font-size: 11px; color: #a0aec0; font-family: monospace; }

.stTextInput>div>div>input          { border-radius:8px!important; font-size:14px!important; }
.stTextArea>div>div>textarea        { border-radius:8px!important; font-size:14px!important; line-height:1.6!important; }
.stButton>button                    { border-radius:8px!important; font-weight:700!important; font-size:13px!important; }
.stSelectbox>div>div                { border-radius:8px!important; }
.stNumberInput>div>div>input        { border-radius:8px!important; }
div[data-testid="stExpander"]       { border-radius:9px!important; }
div[data-testid="stExpander"] summary { font-weight:600; }
</style>"""


# ─── Session helpers ──────────────────────────────────────────────────────────

def _init():
    for k, v in {
        "prod_tab":        "import",
        "import_result":   None,
        "editing_id":       None,
        "edit_product":     None,
        "export_data":      None,
        "upload_result":    None,
        "policies":         None,
        "drafts_page":      1,
        "store_page":       1,
        "store_data":       None,
        "category_suggestions": None,
        "bot_wall_blocked": False,
        "bot_wall_url":      "",
        "bot_wall_domain":   "",
        "_prod_owner_key":   None,
    }.items():
        if k not in st.session_state:
            st.session_state[k] = v

    # Clear cached store/policy data when switching from CEO to a client
    # token account, or from one client to another. Without this, Streamlit
    # session cache can keep showing the previous user's live eBay listings.
    current_owner = (
        (st.session_state.get("client_name") or "").strip()
        or ("ceo" if (st.session_state.get("role") or "").lower() == "ceo" else "default")
    )
    if st.session_state.get("_prod_owner_key") != current_owner:
        st.session_state["_prod_owner_key"] = current_owner
        st.session_state["store_data"] = None
        st.session_state["store_page"] = 1
        st.session_state["policies"] = None
        st.session_state["upload_result"] = None

def _owner() -> str:
    """Resolve owner — matches session.py exactly (client_name or 'ceo')."""
    client_name = st.session_state.get("client_name") or ""
    role        = st.session_state.get("role") or ""
    if client_name:
        return client_name.strip()
    if str(role).lower() == "ceo":
        return "ceo"
    return "default"

def _set_tab(tab: str):
    st.session_state.prod_tab = tab

def _domain_from_url(url: str) -> str:
    from urllib.parse import urlparse
    try:
        return urlparse(url).netloc.lower().replace("www.", "")
    except Exception:
        return ""


# ─── Hero & account banner ────────────────────────────────────────────────────

def _hero(total_drafts: int):
    role       = st.session_state.get("role") or ""
    owner      = _owner()
    role_label = "CEO" if role == "ceo" else owner
    st.markdown(f"""
<div class="pro-hero">
<div class="hero-left">
<h1>📦 Product Manager</h1>
<p>Logged in as <strong>{role_label}</strong> · Import · Optimize · Publish</p>
</div>
<div class="hero-stats">
<div class="hstat"><div class="hstat-num">{total_drafts}</div><div class="hstat-lbl">Drafts</div></div>
</div>
</div>""", unsafe_allow_html=True)


# Bump on every deploy. Rendered in the account banner so a stale process is
# immediately visible: if the badge below does not match the latest commit,
# the running app is not the code in the repo.
APP_BUILD = "r36 · 2026-12-13"


def _account_banner():
    st.caption(f"build {APP_BUILD}")
    try:
        info = get_account_info()
    except Exception as e:
        st.markdown(f"""<div class="acct-banner disconnected">
⚠️ &nbsp;Could not read eBay account: {e}</div>""", unsafe_allow_html=True)
        return

    if info:
        label   = (info.get("store_name") or info.get("ebay_username")
                   or info.get("ebay_user_id") or "eBay Account")
        env     = info.get("environment", "production")
        env_tag = " · Sandbox" if env != "production" else " · Live"
        st.markdown(f"""<div class="acct-banner">
✅ &nbsp;Connected: <strong>{label}</strong>{env_tag}
&nbsp;·&nbsp; Listings post to this account</div>""", unsafe_allow_html=True)
    else:
        owner = _owner()
        st.markdown(f"""<div class="acct-banner disconnected">
⚠️ &nbsp;No eBay account connected for <code>{owner}</code> — go to
<strong>Settings</strong> to connect your store</div>""", unsafe_allow_html=True)


# ─── Tab navigation ───────────────────────────────────────────────────────────

def _tabs(draft_count: int):
    # Keyed so the stylesheet can keep this row inline. The global rule that
    # stacks columns on narrow screens is right for forms, but applied here it
    # turned five tabs into five full-width rows filling the viewport.
    labels = ["Import", f"Drafts ({draft_count})", "Editor", "Publish", "My Store"]

    # Each pill sizes to its own label — no truncation — and the row spreads
    # the leftover width evenly between them, so the spacing is equal without
    # any label being cut short.
    row = st.container(key="prod_tab_row")
    cols = row.columns(len(labels))
    for col, key, label in zip(
        cols,
        ["import", "drafts", "editor", "publish", "store"],
        labels,
    ):
        with col:
            disabled = (key == "editor" and not st.session_state.edit_product)
            ptype    = "primary" if st.session_state.prod_tab == key else "secondary"
            if st.button(label, key=f"ptab_{key}", type=ptype,
                         use_container_width=False, disabled=disabled):
                _set_tab(key); st.rerun()
    st.markdown("<hr style='margin:10px 0 22px;border-color:#e2e8f0;'>", unsafe_allow_html=True)


# ─── Pagination widget ────────────────────────────────────────────────────────

def _pagination(current_page: int, total_pages: int, key_prefix: str, on_change_key: str) -> int:
    """Renders Prev / page numbers / Next. Returns the (possibly new) page number."""
    if total_pages <= 1:
        return current_page

    new_page = current_page
    # Build a window of page numbers around the current page
    window = 2
    start  = max(1, current_page - window)
    end    = min(total_pages, current_page + window)
    page_nums = list(range(start, end + 1))
    if start > 1: page_nums = [1, "…"] + page_nums
    if end < total_pages: page_nums = page_nums + ["…", total_pages]

    cols = st.columns([1] + [1] * len(page_nums) + [1])
    with cols[0]:
        if st.button("‹ Prev", key=f"{key_prefix}_prev", disabled=current_page <= 1,
                     use_container_width=True):
            new_page = current_page - 1
    for i, pn in enumerate(page_nums):
        with cols[i + 1]:
            if pn == "…":
                st.markdown("<div style='text-align:center;color:#a0aec0;padding-top:6px;'>…</div>",
                            unsafe_allow_html=True)
            else:
                is_current = (pn == current_page)
                if st.button(str(pn), key=f"{key_prefix}_p{pn}",
                             type="primary" if is_current else "secondary",
                             use_container_width=True):
                    new_page = pn
    with cols[-1]:
        if st.button("Next ›", key=f"{key_prefix}_next", disabled=current_page >= total_pages,
                     use_container_width=True):
            new_page = current_page + 1

    if new_page != current_page:
        st.session_state[on_change_key] = new_page
        st.rerun()

    return new_page


# ─── IMPORT TAB ───────────────────────────────────────────────────────────────

def _tab_import():
    st.markdown("""
<div class="import-box">
<h3>🔗 Import Product from Any Store</h3>
<p>Paste any product URL — automatically extracts title, images, price, description, features, and specs,
then automatically applies SEO optimization. No extra steps needed.</p>
<div class="site-pills">
<span class="site-pill">🛒 Amazon</span><span class="site-pill">🏪 eBay</span>
<span class="site-pill">🔵 Walmart</span><span class="site-pill">🟠 AliExpress</span>
<span class="site-pill">🛍️ Temu</span><span class="site-pill">🟢 Etsy</span>
<span class="site-pill">🎯 Target</span><span class="site-pill">💛 Best Buy</span>
<span class="site-pill">🏠 Home Depot</span><span class="site-pill">+ Any Shopify Store</span>
</div>
</div>""", unsafe_allow_html=True)

    url = st.text_input("URL", placeholder="https://www.amazon.com/dp/... or any product page URL",
                        label_visibility="collapsed", key="import_url_field")

    if url.strip():
        domain_preview = _domain_from_url(url.strip())
        if any(d in domain_preview for d in ["walmart.com", "amazon.com", "target.com", "bestbuy.com"]):
            st.caption(
                f"⚠️ {domain_preview} runs strong anti-bot protection and usually blocks automated "
                f"fetching. We'll try once quickly, then offer Manual Entry right away if it's blocked."
            )

    go = st.button("⬇️ Import & Auto-Optimize", type="primary", use_container_width=False)

    if go and url.strip():
        _run_import(url.strip())
    elif go:
        st.warning("Paste a product URL above first.")

    # Always available, not only after a block: capture also beats a server
    # fetch on client-rendered pages, where the HTML only has content once
    # the page's own scripts have run.
    _capture_panel(url.strip())

    # .get() rather than attribute access: Streamlit raises AttributeError
    # for a missing key instead of returning None, so any code path that
    # clears this by deletion would crash the whole page.
    imported = st.session_state.get("import_result")
    if imported:
        _show_import_result(imported)

    if st.session_state.get("bot_wall_blocked"):
        _show_manual_entry_form()


def _run_import(url: str):
    """
    Imports a product AND automatically applies SEO optimization —
    no button click required. This always runs; there is no manual-only path
    UNLESS the source site blocks the request with a bot-check page, in which
    case we route straight to a polished manual entry form instead of
    confusingly extracting garbage from the challenge page.

    Uses a spinner instead of a percentage progress bar: the previous bar
    jumped to 15% then froze there for the entire network call (which is
    where ~95% of the real wait time happens), making the import feel stuck
    even when it was actively working. A spinner with honest status text
    doesn't pretend to measure progress it can't actually observe.
    """
    domain = _domain_from_url(url)
    is_known_hard_wall = any(d in domain for d in ["walmart.com", "amazon.com", "target.com", "bestbuy.com"])

    status_text = (
        f"Trying {domain} once — this site usually blocks automated fetching..."
        if is_known_hard_wall else
        f"Fetching and parsing {domain}..."
    )

    with st.spinner(status_text):
        result = fetch_product_page(url)

    if not result["success"]:
        # Clear any previous import before showing the error. Without this the
        # last successful product stays on screen under a fresh failure
        # message, which reads as though the failed URL was extracted.
        st.session_state.import_result = None
        if result.get("bot_wall"):
            st.error(f"🛑 {result['error']}")
            st.session_state.bot_wall_blocked = True
            st.session_state.bot_wall_url     = url
            st.session_state.bot_wall_domain  = domain
        else:
            st.error(f"❌ {result['error']}")
        return

    st.session_state.bot_wall_blocked = False

    if result.get("note"):
        st.info(f"ℹ️ {result['note']}")

    product = result["product"]

    with st.spinner("Auto-optimizing title, description & tags..."):
        product = auto_seo_optimize(product)
        product["seo_auto_applied"] = True

    st.session_state.import_result = product


def _show_import_result(p: dict):
    conf      = p.get("confidence", "low")
    conf_icon = {"high": "🟢", "medium": "🟡", "low": "🔴"}.get(conf, "⚪")
    conf_msg  = {"high": "All key fields extracted", "medium": "Some fields may need filling",
                 "low":  "Limited data — JS site, fill manually"}.get(conf, "")

    st.markdown(f"""
<div style="margin:18px 0 12px;display:flex;align-items:center;gap:10px;">
<span style="font-size:16px;font-weight:800;">Extracted Product</span>
<span class="badge b-draft">{conf_icon} {conf.title()} Confidence</span>
<span style="font-size:12px;color:#718096;">{conf_msg}</span>
</div>""", unsafe_allow_html=True)

    c1, c2 = st.columns([3, 2])
    with c1:
        for lbl, key, pfx, fallback in [
            ("Title",    "title",    "",   "_(not found)_"),
            ("Price",    "price",    "$",  "_(not found)_"),
            ("Brand",    "brand",    "",   "_(unknown)_"),
            ("Category", "category", "",   "_(not found)_"),
        ]:
            val = p.get(key, "")
            st.markdown(f"**{lbl}**")
            st.write((pfx + val) if val else fallback)
        desc = p.get("description", "")
        st.markdown("**Description preview**")
        st.write((desc[:280] + "…") if len(desc) > 280 else desc or "_(not found)_")
        if p.get("features"):
            st.markdown("**Key Features**")
            for f in p["features"][:4]:
                st.write(f"• {f}")
    with c2:
        imgs = p.get("images", [])
        st.markdown(f"**{len(imgs)} image{'s' if len(imgs) != 1 else ''} found**")
        for img in imgs[:4]:
            try:    st.image(img, use_container_width=True)
            except: st.caption(f"🖼️ {img[:50]}…")
        if len(imgs) > 4:
            st.caption(f"+ {len(imgs) - 4} more")

    with st.expander("📋 All extracted data", expanded=False):
        st.json({k: v for k, v in p.items() if k not in ("description", "ebay_html")})

    if p.get("seo_auto_applied"):
        st.success("✨ SEO auto-optimization already applied to this import.")

    st.markdown("---")
    ca, cb, cc = st.columns(3)
    with ca:
        if st.button("💾 Save Draft", type="primary", use_container_width=True):
            did = save_draft(p)
            st.success(f"Saved — ID `{did}`")
            st.session_state.import_result = None
            _set_tab("drafts"); st.rerun()
    with cb:
        if st.button("✏️ Edit Now", use_container_width=True):
            did = save_draft(p); _open_editor(did); st.rerun()
    with cc:
        if st.button("🗑️ Discard", use_container_width=True):
            st.session_state.import_result = None; st.rerun()


@st.fragment(run_every=4)
def _capture_poller(owner: str) -> None:
    """
    Re-checks for a waiting capture every few seconds.

    Runs as a fragment so only this strip reruns on the timer — the rest of
    the page, including anything typed into the import field, is untouched.
    When a capture lands, the whole app reruns once so the panel redraws
    with the button enabled.
    """
    try:
        from core.import_inbox import pending_count
    except Exception:
        return

    try:
        waiting = pending_count(owner)
    except Exception:
        return

    was = st.session_state.get("_capture_waiting", 0)
    st.session_state["_capture_waiting"] = waiting

    # Only a transition from none to some needs a full rerun; reruns on every
    # tick would fight with whatever the seller is doing on the page.
    if waiting and not was:
        st.rerun(scope="app")


def _capture_panel(src_url: str = "") -> None:
    """
    One-tap capture from the seller's own browser.

    The bookmarklet posts the rendered page into a transient Supabase row;
    this claims that row (deleting it in the same step) and runs the normal
    extraction pipeline. Nothing about the page is retained in Supabase.
    """
    try:
        from core.import_inbox import (
            is_configured, claim_capture, pending_count,
            capture_token, build_bookmarklet, CAPTURE_TTL_MINUTES,
        )
    except Exception:
        return

    owner = _owner()

    if not is_configured():
        st.info(
            "One-tap capture needs SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY "
            "in Streamlit secrets. Until then, use the paste box below."
        )
        return

    # Poll on a timer. Without this the panel only checks for a capture when
    # the page happens to rerun, so tapping the bookmark did nothing visible
    # until the page was refreshed by hand.
    _capture_poller(owner)

    waiting = pending_count(owner)

    head, act = st.columns([3, 1])
    with head:
        if waiting:
            st.success(
                f"⚡ {waiting} captured page{'s' if waiting > 1 else ''} waiting."
            )
        else:
            st.caption(
                "⚡ One-tap capture — tap the eBay io button while on any "
                "product page, then press Import below."
            )
    with act:
        go = st.button("Import capture", type="primary",
                       use_container_width=True, disabled=not waiting,
                       key="claim_capture")

    if go:
        with st.spinner("Claiming capture..."):
            cap = claim_capture(owner)
        if not cap or not cap.get("html"):
            st.warning("Nothing to import — the capture may have expired.")
            return

        with st.spinner("Extracting..."):
            res = parse_product_html(cap["html"], cap.get("source_url", ""))
        if not res["success"]:
            st.error(f"❌ {res['error']}")
            return

        prod = res["product"]
        with st.spinner("Auto-optimizing title, description & tags..."):
            prod = auto_seo_optimize(prod)
            prod["seo_auto_applied"] = True
        st.session_state.import_result = prod
        st.session_state.bot_wall_blocked = False
        st.success(f"✅ {res['note']}")
        st.rerun()

    with st.expander("Set up one-tap capture", expanded=False):
        token = capture_token(owner)
        st.markdown(
            """
**You only do this once.** Copy the line below — that is the whole setup.
Everything it needs is already built in, so there is nothing for you to fill
in or look up.

**On your iPhone**
1. In Safari, bookmark any page (tap Share → Add Bookmark). Name it **eBay io**.
2. Tap the bookmarks icon, then Edit, and tap that bookmark.
3. Delete whatever is in the address line and paste the copied line in its place. Save.

**On a computer**
Make a new bookmark named **eBay io** and paste the copied line as its address.

**Then, any time you find a product:** open it, tap your **eBay io** bookmark,
come back here and press **Import capture**.
"""
        )
        try:
            st.code(build_bookmarklet(owner, token), language="javascript")
        except RuntimeError as exc:
            st.error(f"⚠️ {exc}")
            try:
                from core.import_inbox import secrets_diagnostic
                st.caption("Supabase secrets this app can currently see:")
                for line in secrets_diagnostic():
                    st.markdown(f"- {line}")
                st.caption(
                    "Key names and roles only — no key values are shown. If your "
                    "anon key is saved under a different name, rename it to "
                    "SUPABASE_ANON_KEY in Streamlit secrets."
                )
            except Exception:
                pass
            return
        st.caption(
            f"The page you capture is deleted as soon as you import it, and "
            f"anything you never import is thrown away after "
            f"{CAPTURE_TTL_MINUTES} minutes. It reads the page you are already "
            f"looking at in your own browser — it does not get around anything "
            f"on the site, which is why it keeps working."
        )


def _show_manual_entry_form():
    """
    Shown automatically when a source site blocks automated fetching with a
    bot-check/CAPTCHA page (Walmart, Amazon, and similar large retailers do
    this routinely). Pre-fills whatever context we have (domain, source URL)
    and lets the seller paste in the rest by hand — the durable, reliable
    path for sites with strong anti-automation protection.
    """
    domain = st.session_state.get("bot_wall_domain", "")
    src_url = st.session_state.get("bot_wall_url", "")

    st.markdown(f"""
<div class="import-box" style="border-color:#fbd38d;background:linear-gradient(135deg,#fff8f0,#fff3e0);">
<h3 style="color:#92400e;">✋ Manual Entry — {domain or "this site"} blocked automated access</h3>
<p style="color:#744210;">
This site uses anti-bot protection (CAPTCHA / "press and hold to verify you're human")
that no page-fetching tool can pass — only a real browser with a human
actually completing the challenge can get through. Paste the product details
below and we'll still auto-apply SEO optimization, image handling, and
eBay formatting exactly like an automatic import.
</p>
</div>""", unsafe_allow_html=True)

    # ── Paste page source ──────────────────────────────────────────────
    # The block stops a fetch, not the parser. If the seller opens the page
    # in their own browser (passing the challenge as a human) and copies the
    # source, the full extraction pipeline runs on it normally.
    #
    # _capture_panel is NOT called here: it already renders higher up in
    # _tab_import on every import, and a second call created a second button
    # with the same widget key, which Streamlit rejects outright.
    with st.expander("⚡ Faster: paste the page source and auto-extract", expanded=False):
        st.markdown(
            "<p style='color:#744210;font-size:13px;line-height:1.55;'>"
            "Open the product page in your browser, view the page source, select all, "
            "and paste it below. Everything is pulled out automatically — title, price, "
            "brand, description and image URLs — exactly like a normal import.<br>"
            "<b>iPhone:</b> Safari can't view source directly, so use the Shortcuts app "
            "or open the page in a desktop browser.<br>"
            "<b>Desktop:</b> Ctrl+U (Cmd+Option+U on Mac) → Ctrl+A → Ctrl+C."
            "</p>",
            unsafe_allow_html=True,
        )
        pasted = st.text_area(
            "Page source",
            height=130,
            key="manual_pasted_html",
            placeholder="<!DOCTYPE html><html> ... paste the whole page source here ...",
            label_visibility="collapsed",
        )
        if st.button("⚡ Extract from pasted source", type="primary", key="parse_pasted"):
            if not pasted.strip():
                st.warning("Paste the page source first.")
            else:
                with st.spinner("Parsing pasted source..."):
                    res = parse_product_html(pasted, src_url)
                if not res["success"]:
                    st.error(f"❌ {res['error']}")
                else:
                    prod = res["product"]
                    with st.spinner("Auto-optimizing title, description & tags..."):
                        prod = auto_seo_optimize(prod)
                        prod["seo_auto_applied"] = True
                    st.session_state.import_result = prod
                    st.session_state.bot_wall_blocked = False
                    st.success(f"✅ {res['note']}")
                    st.rerun()

    st.markdown(
        "<p class='sec-hdr'><span class='sec-hdr-icon'>✍️</span>Or enter the details by hand</p>",
        unsafe_allow_html=True,
    )

    with st.form("manual_entry_form", clear_on_submit=False):
        st.text_input("Source URL (for reference)", value=src_url, disabled=True)

        m_title = st.text_input("Product Title*", placeholder="Paste the exact product title from the page")
        col1, col2, col3 = st.columns(3)
        with col1:
            m_price = st.text_input("Price (USD)", placeholder="29.99")
        with col2:
            m_brand = st.text_input("Brand", placeholder="e.g. Crest")
        with col3:
            m_condition = st.selectbox("Condition", ["New", "New with tags", "Pre-owned", "Good", "For parts"])

        m_category = st.text_input("Category", placeholder="e.g. Health & Beauty > Oral Care")
        m_description = st.text_area("Description", height=150,
            placeholder="Paste the product description from the page")
        m_features = st.text_area("Key Features (one per line)", height=100,
            placeholder="Long-lasting mint flavor\n3-pack\nWhitens teeth")
        m_image_urls = st.text_area("Image URLs (one per line)", height=100,
            placeholder="Right-click each product photo → Copy Image Address → paste here, one per line")

        submitted = st.form_submit_button("✨ Create Draft & Auto-Optimize", type="primary")

    if submitted:
        if not m_title.strip():
            st.warning("Product title is required.")
            return

        clean_price = re.sub(r"[^\d.]", "", m_price) if m_price else ""

        product = {
            "title":          m_title.strip(),
            "price":          clean_price,
            "brand":          m_brand.strip(),
            "condition":      m_condition,
            "category":       m_category.strip(),
            "description":    m_description.strip(),
            "features":       [f.strip() for f in m_features.splitlines() if f.strip()],
            "specifications": {},
            "images":         [u.strip() for u in m_image_urls.splitlines() if u.strip().startswith("http")],
            "sku":            "",
            "weight":         "",
            "dimensions":     "",
            "variants":       [],
            "tags":           [],
            "domain":         domain,
            "source_url":     src_url,
            "status":         "draft",
            "currency":       "USD",
            "confidence":     "manual",
        }

        product = auto_seo_optimize(product)
        product["seo_auto_applied"] = True

        did = save_draft(product)
        st.success(f"✅ Draft created and SEO-optimized — ID `{did}`")
        st.session_state.bot_wall_blocked = False
        _open_editor(did)
        st.rerun()


# ─── DRAFTS TAB ───────────────────────────────────────────────────────────────

PAGE_SIZE = 12

def _tab_drafts():
    cs, cf = st.columns([4, 2])
    with cs:
        srch = st.text_input("Search", placeholder="🔍 Search by title…",
                              label_visibility="collapsed", key="dsrch")
    with cf:
        filt = st.selectbox("Filter", ["All", "Draft", "Ready", "Live", "Exported"],
                             label_visibility="collapsed", key="dfilt")

    page = st.session_state.drafts_page
    try:
        result = list_drafts(page=page, page_size=PAGE_SIZE)
    except Exception as e:
        st.error(f"⚠️ Could not load drafts: {e}")
        st.caption("Check that `core/draft_store.py` is the latest version and the `product_drafts` table exists in Supabase.")
        return
    drafts = result["items"]

    if result["total"] == 0:
        st.info("No drafts yet. Import a product to get started.")
        if st.button("⬇️ Go to Import", type="primary"):
            _set_tab("import"); st.rerun()
        return

    # Client-side search/filter only applies within current page for display;
    # for a true cross-page search you'd want a server-side query — but with
    # no item cap, paging + light client filtering keeps this fast.
    shown = [d for d in drafts if
             (not srch or srch.lower() in d.get("title","").lower()) and
             (filt == "All" or d.get("status","draft").lower() == filt.lower())]

    st.markdown(f"<div style='font-size:12px;color:#718096;margin-bottom:12px;'>"
                f"{result['total']} total drafts · page {result['page']} of {result['total_pages']}</div>",
                unsafe_allow_html=True)

    for d in shown:
        did    = d.get("draft_id", "?")
        title  = d.get("title", "Untitled")
        price  = d.get("price", "")
        domain = d.get("domain", "")
        imgs   = d.get("images", [])
        status = d.get("status", "draft")
        conf   = d.get("confidence", "low")
        upd    = d.get("updated_at","")[:16].replace("T"," ")

        bmap = {"draft":"b-draft","ready":"b-ready","live":"b-live","exported":"b-exported"}
        cdot = {"high":"#48bb78","medium":"#ed8936","low":"#fc8181"}.get(conf,"#a0aec0")

        ci, cd_info, ca = st.columns([1, 5, 2])
        with ci:
            if imgs:
                try:    st.image(imgs[0], width=70)
                except: st.markdown("📦")
            else:
                st.markdown("<div style='width:70px;height:70px;background:#f0f4f9;border-radius:8px;"
                            "display:flex;align-items:center;justify-content:center;font-size:26px;'>📦</div>",
                            unsafe_allow_html=True)
        with cd_info:
            st.markdown(f"""
<div class="draft-title">{title[:65]}{"…" if len(title)>65 else ""}</div>
<div class="draft-meta">
<span class="badge {bmap.get(status,'b-draft')}">{status.title()}</span>
<span>{"$"+price if price else "No price"}</span>
{"<span>"+domain+"</span>" if domain else ""}
<span>{len(imgs)} img{"s" if len(imgs)!=1 else ""}</span>
<span style="color:{cdot};">● {conf.title()}</span>
<span>Updated {upd}</span>
</div>""", unsafe_allow_html=True)
        with ca:
            # Keyed so the stylesheet keeps these three inline. The global
            # narrow-screen rule stacks columns, which turned one row of
            # icon actions into three full-width rows per draft.
            acts = st.container(key=f"draft_acts_{did}")
            b1, b2, b3 = acts.columns(3)
            with b1:
                if st.button("✏️", key=f"e_{did}", help="Edit",
                             use_container_width=True):
                    _open_editor(did); st.rerun()
            with b2:
                if st.button("⧉",  key=f"d_{did}", help="Duplicate",
                             use_container_width=True):
                    duplicate_draft(did); st.rerun()
            with b3:
                if st.button("🗑",  key=f"x_{did}", help="Delete",
                             use_container_width=True):
                    delete_draft(did); st.rerun()

        st.markdown("<div style='border-top:1px solid #f0f4f9;margin:5px 0;'></div>",
                    unsafe_allow_html=True)

    st.markdown("---")
    _pagination(result["page"], result["total_pages"], "drafts", "drafts_page")

    st.markdown("---")
    if st.button("✨ Auto-SEO This Page", use_container_width=False,
                 help="Optimize all draft-status listings on this page"):
        count = 0
        for d in drafts:
            if d.get("status", "draft") == "draft":
                save_draft(auto_seo_optimize(d), d.get("draft_id"))
                count += 1
        st.success(f"Optimized {count} drafts on this page!")
        st.rerun()


# ─── EDITOR TAB ───────────────────────────────────────────────────────────────

def _open_editor(draft_id: str):
    """
    Opens a draft in the editor. If SEO has never been auto-applied to this
    draft, it's applied automatically right now — no button click required.
    Subsequent manual edits are preserved; SEO only auto-runs once per draft
    unless the seller explicitly clicks ✨ Auto SEO again.
    """
    p = load_draft(draft_id)
    if p:
        if not p.get("seo_auto_applied"):
            p = auto_seo_optimize(p)
            p["seo_auto_applied"] = True
            save_draft(p, draft_id)

        st.session_state.editing_id    = draft_id
        st.session_state.edit_product  = dict(p)
        st.session_state.export_data   = None
        st.session_state.upload_result = None
        st.session_state.prod_tab      = "editor"

def _open_editor_from_ebay(sku: str, listing_id: str = ""):
    """Pull a LIVE eBay listing into the editor (creates a local draft mirror)."""
    result = fetch_inventory_item(sku, listing_id)
    if not result["success"]:
        st.error(f"Could not load listing: {result['error']}")
        return
    product = result["product"]
    did = save_draft(product)
    _open_editor(did)


def _seo_score(p: dict) -> int:
    """
    Kept as a thin wrapper so existing call sites still work. The real
    scoring lives in ui.listing_audit, which weighs the things eBay search
    actually uses and returns the fixes alongside the number — a bare score
    tells a seller nothing about what to do next.
    """
    return listing_audit.audit(p)["score"]

_SEV_STYLE = {
    "critical": ("#fc8181", "Critical"),
    "high":     ("#ed8936", "High"),
    "medium":   ("#ecc94b", "Medium"),
    "low":      ("#90cdf4", "Low"),
}


def _render_audit(report: dict, p: dict) -> None:
    """
    The fix list, worst first, plus measured keyword tools.

    Collapsed by default: the score line above is the at-a-glance read, and
    this is what a seller opens when they want to act on it.
    """
    counts = report["counts"]
    summary = " · ".join(
        f"{counts[s]} {_SEV_STYLE[s][1].lower()}"
        for s in ("critical", "high", "medium", "low") if counts[s]
    ) or "nothing outstanding"

    with st.expander(f"🔎 Listing audit — {summary}", expanded=False):
        cols = st.columns(len(report["breakdown"]))
        for col, (area, b) in zip(cols, report["breakdown"].items()):
            pct = b["points"] / b["max"] if b["max"] else 0
            tone = "#48bb78" if pct >= 0.9 else "#ed8936" if pct >= 0.5 else "#fc8181"
            col.markdown(
                f'<div class="audit-tile"><span class="audit-tile-area">{area.title()}</span>'
                f'<span class="audit-tile-pts" style="color:{tone};">'
                f'{b["points"]:g}<span class="audit-tile-max">/{b["max"]}</span></span></div>',
                unsafe_allow_html=True,
            )

        if not report["findings"]:
            st.success("Every signal eBay looks at is filled in.")
        else:
            st.markdown('<div class="audit-list">', unsafe_allow_html=True)
            for f in report["findings"]:
                tone, sev = _SEV_STYLE.get(f["severity"], ("#a0aec0", "Note"))
                st.markdown(
                    f'<div class="audit-item">'
                    f'<span class="audit-sev" style="background:{tone};">{sev}</span>'
                    f'<div class="audit-body"><strong>{f["message"]}</strong>'
                    f'<span class="audit-fix">{f["fix"]}</span></div></div>',
                    unsafe_allow_html=True,
                )
            st.markdown("</div>", unsafe_allow_html=True)

        st.divider()
        st.markdown(
            "**Measured keywords** — reads the listings eBay is ranking right "
            "now for this item's head term, and reports the words they share. "
            "Only words this item's own description already supports are "
            "offered, so nothing untrue reaches the title."
        )
        if st.button("📊 Measure against live eBay results",
                     key=f"kw_measure_{p.get('draft_id','new')}"):
            with st.spinner("Reading current eBay results…"):
                try:
                    from ui import keyword_demand

                    gap = keyword_demand.term_gap(p.get("title", ""))
                    supported = keyword_demand.supported_gap_terms(
                        p.get("title", ""), p)
                    st.session_state["_kw_gap"] = gap
                    st.session_state["_kw_supported"] = supported
                except Exception as exc:
                    st.session_state["_kw_gap"] = {"error": str(exc)}

        gap = st.session_state.get("_kw_gap")
        if isinstance(gap, dict) and gap.get("error"):
            st.warning(
                "Could not reach eBay's Browse API — check the eBay keys in "
                f"Settings. ({gap['error']})"
            )
        elif isinstance(gap, dict) and gap.get("sampled"):
            supported = st.session_state.get("_kw_supported") or []
            st.caption(
                f"Sampled {gap['sampled']} live listings for “{gap['query']}”."
            )
            if gap.get("missing"):
                st.markdown("**Common in top listings, missing from yours:**")
                st.markdown("  \n".join(
                    f"• `{r['term']}` — in {int(r['share'] * 100)}% of them"
                    + ("  ✅ your copy supports this" if r["term"] in supported else "")
                    for r in gap["missing"]
                ))
            if supported:
                st.success(
                    f"{len(supported)} supported term(s) will be used by the "
                    "next title rewrite."
                )
                p["_gap_terms"] = supported
                st.session_state.edit_product = p
            else:
                st.info(
                    "None of the missing terms appear in this item's own "
                    "copy, so none are safe to add. Fill in more "
                    "Specifications and measure again."
                )
        elif isinstance(gap, dict):
            st.caption("No live results came back for that term.")


def _checklist(p: dict) -> list:
    tl = len(p.get("title",""))
    return [
        (f"Title {tl}/80 chars",            20 <= tl <= 80),
        ("Price set",                        bool(p.get("price"))),
        ("3+ images",                        len(p.get("images",[])) >= 3),
        ("Description > 200 chars",          len(p.get("description","")) > 200),
        ("3+ key features",                  len(p.get("features",[])) >= 3),
        ("Specifications added",             bool(p.get("specifications"))),
        ("5+ search tags",                   len(p.get("tags",[])) >= 5),
        ("Brand filled in",                  bool(p.get("brand"))),
    ]


def _editor_rev() -> int:
    """Revision counter folded into every editor widget key."""
    return int(st.session_state.get("_editor_rev", 0))


def _sync_editor_widgets(p: dict = None) -> None:
    """
    Let the editor fields pick up a programmatic rewrite.

    A Streamlit widget with a key owns its value: once "ed_title" exists in
    session_state the value= argument is ignored, so rewriting p["title"]
    changed the draft while the box kept showing the old text.

    Neither writing nor clearing those keys works: Streamlit raises
    StreamlitAPIException once the widget exists in the run, and these
    buttons sit below their fields. So the keys are versioned instead — a
    bumped revision produces a different key, which is a new widget, which
    initialises from value=. No existing widget's state is touched.
    """
    # Bump the revision instead of touching the widget keys. Streamlit
    # rejects both setting and clearing a widget's key once that widget has
    # been created in the run, and these buttons sit below their fields, so
    # either raised StreamlitAPIException. Changing the key makes Streamlit
    # build a fresh widget, which reads value= and shows the new text.
    st.session_state["_editor_rev"] = _editor_rev() + 1


# ── Photo studio ──────────────────────────────────────────────────────────────

def _studio_source_bytes(p: dict, url: str) -> bytes:
    """
    The original bytes for a photo. A processed photo is re-cut from its
    supplier original, not from its own output, so changing the background
    never degrades the image through a second round of processing.
    """
    originals = p.get("image_originals") or {}
    origin = originals.get(url)
    if origin and image_store.is_remote(origin):
        return studio.fetch_url(origin)
    if image_store.is_remote(url):
        return studio.fetch_url(url)
    data = image_store.read_bytes(url)
    if data is None:
        raise studio.StudioError("This photo's file is missing. Add the original again.")
    return data


def _store_result(res: dict) -> str:
    return image_store.save_jpeg(res["jpeg"], res["digest"])


def _render_photo_studio(p: dict, did) -> None:
    idx = st.session_state.get("_studio_target")
    imgs = p.get("images", [])
    if idx is None or idx >= len(imgs):
        return
    url = imgs[idx]

    with st.container(border=True):
        st.markdown(f"**🪄 Photo studio — image #{idx+1}**")
        st.caption("Cuts the product out of its background, places it on a stock-style "
                   "1600 px square, and brightens it without changing its colour.")

        c_mode, c_shadow = st.columns([3, 2])
        with c_mode:
            mode = st.radio("Background", list(studio.MODES),
                            format_func=lambda k: studio.MODES[k],
                            horizontal=True, key="studio_mode")
        with c_shadow:
            shadow = st.checkbox("Soft shadow under product", value=True, key="studio_shadow")

        go = st.button("Preview cutout", type="primary", use_container_width=True,
                       key="studio_preview")
        if go:
            with st.spinner("Cutting out the product…"):
                try:
                    raw = _studio_source_bytes(p, url)
                    res = studio.process(raw, mode=mode, shadow=shadow)
                    st.session_state["_studio_result"] = {
                        "idx": idx, "mode": mode, "shadow": shadow,
                        "res": res, "source": url,
                    }
                except studio.StudioError as exc:
                    st.session_state.pop("_studio_result", None)
                    st.error(str(exc))
                except Exception as exc:
                    st.session_state.pop("_studio_result", None)
                    st.error(f"The photo could not be processed ({exc.__class__.__name__}).")

        result = st.session_state.get("_studio_result")
        cols = st.columns(2)
        with cols[0]:
            st.caption("Original")
            src = image_store.display_src(url)
            if src:
                st.image(src, use_container_width=True)
        with cols[1]:
            st.caption("Result")
            if result and result.get("idx") == idx:
                res = result["res"]
                st.image(res["jpeg"], use_container_width=True)
            else:
                st.markdown("*Run a preview to see the result.*")

        act_use, act_add, act_close = st.columns(3)
        if result and result.get("idx") == idx:
            res = result["res"]
            if res["confidence"] == "low":
                st.warning(
                    "The engine is not confident about this cutout. "
                    f"{res['note']} Check the edge before you use it, or keep the "
                    "original photo."
                )
            else:
                st.caption(res["note"])

            with act_use:
                if st.button("✅ Use this photo", use_container_width=True, key="studio_use"):
                    ref = _store_result(res)
                    imgs[idx] = ref
                    if image_store.is_remote(result["source"]):
                        p.setdefault("image_originals", {})[ref] = result["source"]
                    p["images"] = imgs
                    save_draft(p, did)
                    st.session_state.pop("_studio_result", None)
                    st.session_state.pop("_studio_target", None)
                    st.rerun()
            with act_add:
                if st.button("➕ Add as new", use_container_width=True, key="studio_add_new"):
                    ref = _store_result(res)
                    p["images"] = imgs + [ref]
                    if image_store.is_remote(result["source"]):
                        p.setdefault("image_originals", {})[ref] = result["source"]
                    save_draft(p, did)
                    st.session_state.pop("_studio_result", None)
                    st.session_state.pop("_studio_target", None)
                    st.rerun()
        with act_close:
            if st.button("Close", use_container_width=True, key="studio_close"):
                st.session_state.pop("_studio_result", None)
                st.session_state.pop("_studio_target", None)
                st.rerun()


def _add_uploaded_photos(p: dict, did, files, mode: str) -> None:
    imgs = list(p.get("images", []))
    added, failed = 0, []
    for f in files:
        if len(imgs) >= 12:
            failed.append(f"{f.name}: the listing already has 12 photos")
            continue
        try:
            res = studio.process(f.getvalue(), mode=mode, shadow=True)
            imgs.append(_store_result(res))
            added += 1
            if res["confidence"] == "low":
                failed.append(f"{f.name}: added, but the cutout is not confident — check it")
        except studio.StudioError as exc:
            failed.append(f"{f.name}: {exc}")
        except Exception as exc:
            failed.append(f"{f.name}: could not process ({exc.__class__.__name__})")
    p["images"] = imgs
    save_draft(p, did)
    st.session_state["_studio_report"] = {"added": added, "problems": failed}
    st.rerun()


def _clean_all_supplier_photos(p: dict, did) -> None:
    imgs = list(p.get("images", []))
    originals = dict(p.get("image_originals") or {})
    done, problems = 0, []
    progress = st.progress(0.0, text="Cleaning supplier photos…")
    remote = [i for i, u in enumerate(imgs) if image_store.is_remote(u)]
    for n, i in enumerate(remote, start=1):
        url = imgs[i]
        try:
            raw = studio.fetch_url(url)
            res = studio.process(raw, mode="white", shadow=True)
            ref = _store_result(res)
            imgs[i] = ref
            originals[ref] = url
            done += 1
            if res["confidence"] == "low":
                problems.append(f"#{i+1}: cutout not confident — check it or revert")
        except studio.StudioError as exc:
            problems.append(f"#{i+1}: {exc}")
        except Exception as exc:
            problems.append(f"#{i+1}: could not process ({exc.__class__.__name__})")
        progress.progress(n / max(1, len(remote)), text=f"Cleaned {n} of {len(remote)}…")
    progress.empty()
    p["images"] = imgs
    p["image_originals"] = originals
    save_draft(p, did)
    st.session_state["_studio_report"] = {"added": done, "problems": problems, "batch": True}
    st.rerun()


def _show_studio_report() -> None:
    rep = st.session_state.pop("_studio_report", None)
    if not rep:
        return
    if rep.get("batch"):
        st.success(f"Cleaned {rep['added']} supplier photo(s).")
    elif rep.get("added"):
        st.success(f"Added {rep['added']} photo(s).")
    for line in rep.get("problems", []):
        st.warning(line)


def _tab_editor():
    if not st.session_state.edit_product:
        st.info("No draft open. Go to Drafts and click ✏️ Edit.")
        if st.button("← Drafts"): _set_tab("drafts"); st.rerun()
        return

    p   = st.session_state.edit_product
    did = st.session_state.editing_id

    if p.get("_from_ebay_sku") or p.get("ebay_listing_id"):
        st.info(
            f"🔗 Editing a **live eBay listing** (SKU `{p.get('_from_ebay_sku') or p.get('sku','')}`). "
            "Publishing from here will update this exact listing on eBay — it will not create a duplicate."
        )

    # Title above its own toolbar: the heading was competing with three
    # buttons for one row and got truncated mid-word.
    st.markdown(
        f"<div class='editor-title'>✏️ {escape(str(p.get('title','Untitled')))}</div>",
        unsafe_allow_html=True,
    )

    bar = st.container(key="editor_toolbar")
    cb, cseo, csave = bar.columns([1, 1.4, 0.7])
    with cb:
        if st.button("← Drafts", use_container_width=True):
            st.session_state.edit_product = None
            _set_tab("drafts"); st.rerun()
    with cseo:
        if st.button("🔄 Rewrite", type="secondary", use_container_width=True,
                     help="Rewrites the title, description and tags. Each click produces a different wording."):
            with st.spinner("Rewriting…"):
                # Advance the variant so each click yields a different
                # wording rather than regenerating the identical text.
                st.session_state["_seo_variant"] = st.session_state.get("_seo_variant", 0) + 1
                p = auto_seo_optimize(p, variant=st.session_state["_seo_variant"])
                p["seo_auto_applied"] = True
                st.session_state.edit_product = p
            save_draft(p, did)
            _sync_editor_widgets(p)
            st.success("Rewritten and saved.")
            st.rerun()
    with csave:
        if st.button("💾 Save", use_container_width=True, help="Save draft"):
            save_draft(p, did); st.toast("Saved!", icon="✅")

    report = listing_audit.audit(p)
    score, grade = report["score"], report["grade"]
    color = "#48bb78" if score >= 75 else "#ed8936" if score >= 50 else "#fc8181"
    st.markdown(f"""
<div class="seo-row">
<span class="seo-lbl-txt">Listing Score</span>
<div class="seo-track"><div class="seo-fill" style="width:{score}%;background:{color};"></div></div>
<span class="seo-label" style="color:{color};">{score}/100</span>
<span style="font-size:12px;color:#718096;">{grade}</span>
</div>""", unsafe_allow_html=True)

    _render_audit(report, p)

    col_l, col_r = st.columns([3, 2])

    with col_l:
        st.markdown('<div class="sec-hdr"><span class="sec-hdr-icon">🏷️</span>Title</div>',
                    unsafe_allow_html=True)
        ct, ctb = st.columns([6, 1])
        with ct:
            p["title"] = st.text_input("Title", value=p.get("title",""),
                                        label_visibility="collapsed", key=f"ed_title_{_editor_rev()}")
        with ctb:
            if st.button("✨ Title", use_container_width=True, help="Rewrite the title"):
                st.session_state["_seo_variant"] = st.session_state.get("_seo_variant", 0) + 1
                # Rewrite from the untouched supplier title. Feeding the
                # already-rewritten title back in made each click append to
                # the last result, so repeated presses degraded the title
                # instead of producing a fresh one.
                p.setdefault("_source_title", p.get("title", ""))
                r = rewrite_title(p.get("_source_title") or p.get("title",""),
                                   brand=p.get("brand",""),
                                   category=p.get("category",""), features=p.get("features",[]),
                                   condition=p.get("condition",""),
                                   variant=st.session_state["_seo_variant"])
                if r["success"]:
                    p["title"] = r["title"]
                    st.session_state.edit_product = p
                    _sync_editor_widgets(p)
                    st.rerun()

        tl = len(p.get("title",""))
        tcls = "title-ok" if tl <= 80 else "title-over"
        tcls = tcls if tl >= 20 else "title-warn"
        st.markdown(f'<div class="title-count {tcls}">{tl}/80 characters</div>',
                    unsafe_allow_html=True)

        st.markdown('<div class="sec-hdr"><span class="sec-hdr-icon">📋</span>Listing Details</div>',
                    unsafe_allow_html=True)
        c1, c2, c3 = st.columns(3)
        with c1: p["price"]  = st.text_input("Price (USD)", value=p.get("price",""), key="ed_price")
        with c2:
            cond_opts = ["New","New with tags","New without tags","New with defects",
                         "Pre-owned","Good","Acceptable","For parts"]
            cur = p.get("condition","New")
            p["condition"] = st.selectbox("Condition", cond_opts,
                                           index=cond_opts.index(cur) if cur in cond_opts else 0,
                                           key="ed_cond")
        with c3: p["category"] = st.text_input("Category", value=p.get("category",""), key="ed_cat")

        # ── eBay leaf category picker ──────────────────────────────────
        # Free-text "category" above is just a human label. eBay requires a
        # specific numeric LEAF category ID for actual publishing — guessing
        # this wrong is exactly what caused error 25005 ("not a leaf
        # category") in earlier versions. This box lets the seller fetch
        # real suggestions from eBay's Taxonomy API and lock one in.
        cat_id_label = p.get("category_id_override", "")
        cat_name_label = p.get("category_id_override_name", "")
        if cat_id_label:
            st.caption(f"✅ eBay category locked: **{cat_name_label}** (ID `{cat_id_label}`)")
        else:
            st.caption("⚠️ No eBay category selected yet — one will be auto-resolved at publish time, "
                       "but picking one explicitly avoids surprises.")

        cc1, cc2 = st.columns([4, 2])
        with cc2:
            if st.button("🔍 Find eBay Category", use_container_width=True, key="btn_find_cat"):
                with st.spinner("Asking eBay for matching categories…"):
                    result = suggest_categories(p.get("title",""), p.get("category",""))
                if result["success"]:
                    st.session_state.category_suggestions = result["suggestions"]
                else:
                    st.session_state.category_suggestions = []
                    st.warning(f"⚠️ {result['error']}")

        suggestions = st.session_state.get("category_suggestions") or []
        if suggestions:
            with cc1:
                options = {f"{s['name']}  ·  {s['path']}  (ID {s['id']})": s for s in suggestions}
                picked = st.selectbox("Select the matching eBay category", list(options.keys()), key="cat_pick")
                if st.button("✅ Use this category", key="btn_use_cat"):
                    chosen = options[picked]
                    p["category_id_override"] = chosen["id"]
                    p["category_id_override_name"] = chosen["name"]
                    st.session_state.category_suggestions = []
                    st.rerun()

        c4, c5 = st.columns(2)
        with c4: p["brand"] = st.text_input("Brand", value=p.get("brand",""), key="ed_brand")
        with c5: p["sku"]   = st.text_input("SKU",   value=p.get("sku",""),   key="ed_sku")

        c6, c7 = st.columns(2)
        with c6: p["weight"]     = st.text_input("Weight",     value=p.get("weight",""),     key="ed_wt")
        with c7: p["dimensions"] = st.text_input("Dimensions", value=p.get("dimensions",""), key="ed_dims")

        p["quantity"] = st.number_input("Quantity", min_value=1, max_value=999999,
                                         value=int(p.get("quantity", 1)), key="ed_qty")

        st.markdown('<div class="sec-hdr"><span class="sec-hdr-icon">📝</span>Description</div>',
                    unsafe_allow_html=True)
        cdb, _ = st.columns([2, 5])
        with cdb:
            if st.button("✨ SEO Rewrite", use_container_width=True, key="btn_desc_rw"):
                with st.spinner("Rewriting…"):
                    r = rewrite_description(
                        title=p.get("title",""),
                        original_description=p.get("description",""),
                        features=p.get("features",[]),
                        specifications=p.get("specifications",{}),
                        category=p.get("category",""),
                        brand=p.get("brand",""),
                        variant=st.session_state.get("_seo_variant", 0) + 1,
                    )
                    st.session_state["_seo_variant"] = st.session_state.get("_seo_variant", 0) + 1
                    if r["success"]:
                        p["description"] = r["description"]
                        st.session_state.edit_product = p
                        _sync_editor_widgets(p)
                        st.rerun()

        p["description"] = st.text_area("Description", value=p.get("description",""),
                                          height=260, label_visibility="collapsed", key=f"ed_desc_{_editor_rev()}")
        st.caption(f"{len(p.get('description',''))} characters")

        st.markdown('<div class="sec-hdr"><span class="sec-hdr-icon">✅</span>Key Features</div>',
                    unsafe_allow_html=True)
        feats_ed = st.text_area("Features (one per line)", value="\n".join(p.get("features",[])),
                                 height=120, label_visibility="collapsed", key=f"ed_feats_{_editor_rev()}")
        p["features"] = [f.strip() for f in feats_ed.splitlines() if f.strip()]

        st.markdown('<div class="sec-hdr"><span class="sec-hdr-icon">🔧</span>Specifications</div>',
                    unsafe_allow_html=True)
        specs_raw = "\n".join(f"{k}: {v}" for k,v in (p.get("specifications") or {}).items())
        specs_ed  = st.text_area("Key: Value per line", value=specs_raw, height=120,
                                  label_visibility="collapsed", key=f"ed_specs_{_editor_rev()}")
        new_specs = {}
        for line in specs_ed.splitlines():
            if ":" in line:
                k, _, v = line.partition(":")
                if k.strip(): new_specs[k.strip()] = v.strip()
        p["specifications"] = new_specs

        st.markdown('<div class="sec-hdr"><span class="sec-hdr-icon">🏷️</span>Search Tags</div>',
                    unsafe_allow_html=True)
        ctg, ctgb = st.columns([6, 1])
        with ctgb:
            if st.button("✨ Tags", use_container_width=True, key="btn_tags", help="Regenerate tags"):
                st.session_state["_seo_variant"] = st.session_state.get("_seo_variant", 0) + 1
                r = generate_tags(p.get("title",""), p.get("description",""),
                                  p.get("category",""),
                                  variant=st.session_state["_seo_variant"])
                if r["success"]:
                    p["tags"] = r["tags"]
                    st.session_state.edit_product = p
                    _sync_editor_widgets(p)
                    st.rerun()
        with ctg:
            tags_ed = st.text_input("Tags (comma-separated)", value=", ".join(p.get("tags",[])),
                                     label_visibility="collapsed", key=f"ed_tags_{_editor_rev()}")
            p["tags"] = [t.strip() for t in tags_ed.split(",") if t.strip()]

    with col_r:
        st.markdown('<div class="sec-hdr"><span class="sec-hdr-icon">🖼️</span>'
                    f'Images ({len(p.get("images",[]))}/12)</div>', unsafe_allow_html=True)
        _show_studio_report()
        imgs   = p.get("images", [])
        to_del = []
        for i in range(0, len(imgs), 3):
            row   = imgs[i:i+3]
            rcols = st.columns(3)
            for j, url in enumerate(row):
                idx = i + j
                with rcols[j]:
                    shown = image_store.display_src(url)
                    if shown:
                        st.image(shown, use_container_width=True)
                    else:
                        st.markdown("🖼️ *file missing*")
                    b_studio, b_del = st.columns(2)
                    with b_studio:
                        if st.button("🪄", key=f"rim_studio_{idx}", use_container_width=True,
                                     help="Cut out the product and place it on a clean background"):
                            st.session_state["_studio_target"] = idx
                            st.session_state.pop("_studio_result", None)
                            st.rerun()
                    with b_del:
                        if st.button("✕", key=f"rim_{idx}", use_container_width=True):
                            to_del.append(idx)
                    tag = " · studio" if image_store.is_local(url) else ""
                    st.caption(f"#{idx+1}{tag}")
        if to_del:
            p["images"] = [u for idx,u in enumerate(imgs) if idx not in to_del]
            st.session_state.pop("_studio_target", None)
            save_draft(p, did)
            st.rerun()

        _render_photo_studio(p, did)

        with st.expander("📷 Add a photo from camera or files"):
            st.caption("Phone photos are cut out and placed on a clean background before they are added.")
            new_files = st.file_uploader(
                "Photos", type=["jpg", "jpeg", "png", "webp", "heic", "heif"],
                accept_multiple_files=True, label_visibility="collapsed",
                key="studio_upload",
            )
            add_mode = st.radio("Background", list(studio.MODES),
                                format_func=lambda k: studio.MODES[k],
                                horizontal=True, key="studio_add_mode")
            if new_files and st.button("🪄 Process and add", type="primary",
                                       use_container_width=True, key="studio_add_go"):
                _add_uploaded_photos(p, did, new_files, add_mode)

        if any(image_store.is_remote(u) for u in imgs):
            if st.button("🪄 Clean up all supplier photos", use_container_width=True,
                         key="studio_batch",
                         help="Cut out and whiten every supplier photo on this listing. "
                              "The original link is kept so any photo can be reverted."):
                _clean_all_supplier_photos(p, did)

        with st.expander("➕ Add image URLs"):
            new_urls_input = st.text_area("One per line", height=70,
                                           label_visibility="collapsed", key="add_imgs")
            if st.button("Add Images", use_container_width=True):
                added = [u.strip() for u in new_urls_input.splitlines()
                         if u.strip().startswith("http")]
                p["images"] = (p.get("images") or []) + added
                st.rerun()
        st.caption("💡 Image #1 = eBay cover photo")

        st.markdown('<div class="sec-hdr"><span class="sec-hdr-icon">📊</span>SEO Checklist</div>',
                    unsafe_allow_html=True)
        for item, ok in _checklist(p):
            icon = '<span class="chk-ok">✅</span>' if ok else '<span class="chk-warn">⚠️</span>'
            st.markdown(f'<div class="chk-row">{icon} {item}</div>', unsafe_allow_html=True)

        if p.get("source_url"):
            st.markdown('<div class="sec-hdr"><span class="sec-hdr-icon">🔗</span>Source</div>',
                        unsafe_allow_html=True)
            st.caption(f"[{p.get('domain','')}]({p['source_url']})")

        if p.get("ebay_listing_url"):
            st.markdown('<div class="sec-hdr"><span class="sec-hdr-icon">🛒</span>Live Listing</div>',
                        unsafe_allow_html=True)
            st.caption(f"[View on eBay]({p['ebay_listing_url']})")

    st.session_state.edit_product = p

    st.markdown("---")
    cg, cp2, cclose = st.columns([3, 2, 2])
    with cg:
        if st.button("📋 Generate eBay Listing", type="primary", use_container_width=True):
            p["ebay_html"] = generate_ebay_html(p)
            p["status"]    = "ready"
            save_draft(p, did)
            st.session_state.export_data  = generate_ebay_export(p)
            st.session_state.edit_product = p
            st.success("Listing generated! Go to the Publish tab to preview and post.")
    with cp2:
        if st.session_state.export_data:
            if st.button("🚀 Go to Publish", use_container_width=True):
                _set_tab("publish"); st.rerun()
    with cclose:
        if st.button("💾 Save & Close", use_container_width=True):
            save_draft(p, did)
            st.session_state.edit_product = None
            _set_tab("drafts"); st.rerun()


# ─── PUBLISH TAB ──────────────────────────────────────────────────────────────

def _tab_publish():
    p   = st.session_state.edit_product
    exp = st.session_state.export_data

    if not p:
        st.info("Open a draft in the Editor first.")
        if st.button("← Editor"): _set_tab("editor"); st.rerun()
        return

    if not exp:
        st.info("Click **Generate eBay Listing** in the Editor tab first.")
        if st.button("← Editor"): _set_tab("editor"); st.rerun()
        return

    st.markdown(f"<div style='font-size:16px;font-weight:800;margin-bottom:16px;'>"
                f"🛒 {p.get('title','')[:60]}</div>", unsafe_allow_html=True)

    t_preview, t_upload = st.tabs(["👁️ Live Preview", "🚀 Upload to eBay"])

    with t_preview:
        st.markdown("**Live Preview:**")
        components.html(exp.get("description_html",""), height=960, scrolling=True)

    with t_upload:
        _upload_panel(p, exp)


def _upload_panel(p: dict, exp: dict):
    did   = st.session_state.editing_id
    owner = _owner()

    try:
        info = get_account_info()
    except Exception as e:
        st.error(f"❌ Could not read eBay account: {e}")
        st.caption(f"Resolved owner_name: `{owner}`")
        return

    if not info:
        st.markdown(f"""
<div class="no-connect-panel">
<h4>⚠️ No eBay Account Connected</h4>
<p>Go to <strong>Settings → eBay</strong> to connect your store via OAuth,
then return here to publish directly with one click.</p>
</div>""", unsafe_allow_html=True)
        st.caption(f"Resolved owner_name: `{owner}` · Make sure the eBay account was connected under this name.")
        with st.expander("📋 Publish manually instead (no eBay connection yet)"):
            st.markdown("Copy the HTML below, then on eBay: Create Listing → Description → click **HTML** → paste.")
            st.text_area("eBay-ready HTML", value=exp.get("description_html",""),
                          height=300, label_visibility="collapsed", key="fallback_html_out")
            st.markdown(f"**Title:** {exp.get('title','')}")
            st.markdown(f"**Price:** ${exp.get('price','')}" if exp.get('price') else "**Price:** (not set)")
            if exp.get("images"):
                st.markdown("**Image URLs:**")
                for url in exp["images"]:
                    st.code(url, language=None)
        return

    acct_label     = (info.get("store_name") or info.get("ebay_username")
                      or info.get("ebay_user_id") or "Your eBay Store")
    env            = info.get("environment", "production")
    env_tag        = " · Sandbox" if env != "production" else " · Live"
    resolved_owner = info.get("_resolved_owner", owner)

    st.markdown(f"""
<div class="upload-panel">
<h4>🚀 Publish to eBay{env_tag}</h4>
<p>Listing will be posted to <strong>{acct_label}</strong>.
Token auto-refreshes on every publish — never stale.</p>
</div>""", unsafe_allow_html=True)
    st.caption(f"Owner: `{resolved_owner}` · Environment: `{env}`")

    st.markdown("**Listing Policies** — required by eBay Inventory API:")
    cload, _ = st.columns([2, 5])
    with cload:
        if st.button("🔄 Load my eBay policies", use_container_width=True, key="load_policies"):
            with st.spinner("Fetching from eBay…"):
                result = get_seller_policies()
                if result.get("error"):
                    st.error(f"Could not load policies: {result['error']}")
                else:
                    st.session_state.policies = result
                    st.rerun()

    policies = st.session_state.policies or {}
    cf, cpcol, cr = st.columns(3)

    with cf:
        ff = policies.get("fulfillment", [])
        if ff:
            sel = st.selectbox("Fulfillment", [x["name"] for x in ff], key="pol_f")
            p["fulfillment_policy_id"] = next(x["id"] for x in ff if x["name"] == sel)
        else:
            p["fulfillment_policy_id"] = st.text_input("Fulfillment Policy ID",
                value=p.get("fulfillment_policy_id",""), key="pol_f_txt")

    with cpcol:
        pp = policies.get("payment", [])
        if pp:
            sel = st.selectbox("Payment", [x["name"] for x in pp], key="pol_p")
            p["payment_policy_id"] = next(x["id"] for x in pp if x["name"] == sel)
        else:
            p["payment_policy_id"] = st.text_input("Payment Policy ID",
                value=p.get("payment_policy_id",""), key="pol_p_txt")

    with cr:
        rr = policies.get("return", [])
        if rr:
            sel = st.selectbox("Return", [x["name"] for x in rr], key="pol_r")
            p["return_policy_id"] = next(x["id"] for x in rr if x["name"] == sel)
        else:
            p["return_policy_id"] = st.text_input("Return Policy ID",
                value=p.get("return_policy_id",""), key="pol_r_txt")

    locs = policies.get("locations", []) or []
    enabled_locs = [x for x in locs if x.get("enabled", True)]
    if enabled_locs:
        labels = [f"{x.get('name') or x.get('key')} · key: {x.get('key')}" for x in enabled_locs]
        current_key = p.get("merchant_location_key", "")
        current_idx = 0
        for i, x in enumerate(enabled_locs):
            if x.get("key") == current_key:
                current_idx = i
                break
        sel = st.selectbox(
            "Inventory Location",
            labels,
            index=current_idx,
            key="loc_select",
            help="This uses the real eBay merchantLocationKey returned by Inventory API."
        )
        p["merchant_location_key"] = enabled_locs[labels.index(sel)]["key"]
        st.caption(f"Using real merchantLocationKey: `{p['merchant_location_key']}`")
    else:
        st.info("No enabled eBay inventory location was returned. The app will create/use `MAINWAREHOUSE` automatically before publishing.")
        p["merchant_location_key"] = "MAINWAREHOUSE"

        st.markdown("**Warehouse address for automatic eBay location creation**")
        ca, cb = st.columns([2, 1])
        with ca:
            p["warehouse_address"] = st.text_input("Warehouse address", value=p.get("warehouse_address", "2083 e 19th St"), key="wh_addr")
        with cb:
            p["warehouse_name"] = st.text_input("Location name", value=p.get("warehouse_name", "Main Warehouse"), key="wh_name")
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            p["warehouse_city"] = st.text_input("City", value=p.get("warehouse_city", "Brooklyn"), key="wh_city")
        with c2:
            p["warehouse_state"] = st.text_input("State", value=p.get("warehouse_state", "NY"), key="wh_state")
        with c3:
            p["warehouse_postal"] = st.text_input("Postal / ZIP", value=p.get("warehouse_postal", "11229"), key="wh_zip")
        with c4:
            p["warehouse_country"] = st.text_input("Country", value=p.get("warehouse_country", "US"), key="wh_country")
        st.caption("eBay will create/use merchantLocationKey `MAINWAREHOUSE`. Keys cannot be renamed after creation.")

    p["ebay_html"] = exp.get("description_html", "")
    st.session_state.edit_product = p

    st.markdown("---")

    missing_policies = not all([
        p.get("fulfillment_policy_id"), p.get("payment_policy_id"), p.get("return_policy_id"),
    ])
    if missing_policies:
        st.warning("⚠️ Load your eBay policies above and select fulfillment, payment, and return policies before publishing.")

    is_live_edit = bool(p.get("_from_ebay_sku") or p.get("ebay_listing_id"))
    publish_label = "🔄 Update Live Listing on eBay" if is_live_edit else "🚀 Publish to eBay"

    if st.button(publish_label, type="primary",
                 use_container_width=True, disabled=missing_policies):
        with st.spinner("Updating eBay…" if is_live_edit else "Publishing to eBay…"):
            result = upload_to_ebay(p)
        st.session_state.upload_result = result
        if result["success"]:
            p["status"]           = "live"
            p["ebay_listing_id"]  = result["listing_id"]
            p["ebay_listing_url"] = result["listing_url"]
            if result.get("merchant_location_key"):
                p["merchant_location_key"] = result["merchant_location_key"]
            save_draft(p, did)
            st.session_state.edit_product = p
        st.rerun()

    ur = st.session_state.upload_result
    if ur:
        if ur.get("success"):
            env_lbl = "Sandbox" if ur.get("environment","production") != "production" else "Live"
            cat_src_label = {
                "taxonomy_api": "✅ matched by eBay's category finder",
                "user_selected": "✅ category you selected",
                "sandbox_fallback": "⚠️ sandbox placeholder category",
                "error_fallback": "⚠️ fallback category — consider picking one explicitly above",
            }.get(ur.get("category_source",""), "")
            st.markdown(f"""
<div class="listing-success">
<div style="font-size:32px;margin-bottom:8px;">🎉</div>
<div class="ls-id">{ur.get('listing_id','')}</div>
<div class="ls-sub">Published to eBay {env_lbl} · SKU: {ur.get('sku','')}</div>
</div>""", unsafe_allow_html=True)
            if ur.get("category_id"):
                st.caption(f"Category used: `{ur['category_id']}` — {cat_src_label}")
            if ur.get("listing_url"):
                st.markdown(f"\n🔗 **[View your listing on eBay]({ur['listing_url']})**")
        else:
            st.error(f"❌ Upload failed: {ur['error']}")
            with st.expander("Troubleshooting"):
                st.markdown("""
- **Category errors (25005 "not a leaf category")**: Click **🔍 Find eBay Category** above and explicitly pick a real leaf category before publishing — don't rely on auto-resolution for unusual products.
- **Policy IDs**: Must be valid policies from your own eBay account, matching the environment (sandbox policies won't work in production and vice versa)
- **Merchant Location**: Must match a location key set up in eBay Seller Hub → Locations
- **Token**: If you reconnected eBay recently and still see auth errors, disconnect and reconnect in Settings
- **Content-Language**: Handled automatically (en-US) — no action needed
                """)


# ─── MY STORE TAB ─────────────────────────────────────────────────────────────

STORE_PAGE_SIZE = 25

def _tab_store():
    st.markdown("<div style='font-size:16px;font-weight:800;margin-bottom:4px;'>"
                "🏬 My eBay Store</div>", unsafe_allow_html=True)
    st.caption("Live listings pulled directly from your connected eBay account — not from our database.")

    try:
        info = get_account_info()
    except Exception as e:
        st.error(f"Could not check eBay connection: {e}")
        return

    if not info:
        st.markdown("""
<div class="no-connect-panel">
<h4>⚠️ No eBay Account Connected</h4>
<p>Connect your store in <strong>Settings</strong> to see your live listings here.</p>
</div>""", unsafe_allow_html=True)
        return

    crf, _ = st.columns([2, 5])
    with crf:
        if st.button("🔄 Refresh listings", use_container_width=True):
            st.session_state.store_data = None
            st.rerun()

    if st.session_state.store_data is None or st.session_state.store_data.get("page") != st.session_state.store_page:
        with st.spinner("Loading your eBay listings…"):
            st.session_state.store_data = fetch_my_listings(
                page=st.session_state.store_page, page_size=STORE_PAGE_SIZE
            )

    data = st.session_state.store_data

    if not data["success"]:
        st.error(f"❌ {data['error']}")
        return

    if data.get("notice"):
        st.info(data["notice"])
        return

    if data["total"] == 0:
        st.info("No live listings found on this signed-in user's connected eBay store yet.")
        return

    st.markdown(f"<div style='font-size:12px;color:#718096;margin-bottom:12px;'>"
                f"{data['total']} live listings · page {data['page']} of {data['total_pages']}</div>",
                unsafe_allow_html=True)

    for item in data["items"]:
        listing_id = item.get("listing_id", "")
        c1, c2, c3, c4 = st.columns([4, 2, 2, 2])
        with c1:
            st.markdown(f"""
<div class="store-row">
<div class="draft-title">{item['title'][:70]}</div>
<div class="draft-meta">
<span class="badge b-live">{item.get('status','ACTIVE')}</span>
<span>${item.get('price','—')}</span>
<span>Qty: {item.get('quantity', 0)}</span>
<span class="store-sku">SKU: {item.get('sku','')}</span>
</div>
</div>""", unsafe_allow_html=True)
        with c2:
            if item.get("listing_url"):
                st.markdown(f"[🔗 View on eBay]({item['listing_url']})")
        with c3:
            if st.button("✏️ Edit", key=f"store_edit_{item.get('listing_id') or item.get('sku')}", use_container_width=True):
                _open_editor_from_ebay(item.get("sku", ""), item.get("listing_id", ""))
                st.rerun()
        with c4:
            confirm_key = f"confirm_del_{listing_id}"
            if st.session_state.get(confirm_key):
                cd1, cd2 = st.columns(2)
                with cd1:
                    if st.button("✅ Confirm", key=f"yes_del_{listing_id}", use_container_width=True):
                        with st.spinner("Ending listing on eBay…"):
                            result = delete_ebay_listing(listing_id)
                        if result["success"]:
                            st.success("Listing ended on eBay.")
                            st.session_state.store_data = None
                            st.session_state[confirm_key] = False
                            st.rerun()
                        else:
                            st.error(f"❌ {result['error']}")
                            st.session_state[confirm_key] = False
                with cd2:
                    if st.button("✖ Cancel", key=f"no_del_{listing_id}", use_container_width=True):
                        st.session_state[confirm_key] = False
                        st.rerun()
            else:
                if st.button("🗑️ Delete", key=f"del_{listing_id}", use_container_width=True,
                             help="Permanently ends this listing on eBay — cannot be undone"):
                    st.session_state[confirm_key] = True
                    st.rerun()

    st.markdown("---")
    _pagination(data["page"], data["total_pages"], "store", "store_page")


# ─── Main ─────────────────────────────────────────────────────────────────────

def render_products() -> None:
    _init()
    st.markdown(CSS, unsafe_allow_html=True)

    try:
        drafts_count = list_drafts(page=1, page_size=1)["total"]
    except Exception as e:
        st.error(
            f"⚠️ Could not load drafts from the database: {e}\n\n"
            "This usually means `core/draft_store.py` in this deployment is an older "
            "version, or the `product_drafts` table doesn't exist yet in Supabase. "
            "Drafts will not work correctly until this is fixed."
        )
        drafts_count = 0

    try:
        store_err = get_last_error()
    except Exception:
        store_err = None
    if store_err:
        st.warning(f"⚠️ {store_err}", icon="⚠️")

    _hero(drafts_count)
    _account_banner()
    _tabs(drafts_count)

    tab = st.session_state.prod_tab
    if   tab == "import":  _tab_import()
    elif tab == "drafts":  _tab_drafts()
    elif tab == "editor":  _tab_editor()
    elif tab == "publish": _tab_publish()
    elif tab == "store":   _tab_store()
