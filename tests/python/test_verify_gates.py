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

    def test_workflow_gate_flags_missing_dag_slot_retry_and_skipci(self):
        root_missing = self._root({})
        msgs_missing = " | ".join(m for _, m in vg.gate_workflows(root_missing))
        self.assertIn("missing unified daily DAG workflow", msgs_missing)

        root = self._root(
            {
                "daily-monitors-dag.yml": _workflow("50 21 * * *", retry=False, skip=False),
            }
        )
        msgs = " | ".join(m for _, m in vg.gate_workflows(root))
        self.assertIn("outside 22:00-22:45", msgs)
        self.assertIn("scheduleHkt", msgs)
        self.assertIn("[skip ci]", msgs)
        self.assertIn("no retry loop", msgs)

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
        root = self._root({"daily-monitors-dag.yml": wf})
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

    def test_architecture_and_docs_gate(self):
        root = self._root({})
        common_dir = root / "scripts" / "common"
        core_dir = common_dir / "core_analysis"
        adapters_dir = common_dir / "adapters"
        mon_dir = root / "scripts" / "monitors"
        arch_dir = root / "docs" / "architecture"
        spec_alpha = root / "docs" / "specs" / "alpha"
        core_dir.mkdir(parents=True)
        adapters_dir.mkdir(parents=True)
        mon_dir.mkdir(parents=True)
        arch_dir.mkdir(parents=True)
        spec_alpha.mkdir(parents=True)
        (mon_dir / "monitor_alpha.py").write_text("# alpha\n")
        (mon_dir / "monitor_beta.py").write_text("# beta\n")
        (core_dir / "parsing.py").write_text("import re\n")
        (arch_dir / "clean.md").write_text("# Clean\n```md\n[ignored](not-a-real-file.md)\n```\n")
        (spec_alpha / "spec.md").write_text(
            "# Alpha\nSee [clean](../../architecture/clean.md)\n"
            "Runtime: Python 3.12 **standard library only**\n"
        )
        (root / "docs" / "specs" / "orphan.md").write_text("# Orphan\n")
        (root / "docs" / "README.md").write_text(
            "[alpha](./specs/alpha/spec.md)\n"
            "[broken](./specs/alpha/missing.md)\n"
        )

        # Violate Layer 0 (hysteresis.py included) with external import and outward Layer 1 import
        (core_dir / "hysteresis.py").write_text(
            "import httpx\nfrom scripts.common import transport\nfrom ..transport.errors import classify_fetch_error\n"
        )
        (core_dir / "models.py").write_text("from scripts.ops import run_daily_dag\n")
        # Violate Layer 1 outward dependency via absolute and relative imports
        (adapters_dir / "rss.py").write_text("import scripts.monitors.monitor_stock\nfrom ...ops import github_issues\n")
        (adapters_dir / "finviz.py").write_text("from scripts import monitors\n")
        msgs = " | ".join(m for _, m in vg.gate_architecture_and_docs(root))
        self.assertIn("imports forbidden adapter `httpx`", msgs)
        self.assertIn("imports Layer 1 adapter `scripts.common.transport`", msgs)
        self.assertIn("imports Layer 1 adapter `..transport.errors`", msgs)
        self.assertIn(
            "scripts/common/core_analysis/models.py: Layer 0 domain module imports outward layer `scripts.ops`",
            msgs,
        )
        self.assertIn("scripts/common/adapters/rss.py: Layer 1 adapter imports outward layer `scripts.monitors.monitor_stock`", msgs)
        self.assertIn("scripts/common/adapters/rss.py: Layer 1 adapter imports outward layer `...ops`", msgs)
        self.assertIn("scripts/common/adapters/finviz.py: Layer 1 adapter imports outward layer `scripts.monitors`", msgs)
        self.assertIn("broken relative link `./specs/alpha/missing.md`", msgs)
        self.assertNotIn("not-a-real-file.md", msgs)
        self.assertIn("monitor_beta.py: missing spec docs under docs/specs/beta/", msgs)
        self.assertIn("docs/architecture/clean.md: not linked from docs/README.md", msgs)
        self.assertIn("docs/specs/orphan.md: not linked from docs/README.md", msgs)
        self.assertIn("stale stdlib-only claim", msgs)

        # Fix all violations -> clean pass
        (core_dir / "hysteresis.py").write_text("from scripts.common.core_analysis.parsing import clean_text\n")
        (core_dir / "models.py").write_text("from typing import Any\n")
        (adapters_dir / "rss.py").write_text("import xml.etree.ElementTree as ET\n")
        (adapters_dir / "finviz.py").write_text("from scripts.common.transport.errors import is_http_auth_or_blocked\n")
        (spec_alpha / "spec.md").write_text("# Alpha\nSee [clean](../../architecture/clean.md)\n")
        (root / "docs" / "specs" / "orphan.md").unlink()
        spec_beta = root / "docs" / "specs" / "beta"
        spec_beta.mkdir(parents=True)
        (spec_beta / "spec.md").write_text("# Beta\n")
        (root / "docs" / "README.md").write_text(
            "[clean](./architecture/clean.md)\n"
            "[alpha](./specs/alpha/spec.md)\n"
            "[beta](./specs/beta/spec.md)\n"
        )
        self.assertEqual(vg.gate_architecture_and_docs(root), [])

    def test_layer0_provider_tokens_extra_imports_and_unclassified_module(self):
        root = self._root({})
        common_dir = root / "scripts" / "common"
        core_dir = common_dir / "core_analysis"
        core_dir.mkdir(parents=True)
        (common_dir / "__init__.py").write_text('"""pkg"""\n')

        # Clean Layer 0 module including English words containing "fred" ("buffered", "offered") -> must PASS
        (core_dir / "clean_series.py").write_text(
            '"""Offered buffered series math."""\n\n'
            "def compute_buffered_mean(offered_values: list[float]) -> float:\n"
            "    return sum(offered_values) / len(offered_values)\n"
        )
        self.assertEqual(vg.gate_architecture_and_docs(root), [])

        # Violate INV-CA-9 via provider tokens (identifier, class, arg, docstring, filename)
        (core_dir / "yahoo_bars.py").write_text(
            '"""Parses CBOE and FRED quotes."""\n\n'
            "class GloomRow:\n"
            "    pass\n\n"
            "def parse_tauric_move(kalshi_prob: float) -> float:\n"
            "    return kalshi_prob\n"
        )
        # Violate INV-CA-9 via subprocess, socket, http.client, and relative L1 import from core_analysis
        (core_dir / "bad_io.py").write_text(
            "import subprocess\n"
            "import socket\n"
            "import http.client\n"
            "from http import client\n"
            "from ..tauric.feeds import parse_tauric_move_bars\n"
        )
        # Violate INV-CA-10 via unclassified top-level module and unexpected subpackage
        (common_dir / "mystery_helper.py").write_text("X = 1\n")
        extra_pkg = common_dir / "other_pkg"
        extra_pkg.mkdir()
        (extra_pkg / "mod.py").write_text("Y = 2\n")

        msgs = " | ".join(m for _, m in vg.gate_architecture_and_docs(root))
        self.assertIn("provider token `yahoo` in module name `yahoo_bars.py`", msgs)
        self.assertIn("provider token `cboe` in docstring", msgs)
        self.assertIn("provider token `fred` in docstring", msgs)
        self.assertIn("provider token `gloom` in identifier `GloomRow`", msgs)
        self.assertIn("provider token `tauric` in identifier `parse_tauric_move`", msgs)
        self.assertIn("provider token `kalshi` in argument `kalshi_prob`", msgs)
        self.assertIn("imports forbidden adapter `subprocess`", msgs)
        self.assertIn("imports forbidden adapter `socket`", msgs)
        self.assertIn("imports forbidden adapter `http.client`", msgs)
        self.assertIn("imports Layer 1 adapter `..tauric.feeds`", msgs)
        self.assertIn("scripts/common/mystery_helper.py: unclassified scripts/common module", msgs)
        self.assertIn("scripts/common/other_pkg/mod.py: unclassified scripts/common module", msgs)

    def test_gates_uniform_spec_and_run_clean(self):
        self.assertGreaterEqual(len(vg.GATES), 10)
        for spec in vg.GATES:
            self.assertIsInstance(spec, vg.GateSpec)
            self.assertTrue(spec.name)
            self.assertTrue(callable(spec.check))
        root = Path(__file__).resolve().parents[2]
        self.assertEqual(vg.run(root), 0)

    def test_workflow_gate_dag_mode_accepts_good_and_flags_duplicate_cron_or_drift(self):
        dag_good = (
            "on:\n  schedule:\n    - cron: '20 22 * * *'\n  workflow_dispatch:\n"
            "steps:\n  - uses: ./.github/actions/commit-monitor-data\n"
        )
        manual_good = "on:\n  workflow_dispatch:\nsteps:\n  - uses: ./.github/actions/commit-monitor-data\n"
        root = self._root(
            {
                "daily-monitors-dag.yml": dag_good,
                "gpu-rent-daily-monitor.yml": manual_good,
                "stocks-daily-monitor.yml": manual_good,
            }
        )
        (root / "web" / "server.js").write_text(
            "const MACRO_MONITORS = [\n  { id: 'gpu-rent', scheduleHkt: '06:20 HKT' },\n];\n"
            "const s = { category: 'stock', scheduleHkt: '06:20 HKT' };\n"
        )
        action_dir = root / ".github" / "actions" / "commit-monitor-data"
        action_dir.mkdir(parents=True)
        (action_dir / "action.yml").write_text(
            "run: |\n  git commit -m 'x [skip ci]'\n  for attempt in 1 2; do git push; done\n"
        )
        self.assertEqual(vg.gate_workflows(root), [])

        # Duplicate cron on individual workflow, missing workflow_dispatch, HKT drift, raw pip install
        (root / ".github" / "workflows" / "gpu-rent-daily-monitor.yml").write_text(
            "on:\n  schedule:\n    - cron: '25 22 * * *'\nsteps:\n  - uses: ./.github/actions/commit-monitor-data\n"
        )
        (root / ".github" / "workflows" / "daily-monitors-dag.yml").write_text(
            dag_good + "  - run: pip install foo\n"
        )
        (root / "web" / "server.js").write_text(
            "const MACRO_MONITORS = [\n  { id: 'gpu-rent', scheduleHkt: '06:25 HKT' },\n];\n"
            "const s = { category: 'stock', scheduleHkt: '06:45 HKT' };\n"
        )
        msgs = " | ".join(m for _, m in vg.gate_workflows(root))
        self.assertIn("duplicate cron schedule", msgs)
        self.assertIn("missing workflow_dispatch", msgs)
        self.assertIn("MACRO_MONITORS[gpu-rent].scheduleHkt", msgs)
        self.assertIn("stockMonitors scheduleHkt", msgs)
        self.assertIn("pip install", msgs)

    def test_dag_waves_doc_parity_gate(self):
        root = self._root({})
        ops_dir = root / "scripts" / "ops"
        arch_dir = root / "docs" / "architecture"
        ops_dir.mkdir(parents=True)
        arch_dir.mkdir(parents=True)
        dag_py = ops_dir / "run_daily_dag.py"
        spec_md = arch_dir / "workflow-loops-and-architecture-spec.md"
        (root / "docs" / "README.md").write_text("[wf](./architecture/workflow-loops-and-architecture-spec.md)\n")

        dag_py.write_text(
            'DAG_WAVES: tuple[tuple[str, ...], ...] = (\n'
            '    ("gpu-rent", "fedwatch"),\n'
            '    ("ai-credit",),\n'
            '    ("stocks",),\n'
            ')\n'
        )
        spec_md.write_text(
            "# Spec\n\n"
            "### 2.1 Unified DAG\n\n"
            "| Wave | Monitor |\n"
            "| :---: | :--- |\n"
            "| **W1** *(parallel)* | `gpu-rent` |\n"
            "| **W1** *(parallel)* | `fedwatch` |\n"
            "| **W2** | `ai-credit` |\n"
            "| **W3** | `stocks` |\n\n"
            "### 2.2 Next\n"
        )
        self.assertEqual(vg.gate_architecture_and_docs(root), [])

        # Drift: swapped wave / missing monitor
        spec_md.write_text(
            "# Spec\n\n"
            "### 2.1 Unified DAG\n\n"
            "| Wave | Monitor |\n"
            "| :---: | :--- |\n"
            "| **W1** | `gpu-rent` |\n"
            "| **W2** | `fedwatch` |\n"
            "| **W3** | `stocks` |\n\n"
            "### 2.2 Next\n"
        )
        msgs = " | ".join(m for _, m in vg.gate_architecture_and_docs(root))
        self.assertIn("DAG wave SSoT mismatch", msgs)

        # Non-sequential wave numbering
        spec_md.write_text(
            "# Spec\n\n"
            "### 2.1 Unified DAG\n\n"
            "| Wave | Monitor |\n"
            "| :---: | :--- |\n"
            "| **W1** | `gpu-rent` |\n"
            "| **W3** | `stocks` |\n"
        )
        msgs = " | ".join(m for _, m in vg.gate_architecture_and_docs(root))
        self.assertIn("non-sequential wave row W3 after W1", msgs)

        # Missing §2.1 heading
        spec_md.write_text("# Spec\n\n## 2. Overview\n")
        msgs = " | ".join(m for _, m in vg.gate_architecture_and_docs(root))
        self.assertIn("missing `### 2.1` DAG wave section", msgs)

    def test_line_anchor_and_common_inventory_parity_gate(self):
        root = self._root({})
        core_dir = root / "scripts" / "common" / "core_analysis"
        arch_dir = root / "docs" / "architecture"
        core_dir.mkdir(parents=True)
        arch_dir.mkdir(parents=True)
        (root / "scripts" / "common" / "__init__.py").write_text('"""pkg"""\n')
        (core_dir / "__init__.py").write_text('"""core"""\n')
        (core_dir / "parsing.py").write_text("X = 1\n")
        spec_md = arch_dir / "workflow-loops-and-architecture-spec.md"
        (root / "docs" / "README.md").write_text("[wf](./architecture/workflow-loops-and-architecture-spec.md)\n")

        spec_md.write_text(
            "# Spec\n\n"
            "### 3.1 Inventory\n"
            "| [`parsing.py`](../../scripts/common/core_analysis/parsing.py) | ok |\n\n"
            "### 3.2 Next\n"
        )
        self.assertEqual(vg.gate_architecture_and_docs(root), [])

        # Undocumented module + stale reference + brittle #L line anchor
        (core_dir / "new_mod.py").write_text("Y = 2\n")
        spec_md.write_text(
            "# Spec\n\n"
            "See [parsing](../../scripts/common/core_analysis/parsing.py#L1-L2)\n\n"
            "### 3.1 Inventory\n"
            "| [`parsing.py`](../../scripts/common/core_analysis/parsing.py) | ok |\n"
            "| [`gone.py`](../../scripts/common/core_analysis/gone.py) | stale |\n\n"
            "### 3.2 Next\n"
        )
        msgs = " | ".join(m for _, m in vg.gate_architecture_and_docs(root))
        self.assertIn("brittle line anchor `../../scripts/common/core_analysis/parsing.py#L1-L2`", msgs)
        self.assertIn("scripts/common/core_analysis/new_mod.py: missing from", msgs)
        self.assertIn("stale module reference `scripts/common/core_analysis/gone.py`", msgs)

    def test_csv_schema_and_web_label_parity_gate(self):
        root = self._root({})
        mon_dir = root / "scripts" / "monitors"
        spec_fw = root / "docs" / "specs" / "fedwatch"
        spec_stk = root / "docs" / "specs" / "stock"
        mon_dir.mkdir(parents=True)
        spec_fw.mkdir(parents=True)
        spec_stk.mkdir(parents=True)
        (root / "docs" / "README.md").write_text(
            "[fw](./specs/fedwatch/architecture-and-methodology.md)\n"
            "[stk](./specs/stock/architecture-provenance.md)\n"
        )

        (mon_dir / "monitor_fedwatch.py").write_text(
            'HISTORY_COLUMNS = ["date", "us10y", "real_10y"]\n'
            'REGIME = "REAL-RATE SHOCK (5%+ UST)"\n'
        )
        (mon_dir / "monitor_stock.py").write_text(
            'STOCK_HISTORY_COLUMNS = ["date", "ticker"]\n'
            'DIRECTIVE = "NO NEW ADDS"\n'
            "def load_cross_monitor_context():\n"
            '    csv_map = {"fedwatch": ("fedwatch-history.csv", (), ("us10y", "real_10y"))}\n'
            "    return csv_map\n"
        )
        (spec_fw / "architecture-and-methodology.md").write_text("`fedwatch-history.csv`: 3 columns\n")
        (spec_stk / "architecture-provenance.md").write_text("`stocks-history.csv`, 2 Columns\n")
        (root / "web" / "app.js").write_text(
            "else if (m.id === 'fedwatch') {\n"
            "  const isShock = regime.includes('SHOCK');\n"
            "}\n\ncard.innerHTML = '';\n"
            "const fwTight = /REAL-RATE SHOCK/i.test(fwRegime);\n"
            "if (sd.toUpperCase().includes('NO NEW ADDS')) {}\n"
        )
        self.assertEqual(vg.gate_architecture_and_docs(root), [])

        # Drift: doc col count mismatch, invalid downstream col in csv_map, and missing web labels (card + compliance)
        (spec_fw / "architecture-and-methodology.md").write_text("`fedwatch-history.csv`: 99 columns\n")
        (mon_dir / "monitor_stock.py").write_text(
            'STOCK_HISTORY_COLUMNS = ["date", "ticker"]\n'
            "def load_cross_monitor_context():\n"
            '    csv_map = {"fedwatch": ("fedwatch-history.csv", (), ("us10y", "nonexistent_col"))}\n'
            "    return csv_map\n"
        )
        (root / "web" / "app.js").write_text(
            "else if (m.id === 'fedwatch') {\n"
            "  const isBad = regime.includes('GHOST_PILL');\n"
            "}\n\ncard.innerHTML = '';\n"
            "const fwTight = /REAL-RATE SHOCK|TYPO REGIME/i.test(fwRegime);\n"
            "if (sd.toUpperCase().includes('NO NEW ADDS')) {}\n"
        )
        msgs = " | ".join(m for _, m in vg.gate_architecture_and_docs(root))
        self.assertIn("`fedwatch-history.csv` column count drift (doc=99 != monitor_fedwatch.py HISTORY_COLUMNS=3)", msgs)
        self.assertIn("column `nonexistent_col` not in producer schema `fedwatch-history.csv`", msgs)
        self.assertIn("web/app.js label parity: `GHOST_PILL` not emitted by scripts/monitors/monitor_fedwatch.py", msgs)
        self.assertIn("web/app.js label parity: `TYPO REGIME` not emitted by scripts/monitors/monitor_fedwatch.py", msgs)
        self.assertIn("web/app.js label parity: `NO NEW ADDS` not emitted by scripts/monitors/monitor_stock.py", msgs)

    def test_repo_workflows_pass_against_real_tree(self):
        root = Path(__file__).resolve().parents[2]
        self.assertEqual(vg.gate_workflows(root), [])
        self.assertEqual(vg.gate_svg_chain(root), [])
        self.assertEqual(vg.gate_dependency_policy(root), [])
        self.assertEqual(vg.gate_skills_catalog(root), [])
        self.assertEqual(vg.gate_agents_md(root), [])
        self.assertEqual(vg.gate_architecture_and_docs(root), [])


if __name__ == "__main__":
    unittest.main()
