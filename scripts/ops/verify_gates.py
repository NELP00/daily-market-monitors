#!/usr/bin/env python3
"""Repo quality-gate runner (Python 3.12 stdlib only).

Single source of truth for cross-layer repo contracts enforced locally and in CI.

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
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

FAIL, WARN, PASS = "FAIL", "WARN", "PASS"
Finding = tuple[str, str]  # (level, message)

BOUNDARY_HEADING_RE = re.compile(r"^###\s+(?:\d+\.\s+)?Coverage Boundary", re.MULTILINE)
BOUNDARY_SRC_RE = re.compile(r"###\s+(?:\d+\.\s+|\{[^}]+\}\.\s+)?Coverage Boundary")
CRON_RE = re.compile(r"^\s*-\s*cron:\s*'(\d+)\s+(\d+)\s+\*\s+\*\s+\*'", re.MULTILINE)
TEMPLATE_REF_RE = re.compile(r"""["']([\w./\-]+\.j2)["']""")
IMPORT_RE = re.compile(r"^\s*(?:from|import)\s+([A-Za-z_]\w*)", re.MULTILINE)
FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
MD_LINK_RE = re.compile(r"\]\(([^)\s]+)\)")
STALE_STDLIB_CLAIM_RE = re.compile(
    r"Python 3\.12\s+\*\*standard library only\*\*|Zero external `pip` dependencies",
    re.IGNORECASE,
)
DAG_SPEC_SECTION_RE = re.compile(
    r"^###\s+2\.1\b[^\n]*\n(.*?)(?=^#{2,3}\s+|\Z)",
    re.MULTILINE | re.DOTALL,
)
DAG_SPEC_ROW_RE = re.compile(r"^\|\s*\*\*W(\d+)\*\*[^|]*\|\s*`([a-z0-9\-]+)`\s*\|", re.MULTILINE)
LINE_ANCHOR_RE = re.compile(r"#L\d+(?:-L\d+)?$")
COMMON_SPEC_SECTION_RE = re.compile(
    r"^###\s+3\.1\b[^\n]*\n(.*?)(?=^#{2,3}\s+|\Z)",
    re.MULTILINE | re.DOTALL,
)
COMMON_SPEC_LINK_RE = re.compile(r"\]\(\.\./\.\./scripts/common/([a-z0-9_]+/[a-z0-9_]+\.py)\)")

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
LAYER1_PACKAGES = frozenset({"adapters", "io", "tauric", "transport"})


# --------------------------------------------------------------------------- helpers
def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def monitor_scripts(root: Path) -> list[Path]:
    return sorted((root / "scripts" / "monitors").glob("monitor_*.py"))


def tracked_files(root: Path) -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True
        ).stdout.splitlines()
        return [root / f for f in out if (root / f).is_file()]
    except (OSError, subprocess.CalledProcessError):
        return [p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts]


def parse_frontmatter(text: str) -> dict[str, str]:
    m = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    if not m:
        return {}
    return {
        k.strip(): v.strip()
        for line in m.group(1).splitlines()
        if ":" in line
        for k, v in (line.split(":", 1),)
    }


def _approved_runtime_imports(root: Path) -> tuple[set[str], list[Finding]]:
    pyproject = root / "pyproject.toml"
    if not pyproject.exists():
        return set(), []
    try:
        data = tomllib.loads(_read(pyproject))
    except Exception as exc:
        return set(), [(FAIL, f"pyproject.toml: failed to parse TOML ({exc})")]

    approved: set[str] = set()
    for spec in (data.get("project") or {}).get("dependencies") or []:
        if isinstance(spec, str):
            dist = re.split(r"[<>=!~;\[\s]", spec.strip(), maxsplit=1)[0].lower()
            if dist:
                approved.add(DIST_TO_IMPORT.get(dist, dist.replace("-", "_")))

    findings = (
        [(FAIL, "pyproject.toml declares dependencies but uv.lock is missing")]
        if approved and not (root / "uv.lock").exists()
        else []
    )
    return approved, findings


def _check_workflow_hygiene(root: Path, wf: Path, text: str) -> list[Finding]:
    """Validate sync/commit action hygiene and uv-only policy."""
    findings: list[Finding] = []
    if "pip install" in text:
        findings.append((FAIL, f"{wf.name}: raw `pip install` violates the locked uv dependency policy"))

    if "./.github/actions/sync-monitor-firestore" in text:
        sync_action = root / ".github" / "actions" / "sync-monitor-firestore" / "action.yml"
        if not sync_action.exists():
            findings.append((FAIL, f"{wf.name}: references missing sync-monitor-firestore composite action"))
        return findings

    target_label, target_text, check_push_only_if_present = wf.name, text, True
    if "./.github/actions/commit-monitor-data" in text:
        action_path = root / ".github" / "actions" / "commit-monitor-data" / "action.yml"
        if not action_path.exists():
            findings.append((FAIL, f"{wf.name}: references missing commit-monitor-data composite action"))
            target_text = ""
        else:
            target_label, target_text, check_push_only_if_present = (
                "commit-monitor-data/action.yml",
                _read(action_path),
                False,
            )

    if target_text:
        if "[skip ci]" not in target_text:
            findings.append((FAIL, f"{target_label}: lacks [skip ci]"))
        if (not check_push_only_if_present or "git push" in target_text) and not re.search(
            r"for\s+attempt\s+in\b", target_text
        ):
            findings.append((FAIL, f"{target_label}: `git push` has no retry loop"))
    return findings


