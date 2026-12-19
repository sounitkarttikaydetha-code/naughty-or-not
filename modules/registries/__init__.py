"""Registry corroboration and Indian watchlist modules (Part B)."""

import modules.ftm  # noqa: F401  # ensure MIT/ISC icu shim before followthemoney imports
from modules.registries.bods import BODSRegistry
from modules.registries.corroborator import corroborate_ownership_structure
from modules.registries.gleif import GLEIFRegistry
from modules.registries.india_exchange import IndiaExchangeRegistry
from modules.registries.mca import MCARegistry
from modules.registries.sebi import SEBIClient
from modules.registries.sec_edgar import SECEdgarClient

__all__ = [
    "BODSRegistry",
    "GLEIFRegistry",
    "IndiaExchangeRegistry",
    "MCARegistry",
    "SEBIClient",
    "SECEdgarClient",
    "corroborate_ownership_structure",
]
