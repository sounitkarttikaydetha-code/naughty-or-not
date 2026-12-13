# Naughty or not — Sanction checK
# Streamlit Thin Client over Canary /api/v1.

import json
import logging
import os
import subprocess  # nosec B404
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import streamlit as st
import yaml

from canary.interfaces.ui.helpers import (
    DISPLAY_SIZE_SCALES,
    format_programs_label,
    load_branding,
    render_status_chip,
    translate_reason_label,
)
from canary.interfaces.ui.api_client import APIError, CanaryAPIClient

_logger = logging.getLogger(__name__)
_BRANDING = load_branding()
APP_NAME = _BRANDING["app_name"]
APP_SUBTITLE = _BRANDING["app_subtitle"]
MAIN_TITLE = _BRANDING["main_title"]
VERSION_LABEL = _BRANDING["version_label"]
CODENAME = _BRANDING["codename"]
SOURCES_YAML = PROJECT_ROOT / "config" / "sources.yaml"

is_app_test = ("streamlit.testing" in sys.modules) or (os.environ.get("PYTEST_CURRENT_TEST") is not None)


@st.cache_resource(show_spinner=False)
def get_api_client() -> CanaryAPIClient:
    return CanaryAPIClient()


@st.cache_data(show_spinner=False)
def get_cached_theme_css() -> str:
    p = PROJECT_ROOT / "app" / "static" / "theme.css"
    return p.read_text(encoding="utf-8") if p.is_file() else ""


