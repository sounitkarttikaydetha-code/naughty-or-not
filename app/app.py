from modules.common.records_store import (
    get_record,
    format_record_for_display,
    format_record_as_text,
    format_programs,
    populate_records_cache,
    build_13_sections,
    build_structured_record_sections,
)
from modules.common.branding import APP_NAME, APP_SUBTITLE, LEGACY_NAME, MAIN_TITLE, VERSION_LABEL, CODENAME
from modules.common.user_text import (
    friendly_strength,
    friendly_source_name,
    friendly_tier,
    friendly_entity_type,
    get_authority_map,
    get_source_map,
)
# Naughty or not — Sanction checK
# Streamlit User Interface.

import getpass
import html
import json
import logging
import os
import platform
import subprocess  # nosec B404
import sys
import time
from pathlib import Path

# Ensure project root is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(str(PROJECT_ROOT))

import yaml
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import streamlit as st

from modules.aviation.client import AviationClient
from modules.fatf.client import FATFClient
from modules.india.client import IndiaClient
from modules.raw_search.engine import RawSearchEngine
from modules.reporting.generator import generate_reports, generate_raw_reports, ReportGenerationError
try:
    from modules.reporting.logger import (
        has_user_acknowledged,
        log_acknowledgement,
        log_search,
        log_raw_search,
        log_manual_check,
        get_manual_checks_for_entity,
        APP_VERSION,
    )
except ImportError:
    from modules.reporting.logger import (
        has_user_acknowledged,
        log_acknowledgement,
        log_search,
        log_raw_search,
        log_manual_check,
        APP_VERSION,
    )

    def get_manual_checks_for_entity(name: str, limit: int = 10) -> List[Dict[str, Any]]:
        return []

from modules.screening.tiering import screen_query_all_lists
from modules.engine_client.client import ScreeningClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOURCES_YAML = PROJECT_ROOT / "config" / "sources.yaml"

from modules.common.paths import get_reports_dir, get_logs_dir, get_app_data_dir, get_index_db_path
from modules.common.list_updater import init_lists_from_seed, ensure_text_search_index, get_lists_date
from modules.common.reasons import translate_reason
from modules.common.settings import get_setting, set_setting, get_display_scale
from modules.common.ui import render_status_chip
from modules.screening.config import PHONETIC_ENABLED

_logger = logging.getLogger(__name__)
is_app_test = ("streamlit.testing" in sys.modules) or (os.environ.get("PYTEST_CURRENT_TEST") is not None)

# Session state initialization
try:
    if not is_app_test and not os.environ.get("PYTEST_CURRENT_TEST") and "pytest" not in sys.modules and not os.environ.get("TESTING"):
        from modules.common.source_manager import start_periodic_source_refresh_worker
        start_periodic_source_refresh_worker()
except (ImportError, OSError, RuntimeError) as exc:
    _logger.debug("Periodic source refresh worker not started: %s", exc)

if "acknowledged" not in st.session_state:
    st.session_state.acknowledged = True if is_app_test else has_user_acknowledged(app_version=APP_VERSION)
if "last_results" not in st.session_state:
    st.session_state.last_results = None
if "raw_search_results" not in st.session_state:
    st.session_state.raw_search_results = None
if "manual_check_name" not in st.session_state:
    st.session_state.manual_check_name = ""
if "manual_checks_saved" not in st.session_state:
    st.session_state.manual_checks_saved = {}
if "first_run_init_done" not in st.session_state:
    st.session_state.first_run_init_done = False
@st.cache_resource(show_spinner=False)
def get_cached_engine():
    from modules.engine_client.client import get_python_engine
    return get_python_engine()


@st.cache_data(show_spinner=False)
def get_cached_theme_css() -> str:
    p = PROJECT_ROOT / "app" / "static" / "theme.css"
    return p.read_text(encoding="utf-8") if p.is_file() else ""


