"""python -m second_brain.atlas -- build a publication's concept atlas, or compare two publications.

  python -m second_brain.atlas build   --markdown ~/blog/_posts --config atlas.json --out ~/atlas-out
  python -m second_brain.atlas build   --feed https://blog.example.org/feed.xml --config atlas.json --out ~/atlas-out
  python -m second_brain.atlas compare --a-markdown ~/blog/_posts --b-feed other-feed.xml --a-name "Ours" \\
                                       --b-name "Theirs" --config atlas.json --out ~/atlas-out

Writes atlas.json and atlas.html (or compare.json and compare.html) into --out, which must not be inside the source
folder. A feed may be a local file or an https URL (fetched once, with its own User-Agent, no redirect to http).
--config is a JSON file; see atlas.example.json beside this module. Exit 0 on success, 2 on bad input, 3 when the
output would carry a file path (nothing is written then).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

from . import core, render

UA = "second-brain-atlas/1.0 (+https://github.com/CorporateTravelDC/agentic-management-tooling-mcp)"
MAX_FEED_BYTES = 10 * 1024 * 1024


def _read_feed(src: str) -> str:
    if src.startswith("https://"):
        req = urllib.request.Request(src, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/atom+xml, text/xml"})
        with urllib.request.urlopen(req, timeout=20) as r:
            if not r.geturl().startswith("https://"):
                raise ValueError("the feed redirected away from https")
            return r.read(MAX_FEED_BYTES).decode("utf-8", errors="replace")
    if "://" in src:
        raise ValueError("a feed URL must be https")
    return Path(src).expanduser().read_text(encoding="utf-8", errors="replace")


def _collect(markdown: str | None, feed: str | None, cfg: dict) -> tuple[list[dict], Path | None]:
    if bool(markdown) == bool(feed):
        raise ValueError("give exactly one of a Markdown folder or a feed")
    if markdown:
        folder = Path(markdown).expanduser().resolve()
        if not folder.is_dir():
            raise ValueError(f"not a folder: {markdown}")
        return core.collect_markdown(folder, cfg), folder
    return core.collect_feed(_read_feed(feed), cfg), None


def _write(out: Path, stem: str, data: dict, page: str, sources: list) -> None:
    out = out.expanduser().resolve()
    for src in sources:
        if src is not None and (out == src or src in out.parents):
            raise ValueError("--out must not be inside the source folder")
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{stem}.json").write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    (out / f"{stem}.html").write_text(page, encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m second_brain.atlas", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="one publication's atlas")
    b.add_argument("--markdown"), b.add_argument("--feed")
    c = sub.add_parser("compare", help="two publications on one vocabulary")
    for side in ("a", "b"):
        c.add_argument(f"--{side}-markdown"), c.add_argument(f"--{side}-feed"), c.add_argument(f"--{side}-name", default=side.upper())
    for p in (b, c):
        p.add_argument("--config", help="JSON: aliases, drop, min_count, infer_min, minj, site_base, publication")
        p.add_argument("--out", required=True)
        p.add_argument("--title", default="")
        p.add_argument("--built", default=dt.datetime.now(dt.timezone.utc).date().isoformat(),
                       help="the date shown on the page (default: today, UTC)")
        p.add_argument("--minj", type=float), p.add_argument("--infer-min", type=int), p.add_argument("--min-count", type=int)
    a = ap.parse_args(argv)
    try:
        cfg = json.loads(Path(a.config).expanduser().read_text(encoding="utf-8")) if a.config else {}
        for k, v in (("minj", a.minj), ("infer_min", a.infer_min), ("min_count", a.min_count)):
            if v is not None:
                cfg[k] = v
        if a.cmd == "build":
            items, src = _collect(a.markdown, a.feed, cfg)
            data = core.build(items, cfg, built=a.built)
            _write(Path(a.out), "atlas", data, render.render_atlas(data, a.title), [src])
            s = data["stats"]
            print(f"atlas: {s['posts']} posts, {s['concepts']} concepts, {s['clusters']} clusters, {s['placed']} placed "
                  f"({s['inferred']} by inference), {s['gaps']} gaps -> {Path(a.out).expanduser() / 'atlas.html'}")
        else:
            ia, sa = _collect(a.a_markdown, a.a_feed, cfg)
            ib, sb = _collect(a.b_markdown, a.b_feed, cfg)
            data = core.compare(ia, ib, cfg, names=(a.a_name, a.b_name), built=a.built)
            _write(Path(a.out), "compare", data, render.render_compare(data, a.title), [sa, sb])
            print(f"compare: {len(data['shared'])} shared, {len(data['only_a'])} only {a.a_name}, "
                  f"{len(data['only_b'])} only {a.b_name} -> {Path(a.out).expanduser() / 'compare.html'}")
    except core.PublicSafetyError as e:
        print(f"atlas: refused, nothing written: {e}", file=sys.stderr)
        return 3
    except (ValueError, OSError) as e:
        print(f"atlas: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
