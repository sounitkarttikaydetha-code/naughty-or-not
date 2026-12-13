"""Tests for Part B3 early-signal trackers (UN, OFAC, UK) and OFAC SHA-256 integrity."""

import hashlib
import json
import pytest

from modules.common.early_signal_trackers import (
    check_ofac_early_signal,
    check_uk_early_signal,
    check_un_early_signal,
    parse_ofac_published_sha256,
    verify_ofac_file_sha256,
)


def test_un_early_signal_newer_older_unreadable():
    """B3: UN Security Council press-release tracker covers newer, older, and unreadable."""
    saved_page = (
        "<ul>"
        "<li><a href='/en/content/sc16001'>Security Council Sanctions Committee Adds Entry (SC/16001)</a>"
        "<span>15 November 2026</span></li>"
        "</ul>"
    )
    # Newer than copy (2026-11-10)
    res_new = check_un_early_signal("2026-11-10", fetcher=lambda u: saved_page)
    assert res_new["status"] == "UPDATE_DUE"
    assert res_new["update_due"] is True
    assert "UN update due" in res_new["message"]
    assert "SC/16001" in res_new["ref_numbers"]
    assert "sc16001" in res_new["link"]

    # Older than copy (2026-11-20)
    res_old = check_un_early_signal("2026-11-20", fetcher=lambda u: saved_page)
    assert res_old["status"] == "OK"
    assert res_old["update_due"] is False

    # Unreadable / unreachable
    def _fail(u):
        raise ConnectionError("Network unreachable")

    res_err = check_un_early_signal("2026-11-10", fetcher=_fail)
    assert res_err["status"] == "NOT_COMPLETED"
    assert res_err["update_due"] is False

    res_empty = check_un_early_signal("2026-11-10", fetcher=lambda u: "<html><body>empty</body></html>")
    assert res_empty["status"] == "NOT_COMPLETED"
    assert res_empty["update_due"] is False


def test_ofac_early_signal_newer_older_unreadable():
    """B3: OFAC Recent Actions tracker covers newer, older, and unreadable."""
    saved_page = (
        "<div class='views-row'>"
        "<span>November 20, 2026</span> - "
        "<a href='/recent-actions/20261120'>Sanctions List Updates: Russia-related Designations</a>"
        "</div>"
    )
    res_new = check_ofac_early_signal("2026-11-10", fetcher=lambda u: saved_page)
    assert res_new["status"] == "UPDATE_DUE"
    assert res_new["update_due"] is True
    assert "Update due" in res_new["message"]
    assert "20261120" in res_new["link"]
    assert "Sanctions List Updates" in res_new["change_text"]

    res_old = check_ofac_early_signal("2026-11-25", fetcher=lambda u: saved_page)
    assert res_old["status"] == "OK"
    assert res_old["update_due"] is False

    res_unreadable = check_ofac_early_signal("2026-11-10", fetcher=lambda u: "<html>no actions</html>")
    assert res_unreadable["status"] == "NOT_COMPLETED"
    assert res_unreadable["update_due"] is False


def test_ofac_sha256_integrity_check_and_mismatch_rejection():
    """B3: OFAC downloaded SDN file is verified against published SHA-256 and mismatch is rejected."""
    sample_bytes = b"12345,TEST ENTITY,-0-,RUSSIA\n"
    good_hash = hashlib.sha256(sample_bytes).hexdigest()
    hash_page = f"<p>sdn.csv SHA-256: <code>{good_hash}</code></p>"

    parsed_hash = parse_ofac_published_sha256(hash_page, "sdn.csv")
    assert parsed_hash == good_hash
    assert verify_ofac_file_sha256(sample_bytes, parsed_hash, "sdn.csv") == good_hash

    tampered_bytes = b"12345,TAMPERED ENTITY,-0-,RUSSIA\n"
    with pytest.raises(ValueError, match="OFAC SHA-256 mismatch"):
        verify_ofac_file_sha256(tampered_bytes, parsed_hash, "sdn.csv")


def test_uk_early_signal_newer_older_unreadable():
    """B3: UK Sanctions List GOV.UK Content API tracker covers newer, older, and unreadable."""
    payload = json.dumps({
        "public_updated_at": "2026-11-25T14:00:00Z",
        "details": {
            "change_history": [
                {"note": "Added 3 entries under Russia regime."}
            ]
        },
    })
    res_new = check_uk_early_signal("10-Nov-2026", fetcher=lambda u: payload)
    assert res_new["status"] == "UPDATE_DUE"
    assert res_new["update_due"] is True
    assert "Update due" in res_new["message"]
    assert "Added 3 entries" in res_new["change_text"]

    res_old = check_uk_early_signal("26-Nov-2026", fetcher=lambda u: payload)
    assert res_old["status"] == "OK"
    assert res_old["update_due"] is False

    res_bad = check_uk_early_signal("10-Nov-2026", fetcher=lambda u: "not json")
    assert res_bad["status"] == "NOT_COMPLETED"
    assert res_bad["update_due"] is False
