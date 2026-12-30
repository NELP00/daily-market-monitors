#!/usr/bin/env python3
"""Repo quality-gate runner (Python 3.12 stdlib only).

Single source of truth for the cross-layer contracts that the `.agents/skills/` runbooks
(`market-monitor-dev`, `institutional-report-auditor`, `monitor-web-contract-qa`,
`dashboard-wire-and-deploy`, `swarm-repo-workflow`) previously re-described by hand.

    python3 scripts/ops/verify_gates.py                  # static gates; stale published reports = WARN
    python3 scripts/ops/verify_gates.py --strict-reports # published reports missing Coverage Boundary = FAIL

Exit code is 1 if any gate FAILs. WARN never fails the run.
"""
from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

FAIL, WARN, PASS = "FAIL", "WARN", "PASS"
Finding = tuple[str, str]  # (level, message)

BOUNDARY_HEADING_RE = re.compile(r"^###\s+(?:\d+\.\s+)?Coverage Boundary", re.MULTILINE)
# Heading string as emitted from Python source, e.g. lines.append("### Coverage Boundary — ...")
BOUNDARY_SRC_RE = re.compile(r"###\s+(?:\d+\.\s+|\{[^}]+\}\.\s+)?Coverage Boundary")
CRON_RE = re.compile(r"^\s*-\s*cron:\s*'(\d+)\s+(\d+)\s+\*\s+\*\s+\*'", re.MULTILINE)
TEMPLATE_REF_RE = re.compile(r"""["']([\w./\-]+\.j2)["']""")
IMPORT_RE = re.compile(r"^\s*(?:from|import)\s+([A-Za-z_]\w*)", re.MULTILINE)
DIST_TO_IMPORT = {
    "beautifulsoup4": "bs4",
    "pyyaml": "yaml",
    "pillow": "PIL",
    "python-dateutil": "dateutil",
}
SECRET_PATTERNS = {
    "GitHub PAT": re.compile(r"\b(?:ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    "Slack webhook": re.compile(r"hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/\w+"),
    "Discord webhook": re.compile(r"discord(?:app)?\.com/api/webhooks/\d+/[\w\-]+"),
}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def monitor_scripts(root: Path) -> list[Path]:
    return sorted((root / "scripts" / "monitors").glob("monitor_*.py"))


def tracked_files(root: Path) -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True
        ).stdout.splitlines()
    except (OSError, subprocess.CalledProcessError):
        return [p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts]
    return [root / f for f in out if (root / f).is_file()]


def _dist_name(spec: str) -> str:
    return re.split(r"[<>=!~;\[\s]", spec.strip(), maxsplit=1)[0].lower()


def _approved_runtime_imports(root: Path) -> tuple[set[str], list[Finding]]:
    pyproject = root / "pyproject.toml"
    if not pyproject.exists():
        return set(), []
    findings: list[Finding] = []
    try:
        data = tomllib.loads(_read(pyproject))
    except Exception as exc:
        return set(), [(FAIL, f"pyproject.toml: failed to parse TOML ({exc})")]
    deps = (data.get("project") or {}).get("dependencies") or []
    approved: set[str] = set()
    for spec in deps:
        if not isinstance(spec, str):
            continue
        dist = _dist_name(spec)
        if not dist:
            continue
        approved.add(DIST_TO_IMPORT.get(dist, dist.replace("-", "_")))
    if approved and not (root / "uv.lock").exists():
        findings.append((FAIL, "pyproject.toml declares dependencies but uv.lock is missing"))
    return approved, findings


