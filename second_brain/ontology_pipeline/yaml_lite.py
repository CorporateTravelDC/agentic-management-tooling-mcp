"""second_brain/ontology_pipeline/yaml_lite.py -- a small, strict YAML subset reader (stdlib only).

It reads `org.yaml`, which nests deeper than note front matter. (Note front matter is read by
second_brain._vault.parse_front_matter, as in the rest of the package.) It covers:

  * mappings by indentation (`key: value`, `key:` with an indented block below);
  * block lists of scalars (`- item`) and inline lists (`[a, b, "c d"]`);
  * plain, "double-quoted" and 'single-quoted' scalars; `# comments`;
  * true / false -> bool, integers -> int, null / ~ / empty -> None. Dates stay strings.

It refuses anchors, tags, multi-line scalars (| and >), flow mappings ({...}) and lists of mappings, with the
line number. PyYAML is not needed. If an organisation already has PyYAML, nothing changes: the files stay plain.
"""
from __future__ import annotations

import re

__all__ = ["YamlError", "loads"]


class YamlError(ValueError):
    pass


_KEY_RE = re.compile(r"^(?P<key>[A-Za-z0-9_][A-Za-z0-9_ .-]*?)\s*:(?:\s+(?P<val>.*))?$")


def _strip_comment(line: str) -> str:
    out, quote = [], None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            break
        out.append(ch)
    return "".join(out).rstrip()


def _scalar(text: str, line: int):
    t = text.strip()
    if t == "" or t in ("null", "~", "Null", "NULL"):
        return None
    if t.startswith("[["):
        return t
    if t[0] == '"':
        if not t.endswith('"') or len(t) < 2:
            raise YamlError(f"line {line}: unclosed double quote")
        return bytes(t[1:-1], "utf-8").decode("unicode_escape") if "\\" in t else t[1:-1]
    if t[0] == "'":
        if not t.endswith("'") or len(t) < 2:
            raise YamlError(f"line {line}: unclosed single quote")
        return t[1:-1].replace("''", "'")
    if t[0] in "&*!|>{":
        raise YamlError(f"line {line}: {t[0]!r} is outside the supported YAML subset")
    if t[0] == "[":
        if not t.endswith("]"):
            raise YamlError(f"line {line}: unclosed inline list")
        return [_scalar(p, line) for p in _split_inline(t[1:-1], line) if p.strip() != ""]
    if t in ("true", "True", "yes"):
        return True
    if t in ("false", "False", "no"):
        return False
    if re.fullmatch(r"[+-]?\d+", t):
        return int(t)
    return t


def _split_inline(body: str, line: int) -> list[str]:
    parts, cur, quote = [], [], None
    for ch in body:
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            cur.append(ch)
        elif ch == ",":
            parts.append("".join(cur))
            cur = []
        elif ch in "[]{}":
            raise YamlError(f"line {line}: nested inline collections are not supported")
        else:
            cur.append(ch)
    if quote:
        raise YamlError(f"line {line}: unclosed quote in inline list")
    parts.append("".join(cur))
    return parts


def loads(text: str) -> dict:
    """Parse the supported subset. The top level is always a mapping."""
    rows = []
    for n, raw in enumerate(text.splitlines(), 1):
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise YamlError(f"line {n}: a tab in the indentation is not allowed")
        s = _strip_comment(raw)
        if s.strip() in ("", "---", "..."):
            continue
        rows.append((len(s) - len(s.lstrip(" ")), s.strip(), n))
    value, i = _block(rows, 0, 0)
    if i != len(rows):
        raise YamlError(f"line {rows[i][2]}: unexpected indentation")
    return value if isinstance(value, dict) else {}


def _block(rows, i, indent):
    if i >= len(rows):
        return None, i
    if rows[i][1].startswith("- ") or rows[i][1] == "-":
        out = []
        while i < len(rows) and rows[i][0] == indent and (rows[i][1].startswith("- ") or rows[i][1] == "-"):
            item = rows[i][1][1:].strip()
            if _KEY_RE.match(item) and not item.startswith(("\"", "'", "[")):
                raise YamlError(f"line {rows[i][2]}: a list of mappings is outside the supported subset")
            out.append(_scalar(item, rows[i][2]))
            i += 1
        return out, i
    out: dict = {}
    while i < len(rows) and rows[i][0] == indent:
        _ind, s, n = rows[i]
        m = _KEY_RE.match(s)
        if not m:
            raise YamlError(f"line {n}: expected 'key: value', got {s[:40]!r}")
        key, val = m.group("key").strip(), m.group("val")
        if key in out:
            raise YamlError(f"line {n}: duplicate key {key!r}")
        i += 1
        if val is None or val.strip() == "":
            if i < len(rows) and rows[i][0] > indent:
                out[key], i = _block(rows, i, rows[i][0])
            elif i < len(rows) and rows[i][0] == indent and rows[i][1].startswith("- "):
                out[key], i = _block(rows, i, indent)     # a list at the same indent as its key
            else:
                out[key] = None
        else:
            out[key] = _scalar(val, n)
    if i < len(rows) and rows[i][0] > indent:
        raise YamlError(f"line {rows[i][2]}: unexpected indentation")
    return out, i
