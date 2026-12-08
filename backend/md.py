"""Render the final report's Markdown to safe HTML on the server (no CDN libraries needed)."""
from __future__ import annotations

import re

import markdown


def render_report(md_text: str) -> str:
    # The report is pasted from Gemini: treat any raw HTML in it as plain text.
    safe = (md_text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    # Markdown block quotes start with '>': restore that one use at line start.
    safe = re.sub(r"(?m)^(\s*)&gt;", r"\1>", safe)
    html = markdown.markdown(safe, extensions=["tables", "sane_lists"])
    # Neutralise script links like [x](javascript:...).
    html = re.sub(r'href="\s*(javascript|data|vbscript):[^"]*"', 'href="#"', html, flags=re.I)
    return html.replace("<a href=", '<a target="_blank" rel="noopener" href=')
