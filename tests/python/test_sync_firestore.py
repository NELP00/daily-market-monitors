"""Unit tests for Firestore sync helper and short GitHub Issue comment formatter."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts.ops.github_issues import GitHubIssueTracker, format_short_issue_comment
from scripts.ops.sync_firestore import collect_artifacts, format_short_comment, pull_csvs


class TestSyncFirestoreAndShortIssues(unittest.TestCase):
    def test_collect_artifacts_filters_allowlists(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            (data_dir / "gpu-rent-history.csv").write_text("date,val\n2026-12-31,1\n", encoding="utf-8")
            (data_dir / "rogue.csv").write_text("nope", encoding="utf-8")
            (data_dir / "gpu-rent-trend.svg").write_text("<svg/>", encoding="utf-8")
            (data_dir / "bad.svg").write_text("<svg/>", encoding="utf-8")
            rep_dir = data_dir / "reports"
            rep_dir.mkdir()
            (rep_dir / "index.json").write_text(
                json.dumps({"gpu-rent": {"updatedAt": "2026-12-31T22:30:00Z"}}),
                encoding="utf-8",
            )
            (rep_dir / "gpu-rent.md").write_text("# GPU Rent\n", encoding="utf-8")
            (rep_dir / "BAD_ID!.md").write_text("skip", encoding="utf-8")

            payload = collect_artifacts(data_dir)
            self.assertEqual(list(payload["csvs"].keys()), ["gpu-rent-history.csv"])
            self.assertEqual(list(payload["charts"].keys()), ["gpu-rent-trend.svg"])
            self.assertEqual(list(payload["reports"].keys()), ["gpu-rent"])
            self.assertEqual(payload["reports"]["gpu-rent"]["updatedAt"], "2026-12-31T22:30:00Z")
            self.assertTrue(payload["mergeIndex"])

    def test_pull_csvs_writes_only_allowlisted_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            fake_resp = {
                "csvs": {
                    "ai-credit-history.csv": "date,orcl\n2026-12-31,100\n",
                    "../escape.csv": "evil",
                }
            }
            with mock.patch("scripts.ops.sync_firestore._http_json", return_value=fake_resp):
                count = pull_csvs(dashboard_url="https://example.com", token="tok", data_dir=data_dir)
            self.assertEqual(count, 1)
            self.assertTrue((data_dir / "ai-credit-history.csv").exists())
            self.assertFalse((data_dir.parent / "escape.csv").exists())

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