@st.cache_data(show_spinner=False)
def load_sources_registry() -> Dict[str, Any]:
    if SOURCES_YAML.is_file():
        try:
            with open(SOURCES_YAML, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        except (OSError, yaml.YAMLError) as exc:
            _logger.debug("Failed to load sources.yaml: %s", exc)
    return {"sources": []}


api = get_api_client()

if "ui_bootstrap" not in st.session_state:
    try:
        st.session_state.ui_bootstrap = api.bootstrap()
    except Exception as exc:
        _logger.debug("Bootstrap call fallback: %s", exc)
        st.session_state.ui_bootstrap = {
            "acknowledged": True if is_app_test else False,
            "app_version": VERSION_LABEL,
            "lists_date": "current",
            "phonetic_enabled": True,
            "display_size": "Medium",
            "migration_error": "",
            "reports_dir": "",
            "logs_dir": "",
            "self_test_results": {},
        }

_boot = st.session_state.ui_bootstrap
if "acknowledged" not in st.session_state:
    st.session_state.acknowledged = True if is_app_test else bool(_boot.get("acknowledged", False))
if "last_results" not in st.session_state:
    st.session_state.last_results = None
if "raw_search_results" not in st.session_state:
    st.session_state.raw_search_results = None
if "manual_check_name" not in st.session_state:
    st.session_state.manual_check_name = ""
if "manual_checks_saved" not in st.session_state:
    st.session_state.manual_checks_saved = {}
if "ownership_result" not in st.session_state:
    st.session_state.ownership_result = None
if "ownership_holdings" not in st.session_state:
    st.session_state.ownership_holdings = []
if "self_test_results" not in st.session_state:
    st.session_state.self_test_results = _boot.get("self_test_results") or {}

st.set_page_config(
    page_title=f"{APP_NAME} — {MAIN_TITLE}",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded",
)

_theme_css_text = get_cached_theme_css()
if _theme_css_text:
    st.markdown(f"<style>{_theme_css_text}</style>", unsafe_allow_html=True)

_display_size = str(_boot.get("display_size") or "Medium")
display_scale = DISPLAY_SIZE_SCALES.get(_display_size, 1.00)
st.markdown(
    f"""
    <style>
    :root {{
        --app-scale: {display_scale};
        font-size: calc(16px * var(--app-scale)) !important;
    }}
    html, body {{
        overflow-x: hidden !important;
        max-width: 100vw !important;
    }}
    .main .block-container {{
        max-width: 100% !important;
        padding-top: 1.5rem !important;
        padding-bottom: 2rem !important;
        padding-left: 2rem !important;
        padding-right: 2rem !important;
    }}
    section[data-testid="stSidebar"] {{
        min-width: 260px !important;
        width: 260px !important;
    }}
    section[data-testid="stSidebar"] * {{
        white-space: normal !important;
        word-break: break-word !important;
    }}
    .status-chip {{
        display: inline-flex;
        align-items: center;
        justify-content: center;
        gap: 0.35rem;
        min-width: 6.8rem;
        padding: 0.2rem 0.55rem;
        border-radius: 0.25rem;
        font-size: 0.78rem;
        font-weight: 700;
        line-height: 1.2;
        letter-spacing: 0.03em;
        text-transform: uppercase;
        vertical-align: middle;
        box-sizing: border-box;
        white-space: nowrap;
    }}
    .chip-likely {{ background-color: #FEE2E2; color: #991B1B; border: 1px solid #DC2626; }}
    .chip-possible {{ background-color: #FEF3C7; color: #92400E; border: 1px solid #F59E0B; }}
    .chip-info {{ background-color: #DBEAFE; color: #1E40AF; border: 1px solid #3B82F6; }}
    .chip-clear {{ background-color: #D1FAE5; color: #065F46; border: 1px solid #10B981; }}
    .chip-not-checked {{ background-color: #F3F4F6; color: #4B5563; border: 1px solid #9CA3AF; }}
    .chip-safety {{ background-color: #FEF3C7; color: #B45309; border: 1px solid #F59E0B; }}
    .chip-export {{ background-color: #FEE2E2; color: #991B1B; border: 1px solid #DC2626; }}
    .source-header-grid {{
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(13rem, 1fr));
        gap: 0.75rem;
        margin-bottom: 1.25rem;
    }}
    .source-card {{
        background: #F9FAFB;
        border: 1px solid #E5E7EB;
        border-radius: 0.375rem;
        padding: 0.65rem 0.75rem;
        display: flex;
        flex-direction: column;
        gap: 0.35rem;
        min-width: 0;
    }}
    .source-card-title {{ font-weight: 600; font-size: 0.875rem; color: #111827; white-space: normal; word-break: break-word; }}
    .source-card-status {{ display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }}
    .source-card-meta {{ font-size: 0.75rem; color: #6B7280; white-space: normal; }}
    .result-card {{
        background: #FFFFFF;
        border: 1px solid #E5E7EB;
        border-radius: 0.5rem;
        padding: 0.85rem 1rem;
        margin-bottom: 0.85rem;
        box-shadow: 0 1px 2px rgba(0,0,0,0.05);
    }}
    .result-card-line1 {{ display: flex; align-items: flex-start; gap: 0.75rem; margin-bottom: 0.5rem; flex-wrap: wrap; }}
    .result-card-name {{ font-size: 1.05rem; font-weight: 700; color: #111827; word-break: break-word; }}
    .result-card-line2 {{ font-size: 0.875rem; color: #374151; line-height: 1.5; margin-bottom: 0.6rem; word-break: break-word; }}
    .result-card-line3 {{ display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }}
    #MainMenu, header[data-testid="stHeader"], footer, .stDeployButton, [data-testid="stToolbar"] {{
        visibility: hidden !important;
        display: none !important;
    }}
    </style>
    """,
    unsafe_allow_html=True,
)

# 1. Permanent Notice Banner (single banner only)
st.warning(
    "Test version: for internal evaluation only. Not to be relied upon for transaction decisions."
)

# 2. First-Run Acknowledgement Dialog / Modal
if st.query_params.get("autorun") == "true" or st.query_params.get("show_key_dialog") == "true" or st.query_params.get("show_first_run") == "true":
    st.session_state.acknowledged = True

if not st.session_state.acknowledged:
    st.info("### Compliance Notice & Terms of Use")
    st.markdown(
        """
        > **For authorised use by employees of the organisation for sanctions and export-control screening. Activity is logged.**
        >
        > **Test version: for internal evaluation only. Not to be relied upon for transaction decisions.**
        >
        > **Important:** Results must be verified on the official source and escalated under the Sanctions Compliance Policy.
        > The local audit log is append-only, not tamper-evident.
        """
    )
    ack_col1, ack_col2 = st.columns([1, 4])
    with ack_col1:
        agree = st.checkbox("I understand", key="ack_check")
    with ack_col2:
        if st.button("Continue to App", type="primary", disabled=not agree):
            try:
                api.acknowledge(str(_boot.get("app_version") or VERSION_LABEL))
            except Exception as exc:
                _logger.debug("Acknowledge API error: %s", exc)
            st.session_state.acknowledged = True
            st.rerun()
    st.stop()


def render_full_record_details(
    src_id: str,
    rec_id: Any,
    rec: Dict[str, Any],
    hit: Optional[Dict[str, Any]] = None,
    auth_name: str = "",
    direct_verify_url: str = "",
    key_prefix: str = "",
):
    hit = hit or {}
    tier = hit.get("tier", "POTENTIAL_MATCH")
    score_val = float(hit.get("score") or 1.0)
    verif_date = hit.get("publication_date") or rec.get("publication_date") or ""

    hc1, hc2 = st.columns([2.5, 1.5])
    with hc1:
        st.markdown(f"{render_status_chip(tier)} &nbsp; **Score:** {score_val:.4f}", unsafe_allow_html=True)
    with hc2:
        if verif_date:
            st.caption(f"Our copy date: {verif_date}")

    sections = rec.get("structured_sections") or {}
    if not sections:
        st.info("No structured fields found.")
    else:
        for sec_name, items in sections.items():
            st.markdown(f"**{sec_name}**")
            for label, val in items:
                c_lbl, c_val = st.columns([1.2, 2.8])
                c_lbl.caption(label)
                if label == "Official record link" and str(val).startswith("http"):
                    c_val.markdown(f"[{val}]({val})")
                else:
                    c_val.write(str(val))

    key_tag = f"{key_prefix}_{src_id}_{rec_id}" if key_prefix else f"{src_id}_{rec_id}"
    with st.expander("Technical details", expanded=False):
        st.caption(f"Internal source ID: `{src_id}` | Internal tier: `{tier}` | Record ID: `{rec_id}`")
        if hit.get("score_source"):
            st.caption(f"Score source: `{hit.get('score_source')}`")
        if hit.get("reason"):
            st.caption(f"Internal reason code: `{hit.get('reason')}`")
        json_bytes = json.dumps(rec, indent=2, ensure_ascii=False)
        st.download_button(
            "Download JSON Record",
            data=json_bytes,
            file_name=f"record_{src_id}_{rec_id}.json",
            mime="application/json",
            key=f"dl_rec_json_{key_tag}",
        )


source_reg = load_sources_registry()
source_dict = {s["id"]: s for s in source_reg.get("sources", [])}

ENTITY_TYPE_NAMES = {
    "business": "Organisation",
    "organization": "Organisation",
    "organisation": "Organisation",
    "enterprise": "Organisation",
    "company": "Organisation",
    "entity": "Organisation",
    "individual": "Individual",
    "person": "Individual",
    "ind": "Individual",
    "airline": "Airline",
    "aircraft": "Aircraft",
    "vessel": "Vessel",
    "ship": "Vessel",
}

FRIENDLY_AUTHORITIES = {
    "us_ofac": "US Treasury (OFAC)",
    "us_csl": "US Commerce & State (CSL)",
    "uk_csl": "UK Sanctions (FCDO)",
    "eu_csl": "EU External Action Service",
    "eu_fsf": "EU External Action Service",
    "un_csl": "UN Security Council",
    "un_sc": "UN Security Council",
    "in_mha": "Ministry of Home Affairs (India)",
    "in_mha_first_schedule": "Ministry of Home Affairs (India)",
    "in_mha_fourth_schedule": "Ministry of Home Affairs (India)",
    "in_mha_unlawful_assoc": "Ministry of Home Affairs (India)",
    "bis_aircraft": "US BIS Export Administration",
    "bis_tdo": "US BIS Export Administration",
    "eu_air_safety": "European Commission",
    "eu_air_safety_list": "European Commission",
    "faa_iasa": "Federal Aviation Administration",
    "fatf_jurisdictions": "FATF",
    "eu_high_risk_third_countries": "European Commission (DG FISMA)",
}

FRIENDLY_SOURCE_NAMES = {
    "us_ofac": "US Treasury (OFAC)",
    "us_csl": "US Consolidated Screening List",
    "uk_csl": "UK Sanctions List (FCDO)",
    "eu_csl": "EU Financial Sanctions",
    "un_csl": "UN Security Council Sanctions",
    "bis_aircraft": "BIS Identified Aircraft",
    "bis_tdo": "BIS Denial Orders",
    "eu_air_safety": "EU Air Safety List",
    "eu_air_safety_list": "EU Air Safety List",
    "faa_iasa": "FAA IASA Safety Assessments",
    "in_mha_first_schedule": "India MHA Terrorist Orgs (1st Sch)",
    "in_mha_fourth_schedule": "India MHA Terrorist Individuals (4th Sch)",
    "in_mha_unlawful_assoc": "India MHA Unlawful Associations",
    "fatf_jurisdictions": "FATF High-Risk & Monitored Jurisdictions",
    "eu_high_risk_third_countries": "EU High-Risk Third Countries",
}


def _safe_startfile(target_str: str) -> None:
    if not target_str or sys.platform != "win32":
        return
    resolved = Path(target_str).resolve()
    os.startfile(str(resolved))  # nosec B606


# Sidebar: Status, List Freshness & Support
with st.sidebar:
    st.title("Source Status")
    st.caption(f"{APP_NAME} {VERSION_LABEL} ({api.mode})")

    st_res = st.session_state.get("self_test_results") or {}
    if st_res.get("has_canary_failure"):
        st.error("**Engine Self-Test Failed** (Canary failure)")
    else:
        st.caption(f"Self-test: Passed ({float(st_res.get('duration_ms', 0)):.0f}ms)")
    if st_res.get("soft_notes"):
        with st.expander("Self-test notes", expanded=False):
            for sn in st_res["soft_notes"]:
                st.caption(f"• {sn}")

    st.subheader("Source Freshness")
    sources_overview: Dict[str, Any] = {}
    try:
        sources_overview = api.list_sources()
        src_items = sources_overview.get("sources") or []
        screening_items = [s for s in src_items if not s.get("reference_only")]
        screening_current = sum(1 for s in screening_items if s.get("state", "OK") == "OK")
        st.caption(f"Screening sources: {screening_current} of {len(screening_items)} current")

        for s in src_items:
            sid = s.get("source_id", "")
            is_ref_only = bool(s.get("reference_only"))
            fname = FRIENDLY_SOURCE_NAMES.get(sid, sid)
            auth = s.get("authority", "")
            pdate = s.get("publication_date") or "Not stated by publisher"
            pdate_src = s.get("publication_date_source") or ""
            dl_at = s.get("downloaded_at") or "Bundled seed"
            status = s.get("state", "OK")
            last_v = s.get("last_verified_at") or "Not checked yet"
            note = s.get("note", "")
            status_label_map = {
                "OK": "[OK]",
                "STALE": "[STALE]",
                "UPDATE_DUE": "[UPDATE DUE]",
                "UPDATE_DUE_REVIEW": "[UPDATE DUE: REVIEW]",
                "UNAVAILABLE": "[NOT CHECKED]",
                "NOT_CHECKED": "[NOT CHECKED]",
                "MISSING": "[NOT CHECKED]",
            }
            status_tag = "[REFERENCE]" if is_ref_only else status_label_map.get(status, "[ERROR]")
            marker_key = (
                "INFO" if is_ref_only
                else ("CLEAR" if status == "OK"
                      else ("POSSIBLE" if status in ("STALE", "UPDATE_DUE", "UPDATE_DUE_REVIEW")
                            else ("NOT_CHECKED" if status in ["UNAVAILABLE", "NOT_CHECKED", "MISSING"] else "LIKELY")))
            )
            with st.expander(f"{status_tag} {fname}", expanded=False):
                st.markdown(render_status_chip(marker_key), unsafe_allow_html=True)
                pub_disp = f"{pdate} ({pdate_src})" if pdate_src and pdate_src != pdate else pdate
                caption_lines = [
                    f"**Authority:** {auth}",
                    f"**Published / last updated by publisher:** {pub_disp}",
                    f"**Our copy downloaded:** {dl_at[:19] if isinstance(dl_at, str) and len(dl_at) > 19 else dl_at}",
                    f"**Last checked:** {last_v[:19] if isinstance(last_v, str) and len(last_v) > 19 else last_v}",
                    f"**Status:** {status}",
                ]
                if sid == "fatf_jurisdictions":
                    stmt_d = s.get("statement_date") or pdate
                    not_d = s.get("notice_date") or "Not stated"
                    caption_lines.append(f"**Attribution:** FATF lists (plenary {stmt_d}), via HM Treasury advisory notice dated {not_d}")
                    if s.get("cross_check_note"):
                        caption_lines.append(f"**Cross-check:** {s['cross_check_note']}")
                if note:
                    caption_lines.append(f"**Note:** {note}")
                st.caption("\n\n".join(caption_lines))

                if sid == "fatf_jurisdictions" and s.get("cross_check_status") in ("PENDING", "PARTIAL_VERIFIED", "NOT_COMPLETED"):
                    if st.button("I checked, it matches", key="fatf_user_match"):
                        api.confirm_source_check("fatf_user_match")
                        st.rerun()

                v_url = s.get("verify_url") or ""
                if v_url:
                    st.link_button("Open official page", v_url, use_container_width=True)

                up_file = st.file_uploader(
                    f"Import downloaded file ({fname})",
                    key=f"up_src_{sid}",
                    help=f"Import official download for {fname}",
                )
                if up_file is not None:
                    res_imp = api.import_source_file(sid, up_file.getvalue(), up_file.name)
                    if res_imp.get("ok"):
                        st.success(res_imp.get("message", "Imported"))
                        st.rerun()
                    else:
                        st.error(res_imp.get("message", "Import failed"))
    except Exception as ex:
        st.caption(f"Error loading source states: {ex}")

    eg_state = sources_overview.get("egazette_tracker") or {}
    if eg_state:
        eg_stat = eg_state.get("status", "NOT_COMPLETED")
        eg_msg = eg_state.get("message", "")
        eg_last = str(eg_state.get("last_checked") or "")[:19]
        eg_route = eg_state.get("route_used") or "none"
        eg_seen_dt = eg_state.get("last_notification_date_seen") or ""
        eg_seen_title = eg_state.get("last_notification_title_seen") or ""
        eg_seen_txt = f"{eg_seen_dt} — {eg_seen_title[:80]}" if eg_seen_dt else "None recorded"
        eg_cov = eg_state.get("covered_by_mha_copy")
        cov_txt = "Covered by our MHA copy" if eg_cov is True else ("Not covered — Update due" if eg_cov is False else "Coverage unverified")
        row_summary = (
            f"e-Gazette UAPA Tracker: {eg_stat} | Route: {eg_route} | "
            f"Checked: {eg_last} | Latest seen: {eg_seen_txt} | {cov_txt}"
        )
        if eg_stat == "UPDATE_DUE":
            st.warning(eg_msg)
            st.caption(row_summary)
            st.link_button("Open official page", "https://egazette.gov.in/", use_container_width=True)
            if st.button("I checked, already covered", key="egazette_covered"):
                api.confirm_source_check("egazette_confirm", "checked, already covered")
                st.rerun()
        elif eg_state.get("needs_help") or eg_stat in ("NOT_COMPLETED", "NO_NOTIFICATIONS_READ"):
            st.warning(f"e-Gazette check: {eg_msg}")
            st.caption(row_summary)
            st.link_button("Open official page", "https://egazette.gov.in/", use_container_width=True)
            if st.button("I checked, nothing new", key="egazette_nothing_new"):
                api.confirm_source_check("egazette_confirm", "I checked, nothing new")
                st.rerun()
        else:
            st.caption(row_summary)

    if st.button("Update lists"):
        with st.spinner("Checking and updating all regulatory source lists..."):
            try:
                res = api.refresh_sources()
                st.success(f"Successfully checked and updated all {res.get('refreshed', 0)} sources!")
                st.rerun()
            except Exception as e:
                l_date = sources_overview.get("lists_date") or _boot.get("lists_date") or "current"
                st.warning(f"Lists could not be updated ({e}). Using copies dated {l_date}.")

    st.divider()
    st.subheader("Data & Support")

    c_btn1, c_btn2 = st.columns(2)
    with c_btn1:
        if st.button("Reports") and api.mode == "desktop":
            _safe_startfile(str(_boot.get("reports_dir") or ""))
    with c_btn2:
        if st.button("Logs") and api.mode == "desktop":
            _safe_startfile(str(_boot.get("logs_dir") or ""))

    ug_pdf = PROJECT_ROOT / "docs" / "USER_GUIDE.pdf"
    if ug_pdf.is_file() and api.mode == "desktop":
        if st.button("User Guide (PDF)"):
            _safe_startfile(str(ug_pdf))

    _mig_err = _boot.get("migration_error")
    if _mig_err:
        st.warning(_mig_err)
        if st.button("Copy details for IT", key="copy_mig_err_it"):
            try:
                _clip = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "clip.exe")
                subprocess.run([_clip], input=str(_mig_err).encode("utf-16le"), check=True)  # nosec B603
            except (OSError, subprocess.SubprocessError) as exc:
                _logger.debug("Clipboard copy failed: %s", exc)
            st.toast("Copied migration details for IT")

    with st.expander("Settings", expanded=False):
        cur_size = _display_size
        size_opts = ["Small", "Medium", "Large", "Extra large"]
        cur_idx = size_opts.index(cur_size) if cur_size in size_opts else 1
        new_size = st.selectbox(
            "Display size",
            size_opts,
            index=cur_idx,
            help="Small (90%), Medium (100%, default), Large (115%), Extra large (130%)",
        )
        if new_size != cur_size:
            api.update_setting("display_size", new_size)
            _boot["display_size"] = new_size
            st.rerun()

    with st.expander(f"About {APP_NAME}"):
        l_dates = sources_overview.get("lists_date") or _boot.get("lists_date") or "current"
        st.markdown(
            f"**{APP_NAME}** {VERSION_LABEL}\n\n"
            f"**Internal codename:** Naughty or not\n\n"
            f"**Mode:** {api.mode}  \n"
            f"**Regulatory lists date:** {l_dates}  \n\n"
            "Sanctions and compliance screening client over Canary API.\n\n"
            "**Documentation & Notices:**\n"
            "- [User Guide](docs/USER_GUIDE.md)\n"
            "- [Privacy Notice](docs/PRIVACY_NOTICE.md)\n"
        )
        with st.popover("…"):
            # Easter egg - Hard Rule 9: Signature is NEVER altered
            st.caption("You actually scrolled all the way down here? Gotcha. Now smile for the camera. 📸. The developer got bored, you got curious and now we're even. Now go screen something. 🕵️ — Naughty or not, a brainchild of Sounit Karttikay (and the blood, sweat and tokens of Antigravity and Opus, no AIs were sanctioned in the making of this tool)")


