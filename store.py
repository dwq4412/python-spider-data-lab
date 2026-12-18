"""旧表导入和在线补采共用的文章库。"""

import sqlite3
import zlib
from hashlib import sha256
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
        CREATE TABLE IF NOT EXISTS bodies (
            digest BLOB PRIMARY KEY, packed BLOB NOT NULL, raw_size INTEGER NOT NULL
        ) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS articles (
            id INTEGER PRIMARY KEY, url TEXT UNIQUE NOT NULL, source TEXT NOT NULL,
            published TEXT NOT NULL, title TEXT NOT NULL,
            summary TEXT NOT NULL, body_id BLOB REFERENCES bodies(digest)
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
    return day.isoformat() if date(2024, 1, 1) <= day <= min(date.today(), date(2026, 12, 31)) else None


def read_body(db: sqlite3.Connection, digest: bytes | None) -> str:
    """只在打开详情时解压正文，校验失败不能冒充没有采集。"""
    if digest is None:
        return ""
    row = db.execute("SELECT packed FROM bodies WHERE digest=?", (digest,)).fetchone()
    if row:
        try:
            raw = zlib.decompress(row[0])
            if sha256(raw).digest() == digest:
                return raw.decode()
        except (zlib.error, UnicodeDecodeError) as exc:
            raise ValueError("正文损坏") from exc
    raise ValueError("正文损坏")


def save(db: sqlite3.Connection, article: dict, origin: dict) -> str:
    """正文、文章和出处在同一事务提交。补采只填空，标题和日期冲突另存。"""
    url = canonical(article["url"])
    source = HOSTS[urlsplit(url).hostname]
    day = in_window(article["published"])
    title = article["title"].strip()
    if not day or not title:
        raise ValueError("日期超出范围或标题为空")
    summary = (article.get("summary") or "").strip()
    raw = (article.get("body") or "").strip().encode()
    locator = origin["locator"]
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT * FROM articles WHERE url=?", (url,)).fetchone()
        digest = old["body_id"] if old else None
        if raw and digest is None:
            digest = sha256(raw).digest()
            db.execute("INSERT OR IGNORE INTO bodies VALUES(?,?,?)",
                       (digest, zlib.compress(raw), len(raw)))
        if old is None:
            key = db.execute(
                """INSERT INTO articles(url, source, published, title, summary, body_id)
                   VALUES(?,?,?,?,?,?)""", (url, source, day, title, summary, digest)
            ).lastrowid
            status = "inserted"
        else:
            key = old["id"]
            status = "unchanged"
            day = article.get("page_date", day)
            if (day, title) != (old["published"], old["title"]):
                db.execute("INSERT OR IGNORE INTO conflicts VALUES(?,?,?,?)", (key, locator, day, title))
            if (summary and not old["summary"]) or digest != old["body_id"]:
                db.execute("UPDATE articles SET summary=?, body_id=? WHERE id=?",
                           (old["summary"] or summary, digest, key))
                status = "updated"
        db.execute("INSERT OR IGNORE INTO origins VALUES(?,?,?,?,?)",
                   (key, origin["kind"], locator, origin["section"], article["url"]))
    return status
