"""Unit tests for Firestore sync helper and short GitHub Issue comment formatter."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts.ops.github_issues import GitHubIssueTracker, format_short_issue_comment
from scripts.ops.sync_firestore import collect_artifacts, format_short_comment, pull_csvs, push_artifacts


class TestSyncFirestoreAndShortIssues(unittest.TestCase):
    def test_collect_artifacts_uses_strict_regexes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            (data_dir / "gpu-rent-history.csv").write_text("date,val\n2026-12-31,1\n", encoding="utf-8")
            (data_dir / "new-theme-history.csv").write_text("date,val\n2026-12-31,2\n", encoding="utf-8")
            (data_dir / "BAD.csv").write_text("nope", encoding="utf-8")
            (data_dir / "weird_name.csv").write_text("nope", encoding="utf-8")
            (data_dir / ".hidden.csv").write_text("nope", encoding="utf-8")
            (data_dir / "gpu-rent-trend.svg").write_text("<svg/>", encoding="utf-8")
            (data_dir / "new-theme-trend.svg").write_text("<svg/>", encoding="utf-8")
            (data_dir / "BAD.svg").write_text("<svg/>", encoding="utf-8")
            (data_dir / "notes.txt").write_text("skip", encoding="utf-8")
            rep_dir = data_dir / "reports"
            rep_dir.mkdir()
            (rep_dir / "index.json").write_text(
                json.dumps({"gpu-rent": {"updatedAt": "2026-12-31T22:30:00Z"}}),
                encoding="utf-8",
            )
            (rep_dir / "gpu-rent.md").write_text("# GPU Rent\n", encoding="utf-8")
            (rep_dir / "BAD_ID!.md").write_text("skip", encoding="utf-8")

            payload = collect_artifacts(data_dir)
            self.assertEqual(sorted(payload["csvs"].keys()), ["gpu-rent-history.csv", "new-theme-history.csv"])
            self.assertEqual(sorted(payload["charts"].keys()), ["gpu-rent-trend.svg", "new-theme-trend.svg"])
            self.assertEqual(list(payload["reports"].keys()), ["gpu-rent"])
            self.assertEqual(payload["reports"]["gpu-rent"]["updatedAt"], "2026-12-31T22:30:00Z")
            self.assertTrue(payload["mergeIndex"])

    def test_push_artifacts_sends_one_request_per_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            (data_dir / "a-history.csv").write_text("date,val\n2026-12-31,1\n", encoding="utf-8")
            (data_dir / "a-trend.svg").write_text("<svg/>", encoding="utf-8")
            rep_dir = data_dir / "reports"
            rep_dir.mkdir()
            (rep_dir / "index.json").write_text(json.dumps({"a": {"updatedAt": "2026-12-31T00:00:00Z"}}), encoding="utf-8")
            (rep_dir / "a.md").write_text("# A\n", encoding="utf-8")
            (rep_dir / "b.md").write_text("# B\n", encoding="utf-8")

            seen: list[dict[str, object]] = []

            def fake_http(
                url: str,
                *,
                method: str = "GET",
                token: str,
                payload: dict[str, object] | None = None,
                timeout: int = 30,
            ) -> dict[str, object]:
                assert method == "POST"
                assert url.endswith("/internal/sync/ingest")
                assert payload is not None
                seen.append(payload)
                return {
                    "ok": True,
                    "written": {
                        "csvs": len(payload.get("csvs", {})) if isinstance(payload.get("csvs"), dict) else 0,
                        "charts": len(payload.get("charts", {})) if isinstance(payload.get("charts"), dict) else 0,
                        "reports": len(payload.get("reports", {})) if isinstance(payload.get("reports"), dict) else 0,
                        "index": "reportsIndex" in payload,
                    },
                    "updatedAt": "2027-01-01T00:00:00Z",
                }

            with mock.patch("scripts.ops.sync_firestore._http_json", side_effect=fake_http):
                res = push_artifacts(dashboard_url="https://example.com", token="tok", data_dir=data_dir)
            self.assertEqual(len(seen), 5)  # 1 csv + 1 svg + 2 reports + 1 index
            self.assertEqual(res["written"], {"csvs": 1, "charts": 1, "reports": 2, "index": True})
            self.assertEqual(res["requests"], 5)

    def test_pull_csvs_writes_only_regex_valid_names(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            fake_resp = {
                "csvs": {
                    "ai-credit-history.csv": "date,orcl\n2026-12-31,100\n",
                    "new-theme.csv": "date,x\n2026-12-31,1\n",
                    "../escape.csv": "evil",
                    "UPPER.csv": "bad",
                }
            }
            with mock.patch("scripts.ops.sync_firestore._http_json", return_value=fake_resp):
                count = pull_csvs(dashboard_url="https://example.com", token="tok", data_dir=data_dir)
            self.assertEqual(count, 2)
            self.assertTrue((data_dir / "ai-credit-history.csv").exists())
            self.assertTrue((data_dir / "new-theme.csv").exists())
            self.assertFalse((data_dir.parent / "escape.csv").exists())
            self.assertFalse((data_dir / "UPPER.csv").exists())

    def test_short_comments_exclude_full_body(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            digest = Path(td) / "ai-credit-digest.md"
            digest.write_text("# AI Credit 2026-12-31\n\nSECRET TAURIC PROSE SHOULD NOT APPEAR\n", encoding="utf-8")
            c1 = format_short_comment("ai-credit", digest)
            c2 = format_short_issue_comment("ai-credit", digest)
            for c in (c1, c2):
                self.assertIn("2026-12-31", c)
                self.assertIn("https://daily-market-monitors.cloud.run", c)
                self.assertNotIn("SECRET TAURIC PROSE", c)

    def test_issue_tracker_comments_short_text(self) -> None:
        seen_body: list[str] = []

        def fake_run(cmd: list[str], env: dict[str, str], check: bool = True) -> None:
            idx = cmd.index("--body-file")
            seen_body.append(Path(cmd[idx + 1]).read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as td:
            digest = Path(td) / "gpu-rent-digest.md"
            digest.write_text("# GPU Rent 2026-12-31\n\nLONG PRIVATE REPORT BODY\n", encoding="utf-8")
            tracker = GitHubIssueTracker({"GPU": "7"}, runner=fake_run)
            tracker.comment("7", digest, {})
            self.assertEqual(len(seen_body), 1)
            self.assertIn("gpu-rent", seen_body[0])
            self.assertIn("https://daily-market-monitors.cloud.run", seen_body[0])
            self.assertNotIn("LONG PRIVATE REPORT BODY", seen_body[0])


if __name__ == "__main__":
    unittest.main()
