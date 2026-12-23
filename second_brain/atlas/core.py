"""second_brain/atlas/core.py -- the five atlas stages (stdlib only). See __init__.py for the stages.

Every function here is pure: it reads the items it is given and returns new data. Only cli.py reads files or a feed
and writes output, and it calls assert_public_safe() first.
"""
from __future__ import annotations

import collections
import email.utils
import html
import itertools
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

from second_brain._vault import as_list, parse_front_matter

DEFAULTS = {
    "min_count": 2,        # stage 2: a tag joins the vocabulary when this many items carry it
    "infer_min": 2,        # stage 3: an untagged item gets a term its text uses at least this many times
    "minj": 0.2,           # stage 5: pairs below this Jaccard overlap do not pull concepts together
    "max_iter": 30,        # stage 5: label propagation rounds (it stops early when nothing moves)
    "aliases": {},         # "chauffeur": "Executive transport" -- a synonym and the label it folds into
    "drop": [],            # terms that are formats, not concepts ("weekly recap", "news brief")
    "site_url_keys": ["url", "site_url", "permalink"],
    "site_base": "",       # https://blog.example.org/ -- the item URL is site_base + slug + site_suffix
    "site_suffix": "",     # ".html" when the site serves slug.html
    "own_hosts": [],       # hosts that are the publication itself, left out of "sources cited"
    "publication": {"name": "", "links": []},
}

_LINK_RE = re.compile(r"https?://([A-Za-z0-9.-]+)")
_TAG_RE = re.compile(r"<[^>]+>")


class PublicSafetyError(ValueError):
    """The output would show something the published items do not: a file path, a folder or a vault path."""


# ---------------------------------------------------------------- helpers
def https(url) -> str:
    """The URL when it is an https link, else ''. The page only ever links https."""
    url = str(url or "").strip()
    return url if url.startswith("https://") and " " not in url else ""


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def merge_config(cfg: dict | None) -> dict:
    out = {k: (v.copy() if isinstance(v, (dict, list)) else v) for k, v in DEFAULTS.items()}
    for k, v in (cfg or {}).items():
        if k == "meta":                      # accepted spelling for the drop list
            out["drop"] = list(out["drop"]) + list(v)
        elif k in out:
            out[k] = v
    out["aliases"] = {str(k).lower(): str(v) for k, v in (out["aliases"] or {}).items()}
    out["drop"] = sorted({str(x).lower() for x in out["drop"]})
    return out


def _syndication_block(fm_text: str) -> tuple[str, list[dict]]:
    """Take the `syndication:` block out of raw front matter: `- site: X` + `url: Y`, `- X | https://...` or a URL."""
    lines, out, rest, inside, cur = fm_text.splitlines(), [], [], False, None
    for line in lines:
        if re.match(r"^syndication:\s*$", line):
            inside = True
            continue
        if inside:
            if line.startswith((" ", "\t", "-")) and line.strip():
                s = line.strip()
                m = re.match(r"^-\s*site:\s*(.+)$", s)
                if m:
                    cur = {"site": m.group(1).strip().strip("\"'"), "url": ""}
                    out.append(cur)
                    continue
                m = re.match(r"^url:\s*(.+)$", s)
                if m and cur is not None:
                    cur["url"] = m.group(1).strip().strip("\"'")
                    continue
                m = re.match(r"^-\s*\"?([^|\"]+?)\s*\|\s*(https://\S+?)\"?$", s)
                if m:
                    out.append({"site": m.group(1).strip(), "url": m.group(2)})
                    cur = None
                    continue
                m = re.match(r"^-\s*\"?(https://\S+?)\"?$", s)
                if m:
                    out.append({"site": _host(m.group(1)), "url": m.group(1)})
                    cur = None
                    continue
                continue
            inside = False
        rest.append(line)
    return "\n".join(rest), [{"site": s["site"], "url": https(s["url"])} for s in out if https(s["url"])]