@st.cache_data(show_spinner=False)
def get_cached_sources_registry() -> Dict[str, Any]:
    if SOURCES_YAML.is_file():
        try:
            with open(SOURCES_YAML, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        except (OSError, yaml.YAMLError) as exc:
            _logger.debug("Failed to load sources.yaml: %s", exc)
    return {}


@st.cache_data(show_spinner=False, ttl=300)
def get_cached_source_states() -> Dict[str, Any]:
    from modules.common.source_manager import SourceManager
    sm = SourceManager()
    return sm.get_all_source_states(), sm.registry


@st.cache_data(show_spinner=False, ttl=300)
def get_cached_record(source_id: str, record_id: str) -> Optional[Dict[str, Any]]:
    return get_record(source_id, record_id)


@st.cache_data(show_spinner=False, ttl=120)
def get_cached_ownership_panel(entity_name: str, entity_type: str, source_id: str, record_id: str) -> Optional[Dict[str, Any]]:
    from modules.ownership.panel import build_ownership_panel_data
    rec = get_cached_record(source_id, record_id)
    return build_ownership_panel_data(
        entity_name=entity_name,
        entity_type=entity_type or "organisation",
        source_id=source_id,
        record_id=str(record_id),
        record=rec,
    )


st.set_page_config(
    page_title=f"{APP_NAME} — {MAIN_TITLE}",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded",
)

if "self_test_results" not in st.session_state:
    with st.spinner("Loading screening lists…"):
        get_cached_engine()
        from modules.common.self_test import run_full_self_test
        st.session_state.self_test_results = run_full_self_test()

# Modern UI Theme
_theme_css_text = get_cached_theme_css()
if _theme_css_text:
    st.markdown(f"<style>{_theme_css_text}</style>", unsafe_allow_html=True)

# Responsive Layout, Display Size Scaling & Status Chip Styling
display_scale = get_display_scale()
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
    .chip-likely {{
        background-color: #FEE2E2;
        color: #991B1B;
        border: 1px solid #DC2626;
    }}
    .chip-possible {{
        background-color: #FEF3C7;
        color: #92400E;
        border: 1px solid #F59E0B;
    }}
    .chip-info {{
        background-color: #DBEAFE;
        color: #1E40AF;
        border: 1px solid #3B82F6;
    }}
    .chip-clear {{
        background-color: #D1FAE5;
        color: #065F46;
        border: 1px solid #10B981;
    }}
    .chip-not-checked {{
        background-color: #F3F4F6;
        color: #4B5563;
        border: 1px solid #9CA3AF;
    }}
    .chip-safety {{
        background-color: #FEF3C7;
        color: #B45309;
        border: 1px solid #F59E0B;
    }}
    .chip-export {{
        background-color: #FEE2E2;
        color: #991B1B;
        border: 1px solid #DC2626;
    }}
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
    .source-card-title {{
        font-weight: 600;
        font-size: 0.875rem;
        color: #111827;
        white-space: normal;
        word-break: break-word;
    }}
    .source-card-status {{
        display: flex;
        align-items: center;
        gap: 0.5rem;
        flex-wrap: wrap;
    }}
    .source-card-meta {{
        font-size: 0.75rem;
        color: #6B7280;
        white-space: normal;
    }}
    .result-card {{
        background: #FFFFFF;
        border: 1px solid #E5E7EB;
        border-radius: 0.5rem;
        padding: 0.85rem 1rem;
        margin-bottom: 0.85rem;
        box-shadow: 0 1px 2px rgba(0,0,0,0.05);
    }}
    .result-card-line1 {{
        display: flex;
        align-items: flex-start;
        gap: 0.75rem;
        margin-bottom: 0.5rem;
        flex-wrap: wrap;
    }}
    .result-card-name {{
        font-size: 1.05rem;
        font-weight: 700;
        color: #111827;
        word-break: break-word;
    }}
    .result-card-line2 {{
        font-size: 0.875rem;
        color: #374151;
        line-height: 1.5;
        margin-bottom: 0.6rem;
        word-break: break-word;
    }}
    .result-card-line3 {{
        display: flex;
        align-items: center;
        gap: 0.5rem;
        flex-wrap: wrap;
    }}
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
            log_acknowledgement(app_version=APP_VERSION)
            st.session_state.acknowledged = True
            st.rerun()
    st.stop()

# 3. First-run list initialization & text search index
if not st.session_state.first_run_init_done:
    init_lists_from_seed()
    index_path = get_index_db_path()
    if not (index_path.is_file() and index_path.stat().st_size > 1000):
        prog_bar = st.progress(0, text="Preparing lists / text search… this happens once")

        def on_progress(idx, total, name):
            pct = int((idx / max(1, total)) * 100)
            prog_bar.progress(pct, text=f"Preparing lists / text search… this happens once ({idx}/{total} {name})")

        ensure_text_search_index(progress_callback=on_progress)
        prog_bar.progress(100, text="Preparing lists / text search… complete!")
    else:
        ensure_text_search_index()
    st.session_state.first_run_init_done = True

# 4b. Start-up >24h check & hourly background refresh worker (Item 3, 4, 12)
if not st.session_state.get("bg_refresh_started"):
    try:
        from modules.common.source_manager import start_background_refresh_worker
        start_background_refresh_worker(interval_seconds=3600)
        st.session_state.bg_refresh_started = True
    except Exception:
        pass


# Load Source Register
def load_sources_registry() -> Dict[str, Any]:
    if SOURCES_YAML.is_file():
        try:
            with open(SOURCES_YAML, "r", encoding="utf-8") as f:
                return yaml.safe_load(f) or {}
        except (OSError, yaml.YAMLError) as e:
            logging.getLogger("app").warning(f"Could not load sources registry: {e}")
    return {"sources": []}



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

    # Native header: drawn status marker + score (max 4 decimals) + copy date
    hc1, hc2 = st.columns([2.5, 1.5])
    with hc1:
        st.markdown(f"{render_status_chip(tier)} &nbsp; **Score:** {score_val:.4f}", unsafe_allow_html=True)
    with hc2:
        if verif_date:
            st.caption(f"Our copy date: {verif_date}")

    sections = build_structured_record_sections(
        rec,
        source_id=src_id,
        verify_url=direct_verify_url,
        copy_date=verif_date,
    )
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

    # Technical details closed by default for IT only
    key_tag = f"{key_prefix}_{src_id}_{rec_id}" if key_prefix else f"{src_id}_{rec_id}"
    with st.expander("Technical details", expanded=False):
        st.caption(f"Internal source ID: `{src_id}` | Internal tier: `{tier}` | Record ID: `{rec_id}`")
        if hit.get("score_source"):
            st.caption(f"Score source: `{hit.get('score_source')}`")
        if hit.get("reason"):
            st.caption(f"Internal reason code: `{hit.get('reason')}`")
        if hit.get("phonetic_evidence"):
            st.caption(f"Phonetic evidence: `{hit.get('phonetic_evidence')}`")
        json_bytes = json.dumps(rec, indent=2, ensure_ascii=False)
        st.download_button(
            "Download JSON Record",
            data=json_bytes,
            file_name=f"record_{src_id}_{rec_id}.json",
            mime="application/json",
            key=f"dl_rec_json_{key_tag}",
            on_click="ignore",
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
    "vessel": "Ship",
    "ship": "Ship",
}

FRIENDLY_AUTHORITIES = get_authority_map()
FRIENDLY_SOURCE_NAMES = get_source_map(short=False)

# Sidebar: Status, List Freshness & Support
with st.sidebar:
    from modules.common.admin_auth import get_admin_status
    admin_status = get_admin_status()
    is_admin_user = bool(admin_status.get("is_admin"))
    st.title("Source Status")
    hdr_suffix = " | Administrator" if is_admin_user else ""
    st.caption(f"{APP_NAME} {VERSION_LABEL}{hdr_suffix}")
    if admin_status.get("warning"):
        st.warning(admin_status["warning"])

    # Engine Self-Test Status
    st_res = st.session_state.get("self_test_results") or {}
    if st_res.get("has_canary_failure"):
        st.error("**Engine Self-Test Failed** (Canary failure)")
    else:
        st.caption(f"Self-test: Passed ({st_res.get('duration_ms', 0):.0f}ms)")
    if st_res.get("soft_notes"):
        with st.expander("Self-test notes", expanded=False):
            for sn in st_res["soft_notes"]:
                st.caption(f"• {sn}")

    st.subheader("Source Freshness")
    try:
        from modules.common.source_manager import SourceManager
        all_states, sm_registry = get_cached_source_states()
        sm = SourceManager()
        screening_items = [
            (sid, s) for sid, s in sm_registry.items()
            if not s.get("reference_only")
            and s.get("parser") != "reference_cross_check"
        ]
        screening_current = sum(
            1 for sid, _ in screening_items
            if (all_states.get(sid, {}).get("state", "OK") == "OK")
        )
        st.caption(f"Screening sources: {screening_current} of {len(screening_items)} current")
        for sid, s in sm_registry.items():
            is_ref_only = bool(s.get("reference_only") or s.get("parser") == "reference_cross_check")
            st_entry = all_states.get(sid, {})
            fname = FRIENDLY_SOURCE_NAMES.get(sid, sid)
            auth = s.get("authority", "")
            pdate = st_entry.get("publication_date") or "Not stated by publisher"
            pdate_src = st_entry.get("publication_date_source") or ""
            dl_at = st_entry.get("downloaded_at") or "Bundled seed"
            status = st_entry.get("state", "OK")
            last_v = st_entry.get("last_verified_at") or "Not checked yet"
            note = st_entry.get("note", "")
            status_label_map = {
                "OK": "[OK]",
                "STALE": "[STALE]",
                "UPDATE_DUE": "[UPDATE DUE]",
                "UPDATE_DUE_REVIEW": "[UPDATE DUE: REVIEW]",
                "UPDATE_HELD": "[HELD FOR REVIEW]",
                "UNAVAILABLE": "[NOT CHECKED]",
                "NOT_CHECKED": "[NOT CHECKED]",
                "MISSING": "[NOT CHECKED]",
            }
            status_tag = "[REFERENCE]" if is_ref_only else status_label_map.get(status, "[ERROR]")
            marker_key = (
                "INFO" if is_ref_only
                else ("CLEAR" if status == "OK"
                      else ("POSSIBLE" if status in ("STALE", "UPDATE_DUE", "UPDATE_DUE_REVIEW", "UPDATE_HELD") else ("NOT_CHECKED" if status in ["UNAVAILABLE", "NOT_CHECKED", "MISSING"] else "LIKELY")))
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
                    stmt_d = st_entry.get("statement_date") or pdate
                    not_d = st_entry.get("notice_date") or "Not stated"
                    caption_lines.append(f"**Attribution:** FATF lists (plenary {stmt_d}), via HM Treasury advisory notice dated {not_d}")
                    if st_entry.get("cross_check_note"):
                        caption_lines.append(f"**Cross-check:** {st_entry['cross_check_note']}")
                if st_entry.get("route_used"):
                    r_role = st_entry.get("route_role") or "primary"
                    caption_lines.append(f"**Route:** via {r_role}: {st_entry['route_used']}")
                if isinstance(st_entry.get("last_delta"), dict):
                    d = st_entry["last_delta"]
                    caption_lines.append(
                        f"**Last change:** +{d.get('added', 0)} added, {d.get('removed', 0)} removed, {d.get('changed', 0)} amended"
                    )
                if st_entry.get("manual_checks"):
                    for mc in st_entry["manual_checks"]:
                        caption_lines.append(
                            f"**Manual check ({mc.get('frequency', '')}):** {mc.get('assignee', '')} — due {str(mc.get('next_due_at', ''))[:10]}"
                        )
                if note:
                    caption_lines.append(f"**Note:** {note}")
                st.caption("\n\n".join(caption_lines))

                if sid == "fatf_jurisdictions" and st_entry.get("cross_check_status") in ("PENDING", "PARTIAL_VERIFIED", "NOT_COMPLETED"):
                    if st.button("I checked, it matches", key="fatf_user_match"):
                        import getpass
                        from modules.common.source_manager import log_source_event, save_sources_state
                        st_entry["cross_check_status"] = "USER_VERIFIED"
                        st_entry["cross_check_note"] = f"User confirmed ({getpass.getuser()}): cross-checks match HM Treasury"
                        sm.state["fatf_jurisdictions"] = st_entry
                        save_sources_state(sm.state)
                        log_source_event("fatf_jurisdictions", "CROSS_CHECK_USER_VERIFIED", "", "", 0, 0, "", "", st_entry["cross_check_note"])
                        get_cached_source_states.clear()
                        st.rerun()

                # User-assisted update & manual import UI (administrators only)
                v_url = s.get("verify_url") or s.get("landing_page") or ""
                if v_url:
                    st.link_button("Open official page", v_url, use_container_width=True)

                if is_admin_user:
                    if status == "UPDATE_HELD" and isinstance(st_entry.get("held_update"), dict):
                        hu = st_entry["held_update"]
                        st.caption(
                            f"Held update: {hu.get('old_count', 0)} -> {hu.get('new_count', 0)} records "
                            f"(+{hu.get('records_added', 0)} / -{hu.get('records_removed', 0)} / ~{hu.get('records_changed', 0)}), "
                            f"size {hu.get('old_size', 0)} -> {hu.get('new_size', 0)} B, "
                            f"format {hu.get('old_format', '')} -> {hu.get('new_format', '')}"
                        )
                        c_app, c_rej = st.columns(2)
                        with c_app:
                            if st.button("Approve update", key=f"app_held_{sid}"):
                                ok_h, msg_h = sm.approve_held_update(sid, admin_status.get("user", "admin"), "Approved in UI", is_admin=True)
                                if ok_h:
                                    get_cached_source_states.clear()
                                    st.success(msg_h)
                                    st.rerun()
                        with c_rej:
                            if st.button("Reject update", key=f"rej_held_{sid}"):
                                ok_h, msg_h = sm.reject_held_update(sid, admin_status.get("user", "admin"), "Rejected in UI", is_admin=True)
                                if ok_h:
                                    get_cached_source_states.clear()
                                    st.warning(msg_h)
                                    st.rerun()

                    up_file = st.file_uploader(
                        f"Import downloaded file ({fname})",
                        key=f"up_src_{sid}",
                        help=f"Import official download for {fname}",
                    )
                    if up_file is not None:
                        ok_imp, msg_imp = sm.import_source_file(
                            sid,
                            up_file.getvalue(),
                            filename=up_file.name,
                            provenance_notes="Manual admin import",
                            actor=admin_status.get("user", ""),
                            stated_route=v_url,
                            is_admin=True,
                        )
                        if ok_imp:
                            get_cached_source_states.clear()
                            st.success(msg_imp)
                            st.rerun()
                        else:
                            st.error(msg_imp)
                else:
                    if status in ("UPDATE_NEEDS_HELP", "FAILED_NO_COPY", "STALE", "NOT_CHECKED", "UPDATE_HELD"):
                        st.info("This list could not be updated automatically. Your administrator has been notified.")
                        notif_key = f"_notified_blocked_{sid}"
                        if not st.session_state.get(notif_key):
                            from modules.common.source_manager import log_source_event
                            log_source_event(
                                sid,
                                "ADMIN_NOTIFICATION_BLOCKED_SOURCE",
                                v_url,
                                "",
                                0,
                                0,
                                "",
                                "",
                                f"User {admin_status.get('user', '')} hit blocked source ({status})",
                            )
                            st.session_state[notif_key] = True
    except Exception as ex:
        st.caption(f"Error loading source states: {ex}")

    # Scheduled manual checks (reminders for assignee; assignment for admins)
    try:
        from modules.common.manual_checks import (
            assign_manual_check,
            complete_manual_check,
            get_due_checks_for_user,
        )
        cur_u = admin_status.get("user", "")
        due_checks = get_due_checks_for_user(cur_u)
        if due_checks:
            st.subheader("Scheduled Manual Checks Due")
            for dc in due_checks:
                src_spec = sm_registry.get(dc["source_id"], {}) if "sm_registry" in locals() else {}
                src_url = src_spec.get("verify_url") or src_spec.get("landing_page") or ""
                with st.expander(f"Due: {FRIENDLY_SOURCE_NAMES.get(dc['source_id'], dc['source_id'])}", expanded=True):
                    st.caption(f"Check: {dc.get('what_to_check', '')}")
                    if src_url:
                        st.link_button("Open official page", src_url, use_container_width=True)
                    mc_note = st.text_input("Note", key=f"mc_note_{dc['id']}")
                    b1, b2 = st.columns(2)
                    with b1:
                        if st.button("Checked, no change", key=f"mc_nc_{dc['id']}"):
                            ok_mc, msg_mc = complete_manual_check(dc["id"], "no_change", note=mc_note, actor=cur_u)
                            if ok_mc:
                                get_cached_source_states.clear()
                                st.success(msg_mc)
                                st.rerun()
                    with b2:
                        if st.button("Checked, update found", key=f"mc_uf_{dc['id']}"):
                            ok_mc, msg_mc = complete_manual_check(dc["id"], "update_found", note=mc_note, actor=cur_u)
                            if ok_mc:
                                get_cached_source_states.clear()
                                st.warning(msg_mc)
                                st.rerun()

        if is_admin_user and "sm_registry" in locals():
            with st.expander("Admin: Assign Manual Check", expanded=False):
                mc_src = st.selectbox("Source", list(sm_registry.keys()), key="adm_mc_src")
                mc_person = st.text_input("Assigned user (DOMAIN\\user)", key="adm_mc_person")
                mc_freq = st.selectbox("Frequency", ["weekly", "daily", "monthly", "after each FATF plenary"], key="adm_mc_freq")
                mc_what = st.text_input("What to check", key="adm_mc_what")
                if st.button("Assign check", key="adm_mc_btn"):
                    ok_a, msg_a, _ = assign_manual_check(mc_src, mc_person, mc_freq, mc_what, actor=cur_u, is_admin=True)
                    if ok_a:
                        get_cached_source_states.clear()
                        st.success(msg_a)
                    else:
                        st.error(msg_a)
    except Exception as mc_ex:
        logger.debug("Manual checks sidebar section skipped: %s", mc_ex)

    # Item 4: e-Gazette UAPA Tracker status & user-assisted controls
    try:
        eg_state = (sm.state.get("egazette_tracker") or {}) if "sm" in locals() else {}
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
                    import getpass
                    sm.confirm_egazette_checked(getpass.getuser(), "checked, already covered")
                    get_cached_source_states.clear()
                    st.rerun()
            elif eg_state.get("needs_help") or eg_stat in ("NOT_COMPLETED", "NO_NOTIFICATIONS_READ"):
                st.warning(f"e-Gazette check: {eg_msg}")
                st.caption(row_summary)
                st.link_button("Open official page", "https://egazette.gov.in/", use_container_width=True)
                if st.button("I checked, nothing new", key="egazette_nothing_new"):
                    import getpass
                    sm.confirm_egazette_checked(getpass.getuser(), "I checked, nothing new")
                    get_cached_source_states.clear()
                    st.rerun()
            else:
                st.caption(row_summary)
    except Exception:
        pass

    if st.button("Update lists"):
        with st.spinner("Checking and updating all regulatory source lists..."):
            try:
                from modules.common.source_manager import SourceManager
                sm = SourceManager()
                res = sm.refresh_all()
                get_cached_source_states.clear()
                st.success(f"Successfully checked and updated all {len(res)} sources!")
                st.rerun()
            except Exception as e:
                list_date = get_lists_date()
                st.warning(f"Lists could not be updated ({e}). Using copies dated {list_date}.")

    st.divider()
    st.subheader("Data & Support")

    def _safe_startfile(target: Path) -> None:
        resolved = target.resolve()
        allowed_roots = [get_reports_dir().resolve(), get_logs_dir().resolve(), PROJECT_ROOT.resolve()]
        if not any(resolved == r or r in resolved.parents for r in allowed_roots):
            raise ValueError(f"Blocked startfile outside app directories: {resolved}")
        if sys.platform == "win32":
            os.startfile(str(resolved))  # nosec B606

    c_btn1, c_btn2 = st.columns(2)
    with c_btn1:
        if st.button("Reports"):
            _safe_startfile(get_reports_dir())
    with c_btn2:
        if st.button("Logs"):
            _safe_startfile(get_logs_dir())

    ug_pdf = PROJECT_ROOT / "USER_GUIDE.pdf"
    if ug_pdf.is_file():
        if st.button("User Guide (PDF)"):
            _safe_startfile(ug_pdf)

    from modules.common.paths import get_last_migration_error
    _mig_err = get_last_migration_error()
    if _mig_err:
        st.warning(_mig_err)
        if st.button("Copy details for IT", key="copy_mig_err_it"):
            try:
                _clip = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "clip.exe")
                subprocess.run([_clip], input=_mig_err.encode("utf-16le"), check=True)  # nosec B603
            except (OSError, subprocess.SubprocessError) as exc:
                _logger.debug("Clipboard copy failed: %s", exc)
            st.toast("Copied migration details for IT")

    with st.expander("Settings", expanded=False):
        cur_size = get_setting("display_size", "Medium")
        size_opts = ["Small", "Medium", "Large", "Extra large"]
        cur_idx = size_opts.index(cur_size) if cur_size in size_opts else 1
        new_size = st.selectbox(
            "Display size",
            size_opts,
            index=cur_idx,
            help="Small (90%), Medium (100%, default), Large (115%), Extra large (130%)",
        )
        if new_size != cur_size:
            set_setting("display_size", new_size)
            st.rerun()

    with st.expander(f"About {APP_NAME}"):
        l_dates = get_lists_date()
        _about_fatf = (sm.state.get("fatf_jurisdictions") or {}) if "sm" in locals() else {}
        _about_eg = (sm.state.get("egazette_tracker") or {}) if "sm" in locals() else {}
        st.markdown(
            f"**{APP_NAME}** {VERSION_LABEL} *(previously {LEGACY_NAME})*\n\n"
            f"**Internal codename:** Naughty or not\n\n"
            f"**Build date:** 19 Dec 2026  \n"
            f"**Regulatory lists date:** {l_dates}  \n"
            f"**FATF cross-check:** {_about_fatf.get('cross_check_note') or 'Pending'}  \n"
            f"**e-Gazette UAPA tracker:** {_about_eg.get('message') or 'Not yet run'}\n\n"
            "Self-contained desktop sanctions and compliance screening tool.\n\n"
            "• Runs entirely on this computer\n"
            "• No background services needed\n"
            "• Records saved in a local log\n"
            "• Searches stay private on your device\n\n"
            "**Documentation & Notices:**\n"
            "- [User Guide (Markdown)](docs/USER_GUIDE.md)\n"
            "- [User Guide (PDF)](docs/USER_GUIDE.pdf)\n"
            "- [Terms of Use](docs/TERMS_OF_USE.md)\n"
            "- [Privacy Notice](docs/PRIVACY_NOTICE.md)\n"
            "- [Third-Party Notices](THIRD_PARTY_NOTICES.md)\n"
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

# Mode Tabs: Name check | Ownership check | Text search | Manual check
is_raw_tab = (st.query_params.get("tab") == "raw")
is_manual_tab = (st.query_params.get("tab") == "manual")
is_ownership_tab = (st.query_params.get("tab") == "ownership")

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
        search_type = st.selectbox(
            "Search Type",
            type_options,
            index=default_idx,
        )

    # Inputs Form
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
        reg_input = ""
        tail_input = ""
        msn_input = ""
        aircraft_type_input = ""
        operator_input = ""
        imo_input = ""
        flag_input = ""
        address_input = ""

        if search_type == "Person":
            c_a, c_b = st.columns(2)
            with c_a:
                name_input = st.text_input("Full Name*", value=qp_q if search_type == "Person" else "", placeholder="e.g. Mohammed Khan")
                nat_input = st.text_input("Nationality (optional)", value=qp_nat if search_type == "Person" else "", placeholder="e.g. Afghanistan")
                address_input = st.text_input("Address (optional)", placeholder="e.g. Street, City, Country")
            with c_b:
                dob_input = st.text_input("Date of Birth / YOB (optional)", value=qp_dob if search_type == "Person" else "", placeholder="e.g. 1980 or 1980-01-01")
                id_input = st.text_input("ID / Passport Number (optional)")

        elif search_type == "Organisation":
            c_a, c_b = st.columns(2)
            with c_a:
                name_input = st.text_input("Organisation Name*", value=qp_q if search_type == "Organisation" else "", placeholder="e.g. Sberbank of Russia")
                address_input = st.text_input("Address (optional)", placeholder="e.g. Street, City, Country")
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
        st.markdown(
            """
            <style>
            div[data-testid="stCheckbox"] label span p {
                white-space: normal !important;
                word-break: normal !important;
                line-height: 1.25;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        src_col1, src_col2, src_col3 = st.columns([1.6, 1.0, 1.0])
        with src_col1:
            use_sanctions = st.checkbox("Official sanctions lists (always on)", value=True, disabled=True)
        with src_col2:
            use_india = st.checkbox("India (MHA)", value=True)
        with src_col3:
            use_aviation = st.checkbox("Aviation", value=(search_type in ["Airline", "Aircraft"]))

        use_country_risk = st.checkbox("Country risk (FATF)", value=True)
        with st.expander("Counterparty Risk Questionnaire (optional)", expanded=False):
            rq_c1, rq_c2, rq_c3 = st.columns(3)
            with rq_c1:
                rq_sector = st.selectbox("Sector", ["General / Other", "Energy", "Defence", "Dual-use", "Shipping", "Aviation"], key="rq_sector")
            with rq_c2:
                rq_payment = st.selectbox("Payment route", ["Domestic direct bank transfer", "Cross-border payment", "Third-party payment"], key="rq_payment")
            with rq_c3:
                rq_countries = st.text_input("Exposure countries (optional)", placeholder="e.g. UAE, India", key="rq_countries")

        submitted = st.form_submit_button("🔍 Screen Entity", type="primary")

    if not submitted and st.query_params.get("autorun") == "true" and (tail_input or name_input):
        submitted = True

    # Screening Execution
    if submitted:
        primary_query = (country_input or tail_input or name_input).strip()
        if not primary_query:
            st.error("Please enter a Name or Registration number to screen.")
            st.stop()
        if len(primary_query) > 200:
            primary_query = primary_query[:200]
            st.info("Query capped at 200 characters.")
        has_any_id = any((x or "").strip() for x in (id_input, msn_input, imo_input))
        if not any(ch.isalpha() for ch in primary_query) and not has_any_id:
            st.error("Please enter a valid name or identifier containing letters.")
            st.stop()
        if len(primary_query) <= 2 and not has_any_id:
            from modules.screening.tiering import get_airline_alias_row
            if search_type not in ("Airline", "Organisation") or get_airline_alias_row(primary_query) is None:
                st.error("Query must be at least 3 characters unless searching a known airline code or identifier.")
                st.stop()

        # Update manual check name box as well
        st.session_state.manual_check_name = primary_query

        if search_type == "Country":
            from modules.screening.country import CountryEngine, log_country_search
            c_eng = CountryEngine()
            c_query = (country_input or primary_query).strip()
            with st.spinner("Preparing report…"):
                c_res = c_eng.screen_country(c_query)
                c_country_hits: List[Dict[str, Any]] = []
                if c_res.get("fatf_finding") in ("FATF_HIGH_RISK", "FATF_INCREASED_MONITORING"):
                    is_blk = c_res.get("fatf_finding") == "FATF_HIGH_RISK"
                    c_country_hits.append({
                        "country": c_res.get("country") or c_query,
                        "list_type": "High-Risk (Black list)" if is_blk else "Increased Monitoring (Grey list)",
                        "summary": c_res.get("fatf_note", ""),
                        "advisory": c_res.get("banner_text", ""),
                    })
                if c_res.get("eu_high_risk"):
                    c_country_hits.append({
                        "country": c_res.get("country") or c_query,
                        "list_type": "EU High-Risk Third Country (AML)",
                        "summary": c_res.get("eu_high_risk_line", ""),
                        "advisory": "EU AML High-Risk Third Country",
                    })
                c_src_statuses = [{
                    "id": "fatf_jurisdictions",
                    "authority": "FATF / Country Regimes",
                    "date": "current",
                    "status": "OK",
                    "tier": c_res.get("overall_tier", "NO_MATCH"),
                    "below_count": 0,
                }]
                c_inputs = {"country": c_res.get("country") or c_query, "query": c_query, "country_details": c_res}
                c_pdf_path = None
                c_excel_path = None
                c_pdf_error = None
                try:
                    c_pdf_path, c_excel_path = generate_reports(
                        search_type="Country",
                        inputs=c_inputs,
                        overall_banner=c_res.get("banner_text", "COUNTRY CHECK"),
                        source_statuses=c_src_statuses,
                        sanctions_hits=[],
                        aviation_hits=[],
                        country_risk_hits=c_country_hits,
                        phonetic_enabled=PHONETIC_ENABLED,
                    )
                except ReportGenerationError as rge:
                    c_excel_path = rge.excel_path
                    c_pdf_error = {
                        "message": rge.message,
                        "traceback": rge.details,
                        "inputs": {"country": c_query},
                    }
                    _logger.error("Country PDF generation failed: %s", rge.message)

                c_rep_name = c_pdf_path.name if c_pdf_path else (c_excel_path.name if c_excel_path else "FAILED")
                log_country_search(
                    country_query=c_query,
                    finding=c_res["overall_tier"],
                    banner_text=c_res["banner_text"],
                    report_file_name=c_rep_name,
                    execution_time_ms=c_res["execution_time_ms"],
                )
                c_pdf_bytes = Path(c_pdf_path).read_bytes() if (c_pdf_path and Path(c_pdf_path).is_file()) else None
                c_excel_bytes = Path(c_excel_path).read_bytes() if (c_excel_path and Path(c_excel_path).is_file()) else None
                st.session_state.last_results = {
                    "search_type": "Country",
                    "primary_query": c_query,
                    "country_res": c_res,
                    "pdf_path": str(c_pdf_path) if c_pdf_path else None,
                    "excel_path": str(c_excel_path) if c_excel_path else None,
                    "pdf_bytes": c_pdf_bytes,
                    "excel_bytes": c_excel_bytes,
                    "pdf_error": c_pdf_error,
                    "report_uid": str(time.time_ns()),
                }

        else:

            imo_validation_error = None
            normalized_imo = None
            if imo_input and imo_input.strip():
                from modules.screening.identifiers import IMO_LOG_NOTE, validate_and_normalize_imo
                imo_ok, imo_norm, imo_err = validate_and_normalize_imo(imo_input.strip())
                if imo_ok and imo_norm:
                    normalized_imo = imo_norm
                    if imo_err:
                        st.warning(imo_err)
                else:
                    imo_validation_error = imo_err
                    if not (name_input and name_input.strip()):
                        st.error(imo_validation_error)
                        st.stop()

            inputs_dict = {
                "search_type": search_type,
                "name": name_input,
                "tail": tail_input,
                "dob": dob_input,
                "nationality": nat_input,
                "country": country_input or aoc_input or flag_input,
                "id_number": IMO_LOG_NOTE if imo_validation_error else (normalized_imo or id_input or msn_input),
                "imo_status": IMO_LOG_NOTE if imo_validation_error else (normalized_imo or ""),
                "aircraft_type": aircraft_type_input,
                "operator": operator_input,
            }

            screening_engine = ScreeningClient()
            india_client = IndiaClient()
            aviation_client = AviationClient()
            fatf_client = FATFClient()

            overall_tier = "NO_MATCH"
            is_incomplete = False

            sanctions_hits: List[Dict[str, Any]] = []
            source_statuses: List[Dict[str, Any]] = []
            aviation_hits: List[Dict[str, Any]] = []
            country_risk_hits: List[Dict[str, Any]] = []
            per_list_data: Dict[str, Any] = {}

            # 1. Sanctions Screening (Screening Engine 5 lists)
            search_t0 = time.time()
            w_query_type = "person" if search_type == "Person" else ("airline" if search_type == "Airline" else "organisation")
            active_identifiers = []
            if id_input and id_input.strip():
                active_identifiers.append(id_input.strip())
            if msn_input and msn_input.strip():
                active_identifiers.append(msn_input.strip())
            if normalized_imo:
                active_identifiers.append(normalized_imo)

            w_results = screen_query_all_lists(
                query=primary_query,
                client=screening_engine,
                query_type=w_query_type,
                dob=dob_input or None,
                nationality=nat_input or None,
                enable_transliteration=True,
                identifiers=active_identifiers or None,
            )

            for src_id in ["us_ofac", "us_csl", "uk_csl", "eu_csl", "un_csl"]:
                src_meta = source_dict.get(src_id, {})
                res_data = w_results.get(src_id, {})
                per_list_data[src_id] = res_data
                best = res_data.get("best_hit", {})
                tier = best.get("tier", "NO_MATCH")
                below_count = res_data.get("below_threshold_count", 0)

                if tier == "NOT_CHECKED":
                    is_incomplete = True

                source_statuses.append({
                    "id": src_id,
                    "authority": src_meta.get("authority", src_id.upper()),
                    "date": src_meta.get("publication_date", "current"),
                    "status": "FAILED" if tier == "NOT_CHECKED" else "OK",
                    "tier": tier,
                    "below_count": below_count,
                })

                if tier == "POTENTIAL_MATCH":
                    overall_tier = "POTENTIAL_MATCH"
                    sanctions_hits.append(best)
                    for rh in res_data.get("red_hits", [])[1:]:
                        sanctions_hits.append(rh)
                elif tier == "POSSIBLE_MATCH_REVIEW":
                    if overall_tier != "POTENTIAL_MATCH":
                        overall_tier = "POSSIBLE_MATCH_REVIEW"
                    sanctions_hits.append(best)

            # 2. India (MHA / UAPA) — routed through tiering.py
            if use_india:
                from modules.screening.tiering import tier_india_results
                in_type = "INDIVIDUAL" if search_type == "Person" else "ORGANIZATION"
                in_res = india_client.screen(primary_query, search_type=in_type)
                tiered_in = tier_india_results(
                    query=primary_query,
                    india_res=in_res,
                    query_type=w_query_type,
                    dob=dob_input or None,
                    nationality=nat_input or None,
                    identifiers=active_identifiers or None,
                )
                in_tier = tiered_in.get("tier", "NO_MATCH")
                in_status = "FAILED" if (in_tier == "NOT_CHECKED" or in_res.get("status") == "FAILED" or in_res.get("finding") == "SOURCE_UNAVAILABLE") else "OK"
                if in_status == "FAILED":
                    is_incomplete = True

                source_statuses.append({
                    "id": "in_mha",
                    "authority": "MHA (India UAPA)",
                    "date": in_res.get("last_good_date") or "Not stated by publisher",
                    "status": in_status,
                    "tier": in_tier,
                    "below_count": len(tiered_in.get("info_hits", [])),
                })

                if in_tier == "POTENTIAL_MATCH":
                    overall_tier = "POTENTIAL_MATCH"
                    sanctions_hits.extend(tiered_in.get("red_hits", []))
                elif in_tier == "POSSIBLE_MATCH_REVIEW":
                    if overall_tier != "POTENTIAL_MATCH":
                        overall_tier = "POSSIBLE_MATCH_REVIEW"
                    sanctions_hits.extend(tiered_in.get("orange_hits", []))
            else:
                source_statuses.append({
                    "id": "in_mha",
                    "authority": "MHA (India UAPA)",
                    "date": "—",
                    "status": "NOT_RUN",
                    "tier": "NOT_RUN",
                    "below_count": 0,
                })

            # 3. Aviation Screening
            if use_aviation and search_type in ["Airline", "Aircraft"]:
                if search_type == "Airline":
                    av_res = aviation_client.screen_airline(
                        name=primary_query,
                        aoc_state=aoc_input or country_input or None,
                        icao=id_input or None,
                    )
                    av_status = "FAILED" if (av_res.get("tier") == "NOT_CHECKED" or av_res.get("finding") == "SOURCE_UNAVAILABLE" or av_res.get("status") == "FAILED") else "OK"
                    if av_status == "FAILED":
                        is_incomplete = True
                    source_statuses.append({
                        "id": "eu_air_safety",
                        "authority": "EU Air Safety (EC)",
                        "date": av_res.get("last_good_date", "current"),
                        "status": av_status,
                        "tier": av_res.get("tier", "NO_MATCH"),
                        "below_count": 0,
                    })
                    for hit in av_res.get("findings", []):
                        aviation_hits.append(hit)
                        if overall_tier != "POTENTIAL_MATCH":
                            overall_tier = "POSSIBLE_MATCH_REVIEW"
                elif search_type == "Aircraft":
                    av_res = aviation_client.screen_aircraft(
                        tail_number=primary_query,
                        msn=msn_input or None,
                        operator=operator_input or None,
                    )
                    av_status = "FAILED" if (av_res.get("tier") == "NOT_CHECKED" or av_res.get("finding") == "SOURCE_UNAVAILABLE" or av_res.get("status") == "FAILED") else "OK"
                    if av_status == "FAILED":
                        is_incomplete = True
                    source_statuses.append({
                        "id": "bis_aircraft",
                        "authority": "US BIS (Export Admin)",
                        "date": av_res.get("last_good_date", "current"),
                        "status": av_status,
                        "tier": av_res.get("tier", "NO_MATCH"),
                        "below_count": 0,
                    })
                    for hit in av_res.get("findings", []):
                        aviation_hits.append(hit)
                        if hit.get("result_type") == "EAR_RESTRICTION":
                            overall_tier = "POTENTIAL_MATCH"
                        elif overall_tier != "POTENTIAL_MATCH":
                            overall_tier = "POSSIBLE_MATCH_REVIEW"

            # 5. Country Risk (FATF)
            country_to_check = nat_input or country_input or aoc_input or flag_input
            if use_country_risk and country_to_check:
                fatf_res = fatf_client.screen_country(country_to_check)
                fatf_status = "FAILED" if (fatf_res.get("tier") == "NOT_CHECKED" or fatf_res.get("status") == "FAILED" or fatf_res.get("finding") == "SOURCE_UNAVAILABLE") else "OK"
                if fatf_status == "FAILED":
                    is_incomplete = True
                source_statuses.append({
                    "id": "fatf",
                    "authority": "FATF High-Risk & Monitored",
                    "date": fatf_res.get("statement_date") or "Not stated by publisher",
                    "status": fatf_status,
                    "tier": fatf_res.get("tier", "NO_MATCH"),
                    "below_count": 0,
                })
                finding = fatf_res.get("finding")
                if finding in ["FATF_HIGH_RISK", "FATF_INCREASED_MONITORING"]:
                    is_black = (finding == "FATF_HIGH_RISK")
                    country_risk_hits.append({
                        "country": fatf_res.get("standardized_country") or country_to_check,
                        "list_type": "High-Risk (Black list)" if is_black else "Increased Monitoring (Grey list)",
                        "call_to_action": fatf_res.get("action", ""),
                        "risk_label": fatf_res.get("risk_label", "Country risk flag — not a sanctions finding"),
                    })
                    if overall_tier != "POTENTIAL_MATCH":
                        overall_tier = "POSSIBLE_MATCH_REVIEW"

                # EU High-Risk Third Countries (AML) — separate from FATF, never changes name-screening tier
                try:
                    from modules.screening.country import CountryEngine
                    eu_hr = CountryEngine().check_eu_high_risk(country_to_check)
                    if eu_hr.get("eu_high_risk"):
                        country_risk_hits.append({
                            "country": country_to_check,
                            "list_type": "EU High-Risk Third Country (AML)",
                            "call_to_action": eu_hr["eu_high_risk_line"],
                            "risk_label": "Country risk flag (manually verified list) — separate from FATF",
                        })
                except (ImportError, OSError, ValueError, KeyError) as exc:
                    _logger.warning("EU high-risk country check failed: %s", exc)


            # Non-Latin check
            is_non_latin = any(w_results.get(s, {}).get("is_non_latin") for s in ["us_ofac", "us_csl", "uk_csl", "eu_csl", "un_csl"])
            non_latin_warning = "This name contains non-Latin characters. Automatic matching is limited — also use Text search and Manual check." if is_non_latin else None
            searched_as_text = next((w_results.get(s, {}).get("searched_as") for s in ["us_ofac", "us_csl", "uk_csl", "eu_csl", "un_csl"] if w_results.get(s, {}).get("searched_as")), None)

            # Overall banner calculation (drawn markers / plain text, no emojis)
            if is_incomplete:
                banner_text = "INCOMPLETE — One or more sources were unavailable"
                banner_type = "info"
            elif overall_tier == "POTENTIAL_MATCH":
                banner_text = "POTENTIAL MATCH — Match identified on official list"
                banner_type = "error"
            elif overall_tier == "POSSIBLE_MATCH_REVIEW":
                banner_text = "POSSIBLE MATCH / RISK FLAG — Review and verification required"
                banner_type = "warning"
            else:
                if is_non_latin:
                    banner_text = "INFO — Non-Latin characters detected. Automatic matching is limited — also use Text search and Manual check."
                    banner_type = "warning"
                else:
                    banner_text = "NO MATCH — Clean on all checked sources"
                    banner_type = "success"

            duration_ms = int((time.time() - search_t0) * 1000)

            # Collect all candidates across all lists for complete audit trail and reports
            all_screening_candidates: List[Dict[str, Any]] = []
            for src_id in ["us_ofac", "us_csl", "uk_csl", "eu_csl", "un_csl"]:
                res_data = per_list_data.get(src_id, {})
                best_id = str(res_data.get("best_hit", {}).get("source_id") or "")
                for c in res_data.get("all_candidates", []):
                    cand_copy = dict(c)
                    cand_copy["is_top_hit"] = 1 if (cand_copy.get("source_id") and str(cand_copy.get("source_id")) == best_id) else 0
                    all_screening_candidates.append(cand_copy)

            if use_india:
                for m in in_res.get("matches", []):
                    all_screening_candidates.append({
                        "source_list": "in_mha",
                        "tier": in_tier,
                        "primary_name": m.get("listed_name"),
                        "matched_name": m.get("matched_name"),
                        "source_id": m.get("id"),
                        "score": float(m.get("score") or 0.0),
                        "reason": "mha_core_match" if in_tier == "POTENTIAL_MATCH" else "mha_partial",
                        "is_top_hit": 1,
                    })

            # Build consolidated entity profiles & optional address flags (Part C)
            from modules.screening.profiles import build_consolidated_profiles, check_address_matches
            consolidated_profiles = build_consolidated_profiles(
                per_list_data,
                entered_identifiers={
                    "dob": dob_input,
                    "nationality": nat_input,
                    "id": id_input or imo_input,
                    "country": country_input or flag_input or aoc_input,
                },
            )
            _eng_records = getattr(getattr(w_client, "_engine", w_client), "records_by_source", {}) if "w_client" in locals() else {}
            address_flags = check_address_matches(address_input, _eng_records) if address_input.strip() else []

            # Compute indicative counterparty risk rating (Part D)
            from modules.screening.risk_rating import compute_counterparty_risk_rating
            _has_likely = any(h.get("tier") == "POTENTIAL_MATCH" for h in sanctions_hits)
            _has_possible = any(h.get("tier") == "POSSIBLE_MATCH_REVIEW" for h in sanctions_hits)
            _exp_countries = [c.strip() for c in (rq_countries or "").split(",") if c.strip()]
            for _c_val in (country_input, nat_input, flag_input, aoc_input):
                if _c_val and _c_val.strip() and _c_val.strip() not in _exp_countries:
                    _exp_countries.append(_c_val.strip())
            risk_rating = compute_counterparty_risk_rating(
                counterparty_name=primary_query,
                screening_findings={
                    "unresolved_likely_hit": _has_likely,
                    "unresolved_possible_hit": _has_possible and not _has_likely,
                    "aircraft_bis_list": any(av.get("result_type") == "EAR_RESTRICTION" for av in aviation_hits),
                    "airline_eu_safety_ban": any("EU" in str(av.get("result_type") or "") for av in aviation_hits),
                    "faa_category_2_state": any("FAA" in str(av.get("result_type") or "") for av in aviation_hits),
                },
                inherent_inputs={
                    "sector": rq_sector,
                    "payment_route": rq_payment,
                    "exposure_countries": _exp_countries,
                    "incorporation_country": country_input,
                },
            )

            # Generate Reports & Log
            session_manual_checks = st.session_state.manual_checks_saved.get(primary_query, [])
            pdf_path = None
            excel_path = None
            pdf_error = None
            with st.spinner("Preparing report…"):
                try:
                    pdf_path, excel_path = generate_reports(
                        search_type=search_type,
                        inputs=inputs_dict,
                        overall_banner=banner_text,
                        source_statuses=source_statuses,
                        sanctions_hits=sanctions_hits,
                        aviation_hits=aviation_hits,
                        country_risk_hits=country_risk_hits,
                        all_candidates=all_screening_candidates,
                        manual_checks=session_manual_checks,
                        phonetic_enabled=PHONETIC_ENABLED,
                        profiles=consolidated_profiles,
                        risk_rating=risk_rating,
                    )
                except ReportGenerationError as rge:
                    excel_path = rge.excel_path
                    pdf_error = {
                        "message": rge.message,
                        "traceback": rge.details,
                        "inputs": inputs_dict,
                    }
                    _logger.error("PDF generation failed: %s", rge.message)

            report_file_name = pdf_path.name if pdf_path else (excel_path.name if excel_path else "FAILED")
            log_search(
                search_type=search_type,
                inputs=inputs_dict,
                source_results=source_statuses,
                report_file_name=report_file_name,
                query_type=w_query_type,
                sources_checked=[s["id"] for s in source_statuses if s.get("status") != "NOT_RUN"],
                duration_ms=duration_ms,
                all_candidates=all_screening_candidates,
                overall_tier=overall_tier,
                phonetic_enabled=PHONETIC_ENABLED,
            )

            pdf_bytes_cached = Path(pdf_path).read_bytes() if (pdf_path and Path(pdf_path).is_file()) else None
            excel_bytes_cached = Path(excel_path).read_bytes() if (excel_path and Path(excel_path).is_file()) else None

            st.session_state.last_results = {
                "banner_text": banner_text,
                "banner_type": banner_type,
                "is_non_latin": is_non_latin,
                "non_latin_warning": non_latin_warning,
                "searched_as": searched_as_text,
                "search_type": search_type,
                "primary_query": primary_query,
                "dob_entered": bool(dob_input),
                "nat_entered": bool(nat_input),
                "sanctions_hits": sanctions_hits,
                "source_statuses": source_statuses,
                "per_list_data": per_list_data,
                "aviation_hits": aviation_hits,
                "country_risk_hits": country_risk_hits,
                "pdf_path": str(pdf_path) if pdf_path else None,
                "excel_path": str(excel_path) if excel_path else None,
                "pdf_bytes": pdf_bytes_cached,
                "excel_bytes": excel_bytes_cached,
                "pdf_error": pdf_error,
                "imo_validation_error": imo_validation_error,
                "consolidated_profiles": consolidated_profiles,
                "address_flags": address_flags,
                "risk_rating": risk_rating,
                "report_uid": str(time.time_ns()),
            }

    # Render Results in Tab 1
    if st.session_state.last_results and st.session_state.last_results.get("search_type") == "Country":
        res = st.session_state.last_results
        c_res = res["country_res"]
        st.markdown("---")
        st.markdown(f"## {c_res['flag']} {c_res['country']} ({c_res['iso2']})")
        if c_res["overall_tier"] == "POTENTIAL_MATCH":
            st.error(c_res["banner_text"])
        elif c_res["overall_tier"] == "POSSIBLE_MATCH_REVIEW":
            st.warning(c_res["banner_text"])
        else:
            st.success(c_res["banner_text"])

        if res.get("pdf_error"):
            st.error("PDF report generation failed. An Excel report is available below.")
            with st.expander("Copy details for IT", expanded=False):
                err_data = res["pdf_error"]
                diag_txt = (
                    f"Product: {APP_NAME} {VERSION_LABEL}\n"
                    f"Timestamp: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n"
                    f"Inputs: {json.dumps(err_data.get('inputs', {}))}\n"
                    f"Diagnostic: {err_data.get('message', '')}"
                )
                st.code(diag_txt, language="")

        uid = res.get("report_uid", "country")
        col_cd1, col_cd2, _ = st.columns([1, 1, 3])
        with col_cd1:
            c_pdf_b = res.get("pdf_bytes")
            if c_pdf_b is None and res.get("pdf_path") and os.path.isfile(res["pdf_path"]):
                c_pdf_b = Path(res["pdf_path"]).read_bytes()
            if c_pdf_b:
                st.download_button(
                    "Download PDF Report",
                    data=c_pdf_b,
                    file_name=Path(res["pdf_path"]).name if res.get("pdf_path") else "Country_Report.pdf",
                    mime="application/pdf",
                    key=f"dl_pdf_{uid}",
                    on_click="ignore",
                )
        with col_cd2:
            c_xl_b = res.get("excel_bytes")
            if c_xl_b is None and res.get("excel_path") and os.path.isfile(res["excel_path"]):
                c_xl_b = Path(res["excel_path"]).read_bytes()
            if c_xl_b:
                st.download_button(
                    "Download Excel Report",
                    data=c_xl_b,
                    file_name=Path(res["excel_path"]).name if res.get("excel_path") else "Country_Report.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key=f"dl_xl_{uid}",
                    on_click="ignore",
                )

        reg_data = c_res.get("regimes_data", {})
        c_col1, c_col2 = st.columns(2)
        with c_col1:
            st.markdown("#### Sanctions Regimes")
            us_s = reg_data.get("us_sanctions", {})
            st.markdown(f"**US OFAC:** {us_s.get('type', 'None')}")
            if us_s.get("summary"):
                st.caption(f"{us_s.get('authority', '')}: {us_s.get('summary')}")

            uk_s = reg_data.get("uk_sanctions", {})
            st.markdown(f"**UK FCDO:** {uk_s.get('type', 'None')}")
            if uk_s.get("summary"):
                st.caption(uk_s.get("summary"))

            eu_s = reg_data.get("eu_sanctions", {})
            st.markdown(f"**EU Restrictive Measures:** {eu_s.get('type', 'None')}")
            if eu_s.get("summary"):
                st.caption(eu_s.get("summary"))

            un_s = reg_data.get("un_sanctions", {})
            st.markdown(f"**UN Security Council:** {un_s.get('type', 'None')}")
            if un_s.get("summary"):
                st.caption(un_s.get("summary"))

        with c_col2:
            st.markdown("#### Export Controls & Regulatory Status")
            exp = reg_data.get("export_controls", {})
            st.markdown(f"**US EAR:** {exp.get('us_ear', 'Standard')}")
            st.markdown(f"**US ITAR 126.1:** {exp.get('us_itar', 'Standard')}")
            st.markdown(f"**FATF Status:** {c_res['fatf_finding']}")
            if c_res["fatf_note"]:
                st.caption(c_res["fatf_note"])
            st.markdown(f"**{c_res.get('eu_high_risk_line', '')}**")
            if c_res.get("eu_high_risk_stale"):
                st.warning("EU high-risk list: update due")
            st.markdown(f"**EU Air Safety Banned Airlines:** {c_res['eu_banned_airlines_count']}")
            if c_res["eu_banned_airlines"]:
                st.caption(", ".join(c_res["eu_banned_airlines"][:10]))

    elif st.session_state.last_results:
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

        if not PHONETIC_ENABLED:
            st.warning("**Sound-alike matching OFF** — Screening conducted with phonetic expansion disabled.")

        if res["search_type"] == "Person" and "POTENTIAL MATCH" in res["banner_text"] and not (res["dob_entered"] or res["nat_entered"]):
            st.info("Common name: add date of birth or nationality.")

        if res.get("is_non_latin") and res.get("banner_type") != "warning":
            st.warning(f"**Non-Latin Input:** {res.get('non_latin_warning')}")
        if res.get("searched_as"):
            st.info(f"**Transliteration:** {res.get('searched_as')}")

        # PDF Error Fallback Banner
        if res.get("pdf_error"):
            st.error("PDF report generation failed. An Excel report is available below.")
            with st.expander("Copy details for IT", expanded=False):
                err_data = res["pdf_error"]
                diag_txt = (
                    f"Product: {APP_NAME} {VERSION_LABEL}\n"
                    f"Timestamp: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n"
                    f"Inputs: {json.dumps(err_data.get('inputs', {}))}\n"
                    f"Diagnostic: {err_data.get('message', '')}"
                )
                st.code(diag_txt, language="")

        # Download Reports Row
        uid = res.get("report_uid", "rep")
        col_d1, col_d2, _ = st.columns([1, 1, 3])
        with col_d1:
            pdf_b = res.get("pdf_bytes")
            if pdf_b is None and res.get("pdf_path") and os.path.isfile(res["pdf_path"]):
                pdf_b = Path(res["pdf_path"]).read_bytes()
            if pdf_b:
                st.download_button(
                    "Download PDF Report",
                    data=pdf_b,
                    file_name=Path(res["pdf_path"]).name if res.get("pdf_path") else "Screening_Report.pdf",
                    mime="application/pdf",
                    key=f"dl_pdf_{uid}",
                    on_click="ignore",
                )
        with col_d2:
            xl_b = res.get("excel_bytes")
            if xl_b is None and res.get("excel_path") and os.path.isfile(res["excel_path"]):
                xl_b = Path(res["excel_path"]).read_bytes()
            if xl_b:
                st.download_button(
                    "Download Excel Report",
                    data=xl_b,
                    file_name=Path(res["excel_path"]).name if res.get("excel_path") else "Screening_Report.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key=f"dl_xl_{uid}",
                    on_click="ignore",
                )

        # Section A — Sanctions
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

        grid_html = f'<div class="source-header-grid">{"".join(cards_html)}</div>'
        st.markdown(grid_html, unsafe_allow_html=True)

        def render_sanctions_hit_card(h: Dict[str, Any], is_soundalike: bool = False):
            src_id = h.get("source_list", "")
            src_info = source_dict.get(src_id, {})
            verify_url = src_info.get("verify_url") or src_info.get("landing_page") or "https://sanctionssearch.ofac.treas.gov/"
            rec_template = src_info.get("record_url_template", "")
            rec_id = h.get("source_id", "")
            if rec_template and rec_id:
                direct_verify_url = rec_template.replace("{id}", str(rec_id))
            else:
                direct_verify_url = verify_url

            tier = h.get("tier", "POTENTIAL_MATCH")
            chip_html = render_status_chip(tier)
            if is_soundalike:
                chip_html = f"{chip_html} &nbsp;{render_status_chip('SOUNDS_LIKE')}"

            primary_name = h.get("primary_name") or h.get("name") or h.get("matched_name") or rec_id or "—"
            matched_name = h.get("matched_name") or primary_name
            exp_text = f" (via alias: {h.get('expanded_from')})" if h.get("expanded_from") else ""
            prog = format_programs(h.get("program"))
            score_val = float(h.get("score") or 0.0)
            reason_code = h.get("tier_reason") or h.get("reason")
            plain_reason = translate_reason(reason_code)
            countries = h.get("country") or h.get("nationality") or ""
            country_str = f" | Country: {countries}" if countries else ""
            etype = ENTITY_TYPE_NAMES.get(str(h.get("entity_type") or "").lower(), h.get("entity_type") or "Organisation")
            friendly_src = FRIENDLY_SOURCE_NAMES.get(src_id, friendly_source_name(src_id))
            auth_name = FRIENDLY_AUTHORITIES.get(src_id, src_info.get("authority", "Official Portal"))
            strength_label = friendly_strength(score_val)
            raw_etype = str(h.get("entity_type") or "").lower()
            is_org_hit = raw_etype not in ("individual", "person", "ind", "vessel", "ship", "aircraft")

            card_box = st.container(border=True)
            with card_box:
                # Header: Source Authority / Friendly Name
                st.caption(f"**List:** {friendly_src}")

                # Line 1: Status chip + listed name (wraps)
                l1_col1, l1_col2 = st.columns([2 if is_soundalike else 1, 5])
                with l1_col1:
                    st.markdown(chip_html, unsafe_allow_html=True)
                with l1_col2:
                    st.markdown(f"**{primary_name}**")

                # Line 2: Plain-language summary (no raw scores or internal codes)
                st.markdown(
                    f"**Matched:** <mark style='background-color: #FFEB3B; padding: 2px 6px; font-weight: bold;'>{matched_name}</mark>{exp_text} &nbsp;|&nbsp; "
                    f"**Type:** {etype} &nbsp;|&nbsp; **Strength:** {strength_label} &nbsp;|&nbsp; "
                    f"**Programme:** {prog}{country_str}<br>"
                    f"**Why it matched:** {plain_reason or 'Details unavailable'}",
                    unsafe_allow_html=True,
                )

                # Corroboration Panel
                corrob = h.get("corroboration") or {}
                if corrob and any(v != "UNKNOWN" for v in [corrob.get("dob_status"), corrob.get("nat_status"), corrob.get("id_status")]):
                    dob_st = corrob.get("dob_status", "UNKNOWN")
                    nat_st = corrob.get("nat_status", "UNKNOWN")
                    id_st = corrob.get("id_status", "UNKNOWN")

                    def c_tag(s):
                        if s == "MATCH":
                            return "<span style='color:#065F46; font-weight:700;'>MATCH</span>"
                        elif s == "CONFLICT":
                            return "<span style='color:#991B1B; font-weight:700;'>CONFLICT [ALERT]</span>"
                        return "<span style='color:#475569;'>Not provided</span>"

                    st.markdown(
                        f"<div style='font-size:0.8rem; background:#F8FAFC; border:1px solid #E2E8F0; border-radius:4px; padding:4px 8px; margin:4px 0;'>"
                        f"<b>Corroboration:</b> DOB: {c_tag(dob_st)} &nbsp;|&nbsp; "
                        f"Nationality: {c_tag(nat_st)} &nbsp;|&nbsp; "
                        f"ID / Passport / IMO: {c_tag(id_st)}"
                        f"</div>",
                        unsafe_allow_html=True,
                    )

                # Line 3: Verify, Copy, and Run ownership check (for organisations)
                btn_cols = st.columns([2.3, 1.2, 1.1, 2.2, 1.2]) if is_org_hit else st.columns([2.5, 1.3, 1.2, 3.0])
                with btn_cols[0]:
                    st.link_button(f"Check on {auth_name}", direct_verify_url)
                with btn_cols[1]:
                    if st.button("Copy name", key=f"cp_name_{src_id}_{rec_id}_{len(matched_name)}"):
                        try:
                            _clip = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "clip.exe")
                            subprocess.run([_clip], input=matched_name.encode("utf-16le"), check=True)  # nosec B603
                        except (OSError, subprocess.SubprocessError) as exc:
                            _logger.debug("Clipboard copy failed: %s", exc)
                        st.toast(f"Copied name: {matched_name}")
                with btn_cols[2]:
                    if st.button("Copy reference", key=f"cp_id_{src_id}_{rec_id}_{len(matched_name)}"):
                        try:
                            _clip = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "clip.exe")
                            subprocess.run([_clip], input=str(rec_id).encode("utf-16le"), check=True)  # nosec B603
                        except (OSError, subprocess.SubprocessError) as exc:
                            _logger.debug("Clipboard copy failed: %s", exc)
                        st.toast(f"Copied reference: {rec_id}")
                # Cached record read once per hit card
                _cached_rec = get_cached_record(src_id, rec_id) if (is_org_hit and rec_id) else None
                if is_org_hit:
                    with btn_cols[3]:
                        if st.button("Run ownership check", key=f"own_btn_{src_id}_{rec_id}_{len(matched_name)}"):
                            from modules.ownership.examples import build_prefill_from_hit
                            from modules.ownership.ui import _apply_structure_to_state
                            prefill = build_prefill_from_hit(
                                name=primary_name,
                                source_id=src_id,
                                record_id=str(rec_id),
                                record=_cached_rec,
                                country=str(countries or ""),
                            )
                            _apply_structure_to_state(prefill)
                            st.session_state["ownership_privacy_acknowledged"] = True
                            st.query_params["tab"] = "ownership"
                            st.rerun()

                # Full record expander
                with st.expander("Show full record", expanded=False):
                    rec = _cached_rec if _cached_rec is not None else get_cached_record(src_id, rec_id)
                    if rec:
                        render_full_record_details(src_id, rec_id, rec, h, auth_name, direct_verify_url, key_prefix="scr")
                    else:
                        st.info("Full details are not available on this computer. Use the official link above to verify.")

                # Part 3: Offline Ownership structure panel (organisations only, cached)
                if is_org_hit:
                    _panel_data = get_cached_ownership_panel(
                        primary_name,
                        raw_etype or "organisation",
                        src_id,
                        str(rec_id),
                    )
                    if _panel_data is not None:
                        _own_lbl = "Ownership structure"
                        if _panel_data.get("owner_flagged"):
                            _own_lbl = "Ownership structure — Owner flagged"
                        with st.expander(_own_lbl, expanded=False):
                            st.caption(_panel_data["header"])
                            if _panel_data.get("owner_flagged"):
                                st.warning("Owner flagged (for information only — this does not change the match result above).")
                            if _panel_data.get("items"):
                                st.dataframe(
                                    [
                                        {
                                            "Party": it["party"],
                                            "Relationship": it["relationship"],
                                            "Source": it["source"],
                                            "Date": it["date"],
                                            "Status": it["verification"],
                                        }
                                        for it in _panel_data["items"]
                                    ],
                                    use_container_width=True,
                                    hide_index=True,
                                )
                            else:
                                st.info(_panel_data["empty_text"])
                            if st.button("Run ownership check from panel", key=f"own_pnl_{src_id}_{rec_id}_{len(matched_name)}"):
                                from modules.ownership.examples import build_prefill_from_hit
                                from modules.ownership.ui import _apply_structure_to_state
                                _prefill = build_prefill_from_hit(
                                    name=primary_name,
                                    source_id=src_id,
                                    record_id=str(rec_id),
                                    record=_cached_rec,
                                    country=str(countries or ""),
                                )
                                _apply_structure_to_state(_prefill)
                                st.session_state["ownership_privacy_acknowledged"] = True
                                st.query_params["tab"] = "ownership"
                                st.rerun()

                # Technical details (closed by default)
                with st.expander("Technical details (for IT)", expanded=False):
                    st.markdown(
                        f"- **Source code:** `{src_id}`\n"
                        f"- **Record reference:** `{rec_id}`\n"
                        f"- **Match tier code:** `{tier}`\n"
                        f"- **Numeric similarity:** `{score_val:.4f}`\n"
                        f"- **Reason code:** `{reason_code or 'none'}`"
                    )

        # Render Flagged Hits grouped by Consolidated Entity Profile (Part C)
        profiles_list = res.get("consolidated_profiles") or []
        if profiles_list:
            for prof in profiles_list:
                highest_tier = prof.get("highest_tier", "POTENTIAL_MATCH")
                chip_html = render_status_chip(highest_tier)
                p_box = st.container(border=True)
                with p_box:
                    pl1, pl2 = st.columns([2, 5])
                    with pl1:
                        st.markdown(chip_html, unsafe_allow_html=True)
                    with pl2:
                        st.markdown(
                            f"**{prof.get('primary_name')}** &nbsp;|&nbsp; "
                            f"**{prof.get('listed_on_display')}** &nbsp;|&nbsp; "
                            f"Strength: **{prof.get('match_strength')}** ({prof.get('matched_name_type')})"
                        )
                    per_grades_str = " · ".join(
                        f"{friendly_source_name(src, short=True)}: {friendly_tier(t)}"
                        for src, t in (prof.get("per_list_grades") or {}).items()
                    )
                    st.caption(f"Per-list results: {per_grades_str}")
                    if prof.get("updated_since_last_screening"):
                        st.info("Updated since your last screening")
                    for rem_msg in prof.get("removed_notices", []):
                        st.info(rem_msg)
                    id_sup = prof.get("identifier_support") or {}
                    if id_sup.get("suggested_label"):
                        st.warning(id_sup["suggested_label"])
                    sup_fields = id_sup.get("fields") or {}
                    active_sup = [f"**{k.upper()}**: {v}" for k, v in sup_fields.items() if v != "Not available"]
                    if active_sup:
                        st.markdown("Secondary identifiers: " + " | ".join(active_sup))

                    prof_etype = str(prof.get("entity_type") or (prof.get("records") or [{}])[0].get("entity_type") or "organisation").lower()
                    is_prof_org = prof_etype not in ("individual", "person", "ind", "vessel", "ship", "aircraft")
                    if is_prof_org:
                        if st.button("Run ownership check", key=f"own_prof_btn_{prof.get('profile_id')}"):
                            from modules.ownership.examples import build_prefill_from_hit
                            from modules.ownership.ui import _apply_structure_to_state
                            first_rec = (prof.get("records") or [{}])[0]
                            rec_obj = get_record(first_rec.get("source_list", ""), first_rec.get("source_id", ""))
                            prefill = build_prefill_from_hit(
                                name=str(prof.get("primary_name") or ""),
                                source_id=str(first_rec.get("source_list") or ""),
                                record_id=str(first_rec.get("source_id") or ""),
                                record=rec_obj,
                            )
                            _apply_structure_to_state(prefill)
                            st.session_state["ownership_privacy_acknowledged"] = True
                            st.query_params["tab"] = "ownership"
                            st.rerun()

                    with st.expander("Show full record", expanded=False):
                        st.markdown(f"**Primary name:** {prof.get('primary_name')}")
                        if prof.get("native_script_names"):
                            st.markdown("**Native-script names:** " + "; ".join(f"{n['name']} ({friendly_source_name(n['source'], short=True)})" for n in prof["native_script_names"]))
                        al = prof.get("aliases") or {}
                        for qk, qlbl in (("strong", "Other known names"), ("weak", "Possible other names"), ("low_quality", "Unconfirmed names")):
                            if al.get(qk):
                                st.markdown(f"**{qlbl}:** " + "; ".join(f"{a['name']} ({friendly_source_name(a['source'], short=True)})" for a in al[qk][:15]))
                        if prof.get("identifiers"):
                            st.markdown("**Identifiers:** " + "; ".join(f"{i['type']}: {i['value']} ({friendly_source_name(i['source'], short=True)})" for i in prof["identifiers"][:15]))
                        if prof.get("programmes"):
                            st.markdown("**Programmes & listing dates:** " + "; ".join(f"{friendly_source_name(p['source'], short=True)}: {p['program']} ({p['listing_date'] or 'date not stated'})" for p in prof["programmes"]))
                        if prof.get("linked_parties"):
                            st.markdown("**Linked parties:** " + "; ".join(f"{lp['name']} ({lp['relationship']}, {friendly_source_name(lp['source'], short=True)})" for lp in prof["linked_parties"]))
                        if prof.get("ownership_links"):
                            st.markdown("**Ownership & control links:** " + "; ".join(f"{ol['category']} — {ol['label']}" for ol in prof["ownership_links"]))
                        if prof.get("history"):
                            st.markdown("**Listing history:** " + "; ".join(f"{ev['change_date']} {ev['change_type']} ({ev['source_label']}): {ev['summary']}" for ev in prof["history"][:10]))
                        for h in prof.get("records", []):
                            src_id = h.get("source_list", "")
                            rec_id = h.get("source_id", "")
                            rec = get_record(src_id, rec_id)
                            if rec:
                                src_info = source_dict.get(src_id, {})
                                auth_name = FRIENDLY_AUTHORITIES.get(src_id, src_info.get("authority", "Official Portal"))
                                verify_url = src_info.get("verify_url") or src_info.get("landing_page") or "https://sanctionssearch.ofac.treas.gov/"
                                render_full_record_details(src_id, rec_id, rec, h, auth_name, verify_url, key_prefix=f"prof_{prof.get('profile_id')}_{src_id}")
                        with st.expander("Technical details (for IT)", expanded=False):
                            st.markdown(f"- **Profile reference:** `{prof.get('profile_id')}`")
        elif res["sanctions_hits"]:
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

        for af in res.get("address_flags") or []:
            st.info(f"INFORMATION — {af.get('message')} (matched address: {af.get('matched_address')})")

        rr = res.get("risk_rating")
        if rr:
            with st.expander(f"Counterparty risk rating: {rr.get('overall_band')} (Inherent: {rr.get('inherent_band')}, Findings: {rr.get('findings_band')})", expanded=True):
                st.caption(rr.get("notice", "Indicative risk rating for prioritising review; not a clearance."))
                if rr.get("band_changed"):
                    st.warning(f"Risk band changed from {rr.get('previous_band')} to {rr.get('overall_band')}.")
                st.markdown(
                    f"**Overall Band:** {rr.get('overall_band')} | **Inherent:** {rr.get('inherent_band')} ({rr.get('inherent_score')} pts) | "
                    f"**Findings:** {rr.get('findings_band')} ({rr.get('findings_score')} pts) | **Total:** {rr.get('total_score')} pts | "
                    f"**Config:** v{rr.get('config_version')}"
                )
                if rr.get("overrides"):
                    st.warning("Overrides: " + "; ".join(rr["overrides"]))
                pol = rr.get("policy") or {}
                st.caption(f"Review: {pol.get('review', 'Standard')} · Re-screening: {pol.get('rescreening_frequency', '12 months')} · Policy: {pol.get('screening_policy', 'Default')}")
                if rr.get("factors"):
                    st.markdown("**Contributing factors:** " + "; ".join(f"[{f['layer']}] {f['factor']} (+{f['points']}){' (' + f['detail'] + ')' if f.get('detail') else ''}" for f in rr["factors"]))

        # Show Candidates Below Threshold Toggle per list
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
                        b_box = st.container(border=True)
                        with b_box:
                            # Line 1: Chip + Name
                            b_l1, b_l2 = st.columns([1, 6])
                            with b_l1:
                                st.markdown(b_chip, unsafe_allow_html=True)
                            with b_l2:
                                st.markdown(f"**{bc.get('primary_name')}** (Matched: `{bc.get('matched_name')}`)")
                            # Line 2: Details
                            st.caption(
                                f"ID: `{bc.get('source_id')}` | Entity Type: {bc.get('entity_type')} | "
                                f"Prog: {bc.get('program')} | Score: `{bc.get('score', 0.0):.4f}` | "
                                f"Reason: {translate_reason(bc.get('reason'))}"
                            )
                            # Line 3: Verify button
                            l_info = source_dict.get(list_id, {})
                            v_url = l_info.get("verify_url") or "https://sanctionssearch.ofac.treas.gov/"
                            st.link_button(f"Verify {list_id}", v_url)

        # Section B — Aviation
        st.subheader("Section B — Aviation Safety & Export Controls")
        if res["aviation_hits"]:
            for av in res["aviation_hits"]:
                rtype = av.get("result_type", "")
                av_info = source_dict.get("bis_aircraft", {})
                if rtype == "EAR_RESTRICTION":
                    st.markdown(
                        f"<div class='result-card'>"
                        f"  <div class='result-card-line1'>{render_status_chip('EXPORT_CONTROL')} <span class='result-card-name'>Export-control restriction (US EAR)</span></div>"
                        f"  <div class='result-card-line2'><b>Aircraft / Operator:</b> {av.get('details')}<br/><span style='color:#6B7280; font-size:0.8rem;'>Source: BIS Aircraft List (copy dated {av_info.get('publication_date')})</span></div>"
                        f"</div>",
                        unsafe_allow_html=True,
                    )
                    st.link_button("Verify on official BIS document", av_info.get("verify_url", "https://www.bis.gov/"))
                else:
                    eu_av = source_dict.get("eu_air_safety", {})
                    st.markdown(
                        f"<div class='result-card'>"
                        f"  <div class='result-card-line1'>{render_status_chip('SAFETY')} <span class='result-card-name'>Safety flag — not a sanctions finding ({rtype})</span></div>"
                        f"  <div class='result-card-line2'><b>Carrier / Scope:</b> {av.get('details')}<br/><span style='color:#6B7280; font-size:0.8rem;'>Source: EU Air Safety List / FAA IASA (copy dated {eu_av.get('publication_date')})</span></div>"
                        f"</div>",
                        unsafe_allow_html=True,
                    )
                    st.link_button("Verify on official Aviation authority", eu_av.get("verify_url", "https://transport.ec.europa.eu/"))
        else:
            st.markdown(f"{render_status_chip('CLEAR')} No aviation safety bans or export-control restrictions found.", unsafe_allow_html=True)

        # Section C — Country Risk
        st.subheader("Section C — Country Risk (FATF)")
        if res["country_risk_hits"]:
            for cr in res["country_risk_hits"]:
                fatf_info = source_dict.get("fatf_jurisdictions", {})
                _stmt_d = fatf_info.get("statement_date") or fatf_info.get("publication_date") or "2026-10-30"
                _not_d = fatf_info.get("notice_date") or fatf_info.get("publication_date") or "Not stated"
                _cc_note = fatf_info.get("cross_check_note") or ""
                _cc_html = f"<br/><span style='color:#6B7280; font-size:0.8rem;'>Cross-check: {_cc_note}</span>" if _cc_note else ""
                st.markdown(
                    f"<div class='result-card'>"
                    f"  <div class='result-card-line1'>{render_status_chip('POSSIBLE_MATCH_REVIEW')} <span class='result-card-name'>Country risk flag — {cr.get('country')}</span></div>"
                    f"  <div class='result-card-line2'><b>FATF Status:</b> {cr.get('list_type')} — <i>{cr.get('call_to_action')}</i><br/><span style='color:#6B7280; font-size:0.8rem;'>FATF lists (plenary {_stmt_d}), via HM Treasury advisory notice dated {_not_d}</span>{_cc_html}</div>"
                    f"</div>",
                    unsafe_allow_html=True,
                )
                st.link_button("Verify on official FATF website", fatf_info.get("verify_url", "https://www.fatf-gafi.org/"))
        else:
            st.markdown(f"{render_status_chip('CLEAR')} No elevated FATF country risk flags.", unsafe_allow_html=True)

        # Section D — Historical Manual Check Audit Trail (Decision 3)
        history_query = res.get("primary_query") or ""
        past_checks = get_manual_checks_for_entity(history_query) if history_query else []
        if past_checks:
            st.divider()
            with st.expander(f"Prior Manual Verification History ({len(past_checks)} recorded)", expanded=True):

                st.caption("Historical analyst check decisions for this counterparty from screening audit trail:")
                for chk in past_checks:
                    chk_marker = render_status_chip("LIKELY" if "Match" in chk.get("result", "") else "CLEAR")
                    st.markdown(f"{chk_marker} **{chk.get('result')}** on `{chk.get('source')}` by `{chk.get('user')}` at `{chk.get('timestamp')[:16]}`", unsafe_allow_html=True)
                    if chk.get("comment"):
                        st.caption(f"Remarks: _{chk.get('comment')}_")



# =========================================================================
# TAB: OWNERSHIP & CONTROL CHECK
# =========================================================================
with tab_ownership:
    from modules.ownership.ui import render_ownership_tab
    render_ownership_tab()


# =========================================================================
# TAB 2: TEXT SEARCH
# =========================================================================
with tab_raw:
    st.markdown("### Text Search")
    st.info("**Text search** — results are keyword occurrences across official records. Review each record.**")

    raw_engine = RawSearchEngine()
    all_raw_sources = [
        "us_ofac", "us_csl", "uk_csl", "eu_csl", "un_csl",
        "bis_aircraft", "eu_air_safety_list", "faa_iasa",
        "in_mha_first_schedule", "in_mha_fourth_schedule", "in_mha_unlawful_assoc",
        "fatf_jurisdictions"
    ]

    with st.form("raw_search_form"):
        raw_q = st.text_input(
            "Search Query*",
            value=st.query_params.get("raw_query", ""),
            placeholder="e.g. RUS2426, VP-BCD, 41215, Sberbank, or passport number",
            help="Minimum 3 characters (except in 'IDs and numbers only')."
        )

        r_col1, r_col2, r_col3 = st.columns(3)
        with r_col1:
            match_opt = st.selectbox(
                "Match Option",
                ["Contains", "Whole word", "Exact phrase", "Starts with"],
                index=0,
            )
        with r_col2:
            search_fields = st.selectbox(
                "Fields to Search",
                ["All fields", "Names only", "IDs and numbers only"],
                index=0,
            )
        with r_col3:
            fold_accents = st.checkbox("Accent & case folding", value=True)

        # Dropdown menu with checkboxes for sources
        with st.popover("Regulatory Sources to Search ▾", use_container_width=True):
            st.markdown("**Select Sources to Search**")
            st.caption("Toggle checkboxes to include or exclude specific regulatory lists:")
            col_s1, col_s2 = st.columns(2)
            selected_raw_sources = []
            for idx, s in enumerate(all_raw_sources):
                auth = source_dict.get(s, {}).get("authority", s)
                friendly = FRIENDLY_SOURCE_NAMES.get(s, s)
                target_col = col_s1 if (idx % 2 == 0) else col_s2
                with target_col:
                    if st.checkbox(
                        f"{friendly} ({auth})",
                        value=True,
                        key=f"cb_raw_src_{s}",
                    ):
                        selected_raw_sources.append(s)

        if not selected_raw_sources:
            selected_raw_sources = all_raw_sources

        raw_submitted = st.form_submit_button("🔍 Search Records", type="primary")

    if raw_submitted or (st.query_params.get("raw_autorun") == "true" and raw_q.strip()):
        if not raw_q.strip():
            st.error("Please enter a search query.")
        else:
            with st.spinner("Searching records database..."):
                raw_res = raw_engine.search(
                    query=raw_q.strip(),
                    match_option=match_opt,
                    fold_accents_and_case=fold_accents,
                    search_field=search_fields,
                    selected_sources=selected_raw_sources,
                    limit=200,
                )

                if raw_res["status"] == "INVALID_QUERY":
                    st.error(raw_res["message"])
                elif raw_res["status"] == "DB_UNAVAILABLE":
                    st.error(raw_res["message"])
                else:
                    # Generate report and log
                    raw_pdf = None
                    raw_excel = None
                    raw_pdf_err = None
                    with st.spinner("Preparing report…"):
                        try:
                            raw_pdf, raw_excel = generate_raw_reports(
                                query=raw_q.strip(),
                                options={
                                    "match_option": match_opt,
                                    "search_field": search_fields,
                                    "fold_accents": fold_accents,
                                },
                                results=raw_res.get("results", []),
                            )
                        except ReportGenerationError as rge:
                            raw_excel = rge.excel_path
                            raw_pdf_err = {
                                "message": rge.message,
                                "traceback": rge.details,
                                "query": raw_q.strip(),
                            }
                            _logger.error("Text search PDF generation failed: %s", rge.message)
                    raw_rep_name = raw_pdf.name if raw_pdf else (raw_excel.name if raw_excel else "FAILED")
                    log_raw_search(
                        query=raw_q.strip(),
                        options={
                            "match_option": match_opt,
                            "search_field": search_fields,
                            "fold_accents": fold_accents,
                            "sources": selected_raw_sources,
                        },
                        result_count=raw_res.get("total_matches", 0),
                        report_file_name=raw_rep_name,
                    )
                    raw_res["pdf_path"] = str(raw_pdf) if raw_pdf else None
                    raw_res["excel_path"] = str(raw_excel) if raw_excel else None
                    raw_res["pdf_bytes"] = Path(raw_pdf).read_bytes() if (raw_pdf and Path(raw_pdf).is_file()) else None
                    raw_res["excel_bytes"] = Path(raw_excel).read_bytes() if (raw_excel and Path(raw_excel).is_file()) else None
                    raw_res["pdf_error"] = raw_pdf_err
                    raw_res["report_uid"] = str(time.time_ns())
                    st.session_state.raw_search_results = raw_res

    # Render Raw Search Results
    if st.session_state.raw_search_results:
        rr = st.session_state.raw_search_results
        st.markdown("---")
        st.markdown(f"**Query:** `{rr['query']}` | **Matches:** `{rr['total_matches']}` | **Time:** `{rr['execution_time_ms']:.1f}ms`")

        if rr.get("limit_reached"):
            st.warning("**Showing top 200** — more may exist; refine the search.")

        # PDF Error Fallback Banner
        if rr.get("pdf_error"):
            st.error("PDF report generation failed. An Excel report is available below.")
            with st.expander("Copy details for IT", expanded=False):
                err_data = rr["pdf_error"]
                diag_txt = (
                    f"Product: {APP_NAME} {VERSION_LABEL}\n"
                    f"Timestamp: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}\n"
                    f"Query: {err_data.get('query', '')}\n"
                    f"Diagnostic: {err_data.get('message', '')}"
                )
                st.code(diag_txt, language="")

        # Download Report Buttons
        raw_uid = rr.get("report_uid", "raw")
        r_d1, r_d2, _ = st.columns([1, 1, 3])
        with r_d1:
            r_pdf_b = rr.get("pdf_bytes")
            if r_pdf_b is None and rr.get("pdf_path") and os.path.isfile(rr["pdf_path"]):
                r_pdf_b = Path(rr["pdf_path"]).read_bytes()
            if r_pdf_b:
                st.download_button(
                    "Download Text Search PDF",
                    data=r_pdf_b,
                    file_name=Path(rr["pdf_path"]).name if rr.get("pdf_path") else "TextSearch.pdf",
                    mime="application/pdf",
                    key=f"raw_pdf_dl_{raw_uid}",
                    on_click="ignore",
                )
        with r_d2:
            r_xl_b = rr.get("excel_bytes")
            if r_xl_b is None and rr.get("excel_path") and os.path.isfile(rr["excel_path"]):
                r_xl_b = Path(rr["excel_path"]).read_bytes()
            if r_xl_b:
                st.download_button(
                    "Download Text Search Excel",
                    data=r_xl_b,
                    file_name=Path(rr["excel_path"]).name if rr.get("excel_path") else "TextSearch.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key=f"raw_excel_dl_{raw_uid}",
                    on_click="ignore",
                )

        if rr["results"]:
            for idx, item in enumerate(rr["results"]):
                with st.container():
                    r_c1, r_c2, r_c3 = st.columns([2, 3, 2])
                    with r_c1:
                        st.markdown(f"**[{item['source']}]** `{item['record_id']}`")
                        st.markdown(f"**Primary Name:** {item['primary_name']}")
                        st.caption(f"Matched Field: `{item['matched_field']}`")
                    with r_c2:
                        st.markdown(f"**Text Extract:**")
                        st.markdown(f"> {item['text_extract']}", unsafe_allow_html=True)
                        st.caption(f"List Date: {item['list_date']}")
                    with r_c3:
                        st.link_button("Verify on official source", item["verify_url"])
                        if not item["has_record_link"]:
                            if st.button("Copy name", key=f"raw_cp_{idx}_{item['record_id']}"):
                                try:
                                    _clip = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "clip.exe")
                                    subprocess.run([_clip], input=str(item["primary_name"]).encode("utf-16le"), check=True)  # nosec B603
                                except (OSError, subprocess.SubprocessError) as exc:
                                    _logger.debug("Clipboard copy failed: %s", exc)
                                st.toast(f"Copied name: {item['primary_name']}")
                    with st.expander("Show full record", expanded=False):
                        rec = get_record(item["source"], item["record_id"])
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
# TAB 3: MANUAL CHECK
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
        recent_checks = get_manual_checks_for_entity(clean_subj, limit=5)
        if recent_checks:
            with st.expander(f"Recent manual checks for '{clean_subj}' ({len(recent_checks)} recorded)", expanded=False):
                for rc in recent_checks:
                    st.markdown(f"• **{rc['source']}** — Result: `{rc['result']}` | User: `{rc.get('user', '—')}` | Date: `{rc['timestamp'][:19]}` | Note: *{rc['comment']}*")

    official_publishers = [
        {"id": "us_ofac", "name": "US OFAC (SDN & Consolidated Lists)", "authority": "US Treasury, OFAC", "inst": "Enter entity or person name into Name field. Set minimum match threshold. Review aliases, IDs, and date of birth details."},
        {"id": "us_csl", "name": "US Consolidated Screening List (CSL)", "authority": "US ITA (Commerce, State, Treasury)", "inst": "Search across Commerce (BIS), State (ISN/DTC), and Treasury agencies on the consolidated search page."},
        {"id": "uk_csl", "name": "UK Sanctions List (FCDO)", "authority": "UK Foreign, Commonwealth & Development Office", "inst": "Search UK Sanctions service; review non-Latin name spellings, regime, and sanctions imposition reason."},
        {"id": "eu_csl", "name": "EU Sanctions Map & Tracker", "authority": "European Commission", "inst": "Use global search bar. Filter by Persons, Entities, or Regimes. Verify legal acts and asset freeze measures."},
        {"id": "un_csl", "name": "UN Security Council Consolidated List", "authority": "UN Security Council", "inst": "Search consolidated XML/HTML list. Match reference numbers, aliases, and Interpol-UN notices."},
        {"id": "eu_air_safety_list", "name": "EU Air Safety List", "authority": "European Commission / DG MOVE", "inst": "Verify air carriers subject to an operating ban or operational restrictions within the European Union (Annex A & B)."},
        {"id": "faa_iasa", "name": "FAA International Aviation Safety Assessment (IASA)", "authority": "US Federal Aviation Administration", "inst": "Review country aviation oversight category (Category 1 meets ICAO standards; Category 2 does not meet standards)."},
        {"id": "bis_tdo", "name": "US BIS Denial Orders (Temporary Denial Orders)", "authority": "US Bureau of Industry and Security", "inst": "Search Denied Persons List (DPL) and active Temporary Denial Orders for export privilege bans."},
        {"id": "bis_aircraft", "name": "US BIS Aircraft List", "authority": "US Bureau of Industry and Security", "inst": "Verify tail numbers, MSNs, and commercial/private operators subject to EAR export restrictions."},
        {"id": "in_mha_first_schedule", "name": "India MHA 1st Schedule (Terrorist Organisations)", "authority": "Ministry of Home Affairs, Government of India", "inst": "Search First Schedule of the Unlawful Activities (Prevention) Act, 1967 (Banned Terrorist Organisations)."},
        {"id": "in_mha_fourth_schedule", "name": "India MHA 4th Schedule (Individuals)", "authority": "Ministry of Home Affairs, Government of India", "inst": "Search Fourth Schedule of the Unlawful Activities (Prevention) Act, 1967 (Designated Terrorist Individuals)."},
        {"id": "in_mha_unlawful_assoc", "name": "India MHA Section 3 (Unlawful Associations)", "authority": "Ministry of Home Affairs, Government of India", "inst": "Search notifications issued under Section 3 of the Unlawful Activities (Prevention) Act declaring associations unlawful."},
        {"id": "fatf_jurisdictions", "name": "FATF High-Risk & Monitored Jurisdictions", "authority": "Financial Action Task Force (FATF)", "inst": "Check High-Risk Jurisdictions subject to a Call for Action (Black list) and Jurisdictions under Increased Monitoring (Grey list)."},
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
                res_val = st.radio(
                    f"Determination ({sid})",
                    ["Not checked", "No match", "Possible match", "Match"],
                    index=0,
                    key=f"manual_res_{sid}",
                )
            with card_c2:
                notes_val = st.text_area(
                    f"Findings / Notes ({sid})",
                    placeholder="e.g. Verified clean on official portal; no active designations found.",
                    key=f"manual_notes_{sid}",
                    height=80,
                )

            if st.button(f"Save {pub['name']} Check", key=f"save_btn_{sid}"):
                if not clean_subj:
                    st.error("Please enter Subject Name at the top before saving.")
                else:
                    log_manual_check(
                        name=clean_subj,
                        source=sid,
                        result=res_val,
                        comment=notes_val,
                    )
                    saved_item = {
                        "source": sid,
                        "source_name": pub["name"],
                        "authority": pub["authority"],
                        "result": res_val,
                        "comment": notes_val,
                        "verify_url": v_url,
                    }
                    if clean_subj not in st.session_state.manual_checks_saved:
                        st.session_state.manual_checks_saved[clean_subj] = []
                    st.session_state.manual_checks_saved[clean_subj].append(saved_item)
                    st.success(f"Saved {pub['name']} check as '{res_val}' (`mode = manual`)!")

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
                    log_manual_check(
                        name=clean_subj,
                        source=sid,
                        result=val["result"],
                        comment=val["comment"],
                    )
                    checks_to_save.append(val)
                    saved_count += 1

            if clean_subj not in st.session_state.manual_checks_saved:
                st.session_state.manual_checks_saved[clean_subj] = []
            st.session_state.manual_checks_saved[clean_subj].extend(checks_to_save)

            # If screened results exist for the same name, regenerate reports with manual check included
            if st.session_state.last_results and st.session_state.last_results.get("primary_query") == clean_subj:
                res = st.session_state.last_results
                try:
                    pdf_p, excel_p = generate_reports(
                        search_type=res["search_type"],
                        inputs={"name": clean_subj},
                        overall_banner=res["banner_text"],
                        source_statuses=res["source_statuses"],
                        sanctions_hits=res["sanctions_hits"],
                        aviation_hits=res["aviation_hits"],
                        country_risk_hits=res["country_risk_hits"],
                        manual_checks=st.session_state.manual_checks_saved[clean_subj],
                    )
                    res["pdf_path"] = str(pdf_p)
                    res["excel_path"] = str(excel_p)
                    res["pdf_bytes"] = pdf_p.read_bytes() if pdf_p.is_file() else None
                    res["excel_bytes"] = excel_p.read_bytes() if excel_p.is_file() else None
                    res["report_uid"] = str(time.time_ns())
                except ReportGenerationError as rge:
                    res["pdf_path"] = None
                    res["excel_path"] = str(rge.excel_path) if rge.excel_path else None
                    res["pdf_bytes"] = None
                    res["excel_bytes"] = Path(rge.excel_path).read_bytes() if (rge.excel_path and Path(rge.excel_path).is_file()) else None
                    res["report_uid"] = str(time.time_ns())
                    res["pdf_error"] = {
                        "message": str(rge),
                        "inputs": {"name": clean_subj},
                    }
                st.success(f"Saved {saved_count} manual check findings to SQLite audit log and updated session report!")
            else:
                st.success(f"Saved {saved_count} manual check findings to SQLite audit log (`mode = manual`).")


# Footer Disclaimer
st.markdown("---")
st.caption(
    "For authorised use by employees of the organisation for sanctions and export-control screening. Activity is logged. | "
    "Screening aid only. A result here is not a legal determination. "
    "Potential matches must be verified against the official source and escalated under the Sanctions Compliance Policy. "
    "The authors and contributors accept no liability for reliance on this tool."
)