# --------------------------------------------------------------------------- gates
def gate_coverage_boundary(root: Path, strict_reports: bool) -> list[Finding]:
    """Gate 5 of institutional-report-auditor: script/template emits it, a test asserts it, reports carry it."""
    findings: list[Finding] = []
    tests = [(p, _read(p)) for p in sorted((root / "tests" / "python").rglob("test_*.py"))]
    templates_dir = root / "scripts" / "templates"
    for script in monitor_scripts(root):
        name = script.stem  # monitor_xxx
        src = _read(script)
        has_boundary = bool(BOUNDARY_SRC_RE.search(src))
        if not has_boundary:
            for tpl_name in TEMPLATE_REF_RE.findall(src):
                tpl_path = templates_dir / tpl_name
                if tpl_path.exists() and (
                    BOUNDARY_SRC_RE.search(_read(tpl_path)) or BOUNDARY_HEADING_RE.search(_read(tpl_path))
                ):
                    has_boundary = True
                    break
        if not has_boundary:
            findings.append((FAIL, f"{script.name}: no `### Coverage Boundary` heading emitted"))
        if not any(name in text and "Coverage Boundary" in text for _, text in tests):
            findings.append((FAIL, f"{script.name}: no unit test asserts the Coverage Boundary section"))

    reports = sorted((root / "data" / "reports").glob("*.md"))
    stale = [p.stem for p in reports if not BOUNDARY_HEADING_RE.search(_read(p))]
    if stale:
        level = FAIL if strict_reports else WARN
        findings.append(
            (level, f"published reports without Coverage Boundary (stale until next scheduled run): {', '.join(stale)}")
        )
    return findings


def gate_gitignore_csv(root: Path) -> list[Finding]:
    """Every data/*.csv a workflow `git add`s must survive the root `*.csv` ignore rule."""
    findings: list[Finding] = []
    csvs: set[str] = set()
    for wf in (root / ".github" / "workflows").glob("*.yml"):
        csvs.update(re.findall(r"(data/[\w\-]+\.csv)", _read(wf)))
    for csv_path in sorted(csvs):
        proc = subprocess.run(["git", "check-ignore", "-q", csv_path], cwd=root)
        if proc.returncode == 0:
            findings.append((FAIL, f"{csv_path} is git-ignored: add `!{csv_path}` to .gitignore"))
    return findings


def gate_svg_chain(root: Path) -> list[Finding]:
    """workflow chart -> raw fetch in server.js -> app.js formatInline allowlist -> /api route."""
    findings: list[Finding] = []
    server = _read(root / "web" / "server.js")
    app = _read(root / "web" / "app.js")
    charts: set[str] = set()
    for wf in (root / ".github" / "workflows").glob("*.yml"):
        charts.update(re.findall(r"data/([\w\-]+-trend\.svg)", _read(wf)))
    routes = dict(
        re.findall(r"includes\('([\w\-]+-trend\.svg)'\)\)\s*\{\s*return\s*`<img src=\"(/api/[\w\-]+\.svg)", app)
    )
    for svg in sorted(charts):
        if f"data/{svg}" not in server:
            findings.append((FAIL, f"{svg}: server.js has no raw.githubusercontent loader for data/{svg}"))
        route = routes.get(svg)
        if not route:
            findings.append((FAIL, f"{svg}: web/app.js formatInline has no allowlist entry"))
        elif f"pathname === '{route}'" not in server:
            findings.append((FAIL, f"{svg}: web/server.js has no `{route}` route"))
    return findings


def _check_workflow_hygiene(root: Path, wf: Path, text: str) -> list[Finding]:
    """Validate [skip ci], push retry loop (inline or via commit-monitor-data), and uv-only policy."""
    findings: list[Finding] = []
    if "./.github/actions/commit-monitor-data" in text:
        action_path = root / ".github" / "actions" / "commit-monitor-data" / "action.yml"
        if not action_path.exists():
            findings.append((FAIL, f"{wf.name}: references missing commit-monitor-data composite action"))
        else:
            action_text = _read(action_path)
            if "[skip ci]" not in action_text:
                findings.append((FAIL, "commit-monitor-data/action.yml: lacks [skip ci]"))
            if not re.search(r"for\s+attempt\s+in\b", action_text):
                findings.append((FAIL, "commit-monitor-data/action.yml: `git push` has no retry loop"))
    else:
        if "[skip ci]" not in text:
            findings.append((FAIL, f"{wf.name}: data commit message lacks [skip ci]"))
        if "git push" in text and not re.search(r"for\s+attempt\s+in\b", text):
            findings.append(
                (FAIL, f"{wf.name}: `git push` has no retry loop (GitHub delays crons; 5-min stagger does not prevent push races)")
            )
    if "pip install" in text:
        findings.append((FAIL, f"{wf.name}: raw `pip install` violates the locked uv dependency policy"))
    return findings


