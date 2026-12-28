# Stock Monitor (`v3`) — News Disambiguation, Deduplication, Sentiment & Tauric Brief Spec

**Document Version:** `3.0`  
**Effective Date:** `2026-12-28`  
**Status:** Normative logic specification for [`build_google_news_query`](../scripts/monitor_stock.py), [`is_headline_relevant`](../scripts/monitor_stock.py), [`normalize_headline_key`](../scripts/monitor_stock.py), [`fetch_news`](../scripts/monitor_stock.py), [`compute_headline_sentiment`](../scripts/monitor_stock.py), and staleness validation in [`fetch_tauric_digest`](../scripts/monitor_stock.py) / [`fetch_tauric_thesis`](../scripts/monitor_stock.py) / [`fetch_tauric_research`](../scripts/monitor_stock.py)  
**Verified By:** [`tests/test_monitor_stock_institutional.py`](../tests/test_monitor_stock_institutional.py) (`test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness`)

---

## 1. Single Purpose

This spec governs **single-stock news & qualitative brief hygiene**: verified news sources (zero blocked Yahoo RSS), entity disambiguation and anti-collision filtering, publisher-suffix-invariant deduplication, subject-vs-peer catalyst classification, calibrated headline sentiment, and staleness bounds on optional Tauric AI Digest / Thesis / Research outputs.

It is intentionally separate from:
- **System provenance state machine** (`docs/stock-architecture-provenance-spec.md`).
- **Quantitative PM sizing scorecard** (`docs/stock-scorecard-spec.md`).

---

## 2. Verified Free News Sources (Zero Blocked Feeds)

- **Removed:** Yahoo Finance RSS (`https://feeds.finance.yahoo.com/rss/2.0/headline`) **MUST NOT** be called (listed under *Known Blocked / Unreliable Sources* in `free-market-data-sources` due to cloud-IP HTTP 429s).
- **Active Sources:**
  1. Finnhub `/api/v1/company-news` (structured ticker-keyed feed when `FINNHUB_API_KEY` is configured).
  2. Google News RSS (`https://news.google.com/rss/search?q=...&hl=en-US&gl=US&ceid=US:en`).

---

## 3. Entity Disambiguation, Noise & Collision Filtering

### 3.1 Strict Disambiguated Google News Query (`build_google_news_query`)
- Never query a bare short ticker (`<= 4` chars, e.g., `EROC` or `RKT`) without finance/company disambiguation.
- Default query when `company_name` is set (and no `NEWS_QUERY` override):
  ```text
  "{company_name}" OR "{ticker} stock" OR "NYSE:{ticker}" OR "NASDAQ:{ticker}" when:3d
  ```
- When `company_name` is blank: `"{ticker} stock" OR "NYSE:{ticker}" OR "NASDAQ:{ticker}" when:3d`.

### 3.2 Exclusion & Noise Filters
- **`TICKER_EXCLUDE_PATTERNS`:**
  - `EROC`: `\b(race\s+of\s+champions|formula\s*1|\bf1\b|vettel|loeb|motorsport|esports|sim\s+racing)\b`
  - `RKT`: `\b(reckitt|benckiser|lse:\s*rkt|dettol|durex|lysol|enfamil|spacex|starship|blue\s+origin|nasa|amazon\s+leo|launch\s+vehicle|orbital|reusability|artemis|missile)\b`
  - `BE`: `\b(be\.ne|belgium)\b`
- **`NOISE_PATTERN`:** Rejects option contract tickers, Yahoo quote/history nav pages (`stock\s+price,\s*news,\s*quote\s*(?:&|and)\s*history`), 2x leveraged ETF wrappers, auto-generated SEO fluff (`what\s+is\s+driving\s+fresh\s+attention\s+now\s*-\s*simply\s+wall\s+st`, `stocks\s+to\s+(?:add\s+to\s+your\s+watchlist|research)\s*-\s*marketbeat`, `breaks?\s+below\s+\$[\d.]+\s+support\s*-\s*stock\s+traders\s+daily`).
- **Generic Relevance Guard (`is_headline_relevant(title, ticker, company_name, source)`):**
  - Finnhub `/company-news` items are pre-tagged by ticker (still subject to `TICKER_EXCLUDE_PATTERNS` & `NOISE_PATTERN`).
  - Google News RSS items **MUST** match either:
    - The full `company_name` (or its distinctive non-generic core phrase, e.g. `"Nebius"`, `"Bloom Energy"`, `"Rocket Companies"`, `"ERock"`), OR
    - The exact uppercase/boundary ticker alongside a finance context word (`stock`, `shares`, `nyse`, `nasdaq`, `earnings`, `quarter`, `guidance`, `analyst`, `target`, `ipo`, `sec`, `short`, `puts`, `calls`, `rally`, `selloff`, `inc`, `corp`, `group`, `holdings`, `ceo`, `cfo`), OR
    - A ticker wrapped in parentheses `(NBIS)` / `(EROC)` / `(RKT)` / `(BE)` or exchange prefix `NYSE:RKT` / `NASDAQ:NBIS`.
  - Headlines failing this check (e.g., `"Amazon Leo needs rockets!"`, `"Vettel loses out to Loeb in Race Of Champions"`) are dropped automatically for **every** watchlist ticker.

