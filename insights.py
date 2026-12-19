"""正文索引的同期对照、来源差异和证据检索。"""

import json
import re
from collections import Counter, defaultdict
from datetime import date

from analysis import MONTHS, TOPICS, cop_ids, share
from mining import NAMES, NOISE, read_index
from stance import LABELS, shifts
from store import SITES, read_body
from text_mining import FRAMES, GROUPS


def gap_reasons(db, directory):
    """只核对本库仍缺正文的网址。同一网址多次失败时保留最后一条记录。"""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='runs'").fetchone():
        return {}
    missing = dict(db.execute("SELECT url, source FROM articles WHERE body_id IS NULL"))
    runs = dict(db.execute("SELECT id, source FROM runs"))
    latest, robots = {}, {}
    for path in sorted(directory.glob("*.json")):
        source = runs.get(path.stem)
        if not source:
            continue
        try:
            log = json.loads(path.read_text(encoding="utf8"))
        except (OSError, ValueError):
            continue
        if not isinstance(log, dict) or log.get("source") != source:
            continue
        robots[source] = log.get("robots_status")
        for error in log.get("errors", []) or []:
            if isinstance(error, list) and len(error) == 2:
                url, cause = error
                if missing.get(str(url)) == source:
                    latest[url] = str(cause)

    reasons = defaultdict(Counter)
    for url, cause in latest.items():
        if cause in ("404", "标题或正文为空"):
            reasons[missing[url]]["404" if cause == "404" else "empty"] += 1
    for source in set(missing.values()):
        if robots.get(source) == 403:
            reasons[source]["robots"] = 403
    return reasons


def site_month(row):
    return row["source"], row["published"][5:7]


def paired(before, after, today):
    """只有两年同一站点均有正文的已结束月份，才进入同比。"""
    cutoff = today.isoformat()[:7]
    keys = {site_month(r) for r in before} & {site_month(r) for r in after if r["published"][:7] < cutoff}
    return tuple([r for r in rows if site_month(r) in keys] for rows in (before, after))


def balanced_change(before, after, match):
    """每个可比站点月份各占一票，检验发稿量变化是否影响总体方向。"""
    def rates(rows):
        cells = defaultdict(list)
        for row in rows:
            cells[site_month(row)].append(bool(match(row)))
        return {key: sum(values) / len(values) for key, values in cells.items()}

    a, b = rates(before), rates(after)
    differences = [b[k] - a[k] for k in a if k in b]
    return sum(differences) / len(differences) if differences else None


def monthly_stance(docs, target, selection):
    counts = {m: [0] * len(LABELS) for m in MONTHS}
    rates, selected = defaultdict(list), []
    for doc in docs:
        month = doc["published"][:7]
        mapped = {v["span"][0]: v for v in doc["voices"]}
        n = critical = 0
        for start, end, label, score, *action in doc.get("predictions", []):
            info = mapped.get(start, {})
            obj = action[0] if action else info.get("target", "对象待核")
            if target and obj != target:
                continue
            counts[month][label] += 1
            n += 1
            critical += label == 1
            if selection in (month, month + "/" + str(label)):
                v = dict(info, target=obj, prediction=LABELS[label], confidence=score)
                selected.append((doc, [start, end], v))
        if n:
            rates[month].append(critical/n)
    changes = shifts(list(counts.values()))
    cutoff = date.today().isoformat()[:7]
    months = [dict(key=m, counts=row, delta=change if m < cutoff else None,
                   articles=len(rates[m]), mean=sum(rates[m])/len(rates[m]) if rates[m] else None)
              for (m, row), change in zip(counts.items(), changes)]
    return months, selected


def compare(before, after, match):
    old, new = [sum(bool(match(r)) for r in rows) for rows in (before, after)]
    change = new / len(after) - old / len(before) if before and after else None
    return dict(before=old, after=new, delta=change, balanced=balanced_change(before, after, match))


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


def phrase_span(text, phrase):
    """按建词表时的停用词规则定位，保留两个实词间的标点、虚词和站名。"""
    previous = None
    plain = NAMES.sub(lambda m: " " * len(m[0]), text)
    for token in re.finditer(r"\b[a-z]{3,}\b", plain.lower()):
        if token[0] in NOISE:
            continue
        if previous and previous[0] + " " + token[0] == phrase:
            return previous.start(), token.end()
        previous = token


def snippet(db, row, span, phrase=None):
    record = db.execute("SELECT body_id FROM articles WHERE id=?", (row["id"],)).fetchone()
    try:
        body = read_body(db, record[0])
    except ValueError:
        return dict(quote="正文校验失败，需重新分析")
    if phrase:
        span = phrase_span(body, phrase)
    start, end = span or (0, min(200, len(body)))
    return dict(start=start, quote=body[start:end], prefix=body[max(0, start-100):start],
                suffix=body[end:end+100])