# ---------------------------------------------------------------- stage 1: collect
def item_from_markdown(text: str, cfg: dict, slug_hint: str = "") -> dict | None:
    """One published item from a Markdown file's text, or None for a draft or a file with no front matter."""
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end < 0:
        return None
    fm_raw = text[3:end]
    fm_clean, synd = _syndication_block(fm_raw)
    meta, body = parse_front_matter("---" + fm_clean + text[end:])
    if str(meta.get("draft", "")).strip().lower() in ("true", "yes", "1"):
        return None
    title = str(meta.get("title") or "").strip()
    if not title:
        return None
    sub = str(meta.get("subtitle") or meta.get("description") or "").strip()
    site = ""
    for k in cfg["site_url_keys"]:
        site = https(meta.get(k))
        if site:
            break
    if not site and cfg["site_base"]:
        slug = str(meta.get("slug") or slug_hint or "").strip().strip("/")
        if slug and re.fullmatch(r"[A-Za-z0-9._-]+", slug):
            site = https(cfg["site_base"].rstrip("/") + "/" + slug + cfg["site_suffix"])
    sub_url = https(meta.get("substack_url"))
    if sub_url and all(s["url"] != sub_url for s in synd):
        synd.insert(0, {"site": "Substack", "url": sub_url})
    return {"title": title, "sub": sub, "date": str(meta.get("date") or "")[:10], "series": as_list(meta.get("series")),
            "tags": as_list(meta.get("tags")), "text": body, "site": site, "syndication": synd}


def collect_markdown(folder, cfg: dict | None = None) -> list[dict]:
    """Every published item in a folder of Markdown files (not recursive), in file-name order."""
    cfg = merge_config(cfg)
    items = []
    for path in sorted(Path(folder).glob("*.md")):
        it = item_from_markdown(path.read_text(encoding="utf-8", errors="replace"), cfg, slug_hint=path.stem)
        if it:
            items.append(it)
    return items


