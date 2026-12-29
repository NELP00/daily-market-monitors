import tempfile
import unittest
from pathlib import Path

from scripts.ops import verify_gates as vg

SERVER = """
const MACRO_MONITORS = [
  { id: 'gpu-rent', scheduleHkt: '06:20 HKT' },
];
"""


def _workflow(cron: str, retry: bool = True, skip: bool = True) -> str:
    push = "for attempt in 1 2 3; do git push; done" if retry else "git push"
    msg = "[skip ci]" if skip else ""
    return f"on:\n  schedule:\n    - cron: '{cron}'\nrun: |\n  git commit -m x {msg}\n  {push}\n"


class TestVerifyGates(unittest.TestCase):
    def _root(self, workflows: dict[str, str]) -> Path:
        tmp = Path(tempfile.mkdtemp())
        wf_dir = tmp / ".github" / "workflows"
        wf_dir.mkdir(parents=True)
        (tmp / "web").mkdir()
        (tmp / "web" / "server.js").write_text(SERVER)
        for name, text in workflows.items():
            (wf_dir / name).write_text(text)
        return tmp

    def test_boundary_heading_regexes(self):
        self.assertTrue(vg.BOUNDARY_HEADING_RE.search("x\n### Coverage Boundary — What\n"))
        self.assertTrue(vg.BOUNDARY_HEADING_RE.search("### 7. Coverage Boundary — What\n"))
        self.assertFalse(vg.BOUNDARY_HEADING_RE.search("see Coverage Boundary below"))
        self.assertTrue(vg.BOUNDARY_SRC_RE.search('lines.append("### Coverage Boundary — What")'))
        self.assertTrue(vg.BOUNDARY_SRC_RE.search('f"### {n}. Coverage Boundary — What"'))

    def test_frontmatter_parse(self):
        fm = vg.parse_frontmatter("---\nname: a-b\ndescription: Does things\n---\n# body")
        self.assertEqual(fm, {"name": "a-b", "description": "Does things"})
        self.assertEqual(vg.parse_frontmatter("# no frontmatter"), {})

    def test_workflow_gate_accepts_good_schedule(self):
        root = self._root({"gpu-rent-daily-monitor.yml": _workflow("20 22 * * *")})
        self.assertEqual(vg.gate_workflows(root), [])

    def test_workflow_gate_flags_collision_slot_retry_skipci_and_hkt_drift(self):
        root = self._root(
            {
                "gpu-rent-daily-monitor.yml": _workflow("25 22 * * *", retry=False),  # HKT drift + no retry
                "b-daily-monitor.yml": _workflow("25 22 * * *", skip=False),  # collision + no skip ci
                "c-daily-monitor.yml": _workflow("50 21 * * *"),  # outside 22:00-22:45
            }
        )
        msgs = " | ".join(m for _, m in vg.gate_workflows(root))
        self.assertIn("no retry loop", msgs)
        self.assertIn("collides with", msgs)
        self.assertIn("scheduleHkt", msgs)
        self.assertIn("[skip ci]", msgs)
        self.assertIn("outside 22:00-22:45", msgs)

    def test_agents_md_gate_flags_missing_path_and_command_not_in_ci(self):
        root = self._root({})
        (root / "AGENTS.md").write_text(
            "See `scripts/ghost.py` and `web/server.js`.\n"
            "## 4. Verification Commands\n```bash\n# c\npython3 scripts/ops/verify_gates.py\nnode only_local.js\n```\n"
        )
        (root / "web" / "server.js").write_text("")
        (root / ".github" / "workflows" / "ci.yml").write_text("run: python3 scripts/ops/verify_gates.py\n")
        msgs = " | ".join(m for _, m in vg.gate_agents_md(root))
        self.assertIn("scripts/ghost.py", msgs)
        self.assertNotIn("web/server.js", msgs)
        self.assertIn("node only_local.js", msgs)
        self.assertNotIn("verify_gates.py`", msgs)

    def test_workflow_gate_validates_composite_action(self):
        wf = "on:\n  schedule:\n    - cron: '20 22 * * *'\nsteps:\n  - uses: ./.github/actions/commit-monitor-data\n"
        root = self._root({"gpu-rent-daily-monitor.yml": wf})
        msgs_missing = " | ".join(m for _, m in vg.gate_workflows(root))
        self.assertIn("missing commit-monitor-data", msgs_missing)

        action_dir = root / ".github" / "actions" / "commit-monitor-data"
        action_dir.mkdir(parents=True)
        (action_dir / "action.yml").write_text("run: |\n  git commit -m 'x [skip ci]'\n  for attempt in 1 2; do git push; done\n")
        self.assertEqual(vg.gate_workflows(root), [])

        (action_dir / "action.yml").write_text("run: |\n  git commit -m 'x'\n  git push\n")
        msgs_bad = " | ".join(m for _, m in vg.gate_workflows(root))
        self.assertIn("[skip ci]", msgs_bad)
        self.assertIn("no retry loop", msgs_bad)

    def test_dependency_policy_gate(self):
        root = self._root({})
        mon_dir = root / "scripts" / "monitors"
        ops_dir = root / "scripts" / "ops"
        mon_dir.mkdir(parents=True)
        ops_dir.mkdir(parents=True)
        (root / "pyproject.toml").write_text(
            '[project]\nname = "x"\ndependencies = ["httpx>=0.27", "beautifulsoup4>=4.12"]\n'
        )
        (root / "uv.lock").write_text("version = 1\n")
        (mon_dir / "monitor_a.py").write_text("import httpx\nfrom bs4 import BeautifulSoup\n")
        (ops_dir / "verify_gates.py").write_text("import tomllib\n")
        (root / "web" / "package.json").write_text('{"name":"w"}\n')
        self.assertEqual(vg.gate_dependency_policy(root), [])

        (mon_dir / "monitor_a.py").write_text("import pandas\n")
        msgs = " | ".join(m for _, m in vg.gate_dependency_policy(root))
        self.assertIn("unapproved import `pandas`", msgs)

        (mon_dir / "monitor_a.py").write_text("import httpx\n")
        (ops_dir / "verify_gates.py").write_text("import httpx\n")
        (root / "uv.lock").unlink()
        (root / "web" / "package.json").write_text('{"dependencies":{"express":"4.0"}}\n')
        msgs2 = " | ".join(m for _, m in vg.gate_dependency_policy(root))
        self.assertIn("uv.lock is missing", msgs2)
        self.assertIn("verify_gates.py must stay stdlib-only", msgs2)
        self.assertIn("npm dependencies", msgs2)

    def test_repo_workflows_pass_against_real_tree(self):
        root = Path(__file__).resolve().parents[2]
        self.assertEqual(vg.gate_workflows(root), [])
        self.assertEqual(vg.gate_svg_chain(root), [])
        self.assertEqual(vg.gate_dependency_policy(root), [])
        self.assertEqual(vg.gate_skills_catalog(root), [])
        self.assertEqual(vg.gate_agents_md(root), [])


if __name__ == "__main__":
    unittest.main()
