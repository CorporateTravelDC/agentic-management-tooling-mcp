"""second_brain.atlas: a concept atlas of a publication, built from what it has published.

A recommendation list says who reads a publication. An atlas says what the publication thinks about. It reads a
Markdown archive with front matter, or an RSS / Atom feed, and runs five stages over the published items only:

  1 collect     published items only (draft: true is skipped); titles, dates, series, tags, links
  2 vocabulary  author tags, case-folded, merged by an alias table, kept when used at least min_count times
  3 infer       an untagged item gets the vocabulary terms its own text uses at least infer_min times (marked inferred)
  4 relate      concept pairs that share items, weighted by Jaccard overlap
  5 cluster     deterministic weighted label propagation over pairs at or above minj; each cluster is named after
                its most-used concept

The output is a data file (atlas.json) and one self-contained page (atlas.html). Both hold only what the published
items already show: never a file name, a folder, a vault path or a draft. `compare` runs one shared vocabulary over
two publications and lists the shared clusters and the ones only each covers.

The first three stages follow the order of the Ontology Pipeline (Jessica Talisman, "Ontology", Intentional
Arrangement): a controlled vocabulary comes before any graph. Standard library only.
"""

STAGES = (
    ("1", "collect", "core.collect_markdown, core.collect_feed"),
    ("2", "vocabulary", "core.build_vocabulary"),
    ("3", "infer", "core.infer_concepts"),
    ("4", "relate", "core.relate"),
    ("5", "cluster", "core.cluster"),
)
