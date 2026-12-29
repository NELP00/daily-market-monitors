"""Shared SVG escaping and Jinja2 document wrapper helpers."""

from __future__ import annotations

from scripts.common.templates import render_template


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
    elements: list[str],
    *,
    background: str = "#0f172a",
    radius: int = 12,
) -> str:
    """Wrap SVG elements inside a dark-theme SVG root document rendered via Jinja2."""
    return render_template(
        "svg_document.svg.j2",
        width=width,
        height=height,
        background=background,
        radius=radius,
        elements=elements,
    )
