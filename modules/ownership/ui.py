"""
Streamlit UI Component for Beneficial Ownership & Control (Ownership check tab).
Uses real-life illustrative structures (Sheremetyevo International Airport and
the Mahan Air network) screened live through the offline engine.
"""

from __future__ import annotations

import html
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import streamlit as st

from modules.common.branding import APP_NAME
from modules.common.user_text import (
    friendly_entity_type,
    friendly_source_name,
    friendly_tier,
)
from modules.ownership.engine import UBOEngine
from modules.ownership.examples import (
    EXAMPLE_STRUCTURES,
    build_mahan_air_example,
    build_sheremetyevo_example,
    compute_trust_range_flags,
)
from modules.ownership.importer import (
    get_user_mappings_dir,
    list_available_mappings,
    parse_docx,
    parse_ownership_table,
    parse_ownership_workbook,
)
from modules.ownership.models import (
    Counterparty,
    ControlRelation,
    Holding,
    KeyPerson,
    UBOResult,
)

TEMPLATE_PATH = Path(__file__).resolve().parent.parent.parent / "templates" / "ownership_template.xlsx"


def _apply_structure_to_state(struct: Dict[str, Any]) -> None:
    """Load an example or hit-prefilled structure into Streamlit session state."""
    st.session_state["ubo_counterparty"] = struct["counterparty"]
    st.session_state["ubo_holdings"] = list(struct.get("holdings") or [])
    st.session_state["ubo_control"] = list(struct.get("control_relations") or [])
    st.session_state["ubo_key_persons"] = list(struct.get("key_persons") or [])
    st.session_state["ubo_linked_edges"] = list(struct.get("linked_edges") or [])
    st.session_state["ubo_example_meta"] = {
        "key": struct.get("key", ""),
        "title": struct.get("title", ""),
        "label": struct.get("label", ""),
        "source": struct.get("source", ""),
        "as_of": struct.get("as_of", ""),
        "trust_disclosure": struct.get("trust_disclosure"),
        "secondary_reporting_nodes": list(struct.get("secondary_reporting_nodes") or []),
        "supports_what_if": bool(struct.get("supports_what_if", False)),
        "what_if_target": struct.get("what_if_target", ""),
        "what_if_holder": struct.get("what_if_holder", ""),
        "what_if_pct": struct.get("what_if_pct", 50.0),
    }
    st.session_state.pop("ubo_last_result", None)
    st.session_state.pop("ubo_linked_screen_results", None)
    st.session_state.pop("ubo_evidence_pack", None)


def _clear_ownership_state() -> None:
    """Clear all loaded ownership data and results from session state."""
    st.session_state["ubo_counterparty"] = Counterparty(name="")
    st.session_state["ubo_holdings"] = []
    st.session_state["ubo_control"] = []
    st.session_state["ubo_key_persons"] = []
    st.session_state["ubo_linked_edges"] = []
    st.session_state.pop("ubo_example_meta", None)
    st.session_state.pop("ubo_last_result", None)
    st.session_state.pop("ubo_linked_screen_results", None)
    st.session_state.pop("ubo_evidence_pack", None)


