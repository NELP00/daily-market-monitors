import datetime as dt
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.monitors import monitor_gpu_rent as mg

NOW = dt.datetime(2026, 12, 26, 22, 20, tzinfo=dt.timezone.utc)


def _build(nebius=None, coreweave=None, gloom_index=None, ornn_index=None, ornn_otpi=None):
    return mg.build_markdown(
        nebius or {},
        coreweave or {},
        gloom_index or {},
        [],
        [],
        NOW,
        ornn_index=ornn_index,
        ornn_otpi=ornn_otpi,
    )


def _make_otpi_history(start_date: dt.date, values: list[float]) -> list[tuple[str, float]]:
    return [((start_date + dt.timedelta(days=i)).isoformat(), v) for i, v in enumerate(values)]


class TestMonitorGpuRent(unittest.TestCase):
    def test_degrades_gracefully_with_no_provider_data(self):
        md = _build()
        self.assertIn("Cloud GPU Rental Pricing Briefing — 2026-12-27 06:20 HKT", md)
        self.assertIn("> **Collateral Regime: `DATA UNAVAILABLE`**", md)
        self.assertIn("### Feed Provenance & Health", md)
        self.assertNotIn("Recent GPU Compute & Neocloud News", md)
        self.assertNotIn("Broader GPU Market", md)
        self.assertNotIn("### Ornn Token Price Index", md)

    def test_coverage_boundary_is_domain_specific_and_last_section(self):
        md = _build()
        self.assertIn("Coverage Boundary — What Free Public Data Cannot Observe", md)
        boundary = md.split("### Coverage Boundary", 1)[1]
        self.assertIn("Ornn OCPI", boundary)
        self.assertIn("Ornn OTPI", boundary)
        self.assertIn("mix-purged", boundary)
        self.assertIn("Take-or-Pay", boundary)
        self.assertIn("Utilization", boundary)
        # Must be the final `###` section (before the footer) per the repo contract.
        self.assertNotIn("\n### ", boundary)

    def test_summary_rows_match_dashboard_regexes(self):
        # web/server.js extractSummaryMetrics runs unscoped `| **B200** | **$x**` regexes (first match wins).
        # Ornn OCPI rows format settle as `**$x.xx/hr**` and OTPI rows use non-GPU labels with `**$0.xxxx/Mtok**`
        # so the regex MUST match Nebius, never Ornn.
        ornn = {
            "B200": {"settle": 7.73, "date": "2026-12-28", "bloomberg": "ORNNB200", "chg_1d": -0.1, "chg_30d": -18.9, "chg_90d": -4.0},
            "H200 SXM": {"settle": 4.46, "date": "2026-12-28", "bloomberg": "", "chg_1d": -10.4, "chg_30d": -37.4, "chg_90d": -22.0},
            "H100 SXM": {"settle": 2.62, "date": "2026-12-28", "bloomberg": "ORNNH100", "chg_1d": -1.5, "chg_30d": -16.3, "chg_90d": -2.6},
        }
        ornn_otpi = {
            "date": "2026-12-28",
            "classes": {
                "closed": {"latest": 0.6169, "med_5d": 0.6434, "chg_7d": 13.6, "chg_30d": 9.1, "chg_90d": -5.1, "labs_priced": 3, "history": []},
                "open": {"latest": 0.0429, "med_5d": 0.0383, "chg_7d": -17.3, "chg_30d": -38.6, "chg_90d": -60.5, "labs_priced": 8, "history": []},
            },
            "labs": {
                "anthropic": {"latest": 0.7869, "med_5d": 0.7869, "chg_7d": 11.1, "chg_30d": 4.3, "chg_90d": -43.2},
            },
        }
        nebius = {"B200": {"on_demand": 8.5}, "H200 SXM": {"on_demand": 5.4}, "H100 SXM": {"on_demand": 4.5}}
        md = _build(nebius=nebius, ornn_index=ornn, ornn_otpi=ornn_otpi)
        for gpu, expected_px in (("B200", "8.50"), ("H200 SXM", "5.40"), ("H100 SXM", "4.50")):
            m = re.search(rf"\|\s*\*\*{re.escape(gpu)}\*\*\s*\|\s*\*\*\$([\d.]+)\*\*", md)
            self.assertIsNotNone(m, f"{gpu} summary row missing or reformatted")
            self.assertEqual(m.group(1), expected_px, f"{gpu} matched wrong table row (expected Nebius {expected_px})")

    def test_collateral_regime_classification_and_provenance_order(self):
        # DATA UNAVAILABLE when no index/settle/ornn/history exist
        r_na = mg.evaluate_gpu_collateral_regime({}, [], [])
        self.assertEqual(r_na["regime"], "DATA UNAVAILABLE")
        self.assertFalse(r_na["impaired"])

        # STABLE / FIRM with modest List->Settle discount and flat index
        r_ok = mg.evaluate_gpu_collateral_regime(
            {"B300": {"latest": 10.0, "settle_latest": 8.5}},
            [],
            [{"date": "2026-11-26", "b300_idx": "10.0"}, {"date": "2026-12-26", "b300_idx": "9.9"}],
        )
        self.assertEqual(r_ok["regime"], "STABLE / FIRM")
        self.assertEqual(r_ok["drift_source"], "Gloom Index 30D")
        self.assertFalse(r_ok["impaired"])

        # SOFTENING — WATCH on -5.5% drift or -22% List->Settle
        r_soft = mg.evaluate_gpu_collateral_regime(
            {"B200": {"latest": 10.0, "settle_latest": 7.8}},
            [],
            [{"date": "2026-11-26", "b200_idx": "10.0"}, {"date": "2026-12-26", "b200_idx": "9.45"}],
        )
        self.assertEqual(r_soft["regime"], "SOFTENING — WATCH")
        self.assertFalse(r_soft["impaired"])

        # IMPAIRED on <= -8% 30D settle drift from CSV
        hist = [
            {"date": "2026-11-26", "settle_b300": "10.00"},
            {"date": "2026-12-03", "settle_b300": "9.80"},
            {"date": "2026-12-10", "settle_b300": "9.50"},
            {"date": "2026-12-17", "settle_b300": "9.20"},
            {"date": "2026-12-26", "settle_b300": "9.00"},
        ]
        r_imp_drift = mg.evaluate_gpu_collateral_regime({"B300": {"latest": 10.0, "settle_latest": 9.0}}, hist, [])
        self.assertEqual(r_imp_drift["regime"], "IMPAIRED — 0.75x NEOCLOUD HAIRCUT")
        self.assertEqual(r_imp_drift["drift_source"], "CSV Settle 30D")
        self.assertTrue(r_imp_drift["impaired"])
        self.assertLessEqual(r_imp_drift["worst_drift_pct"], -8.0)

        # IMPAIRED on <= -30% List->Settle discount even with zero history
        r_imp_lts = mg.evaluate_gpu_collateral_regime({"H100 SXM": {"latest": 5.0, "settle_latest": 3.4}}, [], [])
        self.assertEqual(r_imp_lts["regime"], "IMPAIRED — 0.75x NEOCLOUD HAIRCUT")
        self.assertTrue(r_imp_lts["impaired"])
        self.assertLessEqual(r_imp_lts["worst_lts_pct"], -30.0)

        # Ornn OCPI 5D-median smoothing suppresses a 1-day holiday outlier spike
        start = dt.date(2026, 11, 20)
        flat_series = [((start + dt.timedelta(days=i)).isoformat(), 8.00) for i in range(40)]
        flat_series[-1] = (flat_series[-1][0], 5.00)  # single-day outlier print
        self.assertEqual(mg._ornn_smoothed_30d_drift(flat_series, target_days=30, window=5), 0.0)

        # Real Ornn 30D softening <= -8% triggers IMPAIRED even when Gloom monthly index is flat
        soft_series = [((start + dt.timedelta(days=i)).isoformat(), 10.00 if i < 20 else 8.80) for i in range(40)]
        r_ornn_imp = mg.evaluate_gpu_collateral_regime(
            {"B200": {"latest": 8.40, "settle_latest": 8.00}},
            [],
            [{"date": "2026-11-26", "b200_idx": "8.40"}, {"date": "2026-12-26", "b200_idx": "8.40"}],
            ornn_index={"B200": {"settle": 8.80, "history": soft_series}},
        )
        self.assertEqual(r_ornn_imp["regime"], "IMPAIRED — 0.75x NEOCLOUD HAIRCUT")
        self.assertEqual(r_ornn_imp["drift_source"], "Ornn OCPI 30D")
        self.assertIn("[Ornn OCPI 30D]", r_ornn_imp["detail"])
        self.assertTrue(r_ornn_imp["impaired"])

        # Markdown contains Collateral Regime banner and Feed Provenance strictly BEFORE Coverage Boundary
        md = _build(
            nebius={"B200": {"on_demand": 8.5}},
            gloom_index={"H100 SXM": {"latest": 5.0, "settle_latest": 3.4}},
        )
        self.assertIn("> **Collateral Regime: `IMPAIRED — 0.75x NEOCLOUD HAIRCUT`**", md)
        self.assertIn("### Feed Provenance & Health", md)
        self.assertLess(md.index("### Feed Provenance & Health"), md.index("### Coverage Boundary"))

    def test_ornn_ocpi_parsing_rendering_and_csv(self):
        daily_payload = json.dumps(
            {
                "success": True,
                "date": "2026-12-28T05:00:00.000Z",
                "data": [
                    {"gpu_type": "B300", "index_value": 9.75, "date": "2026-12-28T05:00:00.000Z"},
                    {"gpu_type": "B200", "index_value": 7.73, "date": "2026-12-28T05:00:00.000Z"},
                    {"gpu_type": "H200", "index_value": 4.46, "date": "2026-12-28T05:00:00.000Z"},
                    {"gpu_type": "H100 SXM", "index_value": 2.62, "date": "2026-12-28T05:00:00.000Z"},
                    {"gpu_type": "A100 SXM4", "index_value": 0.91, "date": "2026-12-28T05:00:00.000Z"},
                    {"gpu_type": "RTX PRO 6000 WS", "index_value": 1.48, "date": "2026-12-28T05:00:00.000Z"},
                    {"gpu_type": "RTX 5090", "index_value": 0.66, "date": "2026-12-28T05:00:00.000Z"},
                ],
            }
        ).encode("utf-8")

        def _hist(v_90: float, v_30: float, v_7: float, v_prev: float, v_last: float) -> bytes:
            return json.dumps(
                {
                    "success": True,
                    "data": [
                        {"timestamp": "2026-09-30T04:00:00.000Z", "index_value": v_90},
                        {"timestamp": "2026-11-28T05:00:00.000Z", "index_value": v_30},
                        {"timestamp": "2026-12-21T05:00:00.000Z", "index_value": v_7},
                        {"timestamp": "2026-12-27T05:00:00.000Z", "index_value": v_prev},
                        {"timestamp": "2026-12-28T05:00:00.000Z", "index_value": v_last},
                    ],
                }
            ).encode("utf-8")

        def fake_http(url: str, *args, **kwargs) -> bytes:
            if url.endswith("/api/daily-index/all"):
                return daily_payload
            if "/B300/" in url:
                return _hist(12.27, 10.00, 10.09, 9.70, 9.75)
            if "/B200/" in url:
                return _hist(8.05, 8.00, 7.84, 7.75, 7.73)
            if "/H200/" in url:
                return _hist(5.72, 4.50, 4.63, 4.40, 4.46)
            if "/H100%20SXM/" in url:
                return _hist(2.69, 2.70, 2.82, 2.66, 2.62)
            if "/A100%20SXM4/" in url:
                return _hist(0.91, 1.04, 0.91, 0.91, 0.91)
            if "/RTX%20PRO%206000%20WS/" in url:
                return _hist(1.48, 1.54, 1.49, 1.48, 1.48)
            raise AssertionError(f"Unexpected URL: {url}")

        fs = {}
        with patch.object(mg, "http_request", side_effect=fake_http):
            ornn = mg.fetch_ornn_ocpi(feed_states=fs)

        self.assertEqual(fs["ornn"]["status"], "ok")
        # Only 6 institutional GPUs kept (consumer RTX 5090 filtered out), all 6 with full delta windows
        self.assertEqual(set(ornn.keys()), {"B300", "B200", "H200 SXM", "H100 SXM", "A100 SXM4", "RTX PRO 6000 WS"})
        self.assertNotIn("RTX 5090", ornn)
        self.assertAlmostEqual(ornn["B300"]["chg_30d"], -2.5, places=1)
        self.assertAlmostEqual(ornn["B300"]["chg_7d"], (9.75 / 10.09 - 1.0) * 100.0, places=1)
        self.assertAlmostEqual(ornn["H100 SXM"]["chg_1d"], -1.5, places=1)
        self.assertAlmostEqual(ornn["H100 SXM"]["chg_7d"], (2.62 / 2.82 - 1.0) * 100.0, places=1)
        self.assertAlmostEqual(ornn["A100 SXM4"]["chg_30d"], (0.91 / 1.04 - 1.0) * 100.0, places=1)
        self.assertAlmostEqual(ornn["RTX PRO 6000 WS"]["chg_7d"], (1.48 / 1.49 - 1.0) * 100.0, places=1)
        self.assertEqual(ornn["H100 SXM"]["bloomberg"], "ORNNH100")

        # Tightened lookback tolerance: a 2-day-old point must NOT masquerade as a 1W (7D) delta
        sparse_series = [("2026-12-26", 8.0), ("2026-12-28", 7.8)]
        self.assertIsNone(mg._compute_series_pct_chg(sparse_series, 7))
        self.assertIsNone(mg._compute_series_pct_chg(sparse_series, 30))

        # Verify 19-column CSV schema (including otpi_closed, otpi_open)
        self.assertEqual(len(mg.HISTORY_COLUMNS), 19)
        for retired_prefix in ("lambda_", "runpod_", "vast_"):
            self.assertFalse(any(c.startswith(retired_prefix) for c in mg.HISTORY_COLUMNS))
        for kept in ("nebius_b200", "coreweave_h100", "settle_b300", "ornn_h100", "otpi_closed", "otpi_open"):
            self.assertIn(kept, mg.HISTORY_COLUMNS)

        md = mg.build_markdown(
            {"B200": {"on_demand": 8.5}, "H100 SXM": {"on_demand": 4.5}},
            {"B200": {"on_demand": 14.38, "spot": 5.01}},
            {"H100 SXM": {"latest": 4.25, "settle_latest": 3.20}},
            [],
            [],
            NOW,
            feed_states=fs,
            ornn_index=ornn,
        )
        self.assertIn("### Ornn Compute Price Index (OCPI — Settled Transacted Trades, 2026-12-28)", md)
        self.assertIn("| GPU | OCPI Settle | DoD (1D) | WoW (1W) | MoM (1M) | 3M (90D) |", md)
        self.assertIn("**$7.73/hr**", md)
        self.assertIn("`ORNNH100`", md)
        self.assertIn("`ORNNB200`", md)
        self.assertIn("### Direct Neocloud Rates ($/GPU-hr)", md)
        self.assertIn("vs Ornn OCPI:", md)
        self.assertIn("Ornn Δ:", md)
        self.assertLess(md.index("### Feed Provenance & Health"), md.index("### Coverage Boundary"))

        with tempfile.TemporaryDirectory() as tmp:
            hp = Path(tmp) / "gpu-rent-history.csv"
            rows = mg.update_history_csv(hp, "2026-12-29", {}, {}, {}, ornn)
            self.assertEqual(list(rows[-1].keys()), mg.HISTORY_COLUMNS)
            self.assertEqual(rows[-1]["ornn_b300"], "9.75")
            self.assertEqual(rows[-1]["ornn_b200"], "7.73")
            self.assertEqual(rows[-1]["ornn_h200"], "4.46")
            self.assertEqual(rows[-1]["ornn_h100"], "2.62")

            svg_path = Path(tmp) / "gpu-rent-trend.svg"
            market_rows = [
                {"date": "2026-12-01", "granularity": "monthly", "b200_idx": "7.84", "h100_idx": "3.96"},
                {"date": "2026-12-29", "granularity": "daily", "b200_idx": "8.42", "h100_idx": "4.25"},
            ]
            # Dual-panel SVG when Ornn history is present
            mg.generate_trend_svg(
                market_rows,
                {"B200": {"on_demand": 8.5}, "H100 SXM": {"on_demand": 4.5}},
                svg_path,
                ornn_index=ornn,
            )
            svg_txt = svg_path.read_text(encoding="utf-8")
            self.assertIn('viewBox="0 0 920 640"', svg_txt)
            self.assertIn("Ornn OCPI 90-Day Transacted GPU Clearing Trend", svg_txt)
            self.assertIn("ORNN OCPI (1D / 1W / 1M)", svg_txt)
            self.assertIn("MARKET INDEX · OCPI · NEBIUS", svg_txt)
            self.assertIn("OCPI $7.73 · NBIS $8.50", svg_txt)

            # Fallback single-panel SVG when Ornn history is absent
            svg_fb = Path(tmp) / "gpu-rent-trend-fb.svg"
            mg.generate_trend_svg(
                market_rows,
                {"B200": {"on_demand": 8.5}, "H100 SXM": {"on_demand": 4.5}},
                svg_fb,
                ornn_index={},
            )
            fb_txt = svg_fb.read_text(encoding="utf-8")
            self.assertIn('viewBox="0 0 880 390"', fb_txt)
            self.assertIn("MARKET INDEX · OCPI · NEBIUS", fb_txt)
            self.assertNotIn("ORNN OCPI (1D / 1W / 1M)", fb_txt)

    def test_ornn_ocpi_degrades_gracefully_on_error(self):
        fs = {}
        with patch.object(mg, "http_request", side_effect=RuntimeError("network down")):
            ornn = mg.fetch_ornn_ocpi(feed_states=fs)

        self.assertEqual(ornn, {})
        self.assertEqual(fs["ornn"]["status"], "unavailable")
        md = mg.build_markdown({}, {}, {}, [], [], NOW, feed_states=fs, ornn_index=ornn)
        self.assertNotIn("### Ornn Compute Price Index", md)
        self.assertIn("Ornn OCPI", md)

    def test_ornn_otpi_parsing_smoothing_rendering_and_csv(self):
        start = dt.date(2026, 9, 29)
        n_days = 91  # 2026-09-29 .. 2026-12-28
        closed_vals = [0.6800 if i < 55 else (0.6000 if i < 80 else 0.6200) for i in range(n_days)]
        open_vals = [0.0950 if i < 55 else (0.0600 if i < 80 else 0.0400) for i in range(n_days)]
        anthropic_vals = [1.4000 if i < 50 else 0.7900 for i in range(n_days)]
        google_vals = [0.6100 if i < 60 else 0.6500 for i in range(n_days)]
        openai_vals = [0.4200] * n_days
        # Inject a single-day +100% model-mix spike 4 days before the latest point
        openai_vals[-5] = 0.8400
        deepseek_vals = [0.0550 if i < 60 else 0.0180 for i in range(n_days)]

        wc_rows = []
        for ds, v in _make_otpi_history(start, closed_vals):
            wc_rows.append({"date": ds, "class": "closed", "indexPerMtok": v, "labsPriced": 3})
        for ds, v in _make_otpi_history(start, open_vals):
            wc_rows.append({"date": ds, "class": "open", "indexPerMtok": v, "labsPriced": 8})

        lab_rows = []
        for lab_key, vals in (
            ("anthropic", anthropic_vals),
            ("google", google_vals),
            ("openai", openai_vals),
            ("deepseek", deepseek_vals),
        ):
            for ds, v in _make_otpi_history(start, vals):
                lab_rows.append({"date": ds, "lab": lab_key, "indexPerMtok": v})

        wc_bytes = json.dumps({"success": True, "access": "public-3mo", "data": wc_rows}).encode("utf-8")
        lab_bytes = json.dumps({"success": True, "access": "public-3mo", "data": lab_rows}).encode("utf-8")

        def fake_http(url: str, *args, **kwargs) -> bytes:
            if "/api/otpi/weight-class" in url:
                return wc_bytes
            if "/api/otpi?" in url:
                return lab_bytes
            raise AssertionError(f"Unexpected URL: {url}")

        fs = {}
        with patch.object(mg, "http_request", side_effect=fake_http):
            otpi = mg.fetch_ornn_otpi(now_utc=dt.datetime(2026, 12, 29, 5, 0, tzinfo=dt.timezone.utc), feed_states=fs)

        self.assertEqual(fs["ornn_otpi"]["status"], "ok")
        self.assertEqual(otpi["date"], "2026-12-28")
        self.assertAlmostEqual(otpi["classes"]["closed"]["med_5d"], 0.6200, places=4)
        self.assertAlmostEqual(otpi["classes"]["open"]["med_5d"], 0.0400, places=4)
        self.assertAlmostEqual(otpi["classes"]["closed"]["chg_30d"], (0.62 / 0.60 - 1.0) * 100.0, places=1)
        self.assertAlmostEqual(otpi["classes"]["open"]["chg_90d"], (0.04 / 0.095 - 1.0) * 100.0, places=1)
        # Single-day +100% spike on OpenAI must be completely damped by 5D-median smoothing
        self.assertAlmostEqual(otpi["labs"]["openai"]["med_5d"], 0.4200, places=4)
        self.assertAlmostEqual(otpi["labs"]["openai"]["chg_7d"], 0.0, places=1)
        self.assertAlmostEqual(otpi["labs"]["openai"]["chg_30d"], 0.0, places=1)

        md = mg.build_markdown(
            {"B200": {"on_demand": 8.5}},
            {},
            {},
            [],
            [],
            NOW,
            feed_states=fs,
            ornn_otpi=otpi,
        )
        self.assertIn("### Ornn Token Price Index (OTPI — Inference Output Pricing, 2026-12-28)", md)
        self.assertIn("| **Closed Composite** | **$0.6200/Mtok** | $0.6200 |", md)
        self.assertIn("| **Open Composite** | **$0.0400/Mtok** | $0.0400 |", md)
        self.assertIn("3 closed labs", md)
        self.assertIn("8 open-weight labs", md)
        self.assertIn("Closed / Open Frontier Premium:", md)
        self.assertIn("**15.5×**", md)
        self.assertIn("Bifurcated — closed-lab frontier pricing resilient", md)
        self.assertIn("- **Inference Output (Ornn OTPI 5D Med):** Closed **$0.6200/Mtok**", md)
        self.assertLess(md.index("### Ornn Token Price Index"), md.index("### Pricing Power & Collateral Spread Signals"))
        self.assertLess(md.index("### Feed Provenance & Health"), md.index("### Coverage Boundary"))

        with tempfile.TemporaryDirectory() as tmp:
            hp = Path(tmp) / "gpu-rent-history.csv"
            rows = mg.update_history_csv(hp, "2026-12-29", {}, {}, {}, {}, otpi)
            self.assertEqual(list(rows[-1].keys()), mg.HISTORY_COLUMNS)
            self.assertEqual(rows[-1]["otpi_closed"], "0.6200")
            self.assertEqual(rows[-1]["otpi_open"], "0.0400")

    def test_ornn_otpi_degrades_gracefully_on_partial_and_total_error(self):
        wc_bytes = json.dumps(
            {
                "success": True,
                "access": "public-3mo",
                "data": [
                    {"date": "2026-12-27", "class": "closed", "indexPerMtok": 0.65, "labsPriced": 3},
                    {"date": "2026-12-28", "class": "closed", "indexPerMtok": 0.62, "labsPriced": 3},
                    {"date": "2026-12-27", "class": "open", "indexPerMtok": 0.045, "labsPriced": 8},
                    {"date": "2026-12-28", "class": "open", "indexPerMtok": 0.042, "labsPriced": 8},
                ],
            }
        ).encode("utf-8")

        def partial_http(url: str, *args, **kwargs) -> bytes:
            if "/api/otpi/weight-class" in url:
                return wc_bytes
            raise RuntimeError("per-lab timeout")

        fs_partial = {}
        with patch.object(mg, "http_request", side_effect=partial_http):
            otpi_partial = mg.fetch_ornn_otpi(feed_states=fs_partial)

        self.assertEqual(fs_partial["ornn_otpi"]["status"], "degraded")
        self.assertIn("closed", otpi_partial["classes"])
        self.assertEqual(otpi_partial["labs"], {})
        md_partial = mg.build_markdown({}, {}, {}, [], [], NOW, feed_states=fs_partial, ornn_otpi=otpi_partial)
        self.assertIn("### Ornn Token Price Index", md_partial)
        self.assertIn("Closed Composite", md_partial)
        self.assertNotIn("| **Anthropic** |", md_partial)

        fs_total = {}
        with patch.object(mg, "http_request", side_effect=RuntimeError("network down")):
            otpi_total = mg.fetch_ornn_otpi(feed_states=fs_total)

        self.assertEqual(otpi_total, {})
        self.assertEqual(fs_total["ornn_otpi"]["status"], "unavailable")
        md_total = mg.build_markdown({}, {}, {}, [], [], NOW, feed_states=fs_total, ornn_otpi=otpi_total)
        self.assertNotIn("### Ornn Token Price Index", md_total)
        self.assertIn("Ornn OTPI", md_total)

    def test_ornn_otpi_trend_svg_and_template_embedding(self):
        import xml.etree.ElementTree as ET

        # 1. Rolling median damps a single-day spike cleanly
        noisy = [
            ("2026-12-01", 0.40),
            ("2026-12-02", 0.40),
            ("2026-12-03", 0.90),  # spike
            ("2026-12-04", 0.40),
            ("2026-12-05", 0.40),
        ]
        med = mg._rolling_median_series(noisy, window=5)
        self.assertEqual(len(med), 5)
        self.assertAlmostEqual(med[-1][1], 0.40, places=4)

        # 2. Dual-panel OTPI SVG writes valid XML with expected labels & moat ratio
        start = dt.date(2026, 9, 29)
        n_days = 91
        otpi = {
            "date": "2026-12-28",
            "classes": {
                "closed": {
                    "latest": 0.62,
                    "med_5d": 0.64,
                    "chg_7d": 12.0,
                    "chg_30d": 9.1,
                    "chg_90d": -5.1,
                    "history": _make_otpi_history(start, [0.68 - 0.0005 * i for i in range(n_days)]),
                },
                "open": {
                    "latest": 0.04,
                    "med_5d": 0.038,
                    "chg_7d": -17.3,
                    "chg_30d": -38.6,
                    "chg_90d": -60.5,
                    "history": _make_otpi_history(start, [0.095 - 0.0006 * i for i in range(n_days)]),
                },
            },
            "labs": {
                "anthropic": {
                    "latest": 0.79,
                    "med_5d": 0.79,
                    "chg_7d": 11.1,
                    "chg_30d": 4.3,
                    "chg_90d": -43.2,
                    "history": _make_otpi_history(start, [1.40 - 0.006 * i for i in range(n_days)]),
                },
                "google": {
                    "latest": 0.65,
                    "med_5d": 0.655,
                    "chg_7d": -2.7,
                    "chg_30d": -10.6,
                    "chg_90d": 7.3,
                    "history": _make_otpi_history(start, [0.61 + 0.0005 * i for i in range(n_days)]),
                },
                "openai": {
                    "latest": 0.43,
                    "med_5d": 0.426,
                    "chg_7d": 10.0,
                    "chg_30d": 29.3,
                    "chg_90d": -4.6,
                    "history": _make_otpi_history(start, [0.45 - 0.0002 * i for i in range(n_days)]),
                },
                "deepseek": {
                    "latest": 0.018,
                    "med_5d": 0.018,
                    "chg_7d": -15.6,
                    "chg_30d": -39.0,
                    "chg_90d": -68.2,
                    "history": _make_otpi_history(start, [0.055 - 0.0004 * i for i in range(n_days)]),
                },
            },
        }
        with tempfile.TemporaryDirectory() as tmp:
            svg_path = Path(tmp) / "gpu-rent-otpi-trend.svg"
            ok = mg.generate_otpi_trend_svg(otpi, svg_path)
            self.assertTrue(ok)
            self.assertTrue(svg_path.exists())
            svg_txt = svg_path.read_text(encoding="utf-8")
            ET.fromstring(svg_txt)  # Must be valid XML
            for expected in ("Ornn OTPI", "Closed Comp", "Anthropic", "Open Comp", "DeepSeek", "C/O Moat", "×"):
                self.assertIn(expected, svg_txt)

            # 3. Graceful skip on None / empty data (must not create file)
            empty_path = Path(tmp) / "empty-otpi.svg"
            self.assertFalse(mg.generate_otpi_trend_svg(None, empty_path))
            self.assertFalse(mg.generate_otpi_trend_svg({}, empty_path))
            self.assertFalse(empty_path.exists())

        # 4. Template embedding controlled strictly by otpi_chart_url
        url = "https://example.com/gpu-rent-otpi-trend.svg"
        md_with = mg.build_markdown({}, {}, {}, [], [], NOW, ornn_otpi=otpi, otpi_chart_url=url)
        self.assertIn(f"![Ornn Token Price Index (OTPI) Trend]({url})", md_with)
        self.assertLess(md_with.index("### Ornn Token Price Index"), md_with.index(url))
        self.assertLess(md_with.index(url), md_with.index("| **Closed Composite** |"))

        md_without = mg.build_markdown({}, {}, {}, [], [], NOW, ornn_otpi=otpi, otpi_chart_url=None)
        self.assertNotIn("![Ornn Token Price Index (OTPI) Trend]", md_without)


if __name__ == "__main__":
    unittest.main()