def term_matches(db, periods, terms):
    """按用户输入的字面词组复查拼写差异。每份正文只取第一处证据。"""
    words = [re.escape(k.strip()).replace(r"\ ", "[ -]+") for k in terms.split(",") if k.strip()]
    if not words:
        return {k: [] for k in (*periods, "body_only")}
    pattern = re.compile(r"\b(?:" + "|".join(words) + r")\b", re.I)
    ids = dict(db.execute("SELECT id, body_id FROM articles"))
    spans = {}
    results = {}
    for key, rows in periods.items():
        results[key] = []
        for row in rows:
            digest = ids[row["id"]]
            if digest not in spans:
                try:
                    text = read_body(db, digest)[:row.get("length")]
                except ValueError:
                    continue
                match = pattern.search(text)
                spans[digest] = match.span() if match else None
            if spans[digest]:
                results[key].append((row, spans[digest], None))
    # 使用同一词组和同期样本，单独列出仅查标题会遗漏的文章。
    results["body_only"] = [item for item in results["after"] if not pattern.search(item[0]["title"])]
    return results


def insights(db, source="", year=2026, topic="", cop=None, kind="all", value="", target="", page=1, terms=""):
    docs, meta = read_index(db)
    counts = db.execute("SELECT source, count(*), count(body_id) FROM articles GROUP BY source")
    sites = {source: dict(total=n, bodies=b) for source, n, b in counts}
    coverage = dict(sites=sites, total=sum(s["total"] for s in sites.values()),
                    bodies=sum(s["bodies"] for s in sites.values()), indexed=len(docs), updated=meta.get("updated"),
                    unique=meta.get("unique", 0), excluded=len(meta.get("excluded", ())),
                    damaged=meta.get("damaged", 0))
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
    phrase = None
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

            hits = [(d, pos, None) for d in current if (pos := position(d))]
            result[category].append(dict(key=key, name=name, count=len(hits), **compare(before, after, position)))
            if kind == category and value == key:
                selected = hits
                if category == "groups":
                    selected = [(d, pos, next(v for v in d["voices"] if v["span"] == pos))
                                for d, pos, _ in hits]
        result[category].sort(key=lambda d: -d["count"])

    indexed = Counter(d["source"] for d in docs)
    result["sources"] = []
    for key, (name, _) in SITES.items():
        site = [d for d in rows if d["source"] == key]
        base = yearly(site, year)
        hits = [d for d in base if not topic or topic in d["topics"]]
        present = {d["published"][:7] for d in base}
        missing = [m for m in MONTHS if m.startswith(str(year)) and m not in present]
        old, new = paired(yearly(site, year - 1), base, date.today())
        result["sources"].append(dict(key=key, name=name, indexed=indexed[key], count=len(hits), total=len(base),
                                      months=len(present), missing=missing, old=len(old), new=len(new),
                                      **compare(old, new, lambda d: topic in d["topics"] if topic else True)))
        if kind == "sources" and value == key:
            selected = [(d, d["topics"].get(topic), None) for d in hits]

    result["phrases"] = phrases(before, after, meta.get("vocabulary", []))
    if kind == "phrases" and any(p["key"] == value for p in result["phrases"]):
        phrase = meta["vocabulary"][int(value)]
        selected = [(d, None, None) for d in after if int(value) in d.get("pairs", [])]
    if terms:
        periods = dict(before=before, after=after, current=current)
        matches = term_matches(db, periods, terms)
        result["terms"] = {key: len(items) for key, items in matches.items()}
        result["terms"]["sites"] = {key: Counter(d["source"] for d, _, _ in items)
                                    for key, items in matches.items()}
        result["terms"]["totals"] = {key: Counter(d["source"] for d in periods[key])
                                     for key in ("before", "after")}
        if kind == "terms" and value in matches:
            selected = matches[value]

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
    actors, annual = defaultdict(Counter), defaultdict(Counter)
    for _, _, v in statements:
        actors[v["group"]][v["position"]] += 1
    for doc in focus:
        for v in doc["voices"]:
            if not target or target == v["target"]:
                annual[doc["published"][:4]][v["position"]] += 1
    result["voices"] = dict(
        annual=annual, actors=actors,
        targets=sorted(set(targets) | {v["target"] for d in focus for v in d["voices"]}, key=lambda t: (-certain[t], t == "对象待核", -targets[t], t)),
        total=len(statements), articles=len({d["id"] for d, _, _ in statements}),
        identified=sum(v["group"] != "主体待核" for _, _, v in statements),
        directions=Counter(v["position"] for _, _, v in statements))
    if kind == "voices":
        selected = [x for x in statements if not value or x[2]["position"] == value]
    if meta.get("model"):
        months, matches = monthly_stance(focus, target, value if kind == "model" else "")
        result["model"] = dict(meta["model"], labels=LABELS, months=months)
        if kind == "model":
            selected = matches

    items = []
    for doc, span, voice in selected[8 * (page-1):8 * page]:
        item = {k: doc[k] for k in ("id", "title", "source", "published")}
        items.append(dict(item, voice=voice, **snippet(db, doc, span, phrase)))
    result["list"] = dict(count=len(selected), items=items)
    return result
