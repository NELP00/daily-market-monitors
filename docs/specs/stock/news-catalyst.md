# Stock Monitor (`v4`) — News Disambiguation, Semantic Deduplication, Sentiment & Tauric Brief Spec

**Document Version:** `4.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`build_google_news_query`](../../../scripts/monitors/monitor_stock.py), [`is_headline_relevant`](../../../scripts/monitors/monitor_stock.py), [`normalize_headline_key`](../../../scripts/monitors/monitor_stock.py), [`_significant_tokens`](../../../scripts/monitors/monitor_stock.py), [`_token_jaccard`](../../../scripts/monitors/monitor_stock.py), [`_has_non_latin_script`](../../../scripts/monitors/monitor_stock.py), [`fetch_news`](../../../scripts/monitors/monitor_stock.py), [`compute_headline_sentiment`](../../../scripts/monitors/monitor_stock.py), and staleness validation in [`fetch_tauric_digest`](../../../scripts/monitors/monitor_stock.py) / [`fetch_tauric_thesis`](../../../scripts/monitors/monitor_stock.py) / [`fetch_tauric_research`](../../../scripts/monitors/monitor_stock.py)  
**Verified By:** [`tests/python/monitors/test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py) (`test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness`, `test_v4_news_semantic_dedup_nonlatin_and_ai_dc_catalysts`)

---

## 1. Single Purpose

This spec governs **single-stock news & qualitative brief hygiene**: verified news sources (zero blocked Yahoo RSS), entity disambiguation and anti-collision filtering, AI Datacenter & Power catalyst rules, publisher-invariant & stop-word-filtered semantic Jaccard deduplication, non-Latin reprint suppression, subject-vs-peer catalyst classification, calibrated headline sentiment, and staleness bounds on optional Tauric AI Digest / Thesis / Research outputs.

It is intentionally separate from:
- **System provenance state machine** (`docs/specs/stock/architecture-provenance.md`).
- **Quantitative PM sizing scorecard** (`docs/specs/stock/scorecard.md`).

---

## 2. Verified Free News Sources (Zero Blocked Feeds)

- **Removed:** Yahoo Finance RSS (`https://feeds.finance.yahoo.com/rss/2.0/headline`) **MUST NOT** be called (cloud-IP HTTP 429 blocks).
- **Active Sources:**
  1. Finnhub `/api/v1/company-news` (structured ticker-keyed feed when `FINNHUB_API_KEY` is configured).
  2. Google News RSS (`https://news.google.com/rss/search?q=...&hl=en-US&gl=US&ceid=US:en`).

---

## 3. Entity Disambiguation, Noise & Collision Filtering

### 3.1 Strict Disambiguated Google News Query (`build_google_news_query`)
- Never query a bare short ticker (`<= 4` chars, e.g., `EROC` or `RKT`) without finance/company disambiguation.
- Default query when `company_name` is set: `"{company_name}" OR "{ticker} stock" OR "NYSE:{ticker}" OR "NASDAQ:{ticker}" when:3d`.
- When `company_name` is blank: `"{ticker} stock" OR "NYSE:{ticker}" OR "NASDAQ:{ticker}" when:3d`.

### 3.2 Exclusion & Noise Filters
- **`TICKER_EXCLUDE_PATTERNS`:** Rejects Formula 1 / *Race Of Champions* (`EROC`), *Reckitt* / *SpaceX Starship* / *Amazon Leo* (`RKT`), and Belgium/domain collisions (`BE`).
- **`NOISE_PATTERN`:** Rejects option contract tickers, Yahoo quote/history nav pages, 2x leveraged ETF wrappers, auto-generated SEO fluff, and shareholder class-action / law-firm investigation PR spam (`Investigation Alert`, `Shareholder Alert`, `Portnoy`, `Rosen Law`, `Pomerantz`, etc.).
- **Generic Relevance Guard (`is_headline_relevant`):** Google News RSS items **MUST** match the company core phrase, `(TICKER)` / exchange prefix, or standalone ticker + finance context token.

---

## 4. Publisher-Invariant Semantic Deduplication & Non-Latin Reprint Suppression (`v4.0`)

1. **Publisher Suffix & Possessive Normalization (`normalize_headline_key`):**
   - Strip trailing ` - <Publisher>` / ` — <Publisher>` / ` | <Publisher>` suffix (up to 45 chars).
   - Strip English possessives (`'s` / `’s`) before non-alphanumeric folding so `"Mizuho’s ..."` and `"Mizuho ..."` align on the same token.
