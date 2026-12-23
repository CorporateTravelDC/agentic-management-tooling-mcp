"""second_brain/atlas/render.py -- the atlas data as one self-contained page (stdlib only).

The page loads no script from anywhere. Its only outside request is the Google Fonts stylesheet, with a system-font
fallback. Every value from the data is set with textContent in the page, never as markup, and the page links only
https URLs. The data sits in a JSON script block with every "<" escaped, so a title cannot close the block.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

from .core import assert_public_safe

TEMPLATES = Path(__file__).resolve().parent / "templates"


def _data_block(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True).replace("<", "\\u003c")


def _page(title: str, body_tmpl: str, data: dict) -> str:
    assert_public_safe(data)
    head = (TEMPLATES / "head.html.tmpl").read_text(encoding="utf-8").replace("__TITLE__", html.escape(title))
    body = (TEMPLATES / body_tmpl).read_text(encoding="utf-8").replace("__DATA__", _data_block(data))
    return head + body


def render_atlas(data: dict, title: str = "") -> str:
    name = (data.get("publication") or {}).get("name") or "Publication"
    return _page(title or f"{name} Atlas", "atlas.html.tmpl", data)


def render_compare(data: dict, title: str = "") -> str:
    return _page(title or f"{data['a']['name']} and {data['b']['name']}", "compare.html.tmpl", data)
