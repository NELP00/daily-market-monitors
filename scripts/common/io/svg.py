"""Shared SVG escaping and Jinja2 document wrapper helpers."""

from __future__ import annotations

from collections.abc import Sequence

from scripts.common.io.templates import render_template


def svg_escape(text: str) -> str:
    """Escape XML special characters for safe SVG text/attribute interpolation."""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def render_svg_document(
    width: int,
    height: int,
    elements: Sequence[str],
    *,
    background: str | None = "#0f172a",
    radius: int = 12,
    stroke: str = "",
    extra_attrs: str = "",
) -> str:
    """Wrap SVG elements inside a dark-theme SVG root document rendered via Jinja2."""
    return render_template(
        "svg_document.svg.j2",
        width=width,
        height=height,
        background=background,
        radius=radius,
        stroke=stroke,
        extra_attrs=extra_attrs,
        elements=elements,
    )