2. **Stop-Word-Filtered Semantic Token Jaccard (`_significant_tokens`, `_token_jaccard`, `v4.0`):**
   - Remove `HEADLINE_STOPWORDS` (`the`, `a`, `an`, `stock`, `shares`, `inc`, `corp`, `group`, `energy`, `company`, `why`, `how`, `after`, `amid`, etc.) and 1-char tokens before computing Jaccard overlap (`|A ∩ B| / |A ∪ B|`).
   - Collapse syndicated rewrites whenever **either**:
     - Exact normalized stem prefix `stem[:70]` matches, **OR**
     - `len(stem.split()) >= 4` and `_token_jaccard(stem, prev) >= 0.55` (tightened from `v3`'s raw `0.80` to merge cross-wire rewrites of the same story).
3. **Non-Latin Aggregator Reprint Suppression (`_has_non_latin_script`, `v4.0`):**
   - Sort Latin-script publishers ahead of CJK/Hangul/Cyrillic (`[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\u0400-\u04ff]`) aggregator reprints before deduplication.
   - Drop non-Latin publisher/headline reprints whenever at least `1` clean English headline has already been kept (preserving fallback coverage if zero English headlines exist).

---

## 5. AI Datacenter & Power Catalyst Tagging & Calibrated Sentiment

### 5.1 Subject vs. Peer Read-Through Catalyst Tagging (`CATALYST_RULES`, `v4.0`)
`CATALYST_RULES` classifies headlines across 7 institutional buckets, enriched in `v4.0` for AI Datacenter & Power workflows:
- **`EARNINGS`:** earnings, guidance, results, revenue, EPS, ARR, backlog, beat, miss, pre-announcement.
- **`CAPACITY / DC`:** data center, GPU, Nvidia, Blackwell, `GB200`/`GB300`, `B200`/`B300`, `H200`, megawatt/`MW`, gigawatt/`GW`, power, grid, `FERC`, `ERCOT`, `PJM`, interconnection, behind-the-meter, modular power, fuel cell, solid oxide, turbine, substation, transformer, cluster, capacity, CoWoS, HBM, ASIC, XPU, NVLink, Tomahawk.
- **`CONTRACTS`:** contract, deal, partnership, `PPA`, power purchase, hyperscaler, Microsoft, Meta, Google, AWS, Oracle, OpenAI, SpaceX, xAI, CoreWeave, order, backlog, signed, off-take, `48E`/`45Y`/ITC tax credit.
- **`SOTP / ASSETS`:** Avride, ClickHouse, Toloka, TripleTen, stake, spin-off, sum-of-the-parts, subsidiary, divestiture.
- **`ANALYST`:** upgrade, downgrade, initiates, price target, overweight, underweight, outperform, buy/sell rating, top pick/idea.
- **`FINANCING`:** offering, convertible, capped call, senior notes, dilution, secondary, `ATM`, shelf, `S-3`/`F-3`, `424B`, credit facility, debt, financing, lock-up.
- **`REGULATORY / EXPORT`:** export control/ban/curb/restriction, Commerce Department, `BIS`, tariff, sanction, smuggling/diversion, `DOJ`, antitrust, subpoena, Megaspeed, location verification, China ban/curb, rare earth, chip curb, blacklist, entity list.
- **Peer Read-Through Separation:** Headlines mentioning a configured peer without the subject ticker/company name are tagged `[PEER READ-THROUGH]` and excluded from subject headline sentiment tallies.
- **Mega-Cap Primary-Entity Prioritization (`prioritize_catalyst_headlines`):** When `len(recent) > 50` (e.g., `NVDA` news floods), rank primary-entity non-roundup headlines (`tier 3`, matching ticker, company core phrase, or `TICKER_ENTITY_KEYWORDS`) ahead of primary-entity roundups (`tier 2`, `ROUNDUP_HEADLINE_RE`) and peer read-throughs (`tier 1`), dropping tangential `tier 0` noise whenever `>= 3` primary hits exist. Lower-volume tickers (`<= 50`) preserve chronological order unchanged.

### 5.2 Calibrated Headline Sentiment (`compute_headline_sentiment`)
- Preserves expanded `BEARISH_WORDS` and `BULLISH_WORDS`, excludes peer read-through items from subject tallies, and appends `Tauric Digest: X+ / Y−` polarity when Tauric digest bullets exist.

---

## 6. Tauric Qualitative Brief Staleness Guards

| Feed | Date Field | Staleness Threshold | Provenance / Rendering Action |
| :--- | :--- | :---: | :--- |
| `tauric_digest` | `digest_date` (or `generated_at[:10]`) | `> 14` days | `degraded`, `reason="stale_digest (>14d)"`, render `_(stale >14d)_` |
| `tauric_thesis` | `generated_at[:10]` | `> 30` days | `degraded`, `reason="stale_thesis (>30d)"`, render `_(stale >30d)_` |
| `tauric_research` | `prepared_for` (or `generated_at[:10]`) | `> 30` days | `degraded`, `reason="stale_research (>30d)"`, render `_(stale >30d)_` |

---

## 7. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/python/monitors/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-NEWS-1** | **Zero Yahoo RSS Calls:** `fetch_news` never requests `feeds.finance.yahoo.com`. | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness` |
| **INV-NEWS-2** | **Entity Anti-Collision:** Formula 1 *Race Of Champions* (`EROC`), *SpaceX Starship* & *Amazon Leo* (`RKT`), and Yahoo *quote and history* are rejected. | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness` |
| **INV-NEWS-3** | **Publisher-Suffix & Semantic Jaccard (`0.55`) Dedup (`v4`):** Exact publisher-suffix copies AND stop-word-filtered syndicated rewrites (`Jaccard >= 0.55`, including possessives like `Mizuho's` vs `Mizuho`) collapse cleanly to 1 item. | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness`, `test_v4_news_semantic_dedup_nonlatin_and_ai_dc_catalysts` |
| **INV-NEWS-4** | **Peer Read-Through & Sentiment Calibration:** CoreWeave backlog on `NBIS` gets `is_peer_readthrough=True`; bearish headlines calibrate cleanly. | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness` |
| **INV-NEWS-5** | **Tauric Qualitative Staleness:** Stale digest (`>14d`) or thesis (`>30d`) marks provenance `degraded` and annotates `_(stale >...)_`. | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness` |
| **INV-NEWS-6** | **Non-Latin Reprint Suppression & AI DC/Power Catalysts (`v4`):** Korean/CJK aggregator reprints are suppressed whenever English headlines exist; `ERCOT`/`FERC`/`PPA`/`GB300`/`capped call` match `CAPACITY / DC`, `CONTRACTS`, and `FINANCING`. | `test_v4_news_semantic_dedup_nonlatin_and_ai_dc_catalysts` |
