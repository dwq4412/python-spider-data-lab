"""启动本机查询服务。读取已有库，无需连接爬虫、Redis 或外部模型。"""

import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal
from zlib import crc32

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

import evidence
from insights import gap_reasons, insights
from analysis import MONTHS, TOPICS, classify, read_rows, select_rows, summarize
from store import DATA, ROOT, SITES, read_body


def filters(source: str = "", month: str = "", cop: int | None = None,
            topic: str = "", exact: Literal["finance", "fossil"] | None = None,
            keyword: str = Query("", max_length=80), offline: bool = False):
    if ((source and source not in SITES) or (month and month not in MONTHS)
            or cop not in (None, 29, 30, 31) or (topic and topic not in TOPICS)
            or (topic and exact)):
        raise HTTPException(422, "请核对来源、月份、峰会或议题条件")
    return dict(source=source, month=month, cop=cop, topic=topic,
                exact=exact, keyword=keyword.lower().strip(), offline=offline)


def default_db():
    if os.getenv("NEWS_DB"):
        return Path(os.environ["NEWS_DB"])
    work, sample = DATA / "news.sqlite", DATA / "sample.sqlite"
    return sample if not work.exists() and sample.exists() else work


def serve_page(name: str):
    """给本地脚本和样式加内容版本号，避免新页面沿用旧脚本。"""
    html = (ROOT / "static" / name).read_text(encoding="utf-8")

    def versioned(match):
        url = match.group()
        content = (ROOT / url.lstrip("/")).read_bytes()
        return f"{url}?v={crc32(content):08x}"

    html = re.sub(r'/static/(?:vendor/)?[\w.-]+\.(?:js|css)(?=")', versioned, html)
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


def create_app(db_path: Path) -> FastAPI:
    api = FastAPI(title="气候报道观察室")
    mode = {"sample.sqlite": "sample", "baseline.sqlite": "baseline"}.get(db_path.name, "live")

    api.mount("/static", StaticFiles(directory=ROOT / "static"))

    @api.get("/", include_in_schema=False)
    def home():
        return serve_page("full.html")

    @api.get("/titles", include_in_schema=False)
    def titles():
        return serve_page("index.html")

    def database():
        if not db_path.is_file():
            raise HTTPException(503, "尚未建库，请运行 python -m ingest 或 python -m collect")
        with closing(sqlite3.connect(db_path, check_same_thread=False)) as db:
            db.row_factory = sqlite3.Row
            yield db

    @api.get("/api/insights")
    def analysis_view(year: int = Query(2026, ge=2024, le=2026), page: int = Query(1, ge=1),
                      kind: str = "all", value: str = "", target: str = "",
                      terms: str = Query("", max_length=160, pattern=r"^[a-zA-Z0-9 ,'-]*$"),
                      query: dict = Depends(filters), db=Depends(database)):
        return insights(db, query["source"], year, query["topic"], query["cop"], kind, value, target, page, terms)

    @api.get("/api/gaps")
    def gaps(db=Depends(database)):
        return gap_reasons(db, db_path.parent / "runs")

    @api.get("/api/overview")
    def overview(query: dict = Depends(filters), db=Depends(database)):
        return dict(mode=mode, **summarize(read_rows(db), query))

    @api.get("/api/articles")
    def articles(query: dict = Depends(filters), page: int = Query(1, ge=1),
                 size: int = Query(20, ge=1, le=50), db=Depends(database)):
        matches = select_rows(read_rows(db), query)
        fields = ("id", "source", "published", "title", "url", "topics", "has_body")
        items = [{k: row[k] for k in fields} for row in matches[(page - 1) * size:page * size]]
        return dict(count=len(matches), items=items)

    @api.get("/api/articles/{article_id}")
    def article(article_id: int, db=Depends(database)):
        record = db.execute("SELECT * FROM articles WHERE id=?", (article_id,)).fetchone()
        if record is None:
            raise HTTPException(404, "未找到文章")
        item = dict(record)
        try:
            item["body"] = read_body(db, item.pop("body_id"))
        except ValueError:
            item.update(body="", warning="正文损坏，请查看原文")
        item["topics"] = classify(item["title"])["topics"]
        item["origins"] = [dict(r) for r in db.execute(
            "SELECT kind, section, locator, raw_url FROM origins WHERE article_id=?", (article_id,))]
        item["conflicts"] = [dict(r) for r in db.execute(
            "SELECT locator, published, title FROM conflicts WHERE article_id=?", (article_id,))]
        item["ai"] = evidence.enabled()
        return item

    @api.get("/api/cases")
    def cases(db=Depends(database)):
        return evidence.cases(db)

    @api.post("/api/articles/{article_id}/evidence")
    def extract(article_id: int, x_climate_action: Literal["extract"] = Header(),
                start: int | None = Query(None, ge=0), db=Depends(database)):
        return evidence.extract(db, article_id, start)

    return api


app = create_app(default_db())
