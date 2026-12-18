"""正文索引的同期对照、来源差异和证据检索。"""

from collections import Counter
from datetime import date

from analysis import MONTHS, TOPICS, cop_ids, share
from mining import read_index
from stance import LABELS, shifts
from store import SITES, read_body
from text_mining import FRAMES, GROUPS


def site_month(row):
    return row["source"], row["published"][5:7]


def paired(before, after, today):
    """只有两年同一站点均有正文的已结束月份，才进入同比。"""
    cutoff = today.isoformat()[:7]
    keys = {site_month(r) for r in before} & {site_month(r) for r in after if r["published"][:7] < cutoff}
    return tuple([r for r in rows if site_month(r) in keys] for rows in (before, after))


def compare(before, after, match):
    old, new = [sum(bool(match(r)) for r in rows) for rows in (before, after)]
    change = new / len(after) - old / len(before) if before and after else None
    return dict(before=old, after=new, delta=change)


def phrases(before, after, vocabulary):
    if not before or not after:
        return []
    a, b = (Counter(i for d in rows for i in d.get("pairs", [])) for rows in (before, after))
    ranked = []
    for i, count in b.items():
        delta = count / len(after) - a[i] / len(before)
        if count >= 2 and delta > 0:
            ranked.append(dict(key=str(i), name=vocabulary[i], count=count, before=a[i], delta=delta))
    return sorted(ranked, key=lambda p: (-p["delta"], p["key"]))[:8]


def snippet(db, row, span):
    record = db.execute("SELECT body_id FROM articles WHERE id=?", (row["id"],)).fetchone()
    try:
        body = read_body(db, record[0])
    except ValueError:
        return dict(quote="正文校验失败，需重新分析")
    start, end = span or (0, min(200, len(body)))
    return dict(start=start, quote=body[start:end], prefix=body[max(0, start-100):start],
                suffix=body[end:end+100])


def insights(db, source="", year=2026, topic="", cop=None, kind="all", value="", target="", page=1):
    docs, meta = read_index(db)
    counts = db.execute("SELECT count(*), count(body_id) FROM articles").fetchone()
    coverage = dict(total=counts[0], bodies=counts[1], indexed=len(docs), updated=meta.get("updated"),
                    unique=meta.get("unique", 0), damaged=meta.get("damaged", 0))
    rows = [d for d in docs if not cop or cop in cop_ids(d["title"])]
    scope = [d for d in rows if not source or d["source"] == source]
    focus = [d for d in scope if not topic or topic in d["topics"]]
    yearly = lambda items, y: [r for r in items if r["published"][:4] == str(y)]
    current = yearly(focus, year)
    before, after = paired(yearly(focus, year - 1), current, date.today())
    result = dict(coverage=coverage, count=len(current), pairs=len({site_month(r) for r in after}),
                  before=len(before), after=len(after))
    monthly = Counter(d["published"][:7] for d in focus)
    totals = Counter(d["published"][:7] for d in scope)
    result["months"] = [dict(key=m, count=monthly[m], total=totals[m],
                             share=share(monthly[m], totals[m])) for m in MONTHS]

    # 每次点击使用与图表分子相同的选择函数。值为 (文章, 正文位置, 可选的引述)。
    selected = []
    if kind == "all":
        selected = [(d, d["topics"].get(topic), None) for d in current]
    if kind == "months":
        selected = [(d, d["topics"].get(topic), None) for d in focus if d["published"].startswith(value)]
    categories = {"topics": {k: v["name"] for k, v in TOPICS.items()},
                  "frames": {k: v[0] for k, v in FRAMES.items()}, "groups": {g: g for g in GROUPS}}
    for category, names in categories.items():
        result[category] = []
        for key, name in names.items():
            def position(row):
                if category == "groups":
                    return next((v["span"] for v in row["voices"] if v["group"] == key), None)
                return row[category].get(key)

            hits = [(d, position(d), None) for d in current if position(d)]
            result[category].append(dict(key=key, name=name, count=len(hits), **compare(before, after, position)))
            if kind == category and value == key:
                selected = hits
        result[category].sort(key=lambda d: -d["count"])

    result["sources"] = []
    for key, (name, _) in SITES.items():
        site = [d for d in rows if d["source"] == key]
        base = yearly(site, year)
        hits = [d for d in base if not topic or topic in d["topics"]]
        result["sources"].append(dict(key=key, name=name, count=len(hits), total=len(base),
                                     months=len({site_month(d) for d in base})))
        if kind == "sources" and value == key:
            selected = [(d, d["topics"].get(topic), None) for d in hits]

    result["phrases"] = phrases(before, after, meta.get("vocabulary", []))
    if kind == "phrases" and value.isdigit():
        selected = [(d, None, None) for d in after if int(value) in d.get("pairs", [])]
    result["clusters"] = []
    for group in meta.get("clusters", []):
        members = sorted((d for d in current if d.get("cluster") == group["id"]), key=lambda d: d["distance"])
        if members:
            key = str(group["id"])
            result["clusters"].append(dict(key=key, terms=group["terms"], count=len(members),
                                           representative=members[0]["title"]))
            if kind == "clusters" and value == key:
                selected = [(d, None, None) for d in members]
    result["clusters"].sort(key=lambda d: -d["count"])

    statements = [(d, v["span"], v) for d in current for v in d["voices"]]
    targets = Counter(v["target"] for _, _, v in statements)
    certain = Counter(v["target"] for _, _, v in statements if v["position"] != "待核")
    if target:
        statements = [item for item in statements if item[2]["target"] == target]
    result["voices"] = dict(
        targets=sorted(targets, key=lambda t: (-certain[t], t == "对象待核", -targets[t], t)),
        total=len(statements), articles=len({d["id"] for d, _, _ in statements}),
        identified=sum(v["group"] != "主体待核" for _, _, v in statements),
        directions=Counter(v["position"] for _, _, v in statements))
    if kind == "voices":
        selected = [x for x in statements if not value or x[2]["position"] == value]
    if meta.get("model"):
        # 预测按引述候选句计数。同对象比较只纳入原规则已确定对象的句子。
        counts_by_month = {m: [0] * len(LABELS) for m in MONTHS}
        for doc in focus:
            month = doc["published"][:7]
            mapped = {v["span"][0]: v for v in doc["voices"]}
            for start, end, label, score in doc.get("predictions", []):
                info = mapped.get(start, {})
                if target and info.get("target") != target:
                    continue
                counts_by_month[month][label] += 1
                if kind == "model" and (value == month or value == month + "/" + str(label)):
                    selected.append((doc, [start, end], dict(info, prediction=LABELS[label], confidence=score)))
        values = list(counts_by_month.values())
        changes = shifts(values)
        months = [dict(key=m, counts=counts, delta=change if m < date.today().isoformat()[:7] else None)
                  for (m, counts), change in zip(counts_by_month.items(), changes)]
        result["model"] = dict(meta["model"], labels=LABELS, months=months)

    items = []
    for doc, span, voice in selected[8 * (page-1):8 * page]:
        item = {k: doc[k] for k in ("id", "title", "source", "published")}
        items.append(dict(item, voice=voice, **snippet(db, doc, span)))
    result["list"] = dict(count=len(selected), items=items)
    return result
