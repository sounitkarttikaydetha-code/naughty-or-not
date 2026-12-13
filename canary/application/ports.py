"""Application ports (abstract interfaces)."""
from typing import Any, Dict, List, Optional, Protocol


class ScreeningPort(Protocol):
    def screen_entity(
        self,
        query: str,
        query_type: str = "organisation",
        identifiers: Optional[List[str]] = None,
    ) -> Dict[str, Any]: ...
    def check_country(self, country: str, iso_code: Optional[str] = None) -> Dict[str, Any]: ...
    def list_sources(self) -> List[Dict[str, Any]]: ...
    def get_record(self, source: str, record_id: str) -> Optional[Dict[str, Any]]: ...
    def text_search(self, query: str, source: Optional[str] = None, search_field: str = "All fields", limit: int = 50) -> Dict[str, Any]: ...
    def generate_pdf(self, payload: Dict[str, Any]) -> bytes: ...
    def generate_excel(self, payload: Dict[str, Any]) -> bytes: ...


class RepositoryPort(Protocol):
    def append_screening_log(self, entry: Dict[str, Any]) -> int: ...
    def create_ownership_check(
        self,
        target_name: str,
        prepared_by: str,
        prepared_at: str,
        holdings: List[Dict[str, Any]],
        ofac_verdict: Optional[str] = None,
    ) -> Dict[str, Any]: ...
    def get_ownership_check(self, check_id: int) -> Optional[Dict[str, Any]]: ...
    def append_ownership_audit(
        self,
        check_id: int,
        actor_id: str,
        action: str,
        from_status: str,
        to_status: str,
        comment: str = "",
    ) -> int: ...