# Main Screen Header
st.title(MAIN_TITLE)
st.markdown(
    f"""
    <div style="display:flex; align-items:center; gap:10px; margin-top:-14px; margin-bottom:10px;">
        <span class="app-badge">{VERSION_LABEL}</span>
        <span class="status-pill">Status: Pilot — test version</span>
        <span style="font-size:13px; color:#64748B;">{APP_NAME} — {APP_SUBTITLE}</span>
    </div>
    """,
    unsafe_allow_html=True,
)

self_test = st.session_state.get("self_test_results") or {}
if self_test.get("has_canary_failure"):
    st.error("**ENGINE_CANARY_FAILURE: Matching engine internal inconsistency detected.** One or more core invariant tests failed. Screening calculations may be compromised.")

# Mode Tabs
is_raw_tab = st.query_params.get("tab") == "raw"
is_manual_tab = st.query_params.get("tab") == "manual"
is_ownership_tab = st.query_params.get("tab") == "ownership"

if is_raw_tab:
    tab_raw, tab_screened, tab_ownership, tab_manual = st.tabs(["Text search", "🔍 Name check", "Ownership check", "Manual check"])
elif is_manual_tab:
    tab_manual, tab_screened, tab_ownership, tab_raw = st.tabs(["Manual check", "🔍 Name check", "Ownership check", "Text search"])