# --------------------------------------------------------------------------- gates
def gate_coverage_boundary(root: Path, strict_reports: bool) -> list[Finding]:
    """Gate 5 of institutional-report-auditor: script/template emits it, a test asserts it, reports carry it."""
    findings: list[Finding] = []
    test_texts = [_read(p) for p in sorted((root / "tests" / "python").rglob("test_*.py"))]
    templates_dir = root / "scripts" / "templates"

    for script in monitor_scripts(root):
        src = _read(script)
        has_boundary = bool(BOUNDARY_SRC_RE.search(src)) or any(
            (tpl := templates_dir / tpl_name).exists()
            and bool(BOUNDARY_SRC_RE.search(tpl_text := _read(tpl)) or BOUNDARY_HEADING_RE.search(tpl_text))
            for tpl_name in TEMPLATE_REF_RE.findall(src)
        )
        if not has_boundary:
            findings.append((FAIL, f"{script.name}: no `### Coverage Boundary` heading emitted"))
        if not any(script.stem in text and "Coverage Boundary" in text for text in test_texts):
            findings.append((FAIL, f"{script.name}: no unit test asserts the Coverage Boundary section"))

    stale = [p.stem for p in sorted((root / "data" / "reports").glob("*.md")) if not BOUNDARY_HEADING_RE.search(_read(p))]
    if stale:
        findings.append(
            (
                FAIL if strict_reports else WARN,
                f"published reports without Coverage Boundary (stale until next scheduled run): {', '.join(stale)}",
            )
        )
    return findings


def gate_gitignore_csv(root: Path) -> list[Finding]:
    """Every data/*.csv a git-commit workflow `git add`s must survive the root `*.csv` ignore rule."""
    csvs = {
        match
        for wf in (root / ".github" / "workflows").glob("*.yml")
        for text in [_read(wf)]
        if "./.github/actions/commit-monitor-data" in text
        for match in re.findall(r"(data/[\w\-]+\.csv)", text)
    }
    return [
        (FAIL, f"{csv_path} is git-ignored: add `!{csv_path}` to .gitignore")
        for csv_path in sorted(csvs)
        if subprocess.run(["git", "check-ignore", "-q", csv_path], cwd=root).returncode == 0
    ]


def gate_svg_chain(root: Path) -> list[Finding]:
    """workflow chart -> raw fetch in server.js -> app.js formatInline allowlist -> /api route."""
    findings: list[Finding] = []
    server = _read(root / "web" / "server.js")
    app = _read(root / "web" / "app.js")
    charts = {
        match
        for wf in (root / ".github" / "workflows").glob("*.yml")
        for match in re.findall(r"data/([\w\-]+-trend\.svg)", _read(wf))
    }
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


def gate_workflows(root: Path) -> list[Finding]:
    wf_dir = root / ".github" / "workflows"
    dag_wf = wf_dir / "daily-monitors-dag.yml"
    if not dag_wf.exists():
        return [(FAIL, "daily-monitors-dag.yml: missing unified daily DAG workflow")]

    findings: list[Finding] = []
    dag_text = _read(dag_wf)
    crons = CRON_RE.findall(dag_text)
    if len(crons) != 1:
        findings.append((FAIL, f"{dag_wf.name}: expected exactly one simple daily cron, found {len(crons)}"))
    else:
        minute, hour = int(crons[0][0]), int(crons[0][1])
        if hour != 22 or minute > 45:
            findings.append((FAIL, f"{dag_wf.name}: cron {hour:02d}:{minute:02d} UTC outside 22:00-22:45 slot"))
        expected_hkt = (f"{(hour + 8) % 24:02d}", f"{minute:02d}")
        server = _read(root / "web" / "server.js")
        for wid, hh, mm in re.findall(r"id:\s*'([\w\-]+)',[^}]*?scheduleHkt:\s*'(\d\d):(\d\d) HKT'", server, re.DOTALL):
            if (hh, mm) != expected_hkt:
                findings.append(
                    (FAIL, f"{dag_wf.name}: cron {hour:02d}:{minute:02d} UTC != MACRO_MONITORS[{wid}].scheduleHkt {(hh, mm)}")
                )
        stock_hkt = re.search(r"category:\s*'stock',[^}]*?scheduleHkt:\s*'(\d\d):(\d\d) HKT'", server, re.DOTALL)
        if stock_hkt and stock_hkt.groups() != expected_hkt:
            findings.append(
                (FAIL, f"{dag_wf.name}: cron {hour:02d}:{minute:02d} UTC != stockMonitors scheduleHkt {stock_hkt.groups()}")
            )
    findings.extend(_check_workflow_hygiene(root, dag_wf, dag_text))

    for wf in sorted(wf_dir.glob("*-daily-monitor.yml")):
        text = _read(wf)
        if CRON_RE.findall(text):
            findings.append((FAIL, f"{wf.name}: duplicate cron schedule alongside {dag_wf.name} (keep workflow_dispatch only)"))
        if "workflow_dispatch:" not in text:
            findings.append((FAIL, f"{wf.name}: missing workflow_dispatch trigger for manual re-runs"))
        findings.extend(_check_workflow_hygiene(root, wf, text))
    return findings