def _date(raw: str) -> str:
    raw = (raw or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", raw):
        return raw[:10]
    try:
        return email.utils.parsedate_to_datetime(raw).date().isoformat()
    except (TypeError, ValueError, IndexError):
        return ""


def _text(node) -> str:
    return html.unescape(_TAG_RE.sub(" ", "".join(node.itertext()) if node is not None else ""))


def collect_feed(xml_text: str, cfg: dict | None = None) -> list[dict]:
    """Every item of an RSS 2.0 or Atom feed. Categories become tags. A feed only carries published items."""
    merge_config(cfg)
    root = ET.fromstring(xml_text)
    items = []

    def local(tag):
        return tag.rsplit("}", 1)[-1]

    for node in root.iter():
        name = local(node.tag)
        if name not in ("item", "entry"):
            continue
        kids = {}
        for ch in node:
            kids.setdefault(local(ch.tag), []).append(ch)
        title = _text((kids.get("title") or [None])[0]).strip()
        if not title:
            continue
        link = ""
        for ln in kids.get("link", []):
            href = ln.get("href") or (ln.text or "")
            if ln.get("rel") in (None, "alternate") and https(href):
                link = https(href)
                break
        tags = []
        for c in kids.get("category", []):
            t = (c.get("term") or c.text or "").strip()
            if t:
                tags.append(t)
        body_node = (kids.get("encoded") or kids.get("content") or kids.get("description") or kids.get("summary") or [None])[0]
        date = (kids.get("pubDate") or kids.get("published") or kids.get("updated") or kids.get("date") or [None])[0]
        items.append({"title": title, "sub": _text((kids.get("summary") or kids.get("description") or [None])[0]).strip()[:300],
                      "date": _date(date.text if date is not None else ""), "series": [], "tags": tags,
                      "text": _text(body_node), "site": link, "syndication": [],
                      "raw_html": "".join(body_node.itertext()) if body_node is not None else ""})
    return items


# ---------------------------------------------------------------- stages 2-5
def build_vocabulary(items: list[dict], cfg: dict):
    """Stage 2. Returns (per-item concept keys, display labels, kept keys)."""
    display: dict[str, collections.Counter] = {}
    concepts = []
    for it in items:
        seen = {}
        for t in it["tags"]:
            k = t.lower().strip()
            if not k or k in cfg["drop"]:
                continue
            label = cfg["aliases"].get(k, t.strip())
            key = label.lower()
            if key in cfg["drop"]:
                continue
            seen[key] = 1
            display.setdefault(key, collections.Counter())[label] += 1
        concepts.append(list(seen))
    cnt = collections.Counter(k for cs in concepts for k in cs)
    keep = {k for k, n in cnt.items() if n >= cfg["min_count"]}
    return concepts, display, keep


def infer_concepts(items: list[dict], concepts: list[list[str]], keep: set, cfg: dict) -> list[list[str]]:
    """Stage 3. An untagged item gets its series (when the series is a kept term) and every kept term its own text
    uses at least infer_min times. Returns the inferred keys per item; `concepts` is updated in place."""
    inferred = []
    terms = sorted(keep)
    pats = {t: re.compile(r"\b" + re.escape(t) + r"\b") for t in terms}
    for it, cs in zip(items, concepts):
        got = []
        if not cs:
            for se in it["series"]:
                k = cfg["aliases"].get(se.lower(), se).lower()
                if k in keep and k not in got:
                    got.append(k)
            text = (it["title"] + " " + it["sub"] + " " + it["text"]).lower()
            for t in terms:
                if t not in got and len(pats[t].findall(text)) >= cfg["infer_min"]:
                    got.append(t)
            cs.extend(got)
        inferred.append(got)
    for i, cs in enumerate(concepts):
        concepts[i] = [k for k in dict.fromkeys(cs) if k in keep]
    return inferred


def relate(concepts: list[list[str]]) -> tuple[collections.Counter, collections.Counter]:
    """Stage 4. Concept counts and pair counts (each pair once per item)."""
    cnt = collections.Counter(k for cs in concepts for k in cs)
    co = collections.Counter()
    for cs in concepts:
        for a, b in itertools.combinations(sorted(set(cs)), 2):
            co[(a, b)] += 1
    return cnt, co


def cluster(keep: set, cnt: collections.Counter, co: collections.Counter, minj: float, max_iter: int) -> dict[str, str]:
    """Stage 5. Weighted label propagation in a fixed order, so one archive always gives one map."""
    nbr: dict[str, dict[str, float]] = collections.defaultdict(dict)
    for (a, b), w in co.items():
        if a not in keep or b not in keep:
            continue
        j = w / (cnt[a] + cnt[b] - w)
        if j >= minj:
            nbr[a][b] = j
            nbr[b][a] = j
    lab = {c: c for c in keep}
    order = sorted(keep, key=lambda x: (-cnt[x], x))
    for _ in range(max_iter):
        changed = 0
        for c in order:
            if not nbr[c]:
                continue
            sc = collections.Counter()
            for d, w in sorted(nbr[c].items()):
                sc[lab[d]] += w
            best = max(sc.items(), key=lambda kv: (kv[1], cnt[kv[0]], kv[0]))[0]
            if best != lab[c]:
                lab[c] = best
                changed += 1
        if not changed:
            break
    return lab


def _sources(it: dict, own: set) -> list[str]:
    raw = it.get("raw_html") or it["text"]
    return sorted({h.lower().removeprefix("www.") for h in _LINK_RE.findall(raw)} - own)[:40]


def build(items: list[dict], cfg: dict | None = None, built: str = "") -> dict:
    """Run stages 2 to 5 over collected items and return the public atlas data."""
    cfg = merge_config(cfg)
    concepts, display, keep = build_vocabulary(items, cfg)
    inferred = infer_concepts(items, concepts, keep, cfg)
    cnt, co = relate(concepts)
    lab = cluster(keep, cnt, co, float(cfg["minj"]), int(cfg["max_iter"]))

    def disp(k):
        return display[k].most_common(1)[0][0] if k in display else k

    groups = collections.defaultdict(list)
    for c in sorted(lab):
        groups[lab[c]].append(c)
    clusters = []
    for members in groups.values():
        members.sort(key=lambda x: (-cnt[x], x))
        posts = [i for i, cs in enumerate(concepts) if set(cs) & set(members)]
        clusters.append({"name": disp(members[0]), "labels": [disp(x) for x in members], "posts": posts})
    clusters.sort(key=lambda c: (-len(c["posts"]), c["name"].lower()))
    pub = cfg["publication"] or {}
    own = {h for h in ([_host(cfg["site_base"])] + [_host(lk.get("url", "")) for lk in pub.get("links", [])]
                       + [str(h).lower() for h in cfg["own_hosts"]]) if h}
    posts = []
    for it, cs, inf in zip(items, concepts, inferred):
        posts.append({"title": it["title"], "sub": it["sub"][:180], "date": it["date"], "series": it["series"],
                      "labels": [disp(k) for k in cs], "inferred": [disp(k) for k in inf if k in cs],
                      "words": len(re.findall(r"\w+", it["text"])), "site": https(it["site"]),
                      "syndication": [s for s in it["syndication"] if https(s.get("url"))],
                      "sources": _sources(it, own)})
    placed = sum(1 for p in posts if p["labels"])
    data = {
        "publication": {"name": str(pub.get("name") or ""),
                        "links": [{"label": str(lk.get("label") or _host(lk.get("url", ""))), "url": https(lk.get("url"))}
                                  for lk in pub.get("links", []) if https(lk.get("url"))]},
        "built": built,
        "params": {"min_count": cfg["min_count"], "infer_min": cfg["infer_min"], "minj": cfg["minj"]},
        "stats": {"posts": len(posts), "concepts": len(keep), "clusters": len(clusters), "placed": placed,
                  "inferred": sum(1 for p in posts if p["inferred"]), "gaps": len(posts) - placed,
                  "pairs": sum(1 for (a, b) in co if a in keep and b in keep)},
        "posts": posts,
        "clusters": clusters,
        "counts": {disp(k): cnt[k] for k in sorted(keep)},
        "edges": [[disp(a), disp(b), w] for (a, b), w in sorted(co.items()) if a in keep and b in keep],
    }
    assert_public_safe(data)
    return data


def compare(items_a: list[dict], items_b: list[dict], cfg: dict | None = None, names=("A", "B"), built: str = "") -> dict:
    """One shared vocabulary and one clustering over both publications; each cluster says how many items of each
    publication it holds. Shared, only-A and only-B list the clusters by name."""
    both = build(items_a + items_b, cfg, built=built)
    na = len(items_a)
    rows = []
    for c in both["clusters"]:
        a = sum(1 for i in c["posts"] if i < na)
        b = len(c["posts"]) - a
        rows.append({"name": c["name"], "labels": c["labels"], "a": a, "b": b})
    out = {"a": {"name": names[0], "posts": na}, "b": {"name": names[1], "posts": len(items_b)}, "built": built,
           "params": both["params"], "clusters": rows,
           "shared": [r["name"] for r in rows if r["a"] and r["b"]],
           "only_a": [r["name"] for r in rows if r["a"] and not r["b"]],
           "only_b": [r["name"] for r in rows if r["b"] and not r["a"]]}
    assert_public_safe(out)
    return out


# ---------------------------------------------------------------- public safety
_PATH_RES = (
    re.compile(r"(?:^|[\s\"'(=:])(?:/home/|/srv/|/opt/|/var/|/etc/|/tmp/|/root/|/Users/|/mnt/|/media/|~/)"),
    re.compile(r"(?:^|[\s\"'(=])[A-Za-z]:\\"),
    re.compile(r"file://", re.I),
    re.compile(r"^(?![a-z]+://)[\w .-]+(?:/[\w .-]+)+\.(?:md|markdown|json|txt|yaml|yml|csv|ttl)$", re.I),
)


def assert_public_safe(data) -> None:
    """Refuse output that carries a file path, a folder or a vault path (the 2026-12-10 graph.json lesson: a public
    page shipped real vault paths). Raises PublicSafetyError naming the first offending field."""
    def walk(o, where):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(k, where + "/<key>")
                walk(v, f"{where}/{k}")
        elif isinstance(o, (list, tuple)):
            for i, v in enumerate(o):
                walk(v, f"{where}[{i}]")
        elif isinstance(o, str):
            for rx in _PATH_RES:
                if rx.search(o):
                    raise PublicSafetyError(f"{where or '/'} looks like a file path; it is not published, so it stays out")
    walk(data, "")