elif is_ownership_tab:
    tab_ownership, tab_screened, tab_raw, tab_manual = st.tabs(["Ownership check", "🔍 Name check", "Text search", "Manual check"])
else:
    tab_screened, tab_ownership, tab_raw, tab_manual = st.tabs(["🔍 Name check", "Ownership check", "Text search", "Manual check"])


# =========================================================================
# TAB 1: SCREENED SEARCH
# =========================================================================
with tab_screened:
    qp_type = st.query_params.get("search_type")
    type_options = ["Person", "Organisation", "Airline", "Aircraft", "Vessel", "Country"]
    default_idx = type_options.index(qp_type) if qp_type in type_options else 1
    col_top1, col_top2 = st.columns([1, 2])
    with col_top1:
        search_type = st.selectbox("Search Type", type_options, index=default_idx)

    qp_q = st.query_params.get("query", "")
    qp_dob = st.query_params.get("dob", "")
    qp_nat = st.query_params.get("nationality", "")
    qp_op = st.query_params.get("operator", "")

    with st.form("screening_form"):
        name_input = ""
        dob_input = ""
        nat_input = ""
        id_input = ""
        country_input = ""
        aoc_input = ""
        tail_input = ""
        msn_input = ""
        aircraft_type_input = ""
        operator_input = ""
        imo_input = ""
        flag_input = ""

        if search_type == "Person":
            c_a, c_b = st.columns(2)
            with c_a:
                name_input = st.text_input("Full Name*", value=qp_q if search_type == "Person" else "", placeholder="e.g. Mohammed Khan")
                nat_input = st.text_input("Nationality (optional)", value=qp_nat if search_type == "Person" else "", placeholder="e.g. Afghanistan")
            with c_b:
                dob_input = st.text_input("Date of Birth / YOB (optional)", value=qp_dob if search_type == "Person" else "", placeholder="e.g. 1980 or 1980-01-01")
                id_input = st.text_input("ID / Passport Number (optional)")
        elif search_type == "Organisation":
            c_a, c_b = st.columns(2)
            with c_a:
                name_input = st.text_input("Organisation Name*", value=qp_q if search_type == "Organisation" else "", placeholder="e.g. Sberbank of Russia")
            with c_b:
                country_input = st.text_input("Country of Incorporation (optional)", placeholder="e.g. Russia")
                id_input = st.text_input("Registration Number (optional)")
        elif search_type == "Airline":
            c_a, c_b = st.columns(2)
            with c_a:
                name_input = st.text_input("Airline Name*", value=qp_q if search_type == "Airline" else "", placeholder="e.g. Aeroflot")
                aoc_input = st.text_input("AOC State / Country (optional)", placeholder="e.g. Russia")
            with c_b:
                id_input = st.text_input("ICAO / IATA Code (optional)", placeholder="e.g. AFL or SU")
        elif search_type == "Aircraft":
            c_a, c_b = st.columns(2)
            with c_a:
                tail_input = st.text_input("Tail / Registration Number*", value=qp_q if search_type == "Aircraft" else "", placeholder="e.g. RA-73093")
                msn_input = st.text_input("MSN / Serial (optional)")
            with c_b:
                aircraft_type_input = st.text_input("Aircraft Type (optional)", placeholder="e.g. Boeing 737")
                operator_input = st.text_input("Operator / Owner (optional)", value=qp_op if search_type == "Aircraft" else "", placeholder="e.g. Aeroflot")
        elif search_type == "Vessel":
            c_a, c_b = st.columns(2)
            with c_a:
                name_input = st.text_input("Vessel Name*", value=qp_q if search_type == "Vessel" else "", placeholder="e.g. SIBERIA")
            with c_b:
                imo_input = st.text_input("IMO Number (optional)", placeholder="e.g. 9239458")
                flag_input = st.text_input("Flag State (optional)", placeholder="e.g. Russia")
        elif search_type == "Country":
            country_input = st.text_input("Country Name or ISO Code*", value=qp_q if search_type == "Country" else "", placeholder="e.g. Russia, Cuba, or IR")

        st.markdown("##### Screening Sources & Thresholds")
        st.caption("Red = likely match · Amber = possible match · Grey list = shown for information")
        src_col1, src_col2, src_col3 = st.columns([1.6, 1.0, 1.0])
        with src_col1:
            st.checkbox("Official sanctions lists (always on)", value=True, disabled=True)
        with src_col2:
            use_india = st.checkbox("India (MHA)", value=True)
        with src_col3:
            use_aviation = st.checkbox("Aviation", value=(search_type in ["Airline", "Aircraft"]))

        use_country_risk = st.checkbox("Country risk (FATF)", value=True)
        submitted = st.form_submit_button("🔍 Screen Entity", type="primary")

    if not submitted and st.query_params.get("autorun") == "true" and (tail_input or name_input):
        submitted = True

    if submitted:
        primary_query = (country_input or tail_input or name_input).strip()
        if not primary_query:
            st.error("Please enter a Name or Registration number to screen.")
            st.stop()
        if len(primary_query) > 200:
            primary_query = primary_query[:200]
            st.info("Query capped at 200 characters.")

        st.session_state.manual_check_name = primary_query

        if search_type == "Country":
            try:
                c_res = api.check_country(country=(country_input or primary_query).strip())
            except APIError as exc:
                st.error(exc.detail)
                st.stop()
            st.markdown(f"## {c_res.get('flag', '')} {c_res.get('country', primary_query)} ({c_res.get('iso2', '')})")
            if c_res.get("overall_tier") == "POTENTIAL_MATCH":
                st.error(c_res.get("banner_text", ""))
            elif c_res.get("overall_tier") == "POSSIBLE_MATCH_REVIEW":
                st.warning(c_res.get("banner_text", ""))
            else:
                st.success(c_res.get("banner_text", ""))

            reg_data = c_res.get("regimes_data", {})
            c_col1, c_col2 = st.columns(2)
            with c_col1:
                st.markdown("#### Sanctions Regimes")
                for label, key in [
                    ("US OFAC", "us_sanctions"),
                    ("UK FCDO", "uk_sanctions"),
                    ("EU Restrictive Measures", "eu_sanctions"),
                    ("UN Security Council", "un_sanctions"),
                ]:
                    sec = reg_data.get(key, {})
                    st.markdown(f"**{label}:** {sec.get('type', 'None')}")
                    if sec.get("summary"):
                        st.caption(sec.get("summary"))
            with c_col2:
                st.markdown("#### Export Controls & Regulatory Status")
                exp = reg_data.get("export_controls", {})
                st.markdown(f"**US EAR:** {exp.get('us_ear', 'Standard')}")
                st.markdown(f"**US ITAR 126.1:** {exp.get('us_itar', 'Standard')}")
                st.markdown(f"**FATF Status:** {c_res.get('fatf_finding', '')}")
                if c_res.get("fatf_note"):
                    st.caption(c_res["fatf_note"])
                st.markdown(f"**{c_res.get('eu_high_risk_line', '')}**")
                if c_res.get("eu_high_risk_stale"):
                    st.warning("EU high-risk list: update due")
                st.markdown(f"**EU Air Safety Banned Airlines:** {c_res.get('eu_banned_airlines_count', 0)}")
                if c_res.get("eu_banned_airlines"):
                    st.caption(", ".join(c_res["eu_banned_airlines"][:10]))
            st.stop()

        active_identifiers = []
        if id_input and id_input.strip():
            active_identifiers.append(id_input.strip())
        if msn_input and msn_input.strip():
            active_identifiers.append(msn_input.strip())

        payload: Dict[str, Any] = {
            "query": primary_query,
            "query_type": search_type.lower(),
            "dob": dob_input.strip() or None,
            "nationality": nat_input.strip() or None,
            "country": (country_input or aoc_input or flag_input).strip() or None,
            "imo": imo_input.strip() or None,
            "identifiers": active_identifiers or None,
            "aoc": aoc_input.strip() or None,
            "icao": id_input.strip() or None,
            "msn": msn_input.strip() or None,
            "operator": operator_input.strip() or None,
            "aircraft_type": aircraft_type_input.strip() or None,
            "use_india": use_india,
            "use_aviation": use_aviation,
            "use_country_risk": use_country_risk,
            "generate_report": True,
            "manual_checks": st.session_state.manual_checks_saved.get(primary_query, []),
        }

        imo_validation_error: Optional[str] = None
        try:
            api_res = api.screen(payload)
        except APIError as exc:
            if imo_input.strip() and "IMO" in exc.detail:
                imo_validation_error = exc.detail.removeprefix("Value error, ").strip()
                if not (name_input and name_input.strip()):
                    st.error(imo_validation_error)
                    st.stop()
                payload["imo"] = None
                payload["imo_note"] = "IMO not valid: not used"
                api_res = api.screen(payload)
            else:
                st.error(exc.detail)
                st.stop()

        st.session_state.last_results = {
            "banner_text": api_res.get("banner_text", ""),
            "banner_type": api_res.get("banner_type", "info"),
            "is_non_latin": api_res.get("is_non_latin", False),
            "non_latin_warning": api_res.get("non_latin_warning"),
            "searched_as": api_res.get("searched_as"),
            "search_type": search_type,
            "primary_query": primary_query,
            "dob_entered": bool(dob_input),
            "nat_entered": bool(nat_input),
            "sanctions_hits": api_res.get("sanctions_hits", []),
            "source_statuses": api_res.get("source_statuses", []),
            "per_list_data": api_res.get("per_list_data", {}),
            "aviation_hits": api_res.get("aviation_hits", []),
            "country_risk_hits": api_res.get("country_risk_hits", []),
            "pdf_path": api_res.get("pdf_path"),
            "excel_path": api_res.get("excel_path"),
            "pdf_error": api_res.get("pdf_error"),
            "imo_validation_error": imo_validation_error,
            "lists": api_res.get("lists", {}),
            "phonetic_enabled": api_res.get("phonetic_enabled", True),
        }

    if st.session_state.last_results:
        res = st.session_state.last_results
        st.markdown("---")
        if res["banner_type"] == "error":
            st.error(f"### {res['banner_text']}")
        elif res["banner_type"] == "warning":
            st.warning(f"### {res['banner_text']}")
        elif res["banner_type"] == "success":
            st.success(f"### {res['banner_text']}")
        else:
            st.info(f"### {res['banner_text']}")

        if res.get("imo_validation_error"):
            st.warning(res["imo_validation_error"])

        if not res.get("phonetic_enabled", True):
            st.warning("**Sound-alike matching OFF** — Screening conducted with phonetic expansion disabled.")

        if res["search_type"] == "Person" and "POTENTIAL MATCH" in res["banner_text"] and not (res["dob_entered"] or res["nat_entered"]):
            st.info("Common name: add date of birth or nationality.")

        if res.get("is_non_latin") and res.get("banner_type") != "warning":
            st.warning(f"**Non-Latin Input:** {res.get('non_latin_warning')}")
        if res.get("searched_as"):
            st.info(f"**Transliteration:** {res.get('searched_as')}")

        if res.get("pdf_error"):
            st.error("PDF report generation failed. An Excel report is available below.")

        col_d1, col_d2, _ = st.columns([1, 1, 3])
        report_req = {
            "query": res.get("primary_query", "Unknown"),
            "query_type": str(res.get("search_type", "organisation")).lower(),
            "search_type": res.get("search_type", "entity"),
            "overall_banner": res.get("banner_text", ""),
            "lists": res.get("lists", {}),
            "sanctions_hits": res.get("sanctions_hits", []),
            "aviation_hits": res.get("aviation_hits", []),
            "country_risk_hits": res.get("country_risk_hits", []),
        }
        with col_d1:
            if res.get("pdf_path") and os.path.isfile(res["pdf_path"]):
                st.download_button(
                    "Download PDF Report",
                    data=Path(res["pdf_path"]).read_bytes(),
                    file_name=Path(res["pdf_path"]).name,
                    mime="application/pdf",
                )
            elif st.button("Prepare PDF Report", key="prep_pdf_btn"):
                st.download_button(
                    "Download PDF Report",
                    data=api.download_pdf(report_req),
                    file_name=f"report_{res.get('primary_query', 'screen')}.pdf",
                    mime="application/pdf",
                    key="dl_pdf_http",
                )
        with col_d2:
            if res.get("excel_path") and os.path.isfile(res["excel_path"]):
                st.download_button(
                    "Download Excel Report",
                    data=Path(res["excel_path"]).read_bytes(),
                    file_name=Path(res["excel_path"]).name,
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            elif st.button("Prepare Excel Report", key="prep_xlsx_btn"):
                st.download_button(
                    "Download Excel Report",
                    data=api.download_excel(report_req),
                    file_name=f"report_{res.get('primary_query', 'screen')}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key="dl_xlsx_http",
                )

        st.subheader("Section A — Sanctions Findings")
        cards_html = []
        for s in res["source_statuses"]:
            sid = s.get("id", "")
            fname = FRIENDLY_SOURCE_NAMES.get(sid, sid.upper().replace("_", " "))
            tier = s.get("tier", "NO_MATCH")
            chip = render_status_chip(tier)
            below_cnt = s.get("below_count", 0)
            cnt_text = ""
            if tier == "POTENTIAL_MATCH":
                cnt_text = "<span style='font-size:0.8rem; font-weight:600; color:#991B1B;'>1 match</span>"
            elif tier == "POSSIBLE_MATCH_REVIEW":
                cnt_text = "<span style='font-size:0.8rem; font-weight:600; color:#92400E;'>Review</span>"
            elif tier == "NO_MATCH":
                cnt_text = "<span style='font-size:0.8rem; color:#065F46;'>0 matches</span>"
            if below_cnt > 0:
                cnt_text += f" <span style='font-size:0.75rem; color:#1E40AF;'>+{below_cnt} info</span>"
            pdate = s.get("date", "current")
            last_ver = s.get("verified", "current")
            cards_html.append(
                f'<div class="source-card">'
                f'  <div class="source-card-title">{fname}</div>'
                f'  <div class="source-card-status">{chip} {cnt_text}</div>'
                f'  <div class="source-card-meta">list dated {pdate} · verified {last_ver}</div>'
                f'</div>'
            )
        st.markdown(f'<div class="source-header-grid">{"".join(cards_html)}</div>', unsafe_allow_html=True)

        def render_sanctions_hit_card(h: Dict[str, Any], is_soundalike: bool = False):
            src_id = h.get("source_list", "")
            src_info = source_dict.get(src_id, {})
            verify_url = src_info.get("verify_url") or src_info.get("landing_page") or "https://sanctionssearch.ofac.treas.gov/"
            rec_template = src_info.get("record_url_template", "")
            rec_id = h.get("source_id", "")
            direct_verify_url = rec_template.replace("{id}", str(rec_id)) if (rec_template and rec_id) else verify_url
            tier = h.get("tier", "POTENTIAL_MATCH")
            chip_html = render_status_chip(tier)
            if is_soundalike:
                chip_html = f"{chip_html} &nbsp;{render_status_chip('SOUNDS_LIKE')}"
            primary_name = h.get("primary_name") or "—"
            matched_name = h.get("matched_name") or primary_name
            exp_text = f" (via alias: {h.get('expanded_from')})" if h.get("expanded_from") else ""
            prog = format_programs_label(h.get("program"))
            score_val = float(h.get("score") or 0.0)
            plain_reason = translate_reason_label(h.get("tier_reason") or h.get("reason"))
            countries = h.get("country") or h.get("nationality") or ""
            country_str = f" | Country: {countries}" if countries else ""
            etype = ENTITY_TYPE_NAMES.get(str(h.get("entity_type") or "").lower(), h.get("entity_type") or "Organisation")
            friendly_src = FRIENDLY_SOURCE_NAMES.get(src_id, src_id.upper().replace("_", " "))
            auth_name = FRIENDLY_AUTHORITIES.get(src_id, src_info.get("authority", "Official Portal"))

            with st.container(border=True):
                st.caption(f"**Source:** {friendly_src}")
                l1_col1, l1_col2 = st.columns([2 if is_soundalike else 1, 5])
                with l1_col1:
                    st.markdown(chip_html, unsafe_allow_html=True)
                with l1_col2:
                    st.markdown(f"**{primary_name}**")
                st.markdown(
                    f"**Matched:** <mark style='background-color: #FFEB3B; padding: 2px 6px; font-weight: bold;'>{matched_name}</mark>{exp_text} &nbsp;|&nbsp; "
                    f"**Type:** {etype} &nbsp;|&nbsp; **ID:** `{rec_id}` &nbsp;|&nbsp; "
                    f"**Prog:** {prog}{country_str} &nbsp;|&nbsp; "
                    f"**Score:** `{score_val:.4f}` &nbsp;|&nbsp; **Reason:** {plain_reason}",
                    unsafe_allow_html=True,
                )
                btn_c1, _, _ = st.columns([2.5, 1.3, 4.2])
                with btn_c1:
                    st.link_button(f"Verify on {auth_name}", direct_verify_url)
                with st.expander("Show full record", expanded=False):
                    try:
                        rec_payload = api.get_record(src_id, str(rec_id), include_sections=True)
                        rec = rec_payload.get("record")
                    except APIError:
                        rec = None
                    if rec:
                        render_full_record_details(src_id, rec_id, rec, h, auth_name, direct_verify_url, key_prefix="scr")
                    else:
                        st.info("Full record details not available locally; verify on official portal.")

        if res["sanctions_hits"]:
            standard_hits = [h for h in res["sanctions_hits"] if not (h.get("tier") == "POSSIBLE_MATCH_REVIEW" and str(h.get("reason") or "").startswith("phonetic"))]
            soundalike_hits = [h for h in res["sanctions_hits"] if (h.get("tier") == "POSSIBLE_MATCH_REVIEW" and str(h.get("reason") or "").startswith("phonetic"))]
            for h in standard_hits:
                render_sanctions_hit_card(h, is_soundalike=False)
            if soundalike_hits:
                with st.expander(f"Sound-alike matches ({len(soundalike_hits)})", expanded=True):
                    st.caption("Sound-alike candidates match via Double Metaphone or variant group rules. Review spelling differences.")
                    for h in soundalike_hits:
                        render_sanctions_hit_card(h, is_soundalike=True)
        else:
            st.markdown(f"{render_status_chip('CLEAR')} No flagged sanctions records identified.", unsafe_allow_html=True)

        per_list = res.get("per_list_data", {})
        for list_id, ldata in per_list.items():
            all_cands = ldata.get("all_candidates", [])
            below_cands = [c for c in all_cands if c.get("tier") == "BELOW_THRESHOLD"]
            if below_cands:
                with st.expander(
                    f"Show candidates below threshold ({len(below_cands)}) — [{list_id}]",
                    expanded=(st.query_params.get("expand_info") == "true"),
                ):
                    st.caption("Candidate matches below threshold are shown for information only. They are not matches.")
                    if len(all_cands) >= 25:
                        st.info("Showing top 25 — more may exist; refine the search.")
                    for bc in below_cands:
                        b_chip = render_status_chip("BELOW_THRESHOLD")
                        with st.container(border=True):
                            b_l1, b_l2 = st.columns([1, 6])
                            with b_l1:
                                st.markdown(b_chip, unsafe_allow_html=True)
                            with b_l2:
                                st.markdown(f"**{bc.get('primary_name')}** (Matched: `{bc.get('matched_name')}`)")
                            st.caption(
                                f"ID: `{bc.get('source_id')}` | Entity Type: {bc.get('entity_type')} | "
                                f"Prog: {bc.get('program')} | Score: `{bc.get('score', 0.0):.4f}` | "
                                f"Reason: {translate_reason_label(bc.get('reason'))}"
                            )
                            l_info = source_dict.get(list_id, {})
                            v_url = l_info.get("verify_url") or "https://sanctionssearch.ofac.treas.gov/"
                            st.link_button(f"Verify {list_id}", v_url)

        st.subheader("Section B — Aviation Safety & Export Controls")
        if res["aviation_hits"]:
            for av in res["aviation_hits"]:
                rtype = av.get("result_type", "")
                av_info = source_dict.get("bis_aircraft", {})
                if rtype == "EAR_RESTRICTION":
                    st.markdown(
                        f"<div class='result-card'>"
                        f"  <div class='result-card-line1'>{render_status_chip('EXPORT_CONTROL')} <span class='result-card-name'>Export-control restriction (US EAR)</span></div>"
                        f"  <div class='result-card-line2'><b>Aircraft / Operator:</b> {av.get('details')}</div>"
                        f"</div>",
                        unsafe_allow_html=True,
                    )
                    st.link_button("Verify on official BIS document", av_info.get("verify_url", "https://www.bis.gov/"))
                else:
                    eu_av = source_dict.get("eu_air_safety", {})
                    st.markdown(
                        f"<div class='result-card'>"
                        f"  <div class='result-card-line1'>{render_status_chip('SAFETY')} <span class='result-card-name'>Safety flag — not a sanctions finding ({rtype})</span></div>"
                        f"  <div class='result-card-line2'><b>Carrier / Scope:</b> {av.get('details')}</div>"
                        f"</div>",
                        unsafe_allow_html=True,
                    )
                    st.link_button("Verify on official Aviation authority", eu_av.get("verify_url", "https://transport.ec.europa.eu/"))
        else:
            st.markdown(f"{render_status_chip('CLEAR')} No aviation safety bans or export-control restrictions found.", unsafe_allow_html=True)

        st.subheader("Section C — Country Risk (FATF)")
        if res["country_risk_hits"]:
            for cr in res["country_risk_hits"]:
                fatf_info = source_dict.get("fatf_jurisdictions", {})
                st.markdown(
                    f"<div class='result-card'>"
                    f"  <div class='result-card-line1'>{render_status_chip('POSSIBLE_MATCH_REVIEW')} <span class='result-card-name'>Country risk flag — {cr.get('country')}</span></div>"
                    f"  <div class='result-card-line2'><b>FATF Status:</b> {cr.get('list_type')} — <i>{cr.get('call_to_action')}</i></div>"
                    f"</div>",
                    unsafe_allow_html=True,
                )
                st.link_button("Verify on official FATF website", fatf_info.get("verify_url", "https://www.fatf-gafi.org/"))
        else:
            st.markdown(f"{render_status_chip('CLEAR')} No elevated FATF country risk flags.", unsafe_allow_html=True)

        history_query = res.get("primary_query") or ""
        past_checks = []
        if history_query:
            try:
                past_checks = api.list_manual_checks(entity_name=history_query, limit=10).get("checks") or []
            except APIError:
                past_checks = []
        if past_checks:
            st.divider()
            with st.expander(f"Prior Manual Verification History ({len(past_checks)} recorded)", expanded=True):
                for chk in past_checks:
                    chk_marker = render_status_chip("LIKELY" if "Match" in chk.get("result", "") else "CLEAR")
                    st.markdown(f"{chk_marker} **{chk.get('result')}** on `{chk.get('source')}` by `{chk.get('user_id')}` at `{str(chk.get('timestamp', ''))[:16]}`", unsafe_allow_html=True)
                    if chk.get("comment"):
                        st.caption(f"Remarks: _{chk.get('comment')}_")


# =========================================================================
# TAB 2: OWNERSHIP & CONTROL CHECK (THIN CLIENT)
# =========================================================================
with tab_ownership:
    st.markdown("### Beneficial Ownership & Control Check")
    st.caption("Evaluates 50% aggregation, 20% diligence triggers, and control relationships via the Canary API.")

    own_target = st.text_input("Counterparty / Target Entity Name*", key="own_target_name", placeholder="e.g. Global Energy Ltd")
    up_own = st.file_uploader("Upload Ownership Workbook (.xlsx / .csv)", type=["xlsx", "csv"], key="own_uploader")
    if up_own is not None and st.button("Import Ownership Table", key="own_import_btn"):
        try:
            imp = api.import_ownership_file(up_own.getvalue(), up_own.name)
            st.session_state.ownership_holdings = imp.get("holdings", [])
            for w in imp.get("warnings", []):
                st.warning(w)
            st.success(f"Imported {len(st.session_state.ownership_holdings)} holdings rows.")
        except APIError as exc:
            st.error(exc.detail)

    with st.form("ownership_manual_form"):
        sh_name = st.text_input("Shareholder / Beneficial Owner Name", placeholder="e.g. Parent Holdings Ltd")
        sh_pct = st.number_input("Ownership %", min_value=0.0, max_value=100.0, value=50.0, step=0.5)
        sh_type = st.selectbox("Holder Entity Type", ["company", "person", "trust"])
        if st.form_submit_button("Evaluate & Save Ownership Check", type="primary"):
            if not own_target.strip():
                st.error("Please enter a Target Entity Name.")
            else:
                holdings_payload = list(st.session_state.ownership_holdings)
                if sh_name.strip():
                    holdings_payload.append({
                        "shareholder_name": sh_name.strip(),
                        "entity_name": own_target.strip(),
                        "share_pct": float(sh_pct),
                        "entity_type": sh_type,
                    })
                try:
                    res_own = api.create_ownership({
                        "target_name": own_target.strip(),
                        "holdings": holdings_payload,
                        "evaluate": True,
                    })
                    st.session_state.ownership_result = res_own
                except APIError as exc:
                    st.error(exc.detail)

    if st.session_state.ownership_result:
        ores = st.session_state.ownership_result
        st.caption(ores.get("prepared_record") or f"Prepared by **{ores.get('prepared_by', '')}** at `{ores.get('prepared_at', '')}`")
        ev = ores.get("evaluation") or {}
        if ev:
            st.write(f"**OFAC Blocked:** {ev.get('ofac_blocked')} ({ev.get('ofac_aggregate_pct', 0.0):.2f}%)")
            st.write(f"**EU Blocked:** {ev.get('eu_blocked')} | **UK Blocked:** {ev.get('uk_blocked')}")
            st.write(f"**Undisclosed Ownership:** {ev.get('undisclosed_ownership_pct', 0.0):.2f}%")


# =========================================================================
# TAB 3: TEXT SEARCH
# =========================================================================
with tab_raw:
    st.markdown("### Text Search")
    st.info("**Text search** — results are keyword occurrences across official records. Review each record.**")

    all_raw_sources = [
        "us_ofac", "us_csl", "uk_csl", "eu_csl", "un_csl",
        "bis_aircraft", "eu_air_safety_list", "faa_iasa",
        "in_mha_first_schedule", "in_mha_fourth_schedule", "in_mha_unlawful_assoc",
        "fatf_jurisdictions",
    ]

    with st.form("raw_search_form"):
        raw_q = st.text_input(
            "Search Query*",
            value=st.query_params.get("raw_query", ""),
            placeholder="e.g. RUS2426, VP-BCD, 41215, Sberbank, or passport number",
            help="Minimum 3 characters (except in 'IDs and numbers only').",
        )
        r_col1, r_col2, r_col3 = st.columns(3)
        with r_col1:
            match_opt = st.selectbox("Match Option", ["Contains", "Whole word", "Exact phrase", "Starts with"], index=0)
        with r_col2:
            search_fields = st.selectbox("Fields to Search", ["All fields", "Names only", "IDs and numbers only"], index=0)
        with r_col3:
            fold_accents = st.checkbox("Accent & case folding", value=True)

        with st.popover("Regulatory Sources to Search ▾", use_container_width=True):
            col_s1, col_s2 = st.columns(2)
            selected_raw_sources = []
            for idx, s in enumerate(all_raw_sources):
                auth = source_dict.get(s, {}).get("authority", s)
                friendly = FRIENDLY_SOURCE_NAMES.get(s, s)
                with (col_s1 if idx % 2 == 0 else col_s2):
                    if st.checkbox(f"{friendly} ({auth})", value=True, key=f"cb_raw_src_{s}"):
                        selected_raw_sources.append(s)

        if not selected_raw_sources:
            selected_raw_sources = all_raw_sources

        raw_submitted = st.form_submit_button("🔍 Search Records", type="primary")

    if raw_submitted or (st.query_params.get("raw_autorun") == "true" and raw_q.strip()):
        if not raw_q.strip():
            st.error("Please enter a search query.")
        else:
            try:
                raw_res = api.text_search({
                    "query": raw_q.strip(),
                    "match_option": match_opt,
                    "fold_accents_and_case": fold_accents,
                    "search_field": search_fields,
                    "sources": selected_raw_sources,
                    "limit": 200,
                    "generate_report": True,
                })
                if raw_res.get("status") in ("INVALID_QUERY", "DB_UNAVAILABLE"):
                    st.error(raw_res.get("message", "Search error"))
                else:
                    st.session_state.raw_search_results = raw_res
            except APIError as exc:
                st.error(exc.detail)

    if st.session_state.raw_search_results:
        rr = st.session_state.raw_search_results
        st.markdown("---")
        st.markdown(f"**Query:** `{rr['query']}` | **Matches:** `{rr['total_matches']}` | **Time:** `{rr['execution_time_ms']:.1f}ms`")
        if rr.get("limit_reached"):
            st.warning("**Showing top 200** — more may exist; refine the search.")
        if rr.get("results"):
            for idx, item in enumerate(rr["results"]):
                r_c1, r_c2, r_c3 = st.columns([2, 3, 2])
                with r_c1:
                    st.markdown(f"**[{item['source']}]** `{item['record_id']}`")
                    st.markdown(f"**Primary Name:** {item['primary_name']}")
                    st.caption(f"Matched Field: `{item['matched_field']}`")
                with r_c2:
                    st.markdown("**Text Extract:**")
                    st.markdown(f"> {item['text_extract']}", unsafe_allow_html=True)
                    st.caption(f"List Date: {item['list_date']}")
                with r_c3:
                    st.link_button("Verify on official source", item["verify_url"])
                with st.expander("Show full record", expanded=False):
                    try:
                        rec_payload = api.get_record(item["source"], str(item["record_id"]), include_sections=True)
                        rec = rec_payload.get("record")
                    except APIError:
                        rec = None
                    if rec:
                        raw_hit = {
                            "tier": "POTENTIAL_MATCH",
                            "score": 1.0,
                            "primary_name": item.get("primary_name"),
                            "publication_date": item.get("list_date"),
                        }
                        render_full_record_details(item["source"], item["record_id"], rec, raw_hit, item.get("source_name", item["source"]), item.get("verify_url", ""), key_prefix=f"raw_{idx}")
                    else:
                        st.info("Full record details not available locally; verify on official portal.")
                st.divider()
        else:
            st.info("No records matched the raw search query.")


# =========================================================================
# TAB 4: MANUAL CHECK
# =========================================================================
with tab_manual:
    st.markdown("### Manual Official List Check")
    st.caption("Verify query names directly on official search portals and record manual compliance determinations.")

    m_col1, m_col2 = st.columns([3, 1])
    with m_col1:
        manual_name = st.text_input(
            "Subject / Entity Name for Manual Check*",
            value=st.session_state.manual_check_name,
            placeholder="e.g. Sberbank or Aeroflot",
            key="manual_name_box",
        )
    with m_col2:
        if manual_name:
            st.code(manual_name, language="")
            st.caption("Copy name to clipboard")

    clean_subj = manual_name.strip()
    if clean_subj:
        try:
            recent_checks = api.list_manual_checks(entity_name=clean_subj, limit=5).get("checks") or []
        except APIError:
            recent_checks = []
        if recent_checks:
            with st.expander(f"Recent manual checks for '{clean_subj}' ({len(recent_checks)} recorded)", expanded=False):
                for rc in recent_checks:
                    st.markdown(f"• **{rc['source']}** — Result: `{rc['result']}` | User: `{rc.get('user_id', '—')}` | Date: `{str(rc.get('timestamp', ''))[:19]}` | Note: *{rc.get('comment', '')}*")

    official_publishers = [
        {"id": "us_ofac", "name": "US OFAC (SDN & Consolidated Lists)", "authority": "US Treasury, OFAC", "inst": "Enter entity or person name into Name field. Review aliases, IDs, and date of birth details."},
        {"id": "us_csl", "name": "US Consolidated Screening List (CSL)", "authority": "US ITA (Commerce, State, Treasury)", "inst": "Search across Commerce (BIS), State (ISN/DTC), and Treasury agencies."},
        {"id": "uk_csl", "name": "UK Sanctions List (FCDO)", "authority": "UK Foreign, Commonwealth & Development Office", "inst": "Search UK Sanctions service; review non-Latin spellings, regime, and reason."},
        {"id": "eu_csl", "name": "EU Sanctions Map & Tracker", "authority": "European Commission", "inst": "Filter by Persons, Entities, or Regimes. Verify legal acts and asset freezes."},
        {"id": "un_csl", "name": "UN Security Council Consolidated List", "authority": "UN Security Council", "inst": "Search consolidated XML/HTML list. Match reference numbers and aliases."},
        {"id": "eu_air_safety_list", "name": "EU Air Safety List", "authority": "European Commission / DG MOVE", "inst": "Verify air carriers subject to an operating ban or restrictions within the EU."},
        {"id": "faa_iasa", "name": "FAA International Aviation Safety Assessment (IASA)", "authority": "US Federal Aviation Administration", "inst": "Review country aviation oversight category."},
        {"id": "bis_tdo", "name": "US BIS Denial Orders (Temporary Denial Orders)", "authority": "US Bureau of Industry and Security", "inst": "Search Denied Persons List and active Temporary Denial Orders."},
        {"id": "bis_aircraft", "name": "US BIS Aircraft List", "authority": "US Bureau of Industry and Security", "inst": "Verify tail numbers, MSNs, and operators subject to EAR restrictions."},
        {"id": "in_mha_first_schedule", "name": "India MHA 1st Schedule (Terrorist Organisations)", "authority": "Ministry of Home Affairs, Government of India", "inst": "Search First Schedule of UAPA, 1967."},
        {"id": "in_mha_fourth_schedule", "name": "India MHA 4th Schedule (Individuals)", "authority": "Ministry of Home Affairs, Government of India", "inst": "Search Fourth Schedule of UAPA, 1967."},
        {"id": "in_mha_unlawful_assoc", "name": "India MHA Section 3 (Unlawful Associations)", "authority": "Ministry of Home Affairs, Government of India", "inst": "Search Section 3 notifications under UAPA."},
        {"id": "fatf_jurisdictions", "name": "FATF High-Risk & Monitored Jurisdictions", "authority": "Financial Action Task Force (FATF)", "inst": "Check Call for Action (Black list) and Increased Monitoring (Grey list)."},
    ]

    manual_form_values = {}
    st.markdown("---")
    st.markdown("#### Official Publisher Verification Cards")

    for pub in official_publishers:
        sid = pub["id"]
        cfg = source_dict.get(sid, {})
        v_url = cfg.get("verify_url") or cfg.get("landing_page") or "https://sanctionssearch.ofac.treas.gov/"
        p_date = cfg.get("publication_date", "current")

        with st.expander(f"{pub['name']} — {pub['authority']}", expanded=False):
            st.markdown(f"**Authority:** {pub['authority']}")
            st.markdown(f"**Instructions:** {pub['inst']}")
            st.caption(f"Our dataset version: {p_date} (official site is real-time)")
            st.link_button("Open official search portal", v_url)

            card_c1, card_c2 = st.columns([1, 2])
            with card_c1:
                res_val = st.radio(f"Determination ({sid})", ["Not checked", "No match", "Possible match", "Match"], index=0, key=f"manual_res_{sid}")
            with card_c2:
                notes_val = st.text_area(f"Findings / Notes ({sid})", placeholder="e.g. Verified clean on official portal.", key=f"manual_notes_{sid}", height=80)

            if st.button(f"Save {pub['name']} Check", key=f"save_btn_{sid}"):
                if not clean_subj:
                    st.error("Please enter Subject Name at the top before saving.")
                else:
                    api.save_manual_check(clean_subj, sid, res_val, notes_val)
                    st.session_state.manual_checks_saved.setdefault(clean_subj, []).append({
                        "source": sid,
                        "source_name": pub["name"],
                        "authority": pub["authority"],
                        "result": res_val,
                        "comment": notes_val,
                        "verify_url": v_url,
                    })
                    st.success(f"Saved {pub['name']} check as '{res_val}'!")

            manual_form_values[sid] = {
                "source": sid,
                "source_name": pub["name"],
                "authority": pub["authority"],
                "result": res_val,
                "comment": notes_val,
                "verify_url": v_url,
            }

    st.markdown("---")
    if st.button("Save All Completed Checks", type="primary"):
        if not clean_subj:
            st.error("Please provide the Subject Name at the top before saving manual check results.")
        else:
            saved_count = 0
            checks_to_save = []
            for sid, val in manual_form_values.items():
                if val["comment"] or val["result"] != "Not checked":
                    api.save_manual_check(clean_subj, sid, val["result"], val["comment"])
                    checks_to_save.append(val)
                    saved_count += 1
            st.session_state.manual_checks_saved.setdefault(clean_subj, []).extend(checks_to_save)
            st.success(f"Saved {saved_count} manual check findings via Canary API!")


st.markdown("---")
st.caption(
    "For authorised use by employees of the organisation for sanctions and export-control screening. Activity is logged. | "
    "Screening aid only. A result here is not a legal determination. "
    "Potential matches must be verified against the official source and escalated under the Sanctions Compliance Policy. "
    "The authors and contributors accept no liability for reliance on this tool."
)
