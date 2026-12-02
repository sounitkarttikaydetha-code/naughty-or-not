"""Tests for T21 Part 4 security hardening (XML entity expansion, HTTP allowlist, SQLite)."""

from pathlib import Path
import pytest

from modules.engine.loader import load_eu_csl, load_un_csl, SourceLoadError
from modules.common.http_client import is_allowed_https_url


_BILLION_LAUGHS_XML = """<?xml version="1.0"?>
<!DOCTYPE lolz [
 <!ENTITY lol "lol">
 <!ENTITY lol1 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">
 <!ENTITY lol2 "&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;&lol1;">
]>
<export>
  <sanctionEntity logicalId="1">
    <nameAlias wholeName="&lol2;" />
  </sanctionEntity>
</export>
"""


def test_xml_entity_expansion_rejected_cleanly(tmp_path: Path):
    xml_path = tmp_path / "malicious.xml"
    xml_path.write_text(_BILLION_LAUGHS_XML, encoding="utf-8")

    with pytest.raises(SourceLoadError):
        load_eu_csl(xml_path)

    with pytest.raises(SourceLoadError):
        load_un_csl(xml_path)


def test_https_allowlist_blocks_file_and_http():
    assert is_allowed_https_url("https://api.opensanctions.org/match/default", ["api.opensanctions.org"])
    assert not is_allowed_https_url("file:///etc/passwd", ["api.opensanctions.org"])
    assert not is_allowed_https_url("http://api.opensanctions.org/match/default", ["api.opensanctions.org"])
    assert not is_allowed_https_url("https://evil.example.com/exfil", ["api.opensanctions.org"])