def gate_dependency_policy(root: Path) -> list[Finding]:
    """Enforce pyproject.toml runtime allowlist + uv.lock, stdlib-only verify_gates.py, zero npm deps, no Dockerfile."""
    approved, findings = _approved_runtime_imports(root)
    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    allowed_scripts = stdlib | {"scripts"} | approved

    scripts_dir = root / "scripts"
    if scripts_dir.exists():
        for script in sorted(scripts_dir.rglob("*.py")):
            rel = script.relative_to(root)
            is_self = script == scripts_dir / "ops" / "verify_gates.py"
            allowed = stdlib if is_self else allowed_scripts
            for mod in IMPORT_RE.findall(_read(script)):
                if mod not in allowed:
                    detail = (
                        f"verify_gates.py must stay stdlib-only (found `{mod}`)"
                        if is_self
                        else f"unapproved import `{mod}` (not in stdlib or pyproject.toml dependencies)"
                    )
                    findings.append((FAIL, f"{rel}: {detail}"))

    pkg_path = root / "web" / "package.json"
    if pkg_path.exists() and re.search(r'"(dependencies|devDependencies)"', _read(pkg_path)):
        findings.append((FAIL, "web/package.json declares npm dependencies"))
    for p in tracked_files(root):
        if p.name == "Dockerfile" or p.name.startswith("Dockerfile."):
            findings.append((FAIL, f"{p.relative_to(root)}: Dockerfile forbidden on Cloud Run Starter Tier (--no-build)"))
    return findings


def gate_secrets(root: Path) -> list[Finding]:
    return [
        (FAIL, f"{p.relative_to(root)}: looks like a hardcoded {label}")
        for p in tracked_files(root)
        if p.suffix.lower() not in {".png", ".ico", ".svg", ".zip", ".dll"}
        for text in (_read(p),)
        for label, rx in SECRET_PATTERNS.items()
        if rx.search(text)
    ]


def gate_skills_catalog(root: Path) -> list[Finding]:
    """Skills are discoverable (valid frontmatter) and listed in AGENTS.md + README.md."""
    findings: list[Finding] = []
    skills = [(p.parent.name, _read(p)) for p in sorted((root / ".agents" / "skills").glob("*/SKILL.md"))]
    agents_md = _read(root / "AGENTS.md")
    readme = _read(root / "README.md")
    known = {name for name, _ in skills}

    for name, text in skills:
        fm = parse_frontmatter(text)
        if fm.get("name") != name:
            findings.append((FAIL, f"{name}: frontmatter name={fm.get('name')!r} != directory"))
        if len(fm.get("description", "")) < 40:
            findings.append((FAIL, f"{name}: missing/too-short frontmatter description"))
        if f"`{name}`" not in agents_md:
            findings.append((FAIL, f"{name}: not listed in AGENTS.md skills catalog"))
        if f"/skills/{name}/SKILL.md" not in readme:
            findings.append((FAIL, f"{name}: not linked from README.md"))
        for ref in re.findall(r"\.agents/skills/([\w\-]+)", text):
            if ref not in known:
                findings.append((FAIL, f"{name}: references missing skill `{ref}`"))
    return findings


def gate_brief_hubs(root: Path) -> list[Finding]:
    server = _read(root / "web" / "server.js")
    m = re.search(r"const hubDefs = \{(.*?)\n      \};", server, re.DOTALL)
    if not m:
        return [(FAIL, "web/server.js: hubDefs block not found")]
    known = {p.stem for p in (root / "data" / "reports").glob("*.md")}
    macro_m = re.search(r"const MACRO_MONITORS = \[(.*?)\n\];", server, re.DOTALL)
    if macro_m:
        known.update(re.findall(r"\bid:\s*'([\w\-]+)'", macro_m.group(1)))
    wl_path = root / "data" / "watchlist.json"
    if wl_path.exists():
        import json as _json

        wl = _json.loads(_read(wl_path))
        if isinstance(wl, list):
            known.update(str(item.get("ticker", "")).strip().lower() for item in wl if isinstance(item, dict) and item.get("ticker"))
    return [
        (FAIL, f"hubDefs references unknown monitor id `{hid}`")
        for hub_ids in re.findall(r"ids:\s*\[([^\]]*)\]", m.group(1))
        for hid in re.findall(r"'([\w\-]+)'", hub_ids)
        if hid not in known
    ]


