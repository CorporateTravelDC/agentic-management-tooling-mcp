"""Read-only graph builder for a local vault.

Reads the vault, never writes it. Produces two files in an output folder that
must be OUTSIDE the vault:

    graph.json  nodes and edges, for any other tool
    graph.html  a standalone page (inline script, no external files) with a
                simple force layout you can open in a browser

Nodes: every note, every lexicon entity, and every facet value used in front
matter (domain, genre, lifecycle, provenance).

Edges:
    links_to      an ordinary [[wikilink]] in the body
    <facet>       note -> facet value from front matter
    derived_from  / corrects / summarises: from a `## Provenance` section
    mentions      the note names a lexicon entity (or one of its aliases)
    entity        the note lists the entity in front matter `entity:`
    describes     an entity hub note in 03-Entities -> its entity
    co_mentioned  two entities appear in the same note (linkage, computed)
    precedes      one daily note comes right before the next (linkage, computed)

CLI:
    python -m second_brain.graph --vault DIR --out DIR [--lexicon FILE]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from itertools import combinations
from pathlib import Path

from ._vault import (as_list, iter_notes, load_lexicon, mention_pattern, note_id,
                     parse_front_matter, section, wikilinks, WIKILINK_RE)

FACETS = ("domain", "genre", "lifecycle", "provenance")
DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
DERIVATION_PREFIX = {"corrects": "corrects", "summarises": "summarises", "summarizes": "summarises"}


def _strip_section(body: str, heading: str) -> str:
    out, skipping = [], False
    for line in body.splitlines():
        m = re.match(r"^(#{1,2})\s+(.*?)\s*$", line)
        if m:
            skipping = m.group(2).strip().lower() == heading.lower()
            if skipping:
                continue
        if not skipping:
            out.append(line)
    return "\n".join(out)


def build_graph(vault, lexicon_path=None) -> dict:
    vault = Path(vault).resolve()
    entities = load_lexicon(lexicon_path) if lexicon_path else []
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    seen_edges: set = set()

    def add_edge(src, dst, kind, **attrs):
        key = (src, dst, kind)
        if src == dst or key in seen_edges:
            return
        seen_edges.add(key)
        edges.append({"source": src, "target": dst, "kind": kind, **attrs})

    notes = []
    for path in iter_notes(vault):
        text = path.read_text(encoding="utf-8", errors="replace")
        meta, body = parse_front_matter(text)
        nid = note_id(vault, path)
        title = str(meta.get("title") or path.stem)
        nodes[f"note:{nid}"] = {"id": f"note:{nid}", "type": "note", "label": title, "path": nid + ".md",
                                **{f: as_list(meta.get(f)) for f in FACETS}}
        notes.append((nid, path, meta, body))

    index: dict[str, str] = {}
    for nid, path, meta, _ in notes:
        for key in (nid, path.stem, str(meta.get("title") or "")):
            if key:
                index.setdefault(key.lower(), f"note:{nid}")

    def resolve(name: str):
        name = name.strip().removesuffix(".md")
        return index.get(name.lower()) or index.get(name.split("/")[-1].lower())

    for e in entities:
        nodes[f"entity:{e['name']}"] = {"id": f"entity:{e['name']}", "type": "entity",
                                        "label": e["name"], "subtype": e["subtype"]}
    patterns = [(e, mention_pattern(e)) for e in entities]
    by_lower = {e["name"].lower(): e for e in entities}

    co = Counter()
    dailies = []
    dangling = 0
    for nid, path, meta, body in notes:
        src = f"note:{nid}"
        for facet in FACETS:
            for value in as_list(meta.get(facet)):
                fid = f"facet:{facet}:{value}"
                nodes.setdefault(fid, {"id": fid, "type": "facet", "facet": facet, "label": value})
                add_edge(src, fid, facet)

        prov = section(body, "Provenance")
        for line in prov.splitlines():
            item = line.strip().lstrip("-*").strip()
            if not item:
                continue
            kind = "derived_from"
            head, sep, rest = item.partition(":")
            if sep and head.strip().lower() in DERIVATION_PREFIX:
                kind, item = DERIVATION_PREFIX[head.strip().lower()], rest.strip()
            targets = wikilinks(item) or [item]
            for t in targets:
                dst = resolve(t)
                if dst:
                    add_edge(src, dst, kind)

        main_body = _strip_section(body, "Provenance")
        for link in wikilinks(main_body):
            dst = resolve(link)
            if dst:
                add_edge(src, dst, "links_to")
            elif link.lower() in by_lower:
                add_edge(src, f"entity:{by_lower[link.lower()]['name']}", "mentions")
            else:
                dangling += 1

        if nid.startswith("03-Entities/") and path.stem.lower() in by_lower:
            add_edge(src, f"entity:{by_lower[path.stem.lower()]['name']}", "describes")

        for name in as_list(meta.get("entity")):
            if name.lower() in by_lower:
                add_edge(src, f"entity:{by_lower[name.lower()]['name']}", "entity")

        plain = WIKILINK_RE.sub(lambda m: m.group(1), main_body)
        found = sorted(e["name"] for e, pat in patterns if pat.search(plain))
        for name in found:
            add_edge(src, f"entity:{name}", "mentions")
        if not nid.startswith("03-Entities/"):
            for a, b in combinations(found, 2):
                co[(a, b)] += 1

        is_daily = "daily" in as_list(meta.get("genre")) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", path.stem)
        m = DATE_RE.search(path.stem)
        if is_daily and m:
            dailies.append((m.group(1), nid))

    for (a, b), n in sorted(co.items()):
        add_edge(f"entity:{a}", f"entity:{b}", "co_mentioned", weight=n)
    dailies.sort()
    for (_, a), (_, b) in zip(dailies, dailies[1:]):
        add_edge(f"note:{a}", f"note:{b}", "precedes")

    kinds = Counter(e["kind"] for e in edges)
    types = Counter(n["type"] for n in nodes.values())
    return {
        "nodes": sorted(nodes.values(), key=lambda n: n["id"]),
        "edges": edges,
        "stats": {"nodes": dict(sorted(types.items())), "edges": dict(sorted(kinds.items())),
                  "dangling_wikilinks": dangling},
    }


HTML_TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vault graph</title>
<style>
 html,body{margin:0;height:100%;font:14px system-ui,sans-serif;background:#fafaf7;color:#222}
 #bar{position:fixed;top:0;left:0;right:0;padding:8px 12px;background:#fffd;border-bottom:1px solid #ddd}
 #info{margin-left:12px;color:#555}
 canvas{display:block;width:100%;height:100%}
 .k{display:inline-block;width:10px;height:10px;border-radius:50%;margin:0 4px 0 10px}
</style></head><body>
<div id="bar"><b>Vault graph</b><span id="legend"></span><span id="info">hover a node, drag to move it</span></div>
<canvas id="c"></canvas>
<script id="data" type="application/json">__DATA__</script>
<script>
(function(){
 var G=JSON.parse(document.getElementById('data').textContent);
 var col={note:'#3b6ea8',entity:'#c0662b',facet:'#7a8a3a'};
 var ecol={links_to:'#8aa',mentions:'#d9a07a',derived_from:'#a33',corrects:'#a33',summarises:'#a33',co_mentioned:'#e3c2a8',precedes:'#99b'};
 var lg=document.getElementById('legend');
 Object.keys(col).forEach(function(k){lg.innerHTML+='<span class="k" style="background:'+col[k]+'"></span>'+k;});
 var cv=document.getElementById('c'),cx=cv.getContext('2d'),W,H,dpr=window.devicePixelRatio||1;
 function size(){W=cv.clientWidth;H=cv.clientHeight;cv.width=W*dpr;cv.height=H*dpr;cx.setTransform(dpr,0,0,dpr,0,0);}
 window.addEventListener('resize',size);size();
 var idx={};G.nodes.forEach(function(n,i){idx[n.id]=i;n.x=W/2+(Math.random()-.5)*W*.6;n.y=H/2+(Math.random()-.5)*H*.6;n.vx=0;n.vy=0;n.deg=0;});
 var E=G.edges.filter(function(e){return e.source in idx&&e.target in idx;}).map(function(e){var a=G.nodes[idx[e.source]],b=G.nodes[idx[e.target]];a.deg++;b.deg++;return{a:a,b:b,k:e.kind};});
 var N=G.nodes,hover=null,drag=null,alpha=1;
 function step(){
  for(var i=0;i<N.length;i++){for(var j=i+1;j<N.length;j++){var a=N[i],b=N[j],dx=a.x-b.x,dy=a.y-b.y,d2=dx*dx+dy*dy+.01;if(d2>90000)continue;var f=900/d2;a.vx+=dx*f*.05;a.vy+=dy*f*.05;b.vx-=dx*f*.05;b.vy-=dy*f*.05;}}
  E.forEach(function(e){var dx=e.b.x-e.a.x,dy=e.b.y-e.a.y,d=Math.sqrt(dx*dx+dy*dy)||1,f=(d-70)*.004;e.a.vx+=dx/d*f*d*.1;e.a.vy+=dy/d*f*d*.1;e.b.vx-=dx/d*f*d*.1;e.b.vy-=dy/d*f*d*.1;});
  N.forEach(function(n){n.vx+=(W/2-n.x)*.001;n.vy+=(H/2-n.y)*.001;if(n!==drag){n.x+=n.vx*alpha;n.y+=n.vy*alpha;}n.vx*=.6;n.vy*=.6;});
  alpha=Math.max(.05,alpha*.995);
 }
 function r(n){return 4+Math.min(10,Math.sqrt(n.deg)*2);}
 function draw(){
  cx.clearRect(0,0,W,H);
  E.forEach(function(e){cx.strokeStyle=ecol[e.k]||'#ccc';cx.lineWidth=(e.k==='derived_from'||e.k==='corrects')?1.6:.7;cx.beginPath();cx.moveTo(e.a.x,e.a.y);cx.lineTo(e.b.x,e.b.y);cx.stroke();});
  N.forEach(function(n){cx.fillStyle=col[n.type]||'#888';cx.beginPath();cx.arc(n.x,n.y,r(n),0,6.283);cx.fill();
   if(n===hover||n.type==='entity'){cx.fillStyle='#222';cx.fillText(n.label,n.x+r(n)+3,n.y+4);}});
 }
 function pick(x,y){for(var i=N.length-1;i>=0;i--){var n=N[i],dx=n.x-x,dy=n.y-y;if(dx*dx+dy*dy<=(r(n)+3)*(r(n)+3))return n;}return null;}
 cv.addEventListener('mousemove',function(ev){var b=cv.getBoundingClientRect(),x=ev.clientX-b.left,y=ev.clientY-b.top;
  if(drag){drag.x=x;drag.y=y;alpha=.5;}hover=pick(x,y);
  document.getElementById('info').textContent=hover?(hover.type+': '+hover.label+(hover.path?' ('+hover.path+')':'')):'hover a node, drag to move it';});
 cv.addEventListener('mousedown',function(ev){var b=cv.getBoundingClientRect();drag=pick(ev.clientX-b.left,ev.clientY-b.top);});
 window.addEventListener('mouseup',function(){drag=null;});
 (function loop(){step();draw();requestAnimationFrame(loop);})();
})();
</script></body></html>
"""


def render_html(graph: dict) -> str:
    data = json.dumps(graph, ensure_ascii=False).replace("</", "<\\/")
    return HTML_TEMPLATE.replace("__DATA__", data)


def write_outputs(graph: dict, vault, out_dir) -> tuple[Path, Path]:
    vault = Path(vault).resolve()
    out = Path(out_dir).resolve()
    if out == vault or vault in out.parents:
        raise ValueError("output folder must be outside the vault (the graph builder never writes the vault)")
    out.mkdir(parents=True, exist_ok=True)
    jp, hp = out / "graph.json", out / "graph.html"
    jp.write_text(json.dumps(graph, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    hp.write_text(render_html(graph), encoding="utf-8")
    return jp, hp


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m second_brain.graph", description="Read-only vault graph builder.")
    p.add_argument("--vault", required=True)
    p.add_argument("--out", required=True, help="output folder, outside the vault")
    p.add_argument("--lexicon", help="lexicon JSON (see lexicon.example.json)")
    a = p.parse_args(argv)
    try:
        graph = build_graph(a.vault, a.lexicon)
        jp, hp = write_outputs(graph, a.vault, a.out)
    except (ValueError, OSError) as exc:
        print(f"graph: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(graph["stats"]))
    print(jp)
    print(hp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
