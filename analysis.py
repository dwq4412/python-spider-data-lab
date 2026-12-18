"""标题级统计。所有图表和明细都从同一套匹配条件计算。"""

import argparse
import json
import re
from collections import Counter
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer

from store import DATA, ROOT, SITES, connect

MONTHS = [f"{y}-{m:02}" for y in range(2024, 2027) for m in range(1, 13)]
TOPICS = json.loads((ROOT / "topics.json").read_text(encoding="utf-8"))
PATTERNS = {
    key: re.compile(r"\b(?:" + "|".join(re.escape(t).replace(r"\ ", r"[ -]+")
                                       for t in topic["terms"]) + r")\b", re.I)
    for key, topic in TOPICS.items()
}
EXACT = {"finance": re.compile(r"\bfinance\b", re.I),
         "fossil": re.compile(r"\bfossil[ -]fuels?\b", re.I)}
STOP = ENGLISH_STOP_WORDS | {"cop", "says", "new", "news", "bulletin", "day", "just"}


def cop_ids(title: str) -> set[int]:
    # 兼容 Cop29 和 COP 29，同时排除 COP290 及 scope 等词。
    return {int(x) for x in re.findall(r"\bCOP\s*(29|30|31)\b", title, re.I)}


def share(hits: int, total: int) -> float | None:
    return hits / total if total else None


def title_terms(title):
    tokens = re.findall(r"\b[a-z]{2,}\b", title.lower())
    singles = [t for t in tokens if t not in STOP]
    pairs = [a + " " + b for a, b in zip(tokens, tokens[1:]) if a not in STOP and b not in STOP]
    return singles + pairs


@lru_cache(maxsize=10000)
def classify(title: str) -> dict:
    return {
        "cops": cop_ids(title),
        "exact": {name for name, pattern in EXACT.items() if pattern.search(title)},
        "topics": {k: sorted(set(p.findall(title))) for k, p in PATTERNS.items() if p.search(title)},
        "terms": set(title_terms(title)),
    }


def read_rows(db):
    records = db.execute("""
        SELECT id, title, published, source, url, body_id IS NOT NULL AS has_body
        FROM articles ORDER BY published DESC, id
    """)
    return [dict(row, **classify(row["title"])) for row in records]


def select_rows(rows: list[dict], filters: dict) -> list[dict]:
    source, month, cop = (filters.get(k) for k in ("source", "month", "cop"))
    topic, exact, keyword = (filters.get(k) for k in ("topic", "exact", "keyword"))
    return [r for r in rows
            if (not source or r["source"] == source)
            and (not filters.get("offline") or r["has_body"])
            and (not month or r["published"][:7] == month)
            and (not cop or cop in r["cops"])
            and (not topic or topic in r["topics"])
            and (not exact or exact in r["exact"])
            and (not keyword or keyword in r["terms"])]


@lru_cache(maxsize=2)
def vectorize(titles):
    model = TfidfVectorizer(analyzer=title_terms)
    matrix = model.fit_transform(titles)
    return model.get_feature_names_out(), matrix


def keywords(rows: list[dict], corpus=None) -> dict:
    counts = Counter(t for row in rows for t in row["terms"])
    if not counts:
        return {"counts": [], "tfidf": []}
    # 篇数按文章去重，TF-IDF 用全库拟合，选定组内按篇取均值。
    corpus = corpus or rows
    words, matrix = vectorize(tuple(r["title"] for r in corpus))
    ids = {r["id"] for r in rows}
    indices = [i for i, r in enumerate(corpus) if r["id"] in ids]
    scores = matrix[indices].mean(axis=0).A1
    ranked = sorted(counts, key=lambda w: (-counts[w], w))[:10]
    top = scores.argsort(kind="stable")[::-1][:10]
    return {
        "counts": [dict(word=w, count=counts[w]) for w in ranked],
        "tfidf": [dict(word=str(words[i]), score=round(float(scores[i]), 6),
                       count=counts[words[i]]) for i in top if scores[i] > 0],
    }


def metric(hits, total):
    return dict(hits=hits, total=total, share=share(hits, total))


def summarize(rows: list[dict], filters: dict) -> dict:
    selected = select_rows(rows, filters)
    source = filters.get("source")
    scope = select_rows(rows, {"source": source})
    # 选中某月不截断整条曲线，分母是该来源当月所有有效标题。
    totals = Counter(r["published"][:7] for r in scope)
    hits = Counter(r["published"][:7] for r in select_rows(scope, dict(filters, month=None)))
    monthly = [dict(month=m, **metric(hits[m], totals[m])) for m in MONTHS]
    summits = []
    for cop in (29, 30, 31):
        base = select_rows(scope, dict(month=filters.get("month"), cop=cop))
        matched = select_rows(base, dict(filters, cop=cop))
        cells = {key: len(select_rows(base, dict(filters, cop=cop, topic=None, exact=key)))
                 for key in EXACT}
        summits.append(dict(cop=cop, **metric(len(matched), len(base)), **cells))

    coverage = []
    for key, (name, _) in SITES.items():
        site = select_rows(rows, {"source": key})
        dates = sorted(r["published"] for r in site)
        months = {d[:7] for d in dates}
        coverage.append(dict(source=key, name=name, total=len(site),
                             start=dates[0] if dates else None, end=dates[-1] if dates else None,
                             missing=[m for m in MONTHS if m not in months],
                             bodies=sum(r["has_body"] for r in site),
                             hits=len(select_rows(site, dict(filters, source=key)))))
    group = select_rows(rows, dict(filters, topic=None, exact=None))
    topics = [dict(key=k, name=t["name"], terms=t["terms"],
                   **metric(sum(k in r["topics"] for r in group), len(group)))
              for k, t in TOPICS.items()]
    return dict(count=len(selected), total=len(rows), bodies=sum(r["has_body"] for r in selected),
                monthly=monthly, summits=summits, coverage=coverage, topics=topics,
                keywords=keywords(select_rows(rows, dict(filters, keyword=None)), rows))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATA / "news.sqlite")
    parser.add_argument("--check", action="store_true", help="核对原表基准")
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error("请先导入数据")
    with closing(connect(args.db)) as db:
        rows = read_rows(db)
    result = {key: summarize(rows, filters) for key, filters in
              [("all", {}), ("ccn", {"source": "ccn"})]}
    for key, data in result.items():
        print(key, data["count"])
    if args.check:
        for key, data in result.items():
            for item in data["summits"]:
                print(key, item["cop"], item["total"], item["finance"], item["fossil"])
    args.db.with_name("analysis.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                                 encoding="utf-8")


if __name__ == "__main__":
    main()