def gate_workflows(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    server = _read(root / "web" / "server.js")
    schedules = {
        m[0]: (m[1], m[2])
        for m in re.findall(r"id:\s*'([\w\-]+)',[^}]*?scheduleHkt:\s*'(\d\d):(\d\d) HKT'", server, re.DOTALL)
    }
    wf_dir = root / ".github" / "workflows"
    dag_wf = wf_dir / "daily-monitors-dag.yml"
    if dag_wf.exists():
        dag_text = _read(dag_wf)
        crons = CRON_RE.findall(dag_text)
        expected_hkt: tuple[str, str] | None = None
        if len(crons) != 1:
            findings.append((FAIL, f"{dag_wf.name}: expected exactly one simple daily cron, found {len(crons)}"))
        else:
            minute, hour = int(crons[0][0]), int(crons[0][1])
            if hour != 22 or minute > 45:
                findings.append((FAIL, f"{dag_wf.name}: cron {hour:02d}:{minute:02d} UTC outside 22:00-22:45 slot"))
            expected_hkt = (f"{(hour + 8) % 24:02d}", f"{minute:02d}")
            for wid, hkt_pair in schedules.items():
                if hkt_pair != expected_hkt:
                    findings.append(
                        (
                            FAIL,
                            f"{dag_wf.name}: cron {hour:02d}:{minute:02d} UTC != MACRO_MONITORS[{wid}].scheduleHkt {hkt_pair}",
                        )
                    )
            stock_hkt = re.search(r"category:\s*'stock',[^}]*?scheduleHkt:\s*'(\d\d):(\d\d) HKT'", server, re.DOTALL)
            if stock_hkt and (stock_hkt.group(1), stock_hkt.group(2)) != expected_hkt:
                findings.append(
                    (
                        FAIL,
                        f"{dag_wf.name}: cron {hour:02d}:{minute:02d} UTC != stockMonitors scheduleHkt {(stock_hkt.group(1), stock_hkt.group(2))}",
                    )
                )
        findings.extend(_check_workflow_hygiene(root, dag_wf, dag_text))
        for wf in sorted(wf_dir.glob("*-daily-monitor.yml")):
            text = _read(wf)
            extra_crons = CRON_RE.findall(text)
            if extra_crons:
                findings.append(
                    (FAIL, f"{wf.name}: duplicate cron schedule alongside {dag_wf.name} (keep workflow_dispatch only)")
                )
            if "workflow_dispatch:" not in text:
                findings.append((FAIL, f"{wf.name}: missing workflow_dispatch trigger for manual re-runs"))
            findings.extend(_check_workflow_hygiene(root, wf, text))
        return findings

    seen: dict[tuple[int, int], str] = {}
    for wf in sorted(wf_dir.glob("*-daily-monitor.yml")):
        text, wid = _read(wf), wf.name.removesuffix("-daily-monitor.yml")
        crons = CRON_RE.findall(text)
        if len(crons) != 1:
            findings.append((FAIL, f"{wf.name}: expected exactly one simple daily cron, found {len(crons)}"))
            continue
        minute, hour = int(crons[0][0]), int(crons[0][1])
        if hour != 22 or minute > 45:
            findings.append((FAIL, f"{wf.name}: cron {hour:02d}:{minute:02d} UTC outside 22:00-22:45 slot"))
        if (hour, minute) in seen:
            findings.append((FAIL, f"{wf.name}: cron collides with {seen[(hour, minute)]}"))
        seen[(hour, minute)] = wf.name
        if wid in schedules and schedules[wid] != (f"{(hour + 8) % 24:02d}", f"{minute:02d}"):
            findings.append(
                (FAIL, f"{wf.name}: cron {hour:02d}:{minute:02d} UTC != MACRO_MONITORS scheduleHkt {schedules[wid]}")
            )
        findings.extend(_check_workflow_hygiene(root, wf, text))
    return findings


def gate_dependency_policy(root: Path) -> list[Finding]:
    """Enforce pyproject.toml runtime allowlist + uv.lock, stdlib-only verify_gates.py, zero npm deps, no Dockerfile."""
    findings: list[Finding] = []
    approved, dep_findings = _approved_runtime_imports(root)
    findings.extend(dep_findings)
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    allowed_scripts = stdlib | {"scripts"} | approved

    scripts_dir = root / "scripts"
    if scripts_dir.exists():
        for script in sorted(scripts_dir.rglob("*.py")):
            mods = IMPORT_RE.findall(_read(script))
            rel = script.relative_to(root)
            if script.name == "verify_gates.py" and script.parent == (scripts_dir / "ops"):
                for mod in mods:
                    if mod not in stdlib:
                        findings.append((FAIL, f"{rel}: verify_gates.py must stay stdlib-only (found `{mod}`)"))
                continue
            for mod in mods:
                if mod not in allowed_scripts:
                    findings.append((FAIL, f"{rel}: unapproved import `{mod}` (not in stdlib or pyproject.toml dependencies)"))

    pkg_path = root / "web" / "package.json"
    if pkg_path.exists():
        pkg = _read(pkg_path)
        if re.search(r'"(dependencies|devDependencies)"', pkg):
            findings.append((FAIL, "web/package.json declares npm dependencies"))
    for p in tracked_files(root):
        if p.name == "Dockerfile" or p.name.startswith("Dockerfile."):
            findings.append((FAIL, f"{p.relative_to(root)}: Dockerfile forbidden on Cloud Run Starter Tier (--no-build)"))
    return findings


def gate_secrets(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    for p in tracked_files(root):
        if p.suffix.lower() in {".png", ".ico", ".svg", ".zip", ".dll"}:
            continue
        text = _read(p)
        for label, rx in SECRET_PATTERNS.items():
            if rx.search(text):
                findings.append((FAIL, f"{p.relative_to(root)}: looks like a hardcoded {label}"))
    return findings


def parse_frontmatter(text: str) -> dict[str, str]:
    m = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    out: dict[str, str] = {}
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                out[k.strip()] = v.strip()
    return out


def gate_skills_catalog(root: Path) -> list[Finding]:
    """Skills are discoverable (valid frontmatter) and listed in AGENTS.md + README.md."""
    findings: list[Finding] = []
    skills_dir = root / ".agents" / "skills"
    agents_md = _read(root / "AGENTS.md")
    readme = _read(root / "README.md")
    names = []
    for skill in sorted(skills_dir.glob("*/SKILL.md")):
        fm = parse_frontmatter(_read(skill))
        names.append(skill.parent.name)
        if fm.get("name") != skill.parent.name:
            findings.append((FAIL, f"{skill.parent.name}: frontmatter name={fm.get('name')!r} != directory"))
        if len(fm.get("description", "")) < 40:
            findings.append((FAIL, f"{skill.parent.name}: missing/too-short frontmatter description"))
        if f"`{skill.parent.name}`" not in agents_md:
            findings.append((FAIL, f"{skill.parent.name}: not listed in AGENTS.md skills catalog"))
        if f"/skills/{skill.parent.name}/SKILL.md" not in readme:
            findings.append((FAIL, f"{skill.parent.name}: not linked from README.md"))
    known = set(names)
    for skill in sorted(skills_dir.glob("*/SKILL.md")):
        for ref in re.findall(r"\.agents/skills/([\w\-]+)", _read(skill)):
            if ref not in known:
                findings.append((FAIL, f"{skill.parent.name}: references missing skill `{ref}`"))
    return findings


def gate_brief_hubs(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    server = _read(root / "web" / "server.js")
    known = {p.stem for p in (root / "data" / "reports").glob("*.md")}
    m = re.search(r"const hubDefs = \{(.*?)\n      \};", server, re.DOTALL)
    if not m:
        return [(FAIL, "web/server.js: hubDefs block not found")]
    for hub_ids in re.findall(r"ids:\s*\[([^\]]*)\]", m.group(1)):
        for hid in re.findall(r"'([\w\-]+)'", hub_ids):
            if hid not in known:
                findings.append((FAIL, f"hubDefs references unknown monitor id `{hid}`"))
    return findings


def gate_agents_md(root: Path) -> list[Finding]:
    """AGENTS.md must not rot: referenced repo paths exist, and every verification command runs in CI."""
    findings: list[Finding] = []
    text = _read(root / "AGENTS.md")
    seen: set[str] = set()
    for token in re.findall(r"`([^`\n]+)`", text):
        for cand in re.split(r"[ ,]+", token):
            cand = cand.strip("`,.;:)(")
            if (
                re.match(r"^(scripts|tests|web|src|data|docs|playbooks|\.github|\.agents)/[\w./\-]+$", cand)
                and not any(c in cand for c in "*<>")
                and not cand.endswith("/...")
                and cand not in seen
            ):
                seen.add(cand)
                if not (root / cand).exists():
                    findings.append((FAIL, f"AGENTS.md references missing path `{cand}`"))
    ci = _read(root / ".github" / "workflows" / "ci.yml")
    block = re.search(r"## 4\. Verification Commands.*?```bash\n(.*?)```", text, re.DOTALL)
    if not block:
        return findings + [(FAIL, "AGENTS.md: section 4 verification command block not found")]
    for line in block.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        for cmd in (c.strip() for c in line.split("&&")):
            if cmd and cmd not in ci and cmd.replace(" -v", "") not in ci:
                findings.append((FAIL, f"AGENTS.md verification command not run in ci.yml: `{cmd}`"))
    return findings


LAYER0_MODULES = ("models.py", "time_utils.py", "parsing.py", "analytics.py", "protocols.py")
FORBIDDEN_LAYER0_IMPORTS = frozenset(
    {"httpx", "tenacity", "bs4", "jinja2", "urllib", "requests", "subprocess", "socket"}
)
FORBIDDEN_LAYER0_DOTTED_IMPORTS = frozenset({"http.client"})
FORBIDDEN_LAYER0_PROVIDER_TOKENS = frozenset(
    {"tauric", "gloom", "finviz", "cboe", "finra", "kalshi", "polymarket", "ornn", "edgar", "fred", "yahoo"}
)
_IDENT_SEGMENT_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|$)|[A-Z]?[a-z]+|\d+")
_DOCSTRING_PROVIDER_RE = re.compile(
    r"\b(" + "|".join(sorted(FORBIDDEN_LAYER0_PROVIDER_TOKENS)) + r")\b",
    re.IGNORECASE,
)
LAYER1_ADAPTER_MODULES = frozenset(
    {
        "http",
        "concurrency",
        "tauric",
        "tauric_ports",
        "tauric_schemas",
        "tauric_rate_limit",
        "tauric_cache",
        "tauric_feeds",
        "csv_history",
        "svg",
        "feed_state",
        "errors",
        "gloom",
        "html_parsers",
        "templates",
        "rss",
        "finviz",
        "monitor_io",
        "ohlcv_adapters",
    }
)
FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
MD_LINK_RE = re.compile(r"\]\(([^)\s]+)\)")
STALE_STDLIB_CLAIM_RE = re.compile(
    r"Python 3\.12\s+\*\*standard library only\*\*|Zero external `pip` dependencies",
    re.IGNORECASE,
)


def _identifier_provider_tokens(ident: str) -> list[str]:
    """Split a snake_case or CamelCase identifier into lowercase segments matching provider tokens."""
    hits: list[str] = []
    for part in ident.split("_"):
        for seg in _IDENT_SEGMENT_RE.findall(part):
            low = seg.lower()
            if low in FORBIDDEN_LAYER0_PROVIDER_TOKENS:
                hits.append(low)
    return hits


def _layer0_provider_token_violations(mod_path: Path) -> list[str]:
    """Inspect AST identifiers, docstrings, and module stem of a Layer 0 module for provider tokens (INV-CA-9)."""
    violations: list[str] = []
    seen: set[tuple[str, str]] = set()

    def _record(kind: str, token: str, detail: str) -> None:
        key = (kind, token)
        if key not in seen:
            seen.add(key)
            violations.append(f"Layer 0 domain module contains provider token `{token}` in {detail} (INV-CA-9)")

    for tok in _identifier_provider_tokens(mod_path.stem):
        _record("filename", tok, f"module name `{mod_path.name}`")

    source = _read(mod_path)
    try:
        tree = ast.parse(source, filename=str(mod_path))
    except SyntaxError:
        return violations

    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc:
                for m in _DOCSTRING_PROVIDER_RE.finditer(doc):
                    _record("docstring", m.group(1).lower(), "docstring")
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            for tok in _identifier_provider_tokens(node.name):
                _record("identifier", tok, f"identifier `{node.name}`")
        elif isinstance(node, ast.arg):
            for tok in _identifier_provider_tokens(node.arg):
                _record("identifier", tok, f"argument `{node.arg}`")
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            for tok in _identifier_provider_tokens(node.id):
                _record("identifier", tok, f"identifier `{node.id}`")
        elif isinstance(node, ast.Attribute):
            for tok in _identifier_provider_tokens(node.attr):
                _record("identifier", tok, f"attribute `{node.attr}`")
    return violations


def _layer0_import_violations(mod_path: Path) -> list[str]:
    """Inspect AST imports of a Layer 0 module for forbidden external or outward layer dependencies."""
    source = _read(mod_path)
    try:
        tree = ast.parse(source, filename=str(mod_path))
    except SyntaxError as exc:
        return [f"syntax error while checking imports ({exc.msg})"]
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                top = name.split(".", 1)[0]
                if top in FORBIDDEN_LAYER0_IMPORTS or any(
                    name == d or name.startswith(f"{d}.") for d in FORBIDDEN_LAYER0_DOTTED_IMPORTS
                ):
                    violations.append(f"Layer 0 domain module imports forbidden adapter `{name}`")
                elif name.startswith(("scripts.monitors", "scripts.ops")):
                    violations.append(f"Layer 0 domain module imports outward layer `{name}`")
                elif name.startswith("scripts.common."):
                    sub = name.split(".")[2]
                    if sub in LAYER1_ADAPTER_MODULES:
                        violations.append(f"Layer 0 domain module imports Layer 1 adapter `{name}`")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level > 0:
                dots = "." * node.level
                if node.level >= 2 and (
                    mod.startswith(("monitors", "ops"))
                    or (not mod and any(a.name in ("monitors", "ops") for a in node.names))
                ):
                    target = f"{dots}{mod}" if mod else f"{dots}..."
                    violations.append(f"Layer 0 domain module imports outward layer `{target}`")
                elif not mod:
                    for alias in node.names:
                        if alias.name in LAYER1_ADAPTER_MODULES:
                            violations.append(f"Layer 0 domain module imports Layer 1 adapter `{dots}{alias.name}`")
                elif mod.split(".", 1)[0] in LAYER1_ADAPTER_MODULES:
                    violations.append(f"Layer 0 domain module imports Layer 1 adapter `{dots}{mod}`")
                continue
            top = mod.split(".", 1)[0] if mod else ""
            if top in FORBIDDEN_LAYER0_IMPORTS or any(
                mod == d or mod.startswith(f"{d}.") for d in FORBIDDEN_LAYER0_DOTTED_IMPORTS
            ):
                violations.append(f"Layer 0 domain module imports forbidden adapter `{mod}`")
            elif mod == "http" and any(alias.name == "client" for alias in node.names):
                violations.append("Layer 0 domain module imports forbidden adapter `http.client`")
            elif mod.startswith(("scripts.monitors", "scripts.ops")):
                violations.append(f"Layer 0 domain module imports outward layer `{mod}`")
            elif mod == "scripts.common":
                for alias in node.names:
                    if alias.name in LAYER1_ADAPTER_MODULES:
                        violations.append(
                            f"Layer 0 domain module imports Layer 1 adapter `scripts.common.{alias.name}`"
                        )
            elif mod.startswith("scripts.common."):
                sub = mod.split(".")[2]
                if sub in LAYER1_ADAPTER_MODULES:
                    violations.append(f"Layer 0 domain module imports Layer 1 adapter `{mod}`")
    return violations


def _layer1_import_violations(mod_path: Path) -> list[str]:
    """Inspect AST imports of a Layer 1 adapter for outward imports into scripts.monitors or scripts.ops."""
    source = _read(mod_path)
    try:
        tree = ast.parse(source, filename=str(mod_path))
    except SyntaxError as exc:
        return [f"syntax error while checking imports ({exc.msg})"]
    violations: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                if name.startswith(("scripts.monitors", "scripts.ops")):
                    violations.append(f"Layer 1 adapter imports outward layer `{name}`")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if node.level > 0:
                if node.level >= 2 and (
                    mod.startswith(("monitors", "ops"))
                    or (not mod and any(a.name in ("monitors", "ops") for a in node.names))
                ):
                    target = f"{'.' * node.level}{mod}" if mod else f"{'.' * node.level}..."
                    violations.append(f"Layer 1 adapter imports outward layer `{target}`")
                continue
            if mod.startswith(("scripts.monitors", "scripts.ops")):
                violations.append(f"Layer 1 adapter imports outward layer `{mod}`")
            elif mod == "scripts":
                for alias in node.names:
                    if alias.name in ("monitors", "ops"):
                        violations.append(f"Layer 1 adapter imports outward layer `scripts.{alias.name}`")
    return violations


def gate_architecture_and_docs(root: Path) -> list[Finding]:
    """Enforce Layer 0/1 purity, exhaustive module classification, docs link integrity, and stale claim hygiene."""
    findings: list[Finding] = []

    common_dir = root / "scripts" / "common"
    if common_dir.exists():
        for mod_path in sorted(common_dir.rglob("*.py")):
            rel = mod_path.relative_to(common_dir)
            if "__pycache__" in rel.parts or rel.parts == ("__init__.py",):
                continue
            rel_str = f"scripts/common/{rel.as_posix()}"
            is_core_analysis = len(rel.parts) == 2 and rel.parts[0] == "core_analysis"
            is_layer0 = is_core_analysis or (len(rel.parts) == 1 and rel.name in LAYER0_MODULES)
            is_layer1 = len(rel.parts) == 1 and mod_path.stem in LAYER1_ADAPTER_MODULES
            if is_layer0:
                for msg in _layer0_import_violations(mod_path):
                    findings.append((FAIL, f"{rel_str}: {msg}"))
                for msg in _layer0_provider_token_violations(mod_path):
                    findings.append((FAIL, f"{rel_str}: {msg}"))
            elif is_layer1:
                for msg in _layer1_import_violations(mod_path):
                    findings.append((FAIL, f"{rel_str}: {msg}"))
            else:
                findings.append(
                    (
                        FAIL,
                        f"{rel_str}: unclassified scripts/common module "
                        "(INV-CA-10: classify in LAYER0_MODULES, core_analysis/, or LAYER1_ADAPTER_MODULES)",
                    )
                )

    docs_dir = root / "docs"
    if not docs_dir.exists():
        return findings

    for md_file in sorted(docs_dir.rglob("*.md")):
        prose = FENCED_CODE_RE.sub("", _read(md_file))
        for raw_href in MD_LINK_RE.findall(prose):
            if raw_href.startswith(("http://", "https://", "mailto:", "#")):
                continue
            target_part = raw_href.split("#", 1)[0]
            if not target_part:
                continue
            if not (md_file.parent / target_part).resolve().exists():
                findings.append((FAIL, f"{md_file.relative_to(root)}: broken relative link `{raw_href}`"))

    readme_path = docs_dir / "README.md"
    readme_text = FENCED_CODE_RE.sub("", _read(readme_path)) if readme_path.exists() else ""
    for script in monitor_scripts(root):
        slug = script.stem.removeprefix("monitor_").replace("_", "-")
        spec_dir = docs_dir / "specs" / slug
        if not spec_dir.is_dir() or not list(spec_dir.glob("*.md")):
            findings.append((FAIL, f"{script.name}: missing spec docs under docs/specs/{slug}/"))

    indexed_files = sorted(
        list((docs_dir / "architecture").glob("*.md")) + list((docs_dir / "specs").rglob("*.md"))
    )
    if readme_path.exists():
        linked_targets: set[Path] = set()
        for raw_href in MD_LINK_RE.findall(readme_text):
            if raw_href.startswith(("http://", "https://", "mailto:", "#")):
                continue
            target_part = raw_href.split("#", 1)[0]
            if target_part:
                linked_targets.add((readme_path.parent / target_part).resolve())
        for doc_file in indexed_files:
            if doc_file.resolve() not in linked_targets:
                findings.append((FAIL, f"{doc_file.relative_to(root)}: not linked from docs/README.md"))

    specs_dir = docs_dir / "specs"
    if specs_dir.exists():
        for spec_file in sorted(specs_dir.rglob("*.md")):
            for lineno, line in enumerate(_read(spec_file).splitlines(), 1):
                if STALE_STDLIB_CLAIM_RE.search(line):
                    findings.append(
                        (
                            FAIL,
                            f"{spec_file.relative_to(root)}:{lineno}: stale stdlib-only claim ({line.strip()[:80]})",
                        )
                    )
    return findings


@dataclass(frozen=True)
class GateContext:
    """Uniform runtime context passed to every registered GateSpec."""

    root: Path
    strict_reports: bool = False


@dataclass(frozen=True)
class GateSpec:
    """Open-closed descriptor binding a gate name to its uniform check callable."""

    name: str
    check: Callable[[GateContext], list[Finding]]


GATES: tuple[GateSpec, ...] = (
    GateSpec("coverage-boundary", lambda ctx: gate_coverage_boundary(ctx.root, ctx.strict_reports)),
    GateSpec("gitignore-csv", lambda ctx: gate_gitignore_csv(ctx.root)),
    GateSpec("svg-chain", lambda ctx: gate_svg_chain(ctx.root)),
    GateSpec("workflows", lambda ctx: gate_workflows(ctx.root)),
    GateSpec("dependency-policy", lambda ctx: gate_dependency_policy(ctx.root)),
    GateSpec("secrets", lambda ctx: gate_secrets(ctx.root)),
    GateSpec("skills-catalog", lambda ctx: gate_skills_catalog(ctx.root)),
    GateSpec("brief-hubs", lambda ctx: gate_brief_hubs(ctx.root)),
    GateSpec("agents-md", lambda ctx: gate_agents_md(ctx.root)),
    GateSpec("architecture-and-docs", lambda ctx: gate_architecture_and_docs(ctx.root)),
)


def run(root: Path, strict_reports: bool = False) -> int:
    ctx = GateContext(root=root, strict_reports=strict_reports)
    failed = 0
    for spec in GATES:
        findings = spec.check(ctx)
        level = PASS
        if any(f[0] == FAIL for f in findings):
            level = FAIL
        elif findings:
            level = WARN
        print(f"[{level}] {spec.name}")
        for lvl, msg in findings:
            print(f"    {lvl}: {msg}")
        failed += level == FAIL
    print(f"\n{len(GATES) - failed}/{len(GATES)} gates clean" + ("" if not failed else f" — {failed} FAILED"))
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--strict-reports", action="store_true", help="FAIL (not WARN) on published reports lacking Coverage Boundary")
    args = ap.parse_args()
    return run(Path(args.root), args.strict_reports)


if __name__ == "__main__":
    sys.exit(main())
