"""Cached Jinja2 template environment for Markdown and SVG rendering."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"


@lru_cache(maxsize=1)
def get_template_env() -> Environment:
    """Return the cached Jinja2 Environment rooted at scripts/templates/."""
    return Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )


def render_template(name: str, **context: Any) -> str:
    """Render a named template under scripts/templates/ with the given context."""
    return get_template_env().get_template(name).render(**context)