def _screen_extra_parties(engine: UBOEngine, meta: Dict[str, Any], linked_edges: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Screen linked parties and trust beneficiaries through the live offline engine."""
    from modules.screening.tiering import screen_query_all_lists

    to_screen: List[tuple[str, str]] = []
    for edge in linked_edges:
        for side in ("from", "to"):
            nm = str(edge.get(side) or "").strip()
            et = str(edge.get("entity_type") or "company")
            if nm and all(x[0].lower() != nm.lower() for x in to_screen):
                to_screen.append((nm, et))

    td = meta.get("trust_disclosure")
    if isinstance(td, dict):
        for ben in td.get("beneficiaries") or []:
            nm = str(ben.get("name") or "").strip()
            if nm and all(x[0].lower() != nm.lower() for x in to_screen):
                to_screen.append((nm, "person"))

    results: Dict[str, Dict[str, Any]] = {}
    for nm, et in to_screen:
        try:
            raw = screen_query_all_lists(query=nm, query_type=et)
            per_src: Dict[str, Dict[str, Any]] = {}
            for src in ("us_ofac", "us_csl", "uk_csl", "eu_csl", "un_csl"):
                bh = (raw.get(src) or {}).get("best_hit") or {}
                per_src[src] = {
                    "tier": bh.get("tier") or "NO_MATCH",
                    "source_id": bh.get("source_id") or "",
                    "primary_name": bh.get("primary_name") or bh.get("matched_name") or "",
                }
            results[nm] = per_src
        except Exception:
            results[nm] = {}
    return results


def _dot_escape(text: str) -> str:
    return str(text or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _build_dot_tree(
    last_res: UBOResult,
    linked_edges: List[Dict[str, Any]],
    linked_results: Dict[str, Dict[str, Any]],
    secondary_nodes: List[str],
) -> str:
    """Build Graphviz DOT diagram showing ownership, control, and linked edges clearly."""
    sec_lower = {s.lower() for s in (secondary_nodes or [])}
    node_ids: Dict[str, str] = {}

    def nid(name: str) -> str:
        key = name.strip().lower()
        if key not in node_ids:
            node_ids[key] = f"n_{len(node_ids)}"
        return node_ids[key]

    dot_lines = [
        "digraph OwnershipTree {",
        "  rankdir=TB;",
        '  graph [splines=ortho, nodesep=0.55, ranksep=0.75];',
        '  node [shape=box, style="rounded,filled", fontname="Segoe UI", fontsize=10, margin="0.14,0.08"];',
        '  edge [fontname="Segoe UI", fontsize=9];',
    ]

    # Target counterparty node
    t_id = nid(last_res.target_name)
    dot_lines.append(
        f'  {t_id} [label="{_dot_escape(last_res.target_name)}\\n(Counterparty)", '
        f'fillcolor="#E3F2FD", color="#1565C0", penwidth=2];'
    )

    seen_nodes = {t_id}
    for h in last_res.holdings:
        sh_id = nid(h.shareholder_name)
        ent_id = nid(h.entity_name)
        eff = last_res.effective_holdings.get(h.shareholder_name, h.share_pct)
        if h.is_blocked:
            color, border, status_txt = "#FFCDD2", "#C62828", "Listed party match"
        elif h.screening_hit and h.screening_hit.get("tier") in ("POSSIBLE_MATCH_REVIEW", "POSSIBLE_MATCH"):
            color, border, status_txt = "#FFE0B2", "#EF6C00", "Possible match — please review"
        else:
            color, border, status_txt = "#E8F5E9", "#2E7D32", "No match found"

        if sh_id not in seen_nodes:
            sec_tag = "\\n(Secondary reporting)" if h.shareholder_name.lower() in sec_lower else ""
            lbl = (
                f"{_dot_escape(h.shareholder_name)}{sec_tag}\\n"
                f"{status_txt}\\nDirect: {h.share_pct:.2f}% | Effective: {eff:.2f}%"
            )
            dot_lines.append(f'  {sh_id} [label="{lbl}", fillcolor="{color}", color="{border}"];')
            seen_nodes.add(sh_id)

        edge_lbl = f"owns {h.share_pct:.2f}%"
        edge_style = "dashed" if h.holding_type == "trust" else "solid"
        dot_lines.append(f'  {sh_id} -> {ent_id} [label="{_dot_escape(edge_lbl)}", style="{edge_style}", color="#334155"];')

    for cr in last_res.control_relations:
        c_id = nid(cr.controller_name)
        tgt_id = nid(cr.target_name)
        if c_id not in seen_nodes:
            dot_lines.append(f'  {c_id} [label="{_dot_escape(cr.controller_name)}", fillcolor="#F1F5F9", color="#475569"];')
            seen_nodes.add(c_id)
        if tgt_id not in seen_nodes:
            dot_lines.append(f'  {tgt_id} [label="{_dot_escape(cr.target_name)}", fillcolor="#F1F5F9", color="#475569"];')
            seen_nodes.add(tgt_id)
        dot_lines.append(
            f'  {c_id} -> {tgt_id} [label="controls", style="dotted", color="#6D28D9"];'
        )

    for le in linked_edges:
        fr = str(le.get("from") or "").strip()
        to = str(le.get("to") or "").strip()
        if not fr or not to:
            continue
        f_id = nid(fr)
        to_id = nid(to)
        if f_id not in seen_nodes:
            res_map = linked_results.get(fr, {})
            tiers = [v.get("tier") for v in res_map.values() if isinstance(v, dict)]
            if "POTENTIAL_MATCH" in tiers:
                color, border, status_txt = "#FFCDD2", "#C62828", "Listed party match"
            elif any(t in ("POSSIBLE_MATCH_REVIEW", "POSSIBLE_MATCH") for t in tiers):
                color, border, status_txt = "#FFE0B2", "#EF6C00", "Possible match — please review"
            else:
                color, border, status_txt = "#F8FAFC", "#64748B", "Not flagged"
            dot_lines.append(
                f'  {f_id} [label="{_dot_escape(fr)}\\n{status_txt}", fillcolor="{color}", color="{border}"];'
            )
            seen_nodes.add(f_id)
        if to_id not in seen_nodes:
            dot_lines.append(f'  {to_id} [label="{_dot_escape(to)}", fillcolor="#F8FAFC", color="#64748B"];')
            seen_nodes.add(to_id)
        lbl = str(le.get("label") or "linked to")
        dot_lines.append(
            f'  {f_id} -> {to_id} [label="{_dot_escape(lbl)}", style="dashed", color="#0369A1"];'
        )

    dot_lines.append("}")
    return "\n".join(dot_lines)


def _format_holding_type(ht: str) -> str:
    mapping = {
        "direct": "Direct ownership",
        "indirect": "Indirect ownership",
        "nominee": "Nominee holding",
        "trust": "Trust holding",
        "bearer": "Bearer holding",
    }
    return mapping.get(str(ht or "").lower(), "Ownership")


def _format_verification(vl: str) -> str:
    mapping = {
        "official_registry": "Official record",
        "audited_financials": "Audited accounts",
        "corporate_certificate": "Company certificate",
        "self_declared": "Self-declared",
        "secondary_reporting": "Secondary reporting",
        "unverified": "Unverified",
    }
    return mapping.get(str(vl or "").lower(), "Unverified")


def render_ownership_tab() -> None:
    """Render the Ownership Check tab in plain business language."""
    st.markdown("### Ownership & Control Check")
    st.caption(
        "Checks who owns or controls a counterparty against US, EU, UK, UN and India rules, "
        "plus the company's 20% review threshold. All checks stay on this computer. "
        "[View Privacy Notice](docs/PRIVACY_NOTICE.md)"
    )

    if not st.session_state.get("ownership_privacy_acknowledged"):
        st.info("### Privacy Notice & Authorisation for Ownership Data")
        st.markdown(
            "Checking company shareholdings and key people involves personal information. "
            "Please review the [Privacy Notice](docs/PRIVACY_NOTICE.md) before uploading or checking a structure.\n\n"
            "- Company records and shareholder names stay on this computer.\n"
            "- Nothing is sent outside your device during this check.\n"
            "- Checks are recorded in your local audit log."
        )
        c_ack1, c_ack2 = st.columns([2, 1])
        with c_ack1:
            agreed = st.checkbox(
                "I confirm authorised compliance use and have reviewed the Privacy Notice",
                key="ubo_privacy_ack_box",
            )
        with c_ack2:
            if st.button("Proceed to Ownership Check", type="primary", disabled=not agreed):
                st.session_state["ownership_privacy_acknowledged"] = True
                st.rerun()
        return

    # Top action bar: Example structures selector + Load + Clear + Template download
    c_sel, c_load, c_clear, c_tpl = st.columns([2.6, 1.0, 0.8, 1.6])
    example_options = list(EXAMPLE_STRUCTURES.keys())
    with c_sel:
        selected_key = st.selectbox(
            "Example structures",
            options=example_options,
            format_func=lambda k: EXAMPLE_STRUCTURES[k]["title"],
            key="ubo_example_selector",
            label_visibility="collapsed",
        )
    with c_load:
        if st.button("Load example", use_container_width=True, key="btn_load_example"):
            if selected_key == "sheremetyevo":
                _apply_structure_to_state(build_sheremetyevo_example(include_domodedovo=False))
            else:
                _apply_structure_to_state(build_mahan_air_example(tang_xin_pct=50.0))
            st.rerun()
    with c_clear:
        if st.button("Clear", use_container_width=True, key="btn_clear_ownership"):
            _clear_ownership_state()
            st.rerun()
    with c_tpl:
        if TEMPLATE_PATH.exists():
            with open(TEMPLATE_PATH, "rb") as tf:
                st.download_button(
                    "Download Excel Template",
                    data=tf.read(),
                    file_name=f"{APP_NAME} ownership template.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    use_container_width=True,
                    key="dl_ubo_template",
                    on_click="ignore",
                )

    meta: Dict[str, Any] = st.session_state.get("ubo_example_meta") or {}
    if meta.get("label"):
        st.info(meta["label"])

    # Optional Domodedovo toggle for Sheremetyevo
    if meta.get("key") == "sheremetyevo":
        include_domo = st.checkbox(
            "Include optional note: Domodedovo Airport (reported acquired 100% in January 2026, Reuters, 7 Aug 2026)",
            value=bool(st.session_state.get("ubo_include_domodedovo", False)),
            key="ubo_include_domodedovo",
        )
        current_edges = st.session_state.get("ubo_linked_edges") or []
        has_domo = any("domodedovo" in str(e.get("to") or "").lower() for e in current_edges)
        if include_domo != has_domo:
            _apply_structure_to_state(build_sheremetyevo_example(include_domodedovo=include_domo))
            st.rerun()

    st.divider()

    # Counterparty details
    cp_curr: Counterparty = st.session_state.get("ubo_counterparty", Counterparty(name=""))
    c_cp1, c_cp2, c_cp3 = st.columns([2, 1, 1])
    with c_cp1:
        target_name = st.text_input(
            "Counterparty name",
            value=cp_curr.name,
            placeholder="Enter a company name or load an example above",
        )
    with c_cp2:
        target_jur = st.text_input("Country", value=cp_curr.jurisdiction, placeholder="e.g. India")
    with c_cp3:
        target_reg = st.text_input("Registration or tax ID", value=cp_curr.registration_number, placeholder="Optional")

    cp_curr.name = target_name
    cp_curr.jurisdiction = target_jur
    cp_curr.registration_number = target_reg
    st.session_state["ubo_counterparty"] = cp_curr

    # Optional explicit online fetch from public ownership registries — saved to local offline cache
    with st.expander("Registry sources & offline cache (GLEIF, Open Ownership, MCA, SEC EDGAR, SEBI)", expanded=False):
        st.caption(
            "Screening never sends queries automatically. Use the buttons below only when you want to fetch "
            "public registry data for the current counterparty and save it on this computer for offline reuse."
        )
        from modules.registries.local_cache import (
            fetch_gleif_record_to_cache,
            fetch_mca_from_datagov,
            fetch_sec_edgar_to_cache,
            get_ownership_sources_status,
        )
        reg_status = get_ownership_sources_status()
        if reg_status:
            st.dataframe(
                [
                    {
                        "Registry": r["name"],
                        "Local cache": r["status"],
                        "How it updates": r["fetch_mode"],
                        "Official link": r["landing_page"],
                    }
                    for r in reg_status
                ],
                use_container_width=True,
                hide_index=True,
            )
        if target_name.strip():
            fb1, fb2, fb3 = st.columns(3)
            with fb1:
                if st.button("Fetch parents from GLEIF", key="btn_fetch_gleif_online", use_container_width=True):
                    with st.spinner("Checking public GLEIF registry and saving offline…"):
                        gf_res = fetch_gleif_record_to_cache(target_name.strip())
                        if not gf_res.get("ok"):
                            st.warning(gf_res.get("error") or "Could not reach GLEIF right now.")
                        else:
                            new_edges = gf_res.get("edges") or []
                            if new_edges:
                                existing = list(st.session_state.get("ubo_linked_edges") or [])
                                seen_from = {str(e.get("from") or "").lower() for e in existing}
                                for ne in new_edges:
                                    if str(ne.get("from") or "").lower() not in seen_from:
                                        existing.append(ne)
                                        seen_from.add(str(ne.get("from") or "").lower())
                                st.session_state["ubo_linked_edges"] = existing
                            st.info(gf_res.get("message") or "GLEIF check complete.")
            with fb2:
                if st.button("Fetch from SEC EDGAR", key="btn_fetch_sec_online", use_container_width=True):
                    with st.spinner("Checking US SEC EDGAR and saving offline…"):
                        sec_res = fetch_sec_edgar_to_cache(target_name.strip())
                        if not sec_res.get("ok"):
                            st.warning(sec_res.get("error") or "Could not reach SEC EDGAR right now.")
                        else:
                            st.info(sec_res.get("message") or "SEC EDGAR check complete.")
            with fb3:
                if st.button("Check MCA (data.gov.in)", key="btn_fetch_mca_online", use_container_width=True):
                    with st.spinner("Checking India MCA on data.gov.in…"):
                        mca_res = fetch_mca_from_datagov(target_name.strip())
                        if not mca_res.get("ok"):
                            st.warning(mca_res.get("error") or "Could not reach data.gov.in right now.")
                        else:
                            st.info(mca_res.get("message") or "MCA check complete.")

    # Input method tabs
    in_tab_upload, in_tab_word, in_tab_mappings = st.tabs(
        ["Upload spreadsheet", "Import Word document", "Saved import layouts"]
    )

    with in_tab_upload:
        uploaded_file = st.file_uploader(
            "Upload ownership spreadsheet (.xlsx)",
            type=["xlsx", "csv"],
            key="ubo_file_uploader",
        )
        if uploaded_file is not None:
            fn = uploaded_file.name.lower()
            if fn.endswith(".xlsx") or fn.endswith(".xlsm"):
                cp_parsed, h_parsed, cr_parsed, kp_parsed, preview_issues = parse_ownership_workbook(
                    uploaded_file.getvalue(),
                    filename=uploaded_file.name,
                )
                if cp_parsed.name and cp_parsed.name != "Unknown Target":
                    st.session_state["ubo_counterparty"] = cp_parsed
                if h_parsed:
                    st.session_state["ubo_holdings"] = h_parsed
                if cr_parsed:
                    st.session_state["ubo_control"] = cr_parsed
                if kp_parsed:
                    st.session_state["ubo_key_persons"] = kp_parsed

                if preview_issues:
                    st.markdown("##### Please review these items in your spreadsheet")
                    st.dataframe(preview_issues, use_container_width=True, hide_index=True)
                else:
                    st.success(
                        f"Spreadsheet loaded: {len(h_parsed)} shareholdings, "
                        f"{len(cr_parsed)} control links, {len(kp_parsed)} key people."
                    )
            else:
                nodes, warnings = parse_ownership_table(uploaded_file.getvalue(), filename=uploaded_file.name)
                for w in warnings:
                    st.warning(w)
                if nodes:
                    h_list = [
                        Holding(
                            shareholder_name=n.name,
                            entity_name=n.parent_name or target_name,
                            share_pct=n.ownership_pct,
                            entity_type=n.entity_type,
                            country=n.country,
                            notes=n.notes,
                        )
                        for n in nodes
                    ]
                    st.session_state["ubo_holdings"] = h_list
                    st.success(f"Loaded {len(nodes)} rows from the file.")

    with in_tab_word:
        docx_file = st.file_uploader(
            "Upload Word document with an ownership table (.docx)",
            type=["docx"],
            key="ubo_docx_uploader",
        )
        if docx_file is not None:
            cp_d, h_d, cr_d, kp_d, docx_issues = parse_docx(docx_file.getvalue())
            if docx_issues:
                st.dataframe(docx_issues, use_container_width=True)
            if h_d:
                st.session_state["ubo_holdings"] = h_d
                st.success(f"Loaded {len(h_d)} ownership rows from the Word document.")

    with in_tab_mappings:
        st.markdown("##### Available import layouts")
        mappings = list_available_mappings()
        if mappings:
            m_display = []
            for m in mappings:
                m_display.append({
                    "Layout name": m["name"],
                    "Version": m["version"],
                    "Source": "Built-in" if m["is_builtin"] else "Custom folder",
                })
            st.dataframe(m_display, use_container_width=True, hide_index=True)
        with st.expander("Technical details (for IT)", expanded=False):
            st.caption(f"Custom layouts folder: `{get_user_mappings_dir()}`")

    # What-if control for Mahan Air example (Tang Xin 50% -> 49.9%)
    holdings_curr: List[Holding] = st.session_state.get("ubo_holdings", [])
    linked_edges: List[Dict[str, Any]] = st.session_state.get("ubo_linked_edges", [])

    if meta.get("supports_what_if") and meta.get("what_if_holder"):
        st.markdown("#### What-if check: Change % stake")
        st.caption(
            f"Adjust **{meta['what_if_holder']}**'s stake in **{meta['what_if_target']}** and re-run "
            "to see how the ownership threshold changes the outcome."
        )
        w_col1, w_col2, w_col3 = st.columns([2, 1, 1])
        cur_pct = float(meta.get("what_if_pct", 50.0))
        with w_col1:
            new_pct = st.number_input(
                f"{meta['what_if_holder']} stake in {meta['what_if_target']} (%)",
                min_value=0.0,
                max_value=100.0,
                value=cur_pct,
                step=0.1,
                format="%.1f",
                key="ubo_what_if_pct_input",
            )
        with w_col2:
            if st.button("Set to 50.0% and re-run", use_container_width=True, key="btn_whatif_50"):
                new_pct = 50.0
                for h in holdings_curr:
                    if h.shareholder_name.lower() == meta["what_if_holder"].lower() and h.entity_name.lower() == meta["what_if_target"].lower():
                        h.share_pct = 50.0
                meta["what_if_pct"] = 50.0
                st.session_state["ubo_example_meta"] = meta
                st.session_state["ubo_holdings"] = holdings_curr
                st.session_state["ubo_force_rerun"] = True
                st.rerun()
        with w_col3:
            if st.button("Set to 49.9% and re-run", use_container_width=True, key="btn_whatif_499"):
                new_pct = 49.9
                for h in holdings_curr:
                    if h.shareholder_name.lower() == meta["what_if_holder"].lower() and h.entity_name.lower() == meta["what_if_target"].lower():
                        h.share_pct = 49.9
                meta["what_if_pct"] = 49.9
                st.session_state["ubo_example_meta"] = meta
                st.session_state["ubo_holdings"] = holdings_curr
                st.session_state["ubo_force_rerun"] = True
                st.rerun()
        if abs(new_pct - cur_pct) > 0.001:
            for h in holdings_curr:
                if h.shareholder_name.lower() == meta["what_if_holder"].lower() and h.entity_name.lower() == meta["what_if_target"].lower():
                    h.share_pct = float(new_pct)
            meta["what_if_pct"] = float(new_pct)
            st.session_state["ubo_example_meta"] = meta
            st.session_state["ubo_holdings"] = holdings_curr

    # Loaded holdings summary
    if holdings_curr:
        with st.expander(f"Loaded shareholdings ({len(holdings_curr)} links)", expanded=False):
            disp_data = []
            for h in holdings_curr:
                disp_data.append({
                    "Owner": h.shareholder_name,
                    "Owned company": h.entity_name,
                    "Stake": f"{h.share_pct:.2f}%",
                    "Relationship": _format_holding_type(h.holding_type),
                    "Source quality": _format_verification(h.verification_level),
                })
            st.dataframe(disp_data, use_container_width=True, hide_index=True)

    # Linked parties summary (association edges, not ownership)
    if linked_edges:
        with st.expander(f"Linked parties ({len(linked_edges)} association links — not ownership)", expanded=False):
            link_rows = []
            for le in linked_edges:
                link_rows.append({
                    "Party": le.get("from", ""),
                    "Linked to": le.get("to", ""),
                    "Relationship": le.get("label", "Linked"),
                    "Source": le.get("source_quality", "Public information"),
                    "Identifiers": le.get("identifiers", "—"),
                })
            st.dataframe(link_rows, use_container_width=True, hide_index=True)

    st.markdown("<br>", unsafe_allow_html=True)
    force_rerun = bool(st.session_state.pop("ubo_force_rerun", False))
    btn_screen = st.button("Check ownership structure", type="primary", use_container_width=True)

    if btn_screen or force_rerun:
        if not target_name.strip():
            st.error("Please enter a counterparty name before running the check.")
            return
        if not holdings_curr and not linked_edges:
            if meta.get("key") == "from_hit":
                st.info(
                    f"No shareholding percentages or offline registry parents (GLEIF, MCA, or Open Ownership) are loaded locally for **{target_name}**. "
                    "Click **Load example** above, or upload a spreadsheet / Word table to run the check."
                )
            else:
                st.error("Please load an example or add at least one shareholding link.")
            return

        with st.spinner("Screening every party and applying ownership rules…"):
            engine = UBOEngine()
            if holdings_curr:
                result = engine.evaluate_structure(
                    counterparty=st.session_state["ubo_counterparty"],
                    holdings=holdings_curr,
                    control_relations=st.session_state.get("ubo_control", []),
                    key_persons=st.session_state.get("ubo_key_persons", []),
                    auto_screen=True,
                )
            else:
                result = engine.evaluate_structure(
                    counterparty=st.session_state["ubo_counterparty"],
                    holdings=[],
                    control_relations=[],
                    key_persons=[],
                    auto_screen=True,
                )
            st.session_state["ubo_last_result"] = result
            st.session_state["ubo_linked_screen_results"] = _screen_extra_parties(engine, meta, linked_edges)

    # Display results if available
    last_res: Optional[UBOResult] = st.session_state.get("ubo_last_result")
    linked_results: Dict[str, Dict[str, Any]] = st.session_state.get("ubo_linked_screen_results") or {}

    if last_res:
        st.markdown("---")
        st.markdown(f"### Ownership Check Findings: **{last_res.target_name}**")
        if meta.get("label"):
            st.caption(meta["label"])

        # Ownership hierarchy tree
        with st.expander("Ownership and association diagram", expanded=True):
            try:
                dot_src = _build_dot_tree(
                    last_res,
                    linked_edges,
                    linked_results,
                    meta.get("secondary_reporting_nodes") or [],
                )
                st.graphviz_chart(dot_src, use_container_width=True)
                st.caption(
                    "Solid arrows show ownership. Dashed arrows show trust holdings or association links (not ownership). "
                    "Dotted arrows show control roles."
                )
            except Exception:
                st.info("The ownership diagram could not be displayed on this screen. See the summary table below.")

        # What-if focused verdict for Shanghai Elite (Mahan Air example)
        if meta.get("supports_what_if") and meta.get("what_if_target") and meta.get("what_if_holder"):
            sub_target = meta["what_if_target"]
            holder = meta["what_if_holder"]
            pct_val = float(meta.get("what_if_pct", 50.0))
            sub_engine = UBOEngine()
            sub_holdings = [
                h for h in last_res.holdings
                if h.entity_name.lower() == sub_target.lower()
            ]
            if sub_holdings:
                sub_res = sub_engine.evaluate_structure(
                    counterparty=Counterparty(name=sub_target, jurisdiction="China"),
                    holdings=sub_holdings,
                    auto_screen=True,
                )
                st.markdown(f"#### What-if result for **{sub_target}** ({holder} at **{pct_val:.1f}%**)")
                wc1, wc2, wc3 = st.columns(3)
                with wc1:
                    if sub_res.ofac_blocked:
                        st.error(f"**US rules:** Ownership threshold met ({sub_res.ofac_aggregate_pct:.1f}% — 50% or more)")
                    else:
                        st.success(f"**US rules:** Below 50% threshold ({sub_res.ofac_aggregate_pct:.1f}%)")
                with wc2:
                    if sub_res.eu_blocked:
                        st.error("**EU rules:** Ownership threshold met (50% or more)")
                    else:
                        st.success("**EU rules:** Below 50% threshold based on disclosed data")
                with wc3:
                    if sub_res.uk_blocked:
                        st.error("**UK rules:** Ownership threshold met (more than 50%)")
                    else:
                        st.success("**UK rules:** Below more-than-50% threshold based on disclosed data")

        # 4 Regime Verdict Cards (plain language)
        st.markdown("#### Outcome by sanctions regime")
        v_col1, v_col2, v_col3, v_col4 = st.columns(4)

        with v_col1:
            st.markdown("**US Treasury rules (50% rule)**")
            if last_res.ofac_blocked:
                st.error(
                    f"Ownership threshold met ({last_res.ofac_aggregate_pct:.1f}%)\n\n"
                    "Under US rules this counterparty would be treated as owned by a listed party (50% or more)."
                )
            else:
                st.success(
                    f"Below threshold ({last_res.ofac_aggregate_pct:.1f}%)\n\n"
                    "Based on disclosed, confirmed matches, the US 50% threshold is not met."
                )

        with v_col2:
            st.markdown("**EU rules (50% or control)**")
            if last_res.eu_blocked:
                st.error(
                    "Ownership or control threshold met\n\n"
                    "Under EU rules this counterparty would be treated as owned by a listed party."
                )
            else:
                st.success(
                    "Below threshold\n\n"
                    "Based on disclosed, confirmed matches, the EU 50% ownership threshold is not met."
                )

        with v_col3:
            st.markdown("**UK rules (more than 50%)**")
            if last_res.uk_blocked:
                st.error(
                    "Ownership or control threshold met\n\n"
                    "Under UK rules this counterparty would be treated as owned by a listed party: more than 50% at every link."
                )
            else:
                st.success(
                    "Below threshold\n\n"
                    "Based on disclosed, confirmed matches, the UK more-than-50% threshold is not met."
                )

        with v_col4:
            st.markdown("**UN & India MHA lists**")
            if last_res.un_mha_flags:
                st.error(f"Alert: {len(last_res.un_mha_flags)} listed party found")
            else:
                st.success("No match found on UN or India MHA lists")

        # Trust undisclosed-share range panel (Example A)
        td = meta.get("trust_disclosure")
        if isinstance(td, dict):
            st.markdown("#### Trust with undisclosed beneficiary split")
            st.warning(
                f"**{td['trust_name']}** holds **{td['holding_in_parent_pct']:.2f}%** of {td['parent_name']} "
                f"(an effective **{td['effective_trust_pct']:.2f}%** of {last_res.target_name}). "
                "The split between the named family beneficiaries is **not disclosed**. "
                "Each beneficiary could hold anywhere from **0%** up to the full trust share."
            )
            trust_rows = compute_trust_range_flags(td, linked_results)
            if trust_rows:
                disp_tr = []
                for tr in trust_rows:
                    disp_tr.append({
                        "Named beneficiary": tr["beneficiary"],
                        "Possible share in holding": tr["range_in_parent"],
                        "Possible effective share": tr["range_effective"],
                        "US": tr["flags"]["US"],
                        "EU": tr["flags"]["EU"],
                        "UK": tr["flags"]["UK"],
                    })
                st.dataframe(disp_tr, use_container_width=True, hide_index=True)

        # Undisclosed ownership notice
        if last_res.undisclosed_ownership_pct > 0.0:
            st.warning(
                f"Undisclosed ownership: **{last_res.undisclosed_ownership_pct:.1f}%** is not accounted for. "
                + ("The outcome could change once the remaining owners are known." if last_res.depends_on_undisclosed else "")
            )

        # Diligence triggers (plain language)
        if last_res.diligence_triggers or last_res.india_bo_markers:
            st.markdown("#### Review thresholds")
            c_tr1, c_tr2 = st.columns(2)
            with c_tr1:
                st.markdown("**Company 20% review threshold**")
                if last_res.diligence_triggers:
                    for dt in last_res.diligence_triggers:
                        note = " — identity details needed" if dt.get("kyc_incomplete") else " — review required"
                        st.markdown(f"- **{dt['name']}**: direct {dt['direct_pct']}%, effective {dt['effective_pct']}%{note}")
                else:
                    st.caption("No parties meet or exceed 20%.")
            with c_tr2:
                st.markdown("**Indian 10% beneficial-owner marker**")
                if last_res.india_bo_markers:
                    for bm in last_res.india_bo_markers:
                        st.markdown(f"- **{bm['name']}**: effective {bm['effective_pct']}% (for information)")
                else:
                    st.caption("No parties meet or exceed 10%.")

        # Summary table in plain language
        st.markdown("#### Summary of every party in this structure")
        sec_lower = {s.lower() for s in (meta.get("secondary_reporting_nodes") or [])}
        summary_rows = []
        for s in last_res.look_through_summary:
            if s["is_blocked"]:
                status_badge = "Likely match"
            else:
                status_badge = "No match found"
            raw_src = s.get("blocked_source") or ""
            if raw_src:
                friendly_lists = ", ".join(
                    friendly_source_name(x.strip(), short=True)
                    for x in raw_src.split(";")
                    if x.strip()
                )
            else:
                friendly_lists = "None"
            notes_lbl = "Secondary reporting" if s["name"].lower() in sec_lower else _format_verification(s.get("verification_level", "self_declared"))
            summary_rows.append({
                "Party": s["name"],
                "Type": friendly_entity_type(s["type"]),
                "Country": s["country"] or "Not stated",
                "Direct stake": f"{s['direct_pct']:.2f}%",
                "Effective stake": f"{s['effective_look_through_pct']:.2f}%",
                "Source quality": notes_lbl,
                "Screening result": status_badge,
                "Lists matched": friendly_lists,
            })
        st.dataframe(summary_rows, use_container_width=True, hide_index=True)

        # Linked parties screening results table
        if linked_edges:
            st.markdown("#### Linked parties (association only — not counted as ownership)")
            lp_rows = []
            for le in linked_edges:
                party = str(le.get("from") or "")
                res_map = linked_results.get(party, {})
                matched_lists = []
                for src, d in res_map.items():
                    if isinstance(d, dict) and d.get("tier") in ("POTENTIAL_MATCH", "POSSIBLE_MATCH_REVIEW", "POSSIBLE_MATCH"):
                        rid = d.get("source_id") or ""
                        matched_lists.append(f"{friendly_source_name(src, short=True)}: {friendly_tier(d.get('tier'))}" + (f" (ref {rid})" if rid else ""))
                lp_rows.append({
                    "Party": party,
                    "Relationship": le.get("label", "Linked"),
                    "Source quality": le.get("source_quality", "Public information"),
                    "Identifiers": le.get("identifiers", "—"),
                    "Screening result": "; ".join(matched_lists) if matched_lists else "No match found",
                })
            st.dataframe(lp_rows, use_container_width=True, hide_index=True)

        # Collapsed Technical details (for IT)
        with st.expander("Technical details (for IT)", expanded=False):
            st.markdown(f"- Evaluation time: `{last_res.execution_time_ms:.1f} ms`")
            if last_res.ofac_path_traces:
                st.markdown("**Calculation trace (US):**")
                for tr in last_res.ofac_path_traces:
                    st.markdown(f"- {tr}")
            if last_res.eu_reasons:
                st.markdown("**Calculation trace (EU):**")
                for er in last_res.eu_reasons:
                    st.markdown(f"- {er}")
            if last_res.uk_verdict.get("notes"):
                st.markdown("**UK boundary notes:**")
                for un in last_res.uk_verdict.get("notes", []):
                    st.markdown(f"- {un}")
            if linked_results:
                st.markdown("**Per-party list results:**")
                for nm, mp in linked_results.items():
                    bits = []
                    for src, d in mp.items():
                        if isinstance(d, dict) and d.get("tier") not in (None, "NO_MATCH"):
                            bits.append(f"{src}: {d.get('tier')} ({d.get('source_id') or 'no id'})")
                    st.markdown(f"- {nm}: {', '.join(bits) if bits else 'NO_MATCH'}")

        st.caption(f"Prepared by **{last_res.prepared_by}** at **{last_res.prepared_at}**")

        # Export evidence pack
        if st.button("Download report (PDF and Excel)", use_container_width=True):
            from datetime import datetime as _dt, timezone as _tz
            from modules.reporting.generator import ReportGenerationError

            with st.spinner("Preparing report…"):
                try:
                    p_pdf, p_xlsx = UBOEngine().generate_ubo_evidence_pack(last_res)
                    st.session_state["ubo_evidence_pack"] = {
                        "pdf_path": str(p_pdf),
                        "excel_path": str(p_xlsx),
                        "pdf_bytes": p_pdf.read_bytes() if p_pdf.is_file() else None,
                        "excel_bytes": p_xlsx.read_bytes() if p_xlsx.is_file() else None,
                        "pdf_error": None,
                        "uid": str(time.time_ns()),
                    }
                except ReportGenerationError as rge:
                    xl_p = rge.excel_path
                    st.session_state["ubo_evidence_pack"] = {
                        "pdf_path": None,
                        "excel_path": str(xl_p) if xl_p else None,
                        "pdf_bytes": None,
                        "excel_bytes": Path(xl_p).read_bytes() if (xl_p and Path(xl_p).is_file()) else None,
                        "pdf_error": {
                            "message": rge.message,
                            "target": getattr(last_res, "target_name", ""),
                            "timestamp": _dt.now(_tz.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
                        },
                        "uid": str(time.time_ns()),
                    }

        ubo_pack = st.session_state.get("ubo_evidence_pack")
        if ubo_pack:
            if ubo_pack.get("pdf_error"):
                st.error("We could not create the PDF copy right now. You can still download the Excel copy below.")
                with st.expander("Copy details for support", expanded=False):
                    pe = ubo_pack["pdf_error"]
                    st.code(
                        f"Counterparty: {pe.get('target', '')}\n"
                        f"Time: {pe.get('timestamp', '')}\n"
                        f"Details: {pe.get('message', '')}",
                        language="",
                    )
            else:
                st.success("Your PDF and Excel reports are ready to download.")
            u_uid = ubo_pack.get("uid", "ubo")
            uc1, uc2 = st.columns(2)
            with uc1:
                if ubo_pack.get("pdf_bytes"):
                    st.download_button(
                        "Download PDF report",
                        data=ubo_pack["pdf_bytes"],
                        file_name=Path(ubo_pack["pdf_path"]).name,
                        mime="application/pdf",
                        key=f"dl_ubo_pdf_{u_uid}",
                        on_click="ignore",
                        use_container_width=True,
                    )
            with uc2:
                if ubo_pack.get("excel_bytes"):
                    st.download_button(
                        "Download Excel report",
                        data=ubo_pack["excel_bytes"],
                        file_name=Path(ubo_pack["excel_path"]).name,
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        key=f"dl_ubo_xl_{u_uid}",
                        on_click="ignore",
                        use_container_width=True,
                    )
