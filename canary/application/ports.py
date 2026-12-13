"""Application ports (abstract interfaces)."""
from typing import Any, Dict, List, Optional, Protocol


class ScreeningPort(Protocol):
    def screen_entity(
        self,
        query: str,
        query_type: str = "organisation",
        identifiers: Optional[List[str]] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]: ...
    def check_country(self, country: str, iso_code: Optional[str] = None) -> Dict[str, Any]: ...
    def list_sources(self) -> List[Dict[str, Any]]: ...
    def get_sources_overview(self) -> Dict[str, Any]: ...
    def get_record(self, source: str, record_id: str, include_sections: bool = False) -> Optional[Dict[str, Any]]: ...
    def text_search(
        self,
        query: str,
        source: Optional[str] = None,
        sources: Optional[List[str]] = None,
        match_option: str = "Contains",
        search_field: str = "All fields",
        fold_accents_and_case: bool = True,
        limit: int = 50,
        generate_report: bool = False,
    ) -> Dict[str, Any]: ...
    def evaluate_ownership(
        self,
        target_name: str,
        holdings: List[Dict[str, Any]],
        control_relations: Optional[List[Dict[str, Any]]] = None,
        key_persons: Optional[List[Dict[str, Any]]] = None,
        prepared_by: str = "",
        auto_screen: bool = True,
    ) -> Dict[str, Any]: ...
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
    def save_manual_check(
        self,
        user_id: str,
        entity_name: str,
        source: str,
        result: str,
        comment: str = "",
        report_file_name: str = "",
    ) -> Dict[str, Any]: ...
    def list_manual_checks(self, entity_name: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]: ...
