import tempfile
import unittest
from pathlib import Path

from scripts import verify_gates as vg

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
            "## 4. Verification Commands\n```bash\n# c\npython3 scripts/verify_gates.py\nnode only_local.js\n```\n"
        )
        (root / "web" / "server.js").write_text("")
        (root / ".github" / "workflows" / "ci.yml").write_text("run: python3 scripts/verify_gates.py\n")
        msgs = " | ".join(m for _, m in vg.gate_agents_md(root))
        self.assertIn("scripts/ghost.py", msgs)
        self.assertNotIn("web/server.js", msgs)
        self.assertIn("node only_local.js", msgs)
        self.assertNotIn("verify_gates.py`", msgs)

    def test_repo_workflows_pass_against_real_tree(self):
        root = Path(__file__).resolve().parent.parent
        self.assertEqual(vg.gate_workflows(root), [])
        self.assertEqual(vg.gate_svg_chain(root), [])
        self.assertEqual(vg.gate_skills_catalog(root), [])
        self.assertEqual(vg.gate_agents_md(root), [])


if __name__ == "__main__":
    unittest.main()
