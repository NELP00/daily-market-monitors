# Stock Monitor — News Disambiguation, Semantic Deduplication, Sentiment & Tauric Briefs

Normative for [`stock/news.py`](../../../scripts/monitors/stock/news.py) (`build_google_news_query`, `is_headline_relevant`, `normalize_headline_key`, `_significant_tokens`, `_token_jaccard`, `_has_non_latin_script`, `prioritize_catalyst_headlines`, `fetch_news`), `compute_headline_sentiment` in [`monitor_stock.py`](../../../scripts/monitors/monitor_stock.py), and qualitative staleness guards in [`stock/tauric.py`](../../../scripts/monitors/stock/tauric.py). Tests: [`test_monitor_stock_institutional.py`](../../../tests/python/monitors/test_monitor_stock_institutional.py) (`test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness`, `test_v4_news_semantic_dedup_nonlatin_and_ai_dc_catalysts`, `test_nvda_c2_regulatory_export_noise_filter_and_megacap_prioritization`).

## 1. Scope

Governs news ingestion, entity anti-collision, semantic deduplication, catalyst tagging, sentiment calibration, and Tauric qualitative brief TTLs.

## 2. Verified Free News Sources

- **Active:** Finnhub `/api/v1/company-news` (when `FINNHUB_API_KEY` set) + Google News RSS (`en-US`).
- **Removed:** Yahoo Finance RSS (`feeds.finance.yahoo.com/rss/2.0/headline`) **MUST NOT** be called (cloud-IP 429 blocks).

## 3. Entity Disambiguation & Noise Filtering (`build_google_news_query`, `is_headline_relevant`)

- **Disambiguated Query:** Never query bare short tickers (`<= 4` chars); default `"{company_name}" OR "{ticker} stock" OR "NYSE:{ticker}" OR "NASDAQ:{ticker}" when:3d` (omitting `"{company_name}"` if blank).
- **Exclusions:** `TICKER_EXCLUDE_PATTERNS` drops cross-domain collisions (`EROC` Formula 1 *Race Of Champions*, `RKT` *Reckitt*/*SpaceX Starship*/*Amazon Leo*, `BE` Belgium/domain collisions); `NOISE_PATTERN` drops option tickers, Yahoo nav pages, 2× ETF wrappers, SEO fluff, and law-firm shareholder-alert spam.
- **Relevance Guard:** Google News RSS items must match company core phrase, `(TICKER)` / exchange prefix, or standalone ticker + finance token.

## 4. Semantic Deduplication & Non-Latin Suppression

1. **Key Normalization (`normalize_headline_key`):** Strip trailing ` - / — / | <Publisher>` (`<= 45` chars) and English possessives (`'s`/`’s`) before folding.
2. **Semantic Jaccard (`_token_jaccard`):** Drop `HEADLINE_STOPWORDS` and 1-char tokens; collapse rewrites when exact `stem[:70]` matches **OR** `len(stem.split()) >= 4` and Jaccard `>= 0.55`.
3. **Non-Latin Reprints (`_has_non_latin_script`):** Sort Latin-script items ahead of CJK/Hangul/Cyrillic reprints and drop non-Latin reprints whenever `>= 1` clean English item exists.

## 5. Catalyst Tagging, Mega-Cap Prioritization & Sentiment

- **7 `CATALYST_RULES` Buckets:** `EARNINGS` (guidance/EPS/ARR/backlog), `CAPACITY / DC` (GPU/Blackwell/`GB200`/`GB300`/`MW`/`GW`/`FERC`/`ERCOT`/`PJM`/fuel cell/CoWoS/HBM/ASIC/XPU/NVLink/Tomahawk), `CONTRACTS` (`PPA`/hyperscalers/`48E`/`45Y`/off-take), `SOTP / ASSETS` (`Avride`/`ClickHouse`/`Toloka`/`TripleTen`/spin-off), `ANALYST` (upgrades/targets), `FINANCING` (convertible/capped call/`ATM`/`S-3`/`F-3`/`424B`), `REGULATORY / EXPORT` (export controls/`BIS`/tariffs/sanctions/`DOJ`/antitrust/China curbs/entity list).
- **Peer Read-Throughs:** Headlines mentioning a peer without the subject are tagged `[PEER READ-THROUGH]` and excluded from subject sentiment.
- **Mega-Cap Prioritization (`prioritize_catalyst_headlines`):** When `len(recent) > 50` (e.g., `NVDA`), rank primary-entity non-roundups (`tier 3`) > primary roundups (`tier 2`) > peer read-throughs (`tier 1`), dropping `tier 0` noise if `>= 3` primary hits exist; `<= 50` keeps chronological order.
- **Sentiment (`compute_headline_sentiment`):** `BULLISH_WORDS` vs. `BEARISH_WORDS` excluding peer read-throughs, appending `Tauric Digest: X+ / Y−` polarity when present.

## 6. Tauric Qualitative Brief Staleness Guards

| Feed | Date Field | TTL | Action |
| :--- | :--- | :---: | :--- |
| `tauric_digest` | `digest_date` (fallback `generated_at[:10]`) | `> 14d` | `degraded` (`stale_digest (>14d)`), render `_(stale >14d)_` |
| `tauric_thesis` | `generated_at[:10]` | `> 30d` | `degraded` (`stale_thesis (>30d)`), render `_(stale >30d)_` |
| `tauric_research` | `prepared_for` (fallback `generated_at[:10]`) | `> 30d` | `degraded` (`stale_research (>30d)`), render `_(stale >30d)_` |

## 7. Invariants & Test Traceability (`test_monitor_stock_institutional.py`)

| ID | Invariant | Enforcing Test |
| :--- | :--- | :--- |
| **INV-NEWS-1** | `fetch_news` never requests `feeds.finance.yahoo.com`. | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness` |
| **INV-NEWS-2** | Rejects cross-domain collisions (`EROC` F1, `RKT` SpaceX/Amazon Leo, Yahoo nav) and law-firm/SEO noise. | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness`, `test_nvda_c2_regulatory_export_noise_filter_and_megacap_prioritization` |
| **INV-NEWS-3** | Publisher-suffix + stop-word semantic Jaccard (`>= 0.55`, incl. possessives) collapses syndicated rewrites to 1 item. | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness`, `test_v4_news_semantic_dedup_nonlatin_and_ai_dc_catalysts` |
| **INV-NEWS-4** | Peer read-throughs set `is_peer_readthrough=True` (excluded from subject sentiment); mega-cap feeds (`> 50`) prioritize primary entities. | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness`, `test_nvda_c2_regulatory_export_noise_filter_and_megacap_prioritization` |
| **INV-NEWS-5** | Stale Tauric digest (`> 14d`) / thesis or research (`> 30d`) mark `degraded` and render staleness tags. | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness` |
| **INV-NEWS-6** | Non-Latin reprints suppressed when English headlines exist; AI DC/Power & `REGULATORY / EXPORT` catalyst tags match cleanly. | `test_v4_news_semantic_dedup_nonlatin_and_ai_dc_catalysts`, `test_nvda_c2_regulatory_export_noise_filter_and_megacap_prioritization` |
