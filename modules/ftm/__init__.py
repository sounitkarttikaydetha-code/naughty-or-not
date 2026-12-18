"""FollowTheMoney (FtM) data layer for Clearance Check (MIT schema & library only)."""

from __future__ import annotations

import sys
import types


def _install_mit_levenshtein_shim() -> None:
    """Provide Levenshtein.distance/setmedian via RapidFuzz (MIT) without GPL python-Levenshtein."""
    if "Levenshtein" in sys.modules:
        return
    try:
        __import__("Levenshtein")
        return
    except ImportError:
        pass

    from rapidfuzz.distance import Levenshtein as _rf_lev

    mod = types.ModuleType("Levenshtein")

    def distance(s1: str, s2: str) -> int:
        return int(_rf_lev.distance(s1 or "", s2 or ""))

    def setmedian(strings, weights=None) -> str:
        seq = list(strings or [])
        if not seq:
            return ""
        if len(seq) == 1:
            return seq[0]
        w = list(weights) if weights is not None else [1] * len(seq)
        best = seq[0]
        best_cost = float("inf")
        for cand in seq:
            cost = sum(w[i] * distance(cand, other) for i, other in enumerate(seq))
            if cost < best_cost:
                best_cost = cost
                best = cand
        return best

    mod.distance = distance  # type: ignore[attr-defined]
    mod.setmedian = setmedian  # type: ignore[attr-defined]
    sys.modules["Levenshtein"] = mod


def _install_mit_icu_shim() -> None:
    """Provide icu.Transliterator via anyascii (ISC/MIT) without C++ pyicu build deps on Windows."""
    if "icu" in sys.modules:
        return
    try:
        __import__("icu")
        return
    except ImportError:
        pass

    import unicodedata
    from anyascii import anyascii

    mod = types.ModuleType("icu")

    class Transliterator:
        def __init__(self, spec: str = ""):
            self.spec = spec or ""

        @classmethod
        def createInstance(cls, spec: str) -> "Transliterator":
            return cls(spec)

        def transliterate(self, text: str) -> str:
            s = anyascii(text or "")
            if "ASCII" in self.spec.upper():
                s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
            return s

    mod.Transliterator = Transliterator  # type: ignore[attr-defined]
    sys.modules["icu"] = mod


_install_mit_levenshtein_shim()
_install_mit_icu_shim()

from followthemoney import model as ftm_model

from modules.ftm.store import (
    StatementRecord,
    StatementStore,
    deterministic_entity_id,
    get_default_ftm_store,
)

__all__ = [
    "ftm_model",
    "StatementRecord",
    "StatementStore",
    "deterministic_entity_id",
    "get_default_ftm_store",
]