def gate_agents_md(root: Path) -> list[Finding]:
    """AGENTS.md must not rot: referenced repo paths exist, and every verification command runs in CI."""
    findings: list[Finding] = []
    text = _read(root / "AGENTS.md")
    seen: set[str] = set()
    for token in re.findall(r"`([^`\n]+)`", text):
        for raw in re.split(r"[ ,]+", token):
            cand = raw.strip("`,.;:)(")
            if (
                re.match(r"^(scripts|tests|web|src|data|docs|playbooks|\.github|\.agents)/[\w./\-]+$", cand)
                and not any(c in cand for c in "*<>")
                and not cand.endswith("/...")
                and cand not in seen
            ):
                seen.add(cand)
                if not (root / cand).exists():
                    findings.append((FAIL, f"AGENTS.md references missing path `{cand}`"))

    block = re.search(r"## 4\. Verification Commands.*?```bash\n(.*?)```", text, re.DOTALL)
    if not block:
        return findings + [(FAIL, "AGENTS.md: section 4 verification command block not found")]
    ci = _read(root / ".github" / "workflows" / "ci.yml")
    for line in block.group(1).splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        for cmd in (c.strip() for c in line.split("&&")):
            if cmd and cmd not in ci and cmd.replace(" -v", "") not in ci:
                findings.append((FAIL, f"AGENTS.md verification command not run in ci.yml: `{cmd}`"))
    return findings


