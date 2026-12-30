#!/usr/bin/env python3
"""Build the many-to-many mathematical topic index used by the static site."""

from __future__ import annotations

import json
import html
import os
import re
from collections import OrderedDict, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE_DIR = Path(os.environ.get("FORMALIZATION_SITE_DIR", ROOT / "site"))
TAXONOMY = ROOT / "topic-taxonomy.tsv"
MEMBERSHIPS = ROOT / "source-topics.tsv"
PENDING = ROOT / "pending-sources.tsv"
CORPUS = SITE_DIR / "corpus.json"
OUT = SITE_DIR / "topics.json"
PAGE = SITE_DIR / "topics.html"
LEGACY_PAGE = SITE_DIR / "subjects.html"


def taxonomy_rows() -> list[tuple[str, str, str]]:
    rows = []
    seen = set()
    for lineno, line in enumerate(TAXONOMY.read_text().splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) != 3:
            raise ValueError(f"{TAXONOMY.name}:{lineno}: expected group, slug, label")
        group, slug, label = fields
        if slug in seen:
            raise ValueError(f"{TAXONOMY.name}:{lineno}: duplicate topic {slug}")
        seen.add(slug)
        rows.append((group, slug, label))
    return rows


def membership_rows() -> list[tuple[str, str]]:
    rows = []
    seen = set()
    for lineno, line in enumerate(MEMBERSHIPS.read_text().splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) != 2:
            raise ValueError(f"{MEMBERSHIPS.name}:{lineno}: expected source_id and topic_slug")
        pair = (fields[0], fields[1])
        if pair not in seen:
            rows.append(pair)
            seen.add(pair)
    return rows


def main() -> None:
    taxonomy = taxonomy_rows()
    known_topics = {slug for _, slug, _ in taxonomy}
    corpus = json.loads(CORPUS.read_text())
    known_sources = {source["index_id"] for source in corpus["sources"]}
    # A candidate is annotated before its admission; its topics show once it is active.
    candidates = {Path(line.split("\t")[1]).name for line in PENDING.read_text().splitlines()[1:]}

    by_topic: dict[str, set[str]] = defaultdict(set)
    for source_id, slug in membership_rows():
        if slug in known_topics and source_id in candidates:
            continue
        if source_id not in known_sources:
            raise ValueError(f"unknown source id in {MEMBERSHIPS.name}: {source_id}")
        if slug not in known_topics:
            raise ValueError(f"unknown topic in {MEMBERSHIPS.name}: {slug}")
        by_topic[slug].add(source_id)

    groups: OrderedDict[str, list[dict[str, object]]] = OrderedDict()
    topics = {}
    for group, slug, label in taxonomy:
        sources = sorted(by_topic[slug])
        if not sources:
            continue
        item = {"slug": slug, "label": label, "source_count": len(sources)}
        groups.setdefault(group, []).append(item)
        topics[slug] = {"label": label, "group": group, "sources": sources}

    payload = {
        "groups": [
            {"label": group, "topics": items}
            for group, items in groups.items()
        ],
        "topics": topics,
        "classified_sources": len({source for sources in by_topic.values() for source in sources}),
    }
    OUT.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    sources_by_id = {source["index_id"]: source for source in corpus["sources"]}
    toc = []
    sections = []
    for group in payload["groups"]:
        group_slug = re.sub(r"[^a-z0-9]+", "-", group["label"].lower()).strip("-")
        toc.append(f'<div class="toc-title topic-group-title">{html.escape(group["label"])}</div>')
        section = [f'<h2 id="{group_slug}">{html.escape(group["label"])}</h2>']
        for topic in group["topics"]:
            slug = topic["slug"]
            detail = payload["topics"][slug]
            source_count = len(detail["sources"])
            source_word = "source" if source_count == 1 else "sources"
            toc.append(f'<a href="#topic-{slug}">{html.escape(topic["label"])}</a>')
            section.append(
                f'<h3 id="topic-{slug}">{html.escape(topic["label"])} '
                f'<span class="topic-count">{source_count} {source_word}</span></h3>'
            )
            rows = []
            for source_id in detail["sources"]:
                source = sources_by_id[source_id]
                name = html.escape(source["name"])
                url = html.escape(source["url"], quote=True)
                what = html.escape(source.get("what", ""))
                rows.append(f'<tr><td><a href="{url}">{name}</a></td><td>{what}</td></tr>')
            section.append(
                '<div class="table-wrap"><table><thead><tr><th>Source</th><th>Mathematical content</th></tr></thead>'
                f'<tbody>{"".join(rows)}</tbody></table></div>'
            )
        sections.append("".join(section))

    PAGE.write_text(f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Topics — Formalization Corpus</title>
<link rel="stylesheet" href="./styles.css">
</head>
<body>
<header class="site-header">
  <div class="shell masthead">
    <a class="brand" href="./"><span class="brand-mark" aria-hidden="true">FC</span><span class="brand-name">Formalization Corpus</span></a>
    <nav class="site-nav" aria-label="Primary">
      <a href="./">Search</a><a href="./corpus.html">Sources</a><a href="./topics.html" aria-current="page">Topics</a><a href="./contribute.html">Contribute</a><a href="./agents.html">Agents</a><a href="./api.html">API</a>
    </nav>
  </div>
</header>
<main class="shell page-main">
  <header class="page-heading">
    <h1>Topics</h1>
    <p class="lede">Sources by mathematical topic. A source may appear under more than one topic.</p>
  </header>
  <div class="content-layout topic-layout">
    <aside class="toc topic-toc" aria-label="Topics">{"".join(toc)}</aside>
    <article class="prose topic-prose">{"".join(sections)}</article>
  </div>
</main>
<footer class="site-footer">
  <div class="shell footer-inner"><div></div><div class="footer-links" aria-label="Links">
    <a class="footer-icon-link" href="https://dzackgarza.com" aria-label="dzackgarza.com" title="dzackgarza.com"><svg aria-hidden="true"><use href="./footer-icons.svg#website"></use></svg></a>
    <a class="footer-icon-link" href="mailto:dzackgarza@gmail.com" aria-label="Email dzackgarza@gmail.com" title="Email"><svg aria-hidden="true"><use href="./footer-icons.svg#email"></use></svg></a>
    <a class="footer-icon-link" href="https://github.com/dzackgarza/formalization-corpus" aria-label="Formalization Corpus on GitHub" title="GitHub"><svg aria-hidden="true"><use href="./footer-icons.svg#github"></use></svg></a>
    <a class="footer-icon-link" href="./api.html" aria-label="Formalization Corpus API" title="API"><svg aria-hidden="true"><use href="./footer-icons.svg#api"></use></svg></a>
  </div></div>
</footer>
</body>
</html>
""")
    LEGACY_PAGE.write_text(
        '<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="0; url=./topics.html">'
        '<link rel="canonical" href="./topics.html"><title>Topics — Formalization Corpus</title>'
    )
    print(
        f"{OUT}: {len(topics)} topics, "
        f"{payload['classified_sources']} classified sources"
    )


if __name__ == "__main__":
    main()
