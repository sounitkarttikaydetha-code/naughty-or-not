"""Shared regex patterns for identifier extraction."""

import re

REGISTERED_TAIL_PREFIXES = {
    "RA", "RF", "EW", "N", "G", "D", "F", "I", "EC", "CS", "EI", "HB", "OE",
    "OO", "PH", "SE", "LN", "OY", "OH", "TF", "SP", "OK", "OM", "HA", "LZ",
    "YR", "YU", "9A", "S5", "LY", "YL", "ES", "SX", "TC", "UR", "UK", "UP",
    "EX", "EY", "EZ", "4K", "4L", "EK", "ER", "EP", "YI", "OD", "YK", "JY",
    "SU", "4X", "A6", "A7", "HZ", "A4O", "A9C", "9K", "VT", "AP", "S2", "4R",
    "9N", "A5", "B", "JA", "HL", "9V", "9M", "PK", "HS", "VN", "XU", "RP",
    "VH", "ZK", "ZS", "5N", "ET", "CN", "TS", "7T", "C", "XA", "XB", "XC",
    "PP", "PR", "PT", "PU", "LV", "CC", "HK", "HP", "YS", "TG", "HC", "OB",
    "YV", "VP", "VQ", "V2", "V4", "V8", "P4", "T7", "9H", "5B", "3B", "5Y",
}

TAIL_NUMBER_RE = re.compile(
    r"\b(" + "|".join(sorted(REGISTERED_TAIL_PREFIXES, key=len, reverse=True)) + r")-([A-Z0-9]{2,6})\b",
    re.IGNORECASE,
)
