"""tests/test_atlas.py -- second_brain/atlas on a synthetic publication.

Every value is synthetic: made-up titles, example.org / example.net / example.com links. Each test writes into its
own temporary folder. No test uses the network.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from second_brain.atlas import __main__ as cli  # noqa: E402
from second_brain.atlas import core, render  # noqa: E402

CFG = {
    "publication": {"name": "The Example Ledger", "links": [{"label": "Blog", "url": "https://blog.example.org/"},
                                                            {"label": "Plain", "url": "http://insecure.example.org/"}]},
    "site_base": "https://blog.example.org/", "site_suffix": ".html",
    "aliases": {"self-hosted": "Self-hosting", "ai governance": "AI governance", "governing ai": "AI governance"},
    "drop": ["weekly recap"], "min_count": 2, "infer_min": 2, "minj": 0.2,
}


def post(stem, title, tags=(), series=(), body="Plain text.", extra="", draft=False, inline=False):
    tag_block = (f"tags: [{', '.join(repr(t).replace(chr(39), chr(34)) for t in tags)}]\n" if inline
                 else ("tags:\n" + "".join(f'  - "{t}"\n' for t in tags) if tags else ""))
    ser = ("series:\n" + "".join(f'  - "{s}"\n' for s in series)) if series else ""
    return stem, (f'---\ntitle: "{title}"\nsubtitle: "About {title.lower()}"\ndate: 2026-01-0{len(stem) % 9 + 1}\n'
                  f"slug: {stem}\n{'draft: true' + chr(10) if draft else ''}{tag_block}{ser}{extra}---\n\n# {title}\n\n{body}\n")


def archive(tmp_path, posts):
    d = tmp_path / "posts"
    d.mkdir()
    for stem, text in posts:
        (d / f"{stem}.md").write_text(text, encoding="utf-8")
    return d


SAMPLE = [
    post("a1", "Run your own mail", ["Self-hosted", "Privacy"]),
    post("a2", "A server in the closet", ["self-hosted", "Privacy"], inline=True),
    post("a3", "Agents need a leash", ["AI Governance", "Agents"]),
    post("a4", "Who approves the agent", ["Governing AI", "Agents"]),
    post("a5", "Weekly recap one", ["Weekly recap"]),
    post("a6", "An untagged note", body="Self-hosting matters. We moved to self-hosting last year. Privacy too."),
    post("a7", "Nothing to place", body="Gardening and weather."),
    post("a8", "A draft", ["Privacy"], draft=True),
    post("a9", "Syndicated", ["Privacy", "Agents"],
         extra='substack_url: "https://letter.example.net/p/syndicated"\nsyndication:\n  - site: Social\n    url: https://social.example.com/post/1\n  - "Video | https://video.example.com/v/2"\n  - "http://insecure.example.com/x"\n'),
]


def test_drafts_skipped_and_vocabulary_folds_case_and_aliases(tmp_path):
    items = core.collect_markdown(archive(tmp_path, SAMPLE), CFG)
    assert "A draft" not in [i["title"] for i in items]
    data = core.build(items, CFG)
    assert set(data["counts"]) == {"Self-hosting", "Privacy", "AI governance", "Agents"}
    assert not any("Weekly recap" in p["labels"] for p in data["posts"])   # dropped: a format, not a concept
    assert data["counts"]["Self-hosting"] == 3              # two tags (case-folded) + one inference


def test_inline_tag_lists_are_read(tmp_path):
    items = core.collect_markdown(archive(tmp_path, SAMPLE), CFG)
    a2 = next(i for i in items if i["title"] == "A server in the closet")
    assert sorted(a2["tags"]) == ["Privacy", "self-hosted"]


def test_untagged_post_inferred_and_marked(tmp_path):
    data = core.build(core.collect_markdown(archive(tmp_path, SAMPLE), CFG), CFG)
    p = next(p for p in data["posts"] if p["title"] == "An untagged note")
    assert p["labels"] == ["Self-hosting"] and p["inferred"] == ["Self-hosting"]   # privacy is used only once
    gap = next(p for p in data["posts"] if p["title"] == "Nothing to place")
    assert gap["labels"] == [] and data["stats"]["gaps"] >= 1


def test_infer_threshold_is_configurable(tmp_path):
    cfg = dict(CFG, infer_min=1)
    data = core.build(core.collect_markdown(archive(tmp_path, SAMPLE), cfg), cfg)
    p = next(p for p in data["posts"] if p["title"] == "An untagged note")
    assert set(p["labels"]) == {"Self-hosting", "Privacy"}


def test_clusters_are_deterministic_and_minj_splits(tmp_path):
    items = core.collect_markdown(archive(tmp_path, SAMPLE), CFG)
    one = core.build(items, CFG)
    two = core.build(core.collect_markdown(tmp_path / "posts", CFG), CFG)
    assert one["clusters"] == two["clusters"]
    names = {c["name"]: set(c["labels"]) for c in one["clusters"]}
    assert any({"Self-hosting", "Privacy"} <= s for s in names.values())
    loose = core.build(items, dict(CFG, minj=0.99))
    assert len(loose["clusters"]) > len(one["clusters"])


def test_links_https_only_and_syndication(tmp_path):
    data = core.build(core.collect_markdown(archive(tmp_path, SAMPLE), CFG), CFG)
    p = next(p for p in data["posts"] if p["title"] == "Syndicated")
    assert p["site"] == "https://blog.example.org/a9.html"
    assert [s["site"] for s in p["syndication"]] == ["Substack", "Social", "Video"]
    assert all(s["url"].startswith("https://") for s in p["syndication"])
    assert [lk["url"] for lk in data["publication"]["links"]] == ["https://blog.example.org/"]


def test_output_holds_no_filesystem_path(tmp_path):
    folder = archive(tmp_path, SAMPLE)
    data = core.build(core.collect_markdown(folder, CFG), CFG)
    page = render.render_atlas(data)
    for blob in (json.dumps(data), page):
        assert str(tmp_path) not in blob and str(folder) not in blob
        assert not re.search(r"\b[\w-]+\.md\b", blob)
        assert "/tmp/" not in blob and "/home/" not in blob


@pytest.mark.parametrize("bad", ["/home/someone/vault/note.md", "notes/2026/plan.md", "file:///etc/hosts", "C:\\Users\\x"])
def test_public_safety_refuses_paths(bad):
    with pytest.raises(core.PublicSafetyError):
        core.assert_public_safe({"posts": [{"title": bad}]})


def test_page_escapes_and_has_no_outside_script(tmp_path):
    posts = SAMPLE + [post("b1", "Closing </script><b>tags", ["Privacy", "Agents"])]
    data = core.build(core.collect_markdown(archive(tmp_path, posts), CFG), CFG)
    page = render.render_atlas(data, title="Ledger <Atlas>")
    block = page[page.index('id="atlas-data"'):]
    block = block[:block.index("</script>")]
    assert "</script><b>" not in block and "\\u003c/script>" in block
    assert "<title>Ledger &lt;Atlas&gt;</title>" in page
    assert "<script src" not in page and "innerHTML" not in page


FEED = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Other Example</title>
<item><title>Running a box at home</title><link>https://other.example.net/p/box</link><pubDate>Mon, 05 Jan 2026 10:00:00 +0000</pubDate>
<category>Self-hosted</category><category>Privacy</category><description>&lt;p&gt;A box. See https://docs.example.com/x&lt;/p&gt;</description></item>
<item><title>Bread at scale</title><link>https://other.example.net/p/bread</link><pubDate>Tue, 06 Jan 2026 10:00:00 +0000</pubDate>
<category>Baking</category><category>Food</category></item>
<item><title>More bread</title><link>http://other.example.net/p/more</link><category>Baking</category><category>Food</category></item>
</channel></rss>"""

