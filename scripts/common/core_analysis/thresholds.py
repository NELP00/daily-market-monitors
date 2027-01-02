"""Pure Layer 0 cross-monitor freshness TTLs and macro/credit stress cutoffs.

Single source of truth for numerical thresholds shared across multiple monitors
(rates, credit stress, systematic positioning, cybersecurity, and single-stock).
Provider-neutral and stdlib-only (`INV-CA-9`).
"""

from __future__ import annotations

from scripts.common.core_analysis.credit_oas import CREDIT_CCC_TAIL_BP

# --------------------------------------------------------------------------- Cross-monitor freshness TTLs
CROSS_CONTEXT_MAX_AGE_DAYS: int = 7

# --------------------------------------------------------------------------- Rates / discount-rate stress (%)
REAL_10Y_STRESS_PCT: float = 2.50
US10Y_SQUEEZE_PCT: float = 4.75  # Real-rate / mortgage-refi squeeze cutoff (credit & stock monitors)
US10Y_SHOCK_PCT: float = 5.00  # Headline 5%+ nominal shock cutoff (rates regime classifier)

# --------------------------------------------------------------------------- AI & broad credit stress (bp)
ORCL_CDS_WATCH_BP: float = 250.0  # Early credit overhang (positioning veto & stock dc_offtaker)
ORCL_CDS_ELEVATED_BP: float = 300.0  # AI credit ELEVATED regime boundary
ORCL_CDS_ACUTE_BP: float = 400.0  # Fallen-angel / ACUTE STRESS boundary (credit, rates & stock)

CRWV_CDS_WATCH_BP: float = 800.0  # Early positioning credit-veto cutoff
CRWV_CDS_ELEVATED_BP: float = 1000.0  # AI credit ELEVATED & stock neocloud overhang boundary
CRWV_CDS_ACUTE_BP: float = 1300.0  # ACUTE STRESS boundary (credit, rates & stock)

HYPERSCALER_BOND_CONTAGION_BP: float = 85.0  # Hyperscaler 5Y cash bond contagion cutoff
CCC_OAS_DISTRESSED_BP: float = CREDIT_CCC_TAIL_BP  # Broad CCC OAS distressed / tail-decompression cutoff (1,000 bp)