---

## 4. Publisher-Suffix-Invariant Deduplication (`normalize_headline_key`)

Google News appends ` - <Publisher>` or ` | <Publisher>` to titles, causing short titles (`< 60` chars) to bypass prefix deduplication against Finnhub/Yahoo copies (e.g., `"Why Nebius Stock Is Likely to Struggle in 2027"` vs. `"Why Nebius Stock Is Likely to Struggle in 2027 - The Motley Fool"`).

1. Strip trailing ` - <Publisher>` / ` — <Publisher>` / ` | <Publisher>` suffix (up to 45 chars after final separator).
2. Lowercase, collapse non-alphanumerics to single spaces, and check **both**:
   - Exact normalized stem match (`stem[:70]`), AND
   - Token-Jaccard similarity `>= 0.80` against previously kept headlines (for stems with `>= 4` tokens).
3. Keep the earliest-sorted (newest / primary Finnhub) copy; dropped duplicates **MUST NOT** double-count headline sentiment.

---

## 5. Subject vs. Peer Read-Through Catalyst Tagging & Calibrated Sentiment

### 5.1 Subject vs. Peer Read-Through Tagging
- Every headline is checked against `CATALYST_RULES` (`EARNINGS`, `CAPACITY / DC`, `CONTRACTS`, `SOTP / ASSETS`, `ANALYST`, `FINANCING`).
- If a headline has catalyst tags AND explicitly mentions a configured peer (e.g., `CoreWeave` / `CRWV`) while **not** mentioning the subject ticker or company name, tag it with `item["is_peer_readthrough"] = True` and prefix `[PEER READ-THROUGH]` so peer backlog news is never confused with the subject company's own contract win.

### 5.2 Calibrated Headline Sentiment (`compute_headline_sentiment`)
- Expanded `BEARISH_WORDS` includes: `struggle|struggling|burst|bubble|puts|short|shorts|breaks?\s+below|plunge|plunges|lawsuit|probe|investigation|overvalued|cash\s+burn|insolven|default|bankrupt|layoffs?|caution` (in addition to `sell|downgrade|miss|cut|delay|crater|tumble|slump|dilution|risk|concern|warning|headwind|selloff|drop`).
- Expanded `BULLISH_WORDS` includes: `breakout|breaks?\s+above|expansion|expands|ramp|ramping|backlog|accelerating|raises?\s+guidance|record\s+revenue` (in addition to `buy|upgrade|outperform|beat|surge|rally|undervalued|bullish|deal|contract|partnership|breakeven|prepayment|funding|growth|soar`).
- Peer read-through headlines are excluded from subject headline sentiment tallies so peer rallies/selloffs don't corrupt the subject's headline sentiment score.
- When `tauric_digest` bullets are present, render Tauric digest polarity summary (`Tauric Digest: X+ / Y−`) alongside headline sentiment in `Headline Sentiment`.

---

## 6. Tauric Qualitative Brief Staleness Guards

| Feed | Date Field | Staleness Threshold | Provenance / Rendering Action |
| :--- | :--- | :---: | :--- |
| `tauric_digest` | `digest_date` (or `generated_at[:10]`) | `> 14` days | Mark `status="degraded"`, `reason="stale_digest (>14d)"`, render `_(stale >14d)_` |
| `tauric_thesis` | `generated_at[:10]` | `> 30` days | Mark `status="degraded"`, `reason="stale_thesis (>30d)"`, render `_(stale >30d)_` |
| `tauric_research` | `prepared_for` (or `generated_at[:10]`) | `> 30` days | Mark `status="degraded"`, `reason="stale_research (>30d)"`, render `_(stale >30d)_` |

---

## 7. Mandatory Logic Audit Invariants & Test Traceability

| ID | Invariant | Enforcing Unit Test (`tests/test_monitor_stock_institutional.py`) |
| :--- | :--- | :--- |
| **INV-NEWS-1** | **Zero Yahoo RSS Calls:** `fetch_news` never requests `feeds.finance.yahoo.com`. | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness` |
| **INV-NEWS-2** | **Entity Anti-Collision:** Formula 1 *Race Of Champions* (`EROC`), *SpaceX Starship* & *Amazon Leo needs rockets!* (`RKT`), and Yahoo *quote and history* are all rejected. | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness` |
| **INV-NEWS-3** | **Publisher-Suffix Dedup:** `"Why Nebius Stock Is Likely to Struggle in 2027"` and `"... - The Motley Fool"` collapse to 1 item. | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness` |
| **INV-NEWS-4** | **Peer Read-Through & Sentiment Calibration:** CoreWeave backlog on `NBIS` gets `is_peer_readthrough=True`; `"Why Nebius Stock Is Likely to Struggle in 2027"` + `"AI Bubble May Burst"` score `Bearish` (`>= 2` bearish). | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness` |
| **INV-NEWS-5** | **Tauric Qualitative Staleness:** A 20-day-old Tauric digest or 45-day-old thesis marks provenance `degraded` and annotates `_(stale >14d)_` / `_(stale >30d)_`. | `test_wave3_news_disambiguation_dedup_sentiment_and_tauric_staleness` |