ATOM = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Atom Example</title>
<entry><title>Agents in the office</title><link rel="alternate" href="https://atom.example.org/agents"/><updated>2026-02-01T00:00:00Z</updated>
<category term="Agents"/><category term="AI Governance"/><summary>Short.</summary></entry></feed>"""


def test_feeds_rss_and_atom():
    rss = core.collect_feed(FEED, CFG)
    assert [i["date"] for i in rss][:2] == ["2026-01-05", "2026-01-06"]
    assert rss[2]["site"] == ""                                  # http link refused
    assert rss[0]["tags"] == ["Self-hosted", "Privacy"]
    atom = core.collect_feed(ATOM, CFG)
    assert atom[0]["site"] == "https://atom.example.org/agents" and atom[0]["tags"] == ["Agents", "AI Governance"]
    data = core.build(rss, CFG)
    assert "docs.example.com" in data["posts"][0]["sources"]


def test_compare_shared_and_only(tmp_path):
    a = core.collect_markdown(archive(tmp_path, SAMPLE), CFG)
    b = core.collect_feed(FEED, CFG)
    out = core.compare(a, b, CFG, names=("Ledger", "Other"))
    assert out["a"]["posts"] == len(a) and out["b"]["posts"] == 3
    labels = {r["name"]: r for r in out["clusters"]}
    assert any(n in out["shared"] for n in ("Self-hosting", "Privacy"))
    assert any(set(labels[n]["labels"]) & {"Baking", "Food"} for n in out["only_b"])
    assert any(set(labels[n]["labels"]) & {"Agents", "AI governance"} for n in out["only_a"])


def test_cli_build_and_compare(tmp_path, capsys):
    folder = archive(tmp_path, SAMPLE)
    cfgf = tmp_path / "cfg.json"
    cfgf.write_text(json.dumps(CFG), encoding="utf-8")
    feed = tmp_path / "feed.xml"
    feed.write_text(FEED, encoding="utf-8")
    out = tmp_path / "out"
    assert cli.main(["build", "--markdown", str(folder), "--config", str(cfgf), "--out", str(out), "--built", "2026-01-31"]) == 0
    assert (out / "atlas.json").exists() and (out / "atlas.html").exists()
    assert json.loads((out / "atlas.json").read_text())["built"] == "2026-01-31"
    assert cli.main(["compare", "--a-markdown", str(folder), "--b-feed", str(feed), "--a-name", "Ledger",
                     "--b-name", "Other", "--config", str(cfgf), "--out", str(out)]) == 0
    assert (out / "compare.html").exists()
    assert cli.main(["build", "--markdown", str(folder), "--out", str(folder / "inside")]) == 2   # never inside the source
    assert cli.main(["build", "--feed", "http://insecure.example.org/feed.xml", "--out", str(out)]) == 2
    assert not (folder / "inside").exists()
