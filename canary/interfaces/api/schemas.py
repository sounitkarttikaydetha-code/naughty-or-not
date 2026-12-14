"""BRD Annex B input validation schemas for Clearance Check Canary API v1."""
import math
import re
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


ALLOWED_QUERY_TYPES = {
    "person",
    "individual",
    "organisation",
    "organization",
    "airline",
    "aircraft",
    "vessel",
    "all",
    "any",
    "country",
}

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._:/\-\s]{1,128}$")
_ISO_CODE_RE = re.compile(r"^[A-Za-z]{2,3}$")


def validate_imo_check_digit(raw_imo: str) -> str:
    """Validate 7-digit SOLAS IMO number and its Mod-10 check digit, returning normalized 7 digits."""
    cleaned = re.sub(r"^\s*imo\s*[:#\-]?\s*", "", raw_imo.strip(), flags=re.IGNORECASE)
    digits_only = re.sub(r"[\s\-]+", "", cleaned)
    if not digits_only.isdigit() or len(digits_only) != 7:
        raise ValueError("This IMO number isn't valid (check digit doesn't match). Please check it.")
    digits = [int(ch) for ch in digits_only]
    expected_check = sum(digits[i] * (7 - i) for i in range(6)) % 10
    if digits[6] != expected_check:
        raise ValueError("This IMO number isn't valid (check digit doesn't match). Please check it.")
    return digits_only


def _validate_pct(val: Optional[float], field_name: str) -> Optional[float]:
    if val is None:
        return None
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        raise ValueError(f"{field_name} must be a numeric percentage between 0 and 100")
    f = float(val)
    if not math.isfinite(f) or f < 0.0 or f > 100.0:
        raise ValueError(f"{field_name} must be between 0 and 100")
    return f


class ScreenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=200)
    query_type: str = Field(default="organisation", min_length=1, max_length=32)
    dob: Optional[str] = Field(default=None, max_length=32)
    yob: Optional[str] = Field(default=None, max_length=10)
    nationality: Optional[str] = Field(default=None, max_length=100)
    country: Optional[str] = Field(default=None, max_length=120)
    imo: Optional[str] = Field(default=None, max_length=32)
    identifiers: Optional[List[str]] = Field(default=None, max_length=20)
    threshold: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    aoc: Optional[str] = Field(default=None, max_length=120)
    icao: Optional[str] = Field(default=None, max_length=32)
    msn: Optional[str] = Field(default=None, max_length=64)
    operator: Optional[str] = Field(default=None, max_length=200)
    aircraft_type: Optional[str] = Field(default=None, max_length=120)
    use_india: bool = True
    use_aviation: bool = True
    use_country_risk: bool = True
    generate_report: bool = False
    imo_note: Optional[str] = Field(default=None, max_length=200)
    manual_checks: List[Dict[str, Any]] = Field(default_factory=list, max_length=100)

    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("query must not be blank")
        return s

    @field_validator("query_type")
    @classmethod
    def check_query_type(cls, v: str) -> str:
        norm = v.strip().lower()
        if norm not in ALLOWED_QUERY_TYPES:
            raise ValueError(f"Unsupported query_type '{v}'. Allowed: {sorted(ALLOWED_QUERY_TYPES)}")
        return norm

    @field_validator("imo")
    @classmethod
    def check_imo(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        return validate_imo_check_digit(v)

    @field_validator("identifiers")
    @classmethod
    def check_identifiers(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        if v is None:
            return None
        cleaned: List[str] = []
        for item in v:
            s = str(item).strip()
            if not s:
                continue
            if len(s) > 64:
                raise ValueError("Each identifier must be at most 64 characters")
            cleaned.append(s)
        return cleaned

    @field_validator("threshold")
    @classmethod
    def check_threshold(cls, v: Optional[float]) -> Optional[float]:
        return _validate_pct(v, "threshold")


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    queries: List[ScreenRequest] = Field(..., min_length=1, max_length=500)


class CountryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    country: str = Field(default="", max_length=120)
    iso_code: Optional[str] = Field(default=None, max_length=3)

    @field_validator("iso_code")
    @classmethod
    def check_iso(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        s = v.strip().upper()
        if not _ISO_CODE_RE.match(s):
            raise ValueError("iso_code must be a 2- or 3-letter ISO country code")
        return s

    @model_validator(mode="after")
    def require_country_or_iso(self) -> "CountryRequest":
        if not self.country.strip() and not self.iso_code:
            raise ValueError("Either country or iso_code must be provided")
        return self


class HoldingInput(BaseModel):
    model_config = ConfigDict(extra="allow")

    shareholder_name: str = Field(..., min_length=1, max_length=200)
    entity_name: str = Field(..., min_length=1, max_length=200)
    share_pct: float = Field(..., ge=0.0, le=100.0)
    voting_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    entity_type: str = Field(default="company", max_length=32)
    holding_type: str = Field(default="direct", max_length=32)
    imo: Optional[str] = Field(default=None, max_length=32)
    id_number: str = Field(default="", max_length=64)
    country: str = Field(default="", max_length=100)
    dob: str = Field(default="", max_length=32)

    @field_validator("shareholder_name", "entity_name")
    @classmethod
    def non_blank(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Name must not be blank")
        return s

    @field_validator("share_pct")
    @classmethod
    def check_share_pct(cls, v: float) -> float:
        res = _validate_pct(v, "share_pct")
        assert res is not None
        return res

    @field_validator("voting_pct")
    @classmethod
    def check_voting_pct(cls, v: Optional[float]) -> Optional[float]:
        return _validate_pct(v, "voting_pct")

    @field_validator("imo")
    @classmethod
    def check_holding_imo(cls, v: Optional[str]) -> Optional[str]:
        if v is None or not v.strip():
            return None
        return validate_imo_check_digit(v)


class OwnershipCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_name: str = Field(..., min_length=1, max_length=200)
    holdings: List[HoldingInput] = Field(default_factory=list, max_length=500)
    control_relations: List[Dict[str, Any]] = Field(default_factory=list, max_length=200)
    key_persons: List[Dict[str, Any]] = Field(default_factory=list, max_length=200)
    ofac_verdict: Optional[str] = Field(default=None, max_length=200)
    evaluate: bool = False
    auto_screen: bool = True

    @field_validator("target_name")
    @classmethod
    def target_non_blank(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("target_name must not be blank")
        return s


class TextSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=1, max_length=200)
    source: Optional[str] = Field(default=None, max_length=64)
    sources: Optional[List[str]] = Field(default=None, max_length=25)
    match_option: Literal["Contains", "Whole word", "Exact phrase", "Starts with"] = "Contains"
    search_field: Literal["All fields", "Names only", "IDs and numbers only"] = "All fields"
    fold_accents_and_case: bool = True
    limit: int = Field(default=50, ge=1, le=200)
    generate_report: bool = False

    @field_validator("query")
    @classmethod
    def query_non_blank(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("query must not be blank")
        return s


class ManualCheckCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_name: str = Field(..., min_length=1, max_length=200)
    source: str = Field(..., min_length=1, max_length=64)
    result: str = Field(..., min_length=1, max_length=64)
    comment: str = Field(default="", max_length=2000)
    report_file_name: str = Field(default="", max_length=255)

    @field_validator("entity_name", "source", "result")
    @classmethod
    def field_non_blank(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("field must not be blank")
        return s


class ReportRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    query: str = Field(default="Unknown", min_length=1, max_length=200)
    query_type: str = Field(default="organisation", max_length=32)
    search_type: str = Field(default="entity", max_length=32)
    overall_banner: str = Field(default="", max_length=500)
    lists: Dict[str, Any] = Field(default_factory=dict)
    sanctions_hits: List[Dict[str, Any]] = Field(default_factory=list, max_length=500)
    aviation_hits: List[Dict[str, Any]] = Field(default_factory=list, max_length=200)
    country_risk_hits: List[Dict[str, Any]] = Field(default_factory=list, max_length=200)
    manual_checks: List[Dict[str, Any]] = Field(default_factory=list, max_length=100)
    case_ids: List[str] = Field(default_factory=list, max_length=200)
    case_summary: List[Dict[str, Any]] = Field(default_factory=list, max_length=200)


class AcknowledgementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app_version: str = Field(default="2.0.1-canary.2", min_length=1, max_length=32)


class SettingUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(..., min_length=1, max_length=64)
    value: str = Field(..., min_length=1, max_length=128)


class SourceConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["fatf_user_match", "egazette_confirm"]
    note: str = Field(default="", max_length=500)


class CounterpartyRegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=200)
    query_type: str = Field(default="organisation", max_length=32)
    identifiers: List[str] = Field(default_factory=list, max_length=20)
    owner: str = Field(..., min_length=1, max_length=128)
    review_date: str = Field(..., min_length=8, max_length=32)

    @field_validator("name", "owner")
    @classmethod
    def not_blank(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("field must not be blank")
        return s

    @field_validator("query_type")
    @classmethod
    def check_cp_qtype(cls, v: str) -> str:
        norm = v.strip().lower()
        if norm not in ALLOWED_QUERY_TYPES:
            raise ValueError(f"Unsupported query_type '{v}'")
        return norm


class ChangedRecordInput(BaseModel):
    model_config = ConfigDict(extra="allow")

    record_id: str = Field(..., min_length=1, max_length=128)
    primary_name: str = Field(..., min_length=1, max_length=200)
    aliases: List[str] = Field(default_factory=list, max_length=100)
    identifiers: List[str] = Field(default_factory=list, max_length=50)


class MonitoringRescreenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(..., min_length=1, max_length=64)
    list_change_id: str = Field(..., min_length=1, max_length=128)
    changed_records: List[ChangedRecordInput] = Field(..., min_length=1, max_length=5000)


class CaseOpenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    origin_type: Literal["alert", "hit"]
    alert_id: Optional[int] = Field(default=None, ge=1)
    screening_log_id: Optional[int] = Field(default=None, ge=1)
    subject_name: str = Field(default="", max_length=200)
    source_id: str = Field(default="", max_length=64)
    record_id: str = Field(default="", max_length=128)
    hit_tier: str = Field(default="", max_length=64)
    score: float = Field(default=0.0, ge=0.0, le=100.0)
    notes: str = Field(default="", max_length=2000)
    reason: str = Field(default="", max_length=1000)


class CaseDispositionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    disposition: str = Field(..., min_length=1, max_length=64)
    reason: str = Field(..., min_length=1, max_length=2000)
    notes: str = Field(default="", max_length=2000)

    @field_validator("reason")
    @classmethod
    def reason_non_blank(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("reason must not be blank")
        return s


class InboundVendorEventRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(..., min_length=1, max_length=128)
    idempotency_key: str = Field(default="", max_length=128)
    source_system: Literal["SAP_S4HANA", "SAP_ARIBA", "GROUP_MIDDLEWARE"]
    event_type: str = Field(..., min_length=1, max_length=64)
    vendor_id: str = Field(..., min_length=1, max_length=128)
    vendor_name: str = Field(..., min_length=1, max_length=200)
    country: str = Field(default="", max_length=100)
    address: str = Field(default="", max_length=400)
    bank_account_iban: str = Field(default="", max_length=64)
    identifiers: List[str] = Field(default_factory=list, max_length=50)
    ownership_holdings: List[HoldingInput] = Field(default_factory=list, max_length=200)
    correlation_id: str = Field(default="", max_length=128)

    @field_validator("event_id", "vendor_id", "vendor_name")
    @classmethod
    def non_blank_id(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("field must not be blank")
        return s


class PaymentReleaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    vendor_id: str = Field(..., min_length=1, max_length=128)
    payment_id: str = Field(default="", max_length=128)
    amount: Optional[float] = Field(default=None, ge=0.0)
    currency: str = Field(default="INR", max_length=12)

    @field_validator("vendor_id")
    @classmethod
    def vendor_non_blank(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("vendor_id must not be blank")
        return s

