"""旧表导入和在线补采共用的文章库。"""

import sqlite3
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "var"
SITES = {
    "ccn": ("Climate Change News", "www.climatechangenews.com"),
    "carbonbrief": ("Carbon Brief", "www.carbonbrief.org"),
    "dreams": ("Common Dreams", "www.commondreams.org"),
    "conservation": ("Conservation International", "www.conservation.org"),
    "reality": ("Climate Reality Project", "www.climaterealityproject.org"),
}
HOSTS = {host: key for key, (_, host) in SITES.items()}


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.executescript("""
        PRAGMA foreign_keys = ON;
        CREATE TABLE IF NOT EXISTS articles (
            id INTEGER PRIMARY KEY, url TEXT UNIQUE NOT NULL, source TEXT NOT NULL,
            published TEXT NOT NULL, title TEXT NOT NULL,
            summary TEXT NOT NULL, body TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS by_date ON articles(source, published);
        CREATE TABLE IF NOT EXISTS origins (
            article_id INTEGER REFERENCES articles(id), kind TEXT, locator TEXT,
            section TEXT, raw_url TEXT, PRIMARY KEY(article_id, kind, locator)
        );
        CREATE TABLE IF NOT EXISTS conflicts (
            article_id INTEGER REFERENCES articles(id), locator TEXT,
            published TEXT, title TEXT, PRIMARY KEY(article_id, locator)
        );
    """)
    return db


def canonical(url: str) -> str:
    parts = urlsplit(url.strip())
    host = parts.hostname
    if parts.scheme not in {"http", "https"} or host not in HOSTS or parts.netloc.lower() != host:
        raise ValueError("不支持的来源网址")
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid"}]
    return urlunsplit((parts.scheme, host, parts.path or "/", urlencode(query), ""))


def in_window(value: object) -> str | None:
    if isinstance(value, datetime):
        value = value.date()
    try:
        day = value if isinstance(value, date) else date.fromisoformat(str(value))
    except ValueError:
        return None
    return day.isoformat() if 2023 <= day.year <= 2025 else None


def save(db: sqlite3.Connection, article: dict, origin: dict) -> str:
    """原子写入文章和出处。补采只填空，标题和日期冲突另存待核查。"""
    url = canonical(article["url"])
    source = HOSTS[urlsplit(url).hostname]
    day = in_window(article["published"])
    title = article["title"].strip()
    if not day or not title:
        raise ValueError("日期超出范围或标题为空")
    summary = (article.get("summary") or "").strip()
    body = (article.get("body") or "").strip()
    locator = origin["locator"]
    with db:
        cursor = db.execute(
            """INSERT INTO articles(url, source, published, title, summary, body)
               VALUES(?,?,?,?,?,?) ON CONFLICT(url) DO NOTHING""",
            (url, source, day, title, summary, body),
        )
        if cursor.rowcount:
            key = cursor.lastrowid
            status = "inserted"
        else:
            old = db.execute("SELECT id, published, title FROM articles WHERE url=?", (url,)).fetchone()
            key = old["id"]
            if (day, title) != (old["published"], old["title"]):
                db.execute("INSERT OR IGNORE INTO conflicts VALUES(?,?,?,?)", (key, locator, day, title))
            changed = db.execute(
                """UPDATE articles SET summary=coalesce(nullif(summary,''), ?),
                       body=coalesce(nullif(body,''), ?)
                   WHERE id=? AND ((summary='' AND ?!='') OR (body='' AND ?!=''))""",
                (summary, body, key, summary, body),
            )
            status = "updated" if changed.rowcount else "unchanged"
        db.execute("INSERT OR IGNORE INTO origins VALUES(?,?,?,?,?)",
                   (key, origin["kind"], locator, origin["section"], article["url"]))
    return status
