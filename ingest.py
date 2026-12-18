"""逐行读取旧表，按原始行号保留每篇文章的出处。"""

import argparse
import csv
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from openpyxl import load_workbook

from store import DATA, ROOT, connect, in_window, save


def rows(path):
    with closing(load_workbook(path, read_only=True, data_only=True)) as wb:
        sheet = iter(wb.active.values)
        names = next(sheet, ())
        for line, values in enumerate(sheet, 2):
            yield line, dict(zip(names, values))


def source_map(tasks):
    for line, row in rows(tasks):
        url = str(row.get("Link") or "").strip()
        note = "待核查"
        if not url.startswith("https://"):
            note = "缺少链接"
        elif "/science/nature/" in url:
            note = "旧路径，原表另有 nature 栏目"
        elif url == "https://www.conservation.org/blog":
            note = "清单为 blog，历史结果来自 news"
        yield dict(line=line, site=row["Website scraped"] if "Website scraped" in row else row.get("Site"),
                   url=url, status=note)


def clean_body(text):
    """旧表长文本可能触及 Excel 上限或混入募捐、署名信息。"""
    text = (text or "").strip()
    if len(text) < 300 or len(text) >= 32767 or "year-end campaign" in text.lower():
        return ""
    return text


def load(db, results: Path, tasks: Path) -> dict:
    files = sorted(p for p in results.glob("*.xlsx") if not p.name.startswith("~$"))
    if not files:
        raise ValueError(f"没有找到新闻表格，请检查路径 {results}")
    counts = Counter(files=len(files), inserted=0)
    all_urls, selected = set(), set()
    issues = []
    sources = list(source_map(tasks))
    for path in files:
        size = 0
        for line, row in rows(path):
            size += 1
            locator = f"{path.name}:{line}"
            url = str(row.get("URL") or "").strip()
            if url:
                all_urls.add(url)
            day = in_window(row.get("Date"))
            if not row.get("Date"):
                counts["missing_date"] += 1
                issues.append([locator, "缺日期"])
            if not day:
                continue
            counts["in_window"] += 1
            selected.add(url)
            summary = str(row.get("Subtitle") or "").strip().removesuffix("Read More").strip()
            if summary.startswith("Category:"):
                summary = ""
            # 旧 Content 只做质检。有效全文由在线采集器提供。
            if row.get("Content") and not clean_body(row["Content"]):
                issues.append([locator, "旧正文待核查"])
            article = dict(url=url, title=str(row.get("Title") or ""), published=day, summary=summary)
            try:
                status = save(db, article, dict(kind="excel", locator=locator, section=path.stem))
            except ValueError as exc:
                issues.append([locator, str(exc)])
                counts["invalid"] += 1
            else:
                counts[status] += 1
        counts["rows"] += size
        counts["empty"] += int(not size)
    return dict(counts, distinct=len(all_urls), selected=len(selected),
                sources=sources, issues=issues)


def load_sample(directory: Path) -> Path:
    path = directory / "sample.sqlite"
    with closing(connect(path)) as db, (ROOT / "examples/sample.csv").open(encoding="utf-8") as fh:
        for i, article in enumerate(csv.DictReader(fh), 2):
            if not in_window(article["published"]):
                continue
            save(db, article, dict(kind="sample", locator=f"sample.csv:{i}", section="演示"))
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", action="store_true", help="读取本地 examples/sample.csv")
    parser.add_argument("--results", type=Path, default=Path("../results"))
    parser.add_argument("--tasks", type=Path, default=Path("../../my_task.xlsx"))
    parser.add_argument("--db", type=Path, default=DATA / "baseline.sqlite")
    args = parser.parse_args()
    if args.sample:
        if not (ROOT / "examples/sample.csv").is_file():
            parser.error("未找到本地 examples/sample.csv，请导入工作簿或使用 collect 采集")
        print(load_sample(DATA))
        return
    if not args.tasks.is_file() or not args.results.is_dir():
        parser.error("找不到旧表目录或网址清单，请指定 --results 和 --tasks")
    work = args.db.with_name("news.sqlite")
    with closing(connect(args.db)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        stats = load(db, args.results, args.tasks)
        if not work.exists():
            with closing(sqlite3.connect(work)) as dest:
                db.backup(dest)
        sources = stats.pop("sources")
        if sources:
            with args.db.with_name("sources.csv").open("w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(sources[0]))
                writer.writeheader()
                writer.writerows(sources)
        args.db.with_name("import.json").write_text(
            json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
        print({k: v for k, v in stats.items() if k != "issues"})


if __name__ == "__main__":
    main()