# --------------------------------------------------------------------------- architecture & docs helpers
def _iter_ast_imports(tree: ast.AST) -> Iterator[tuple[int, str, tuple[str, ...]]]:
    """Yield normalized `(level, module, names)` tuples for all Import / ImportFrom AST nodes."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield (0, alias.name, ())
        elif isinstance(node, ast.ImportFrom):
            yield (node.level, node.module or "", tuple(a.name for a in node.names))


def _outward_import_targets(level: int, mod: str, names: tuple[str, ...]) -> list[str]:
    if level >= 2 and (mod.startswith(("monitors", "ops")) or (not mod and any(n in ("monitors", "ops") for n in names))):
        return [f"{'.' * level}{mod or '...'}"]
    if level == 0:
        if mod.startswith(("scripts.monitors", "scripts.ops")):
            return [mod]
        if mod == "scripts":
            return [f"scripts.{n}" for n in names if n in ("monitors", "ops")]
    return []


def _identifier_provider_tokens(ident: str) -> list[str]:
    """Split a snake_case or CamelCase identifier into lowercase segments matching provider tokens."""
    return [
        low
        for part in ident.split("_")
        for seg in _IDENT_SEGMENT_RE.findall(part)
        if (low := seg.lower()) in FORBIDDEN_LAYER0_PROVIDER_TOKENS
    ]


def _parse_ast(mod_path: Path, tree: ast.AST | None) -> tuple[ast.AST | None, str | None]:
    if tree is not None:
        return tree, None
    try:
        return ast.parse(_read(mod_path), filename=str(mod_path)), None
    except SyntaxError as exc:
        return None, f"syntax error while checking imports ({exc.msg})"


def _layer0_provider_token_violations(mod_path: Path, tree: ast.AST | None = None) -> list[str]:
    """Inspect AST identifiers, docstrings, and module stem of a Layer 0 module for provider tokens (INV-CA-9)."""
    violations: list[str] = []
    seen: set[tuple[str, str]] = set()

    def _record(kind: str, token: str, detail: str) -> None:
        if (kind, token) not in seen:
            seen.add((kind, token))
            violations.append(f"Layer 0 domain module contains provider token `{token}` in {detail} (INV-CA-9)")

    def _check_ident(name: str, label: str) -> None:
        for tok in _identifier_provider_tokens(name):
            _record("identifier", tok, f"{label} `{name}`")

    for tok in _identifier_provider_tokens(mod_path.stem):
        _record("filename", tok, f"module name `{mod_path.name}`")

    parsed, _ = _parse_ast(mod_path, tree)
    if parsed is None:
        return violations

    for node in ast.walk(parsed):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if doc := ast.get_docstring(node, clean=False):
                for m in _DOCSTRING_PROVIDER_RE.finditer(doc):
                    _record("docstring", m.group(1).lower(), "docstring")
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            _check_ident(node.name, "identifier")
        elif isinstance(node, ast.arg):
            _check_ident(node.arg, "argument")
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            _check_ident(node.id, "identifier")
        elif isinstance(node, ast.Attribute):
            _check_ident(node.attr, "attribute")
    return violations


def _layer0_import_violations(mod_path: Path, tree: ast.AST | None = None) -> list[str]:
    """Inspect AST imports of a Layer 0 module for forbidden external or outward layer dependencies."""
    parsed, err = _parse_ast(mod_path, tree)
    if parsed is None:
        return [err] if err else []

    violations: list[str] = []
    for level, mod, names in _iter_ast_imports(parsed):
        if outward := _outward_import_targets(level, mod, names):
            violations.extend(f"Layer 0 domain module imports outward layer `{t}`" for t in outward)
            continue
        if level > 0:
            dots = "." * level
            targets = [mod] if mod else list(names)
            for tgt in targets:
                if tgt.split(".", 1)[0] in LAYER1_PACKAGES:
                    violations.append(f"Layer 0 domain module imports Layer 1 adapter `{dots}{tgt}`")
            continue

        top = mod.split(".", 1)[0]
        if top in FORBIDDEN_LAYER0_IMPORTS or any(
            mod == d or mod.startswith(f"{d}.") for d in FORBIDDEN_LAYER0_DOTTED_IMPORTS
        ):
            violations.append(f"Layer 0 domain module imports forbidden adapter `{mod}`")
        elif mod == "http" and "client" in names:
            violations.append("Layer 0 domain module imports forbidden adapter `http.client`")
        elif mod == "scripts.common":
            violations.extend(
                f"Layer 0 domain module imports Layer 1 adapter `scripts.common.{name}`"
                for name in names
                if name in LAYER1_PACKAGES
            )
        elif mod.startswith("scripts.common.") and mod.split(".")[2] in LAYER1_PACKAGES:
            violations.append(f"Layer 0 domain module imports Layer 1 adapter `{mod}`")
    return violations


def _layer1_import_violations(mod_path: Path, tree: ast.AST | None = None) -> list[str]:
    """Inspect AST imports of a Layer 1 adapter for outward imports into scripts.monitors or scripts.ops."""
    parsed, err = _parse_ast(mod_path, tree)
    if parsed is None:
        return [err] if err else []
    return [
        f"Layer 1 adapter imports outward layer `{target}`"
        for level, mod, names in _iter_ast_imports(parsed)
        for target in _outward_import_targets(level, mod, names)
    ]


def _iter_relative_md_links(md_path: Path) -> list[tuple[str, Path]]:
    prose = FENCED_CODE_RE.sub("", _read(md_path))
    links: list[tuple[str, Path]] = []
    for raw_href in MD_LINK_RE.findall(prose):
        if raw_href.startswith(("http://", "https://", "mailto:", "#")):
            continue
        if target_part := raw_href.split("#", 1)[0]:
            links.append((raw_href, (md_path.parent / target_part).resolve()))
    return links


def _check_common_layers(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    common_dir = root / "scripts" / "common"
    if not common_dir.exists():
        return findings

    for mod_path in sorted(common_dir.rglob("*.py")):
        rel = mod_path.relative_to(common_dir)
        if "__pycache__" in rel.parts or rel.parts == ("__init__.py",):
            continue
        rel_str = f"scripts/common/{rel.as_posix()}"
        is_layer0 = len(rel.parts) == 2 and rel.parts[0] == "core_analysis"
        is_layer1 = len(rel.parts) == 2 and rel.parts[0] in LAYER1_PACKAGES
        if not (is_layer0 or is_layer1):
            findings.append(
                (
                    FAIL,
                    f"{rel_str}: unclassified scripts/common module "
                    f"(INV-CA-10: place Layer 0 in core_analysis/ or Layer 1 in {sorted(LAYER1_PACKAGES)})",
                )
            )
            continue

        try:
            tree: ast.AST | None = ast.parse(_read(mod_path), filename=str(mod_path))
        except SyntaxError as exc:
            findings.append((FAIL, f"{rel_str}: syntax error while checking imports ({exc.msg})"))
            continue

        if is_layer0:
            msgs = _layer0_import_violations(mod_path, tree) + _layer0_provider_token_violations(mod_path, tree)
        else:
            msgs = _layer1_import_violations(mod_path, tree)
        findings.extend((FAIL, f"{rel_str}: {msg}") for msg in msgs)
    return findings


def _check_docs_integrity(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    docs_dir = root / "docs"
    if not docs_dir.exists():
        return findings

    for md_file in sorted(docs_dir.rglob("*.md")):
        for raw_href, resolved in _iter_relative_md_links(md_file):
            if not resolved.exists():
                findings.append((FAIL, f"{md_file.relative_to(root)}: broken relative link `{raw_href}`"))
            elif LINE_ANCHOR_RE.search(raw_href):
                findings.append(
                    (
                        FAIL,
                        f"{md_file.relative_to(root)}: brittle line anchor `{raw_href}` "
                        "(link to file or symbol name instead)",
                    )
                )

    for script in monitor_scripts(root):
        slug = script.stem.removeprefix("monitor_").replace("_", "-")
        spec_dir = docs_dir / "specs" / slug
        if not spec_dir.is_dir() or not list(spec_dir.glob("*.md")):
            findings.append((FAIL, f"{script.name}: missing spec docs under docs/specs/{slug}/"))

    readme_path = docs_dir / "README.md"
    if readme_path.exists():
        linked_targets = {resolved for _, resolved in _iter_relative_md_links(readme_path)}
        indexed_files = sorted(
            list((docs_dir / "architecture").glob("*.md")) + list((docs_dir / "specs").rglob("*.md"))
        )
        for doc_file in indexed_files:
            if doc_file.resolve() not in linked_targets:
                findings.append((FAIL, f"{doc_file.relative_to(root)}: not linked from docs/README.md"))

    specs_dir = docs_dir / "specs"
    if specs_dir.exists():
        for spec_file in sorted(specs_dir.rglob("*.md")):
            for lineno, line in enumerate(_read(spec_file).splitlines(), 1):
                if STALE_STDLIB_CLAIM_RE.search(line):
                    findings.append(
                        (FAIL, f"{spec_file.relative_to(root)}:{lineno}: stale stdlib-only claim ({line.strip()[:80]})")
                    )
    return findings


def _extract_dag_waves_from_code(dag_py: Path) -> tuple[tuple[tuple[str, ...], ...] | None, str | None]:
    try:
        tree = ast.parse(_read(dag_py), filename=str(dag_py))
    except SyntaxError as exc:
        return None, f"scripts/ops/run_daily_dag.py: syntax error while parsing DAG_WAVES ({exc.msg})"

    raw_node: ast.AST | None = None
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "DAG_WAVES":
            raw_node = node.value
            break
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "DAG_WAVES" for t in node.targets
        ):
            raw_node = node.value
            break

    if raw_node is None:
        return None, "scripts/ops/run_daily_dag.py: missing module-level DAG_WAVES literal"

    try:
        val = ast.literal_eval(raw_node)
    except (ValueError, TypeError) as exc:
        return None, f"scripts/ops/run_daily_dag.py: DAG_WAVES must be a literal tuple of string tuples ({exc})"

    if not isinstance(val, (tuple, list)) or not val:
        return None, "scripts/ops/run_daily_dag.py: DAG_WAVES must be a non-empty tuple of monitor tuples"

    waves: list[tuple[str, ...]] = []
    for wave in val:
        if not isinstance(wave, (tuple, list)) or not wave or any(not isinstance(m, str) or not m for m in wave):
            return None, "scripts/ops/run_daily_dag.py: each DAG_WAVES entry must be a non-empty tuple of strings"
        waves.append(tuple(wave))
    return tuple(waves), None


def _extract_dag_waves_from_spec(spec_md: Path) -> tuple[tuple[tuple[str, ...], ...] | None, str | None]:
    match = DAG_SPEC_SECTION_RE.search(_read(spec_md))
    if not match:
        return None, "docs/architecture/workflow-loops-and-architecture-spec.md: missing `### 2.1` DAG wave section"

    section = FENCED_CODE_RE.sub("", match.group(1))
    grouped: list[list[str]] = []
    for row in DAG_SPEC_ROW_RE.finditer(section):
        wave_num = int(row.group(1))
        monitor_id = row.group(2)
        if wave_num < 1:
            return None, "docs/architecture/workflow-loops-and-architecture-spec.md (§2.1): invalid wave number W0"
        if wave_num == len(grouped):
            grouped[-1].append(monitor_id)
        elif wave_num == len(grouped) + 1:
            grouped.append([monitor_id])
        else:
            return (
                None,
                "docs/architecture/workflow-loops-and-architecture-spec.md (§2.1): "
                f"non-sequential wave row W{wave_num} after W{len(grouped)}",
            )

    if not grouped:
        return (
            None,
            "docs/architecture/workflow-loops-and-architecture-spec.md (§2.1): "
            "no `| **W<n>** | `<monitor>` |` rows found",
        )
    return tuple(tuple(wave) for wave in grouped), None


def _check_dag_spec_parity(root: Path) -> list[Finding]:
    dag_py = root / "scripts" / "ops" / "run_daily_dag.py"
    spec_md = root / "docs" / "architecture" / "workflow-loops-and-architecture-spec.md"
    if not dag_py.exists() or not spec_md.exists():
        return []

    code_waves, code_err = _extract_dag_waves_from_code(dag_py)
    if code_err:
        return [(FAIL, code_err)]

    doc_waves, doc_err = _extract_dag_waves_from_spec(spec_md)
    if doc_err:
        return [(FAIL, doc_err)]

    if code_waves != doc_waves:
        return [
            (
                FAIL,
                "DAG wave SSoT mismatch: scripts/ops/run_daily_dag.py "
                f"DAG_WAVES={code_waves!r} != workflow-loops-and-architecture-spec.md §2.1={doc_waves!r}",
            )
        ]
    return []


CSV_SCHEMA_REGISTRY: tuple[tuple[str, str, str, str], ...] = (
    ("monitor_gpu_rent.py", "HISTORY_COLUMNS", "gpu-rent-history.csv", "docs/specs/gpu-rent/architecture-and-methodology.md"),
    ("monitor_gpu_rent.py", "MARKET_INDEX_COLUMNS", "gpu-market-index.csv", "docs/specs/gpu-rent/architecture-and-methodology.md"),
    ("monitor_fedwatch.py", "HISTORY_COLUMNS", "fedwatch-history.csv", "docs/specs/fedwatch/architecture-and-methodology.md"),
    ("monitor_ai_credit.py", "HISTORY_FIELDS", "ai-credit-history.csv", "docs/specs/ai-credit/architecture-provenance.md"),
    ("monitor_positioning.py", "HISTORY_COLUMNS", "positioning-history.csv", "docs/specs/positioning/architecture-provenance.md"),
    ("monitor_cybersecurity.py", "HISTORY_COLUMNS", "cybersecurity-history.csv", "docs/specs/cybersecurity/architecture-and-methodology.md"),
    ("monitor_cybersecurity.py", "COMPS_HISTORY_COLUMNS", "cybersecurity-comps-history.csv", "docs/specs/cybersecurity/architecture-and-methodology.md"),
    ("cybersecurity/threats.py", "RANSOM_CACHE_COLUMNS", "cybersecurity-ransomware-monthly.csv", "docs/specs/cybersecurity/architecture-and-methodology.md"),
    ("monitor_stock.py", "STOCK_HISTORY_COLUMNS", "stocks-history.csv", "docs/specs/stock/architecture-provenance.md"),
)


def _extract_top_level_str_seq(py_path: Path, symbol: str) -> tuple[tuple[str, ...] | None, str | None]:
    try:
        tree = ast.parse(_read(py_path), filename=str(py_path))
    except SyntaxError as exc:
        return None, f"{py_path.name}: syntax error while parsing {symbol} ({exc.msg})"

    raw_node: ast.AST | None = None
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == symbol:
            raw_node = node.value
            break
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == symbol for t in node.targets):
            raw_node = node.value
            break

    if raw_node is None:
        return None, f"{py_path.name}: missing module-level {symbol}"

    try:
        val = ast.literal_eval(raw_node)
    except (ValueError, TypeError) as exc:
        return None, f"{py_path.name}: {symbol} must be a literal string sequence ({exc})"

    if not isinstance(val, (list, tuple)) or not val or any(not isinstance(c, str) or not c for c in val):
        return None, f"{py_path.name}: {symbol} must be a non-empty sequence of strings"
    return tuple(val), None


def _check_common_inventory_parity(root: Path) -> list[Finding]:
    common_dir = root / "scripts" / "common"
    spec_md = root / "docs" / "architecture" / "workflow-loops-and-architecture-spec.md"
    if not common_dir.exists() or not spec_md.exists():
        return []

    actual: set[str] = set()
    for mod_path in sorted(common_dir.rglob("*.py")):
        rel = mod_path.relative_to(common_dir)
        if "__pycache__" in rel.parts or mod_path.name == "__init__.py":
            continue
        actual.add(rel.as_posix())
    if not actual:
        return []

    match = COMMON_SPEC_SECTION_RE.search(_read(spec_md))
    if not match:
        return [(FAIL, "docs/architecture/workflow-loops-and-architecture-spec.md: missing `### 3.1` module inventory")]

    documented = set(COMMON_SPEC_LINK_RE.findall(FENCED_CODE_RE.sub("", match.group(1))))
    findings: list[Finding] = []
    for mod in sorted(actual - documented):
        findings.append(
            (
                FAIL,
                f"scripts/common/{mod}: missing from workflow-loops-and-architecture-spec.md §3.1 inventory",
            )
        )
    for mod in sorted(documented - actual):
        findings.append(
            (
                FAIL,
                f"workflow-loops-and-architecture-spec.md §3.1: stale module reference `scripts/common/{mod}`",
            )
        )
    return findings


def _check_csv_schema_parity(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    producers: dict[str, set[str]] = {}
    monitors_dir = root / "scripts" / "monitors"

    for script_name, const_name, csv_name, spec_rel in CSV_SCHEMA_REGISTRY:
        script_path = monitors_dir / script_name
        if not script_path.exists():
            continue
        cols, err = _extract_top_level_str_seq(script_path, const_name)
        if err:
            findings.append((FAIL, err))
            continue
        assert cols is not None
        producers[csv_name] = set(cols)

        spec_path = root / spec_rel
        if not spec_path.exists():
            continue
        spec_text = _read(spec_path)
        count_found: int | None = None
        for line in spec_text.splitlines():
            if csv_name not in line and const_name not in line:
                continue
            m = re.search(r"\b(\d+)[\s-]*(?:col(?:umn)?s?)\b", line, re.IGNORECASE)
            if m:
                count_found = int(m.group(1))
                break
        if count_found is None:
            findings.append(
                (FAIL, f"{spec_rel}: missing column count for `{csv_name}` (`{const_name}` has {len(cols)} cols)")
            )
        elif count_found != len(cols):
            findings.append(
                (
                    FAIL,
                    f"{spec_rel}: `{csv_name}` column count drift (doc={count_found} != {script_name} {const_name}={len(cols)})",
                )
            )

    # Verify monitor_stock.py load_cross_monitor_context csv_map columns exist in upstream producer schemas
    stock_py = monitors_dir / "monitor_stock.py"
    if stock_py.exists() and producers:
        try:
            tree = ast.parse(_read(stock_py), filename=str(stock_py))
        except SyntaxError:
            tree = None
        if tree is not None:
            for fn in tree.body:
                if isinstance(fn, ast.FunctionDef) and fn.name == "load_cross_monitor_context":
                    for stmt in ast.walk(fn):
                        val_node: ast.AST | None = None
                        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == "csv_map":
                            val_node = stmt.value
                        elif isinstance(stmt, ast.Assign) and any(
                            isinstance(t, ast.Name) and t.id == "csv_map" for t in stmt.targets
                        ):
                            val_node = stmt.value
                        if val_node is None:
                            continue
                        try:
                            csv_map = ast.literal_eval(val_node)
                        except (ValueError, TypeError):
                            continue
                        if isinstance(csv_map, dict):
                            for link_name, entry in csv_map.items():
                                if not isinstance(entry, tuple) or len(entry) != 3:
                                    continue
                                fname, fb_cols, wow_cols = entry
                                if fname not in producers:
                                    continue
                                for col in (*fb_cols, *wow_cols):
                                    if col not in producers[fname]:
                                        findings.append(
                                            (
                                                FAIL,
                                                f"monitor_stock.py csv_map[{link_name!r}]: column `{col}` "
                                                f"not in producer schema `{fname}`",
                                            )
                                        )
    return findings


def _check_web_label_parity(root: Path) -> list[Finding]:
    app_js_path = root / "web" / "app.js"
    monitors_dir = root / "scripts" / "monitors"
    if not app_js_path.exists() or not monitors_dir.exists():
        return []

    app_js = _read(app_js_path)
    var_to_mon = {
        "fwRegime": "fedwatch",
        "credDir": "ai_credit",
        "transStage": "ai_credit",
        "stressReg": "ai_credit",
        "cyberCall": "cybersecurity",
    }
    tokens_by_mon: dict[str, set[str]] = {
        m: set() for m in ("positioning", "fedwatch", "gpu_rent", "ai_credit", "cybersecurity", "stock")
    }

    for match in re.finditer(r"/((?:\\/|[^/\n])+)/[a-z]*\.test\((\w+)\)", app_js):
        pat, var = match.group(1), match.group(2)
        if var in var_to_mon:
            for raw_tok in pat.split("|"):
                tok = raw_tok.replace(r"\/", "/").strip()
                if tok and not re.search(r"[\\^$*+?()\[\]{}]", tok):
                    tokens_by_mon[var_to_mon[var]].add(tok)

    pos_block = re.search(r"if\s*\(posDir\)\s*\{(.*?)const\s+fwMon", app_js, re.DOTALL)
    if pos_block:
        for tok in re.findall(r"up\.includes\(['\"]([^'\"]+)['\"]\)", pos_block.group(1)):
            tokens_by_mon["positioning"].add(tok)

    for tok in re.findall(r"\bsd(?:\.toUpperCase\(\))?\.includes\(['\"]([^'\"]+)['\"]\)", app_js):
        tokens_by_mon["stock"].add(tok)

    gpu_match = re.search(r"Collateral Regime:\\s\*`([A-Z _-]+)", app_js)
    if gpu_match:
        tokens_by_mon["gpu_rent"].add(gpu_match.group(1))

    # Dashboard card regime-pill matchers (`else if (m.id === '<id>') { ... }`)
    card_id_to_mon = {
        "fedwatch": "fedwatch",
        "ai-credit": "ai_credit",
        "positioning": "positioning",
        "cybersecurity": "cybersecurity",
    }
    for cid, mon_key in card_id_to_mon.items():
        block_m = re.search(
            rf"m\.id\s*===\s*['\"]{re.escape(cid)}['\"]\)\s*\{{(.*?)(?=\}}\s*else\s+if\s*\(m\.id\s*===|\n\s*\}}\n\n\s*card\.innerHTML|\Z)",
            app_js,
            re.DOTALL,
        )
        if not block_m:
            continue
        blk = block_m.group(1)
        for tok in re.findall(r"regime\s*===\s*['\"]([^'\"]+)['\"]", blk):
            tokens_by_mon[mon_key].add(tok)
        for tok in re.findall(r"regime\.includes\(['\"]([^'\"]+)['\"]\)", blk):
            tokens_by_mon[mon_key].add(tok)
        for tok in re.findall(r"\.replace\(['\"]([^'\"]+)['\"]\s*,", blk):
            tokens_by_mon[mon_key].add(tok)

    findings: list[Finding] = []
    tpl_dir = root / "scripts" / "templates"
    for mon, tokens in sorted(tokens_by_mon.items()):
        script_path = monitors_dir / f"monitor_{mon}.py"
        if not tokens or not script_path.exists():
            continue
        parts = [_read(script_path)]
        sub_dir = monitors_dir / mon
        if sub_dir.is_dir():
            parts.extend(_read(p) for p in sorted(sub_dir.glob("*.py")))
        if tpl_dir.is_dir():
            parts.extend(_read(t) for t in sorted(tpl_dir.glob(f"{mon}*.j2")))
        bundle = "\n".join(parts).upper()
        for tok in sorted(tokens):
            if tok.upper() not in bundle:
                findings.append(
                    (
                        FAIL,
                        f"web/app.js label parity: `{tok}` not emitted by scripts/monitors/monitor_{mon}.py",
                    )
                )
    return findings


def gate_architecture_and_docs(root: Path) -> list[Finding]:
    """Enforce L0/L1 purity, module layout, docs links, DAG/inventory/CSV/web-label SSoT parity, and claim hygiene."""
    return (
        _check_common_layers(root)
        + _check_docs_integrity(root)
        + _check_dag_spec_parity(root)
        + _check_common_inventory_parity(root)
        + _check_csv_schema_parity(root)
        + _check_web_label_parity(root)
    )


# --------------------------------------------------------------------------- runner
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
        level = FAIL if any(f[0] == FAIL for f in findings) else (WARN if findings else PASS)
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
