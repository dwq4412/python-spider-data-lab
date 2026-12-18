"""限速采集公开气候报道。列表发现与历史链接补采共用详情解析器。"""

import argparse
import json
import os
import re
import time
from collections import Counter
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import redis
import scrapy
from protego import Protego
from scrapy.crawler import CrawlerProcess
from scrapy.http import HtmlResponse

from store import DATA, SITES, canonical, connect, in_window, save

AGENT = "ClimateCourseProject/1.0"
# 清单中的一些旧路径已改版，采用实际的栏目页，避免跳到同名旧新闻。
SECTIONS = {
    "reality": ("/climate-101/blog", "/blog/", ".field--name-field-copy"),
    "dreams": ("/climate", "/news/", ".body-description"),
    "conservation": ("/news", "/news/", "main .rich-text.prose"),
    "carbonbrief": ("/topics/un-climate-talks", "/", ".site-main__content"),
    "ccn": ("/category/news/", "/20", ".post__content"),
}


def rules(status, text):
    if status == 200 and re.search(r"(?im)^user-agent\s*:", text):
        return Protego.parse(text)
    return None


def allowed(url, source, policy):
    parts = urlsplit(url)
    return bool(policy and parts.scheme == "https" and parts.netloc == SITES[source][1]
                and policy.can_fetch(url, AGENT))


def links(response, source):
    selector = 'a[href*="/news/"]' if source == "conservation" else "h2 a, h3 a, a.h2__link"
    found = {}
    for href in response.css(selector).xpath("@href").getall():
        url = response.urljoin(href)
        parts = urlsplit(url)
        if (parts.netloc == SITES[source][1] and parts.path.startswith(SECTIONS[source][1])
                and not parts.path.startswith(("/topics/", "/author/"))):
            found[canonical(url)] = None
    return list(found)


def clean_paragraphs(parts, source):
    # Common Dreams 同时提供桌面和移动端段落，其他站点在正文容器末尾附推荐区。
    result = []
    for part in parts:
        text = " ".join(part.split())
        if (source, text) in {("carbonbrief", "Related"), ("conservation", "Recent posts:")}:
            break
        if not text or re.match(r"^(subscribe to|donate now|sign up for)", text, re.I):
            continue
        if source == "dreams" and (text in result or text.endswith("›")):
            continue
        if source == "reality" and re.search(r"digital (advocate|supporter) list", text, re.I):
            continue
        result.append(text)
    return "\n\n".join(result)


def detail(response, source):
    title = response.css("h1").xpath("normalize-space(.)").get("")
    day = response.css('meta[property="article:published_time"]::attr(content), time::attr(datetime)').get("")
    if not day:
        match = re.search(r'"datePublished"\s*:\s*"(\d{4}-\d\d-\d\d)', response.text)
        day = match[1] if match else ""
    blocks = response.css(SECTIONS[source][2])
    parts = blocks.css("p, li, h2, h3").xpath("normalize-space(.)").getall()
    summary = response.css('meta[name="description"]::attr(content)').get("")
    return dict(url=response.url, title=title, published=day[:10], summary=summary,
                body=clean_paragraphs(parts, source))


def persist(db, client, key, article):
    status = save(db, article, dict(kind="live", locator=article["url"], section="详情页"))
    # 数据库事务先提交。即使 Redis 短暂断线，再次写入也不会增加文章数。
    client.sadd(key, canonical(article["url"]))
    return status


class NewsSpider(scrapy.Spider):
    name = "climate"

    def __init__(self, job, **kwargs):
        super().__init__(**kwargs)
        self.job = job
        self.seen = {}
        self.pages = 0
        self.lock = None

    async def start(self):
        if self.job.seeds is None:
            yield scrapy.Request(self.job.home, callback=self.parse, errback=self.failed)
        else:
            request = self.begin(self.job.seeds)
            if request:
                yield request

    def parse(self, response):
        job = self.job
        if response.status != 200:
            job.error(response.url, response.status)
            if response.status in (403, 429):
                return
        else:
            self.pages += 1
            before = len(self.seen)
            self.seen.update(dict.fromkeys(links(response, job.source)))
            job.report["pages"].append(len(self.seen) - before)
            href = response.css('a[rel="next"]::attr(href), .pager__item--next a::attr(href), '
                                'a.next::attr(href)').get()
            if href and self.pages < job.pages and len(self.seen) > before:
                url = response.urljoin(href)
                if job.permitted(url):
                    return scrapy.Request(url, self.parse, errback=self.failed)
        return self.begin(job.candidates(self.seen))

    def begin(self, urls):
        self.job.report["candidates"] = urls
        self.pending = iter(urls)
        return self.next_article()

    def next_article(self):
        job = self.job
        for url in self.pending:
            if not job.permitted(url):
                job.error(url, "规则或域名限制")
                continue
            row = job.db.execute("SELECT body_id FROM articles WHERE url=?", (url,)).fetchone()
            if row and row[0]:
                if not job.client.sismember(job.done, url):
                    job.client.sadd(job.done, url)
                job.counts["skipped"] += 1
                continue
            # 只给马上要发出的请求加锁，避免排队时超时。
            lock = job.client.lock(job.prefix + sha256(url.encode()).hexdigest(), timeout=180)
            if not lock.acquire(blocking=False):
                job.counts["busy"] += 1
                continue
            self.lock = lock
            return self.request(url, url, 0)

    def request(self, url, original, hops):
        return scrapy.Request(url, self.parse_detail, errback=self.failed,
                              meta=dict(original=original, hops=hops), dont_filter=True)

    def parse_detail(self, response):
        job = self.job
        url, hops = response.meta["original"], response.meta["hops"]
        if response.status in (301, 302, 303, 307, 308) and hops < 3:
            target = response.urljoin(response.headers.get("Location", b"").decode("latin1"))
            if target != response.url and job.permitted(target):
                return self.request(target, url, hops + 1)
        try:
            if response.status == 200:
                article = detail(response, job.source)
                article["url"] = url
                job.counts["downloaded"] += 1
                if not article["published"]:
                    old = job.db.execute("SELECT published FROM articles WHERE url=?", (url,)).fetchone()
                    if old:
                        article["published"] = old[0]
                        job.counts["date_from_index"] += 1
                if not article["published"]:
                    job.error(url, "缺日期")
                elif not in_window(article["published"]):
                    job.counts["outside"] += 1
                elif not article["title"] or len(article["body"]) < 300:
                    job.error(url, "标题为空或正文不足 300 字符")
                else:
                    status = persist(job.db, job.client, job.done, article)
                    job.counts[status] += 1
            else:
                job.error(url, response.status)
        finally:
            self.release()
        if response.status not in (403, 429):
            return self.next_article()

    def release(self):
        if self.lock and self.lock.owned():
            self.lock.release()
        self.lock = None

    def failed(self, failure):
        self.job.error(failure.request.url, failure.type.__name__)
        self.release()
        if hasattr(self, "pending"):
            return self.next_article()
        return self.begin(self.job.candidates(self.seen))

class Job:
    def __init__(self, args):
        replay = json.loads(args.replay.read_text(encoding="utf-8")) if args.replay else None
        self.source = replay["source"] if replay else args.source
        self.pages, self.limit = args.pages, args.limit
        self.seeds = replay["candidates"] if replay else None
        root = "https://" + SITES[self.source][1]
        self.home = root + SECTIONS[self.source][0]
        self.robots = root + "/robots.txt"
        self.client = redis.from_url(os.getenv("REDIS_URL", "redis://127.0.0.1:16379/0"),
                                     socket_connect_timeout=4, socket_timeout=5)
        self.client.ping()
        self.prefix = "climate:" + sha256(str(args.db.resolve()).encode()).hexdigest()[:16] + ":"
        self.done = self.prefix + "done"
        self.db = connect(args.db)
        self.counts = Counter()
        self.report = dict(source=self.source, started=datetime.now().isoformat(timespec="seconds"),
                           robots=self.robots, candidates=[], pages=[], counts=self.counts, errors=[])

    def permitted(self, url):
        return allowed(url, self.source, self.policy)

    def error(self, url, reason):
        self.counts["failed"] += 1
        self.report["errors"].append([url, str(reason)])

    def candidates(self, found):
        # 旧库优先补齐峰会新闻。没有旧库时也可直接从列表发现链接。
        rows = self.db.execute("""
            SELECT url FROM articles WHERE source=? AND body_id IS NULL
            ORDER BY title LIKE '%COP%' DESC, published DESC, id
        """, (self.source,))
        urls = dict.fromkeys(row[0] for row in rows)
        urls.update(dict.fromkeys(found))
        return list(urls)[:self.limit]

    def run(self, dynamic):
        r = httpx.get(self.robots, headers={"User-Agent": AGENT}, timeout=20)
        self.policy = rules(r.status_code, r.text)
        self.report["robots_status"] = r.status_code
        if not self.permitted(self.home):
            raise RuntimeError("无法核实规则或栏目禁止采集")
        delay = max(2, self.policy.crawl_delay(AGENT) or 0, 10 if self.source == "carbonbrief" else 0)
        self.report["interval"] = delay
        time.sleep(delay)
        if dynamic and self.seeds is None:
            from dynamic import browser_links

            def extract(html):
                page = HtmlResponse(self.home, body=html, encoding="utf8")
                return links(page, self.source)

            found, additions = browser_links(self.home, self.pages, AGENT, self.permitted, extract, delay)
            self.report["pages"] = additions
            self.seeds = self.candidates(found)
            time.sleep(delay)
        process = CrawlerProcess(dict(
            USER_AGENT=AGENT, ROBOTSTXT_OBEY=True, DOWNLOAD_DELAY=delay, RANDOMIZE_DOWNLOAD_DELAY=False,
            CONCURRENT_REQUESTS_PER_DOMAIN=1, DOWNLOAD_TIMEOUT=20, RETRY_TIMES=2,
            RETRY_HTTP_CODES=[500, 502, 503, 504], REDIRECT_ENABLED=False, METAREFRESH_ENABLED=False,
            HTTPERROR_ALLOW_ALL=True, COOKIES_ENABLED=False, TELNETCONSOLE_ENABLED=False, LOG_LEVEL="ERROR",
        ))
        crawler = process.create_crawler(NewsSpider)
        process.crawl(crawler, job=self)
        process.start()
        stats = crawler.stats.get_stats()
        if stats.get("finish_reason") != "finished" or stats.get("log_count/ERROR"):
            raise RuntimeError("采集未正常结束，查看 Scrapy 错误信息")

    def record(self, elapsed):
        self.report["seconds"] = round(elapsed, 2)
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        directory = DATA / "runs"
        directory.mkdir(parents=True, exist_ok=True)
        output = directory / f"{run_id}.json"
        output.write_text(json.dumps(self.report, ensure_ascii=False, indent=2), encoding="utf-8")
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, started, source, stats)")
            self.db.execute("INSERT INTO runs VALUES(?,?,?,?)",
                            (run_id, self.report["started"], self.source, json.dumps(self.counts)))
        self.db.close()
        print(output.name, self.report["pages"], dict(self.counts), self.report["seconds"], "s")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=SITES, default="reality")
    parser.add_argument("--db", type=Path, default=DATA / "news.sqlite")
    parser.add_argument("--pages", type=int, default=2)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--dynamic", action="store_true", help="用本机 Chrome 滚动或点击加载")
    args = parser.parse_args()
    if min(args.pages, args.limit) < 1 or args.db.name in {"sample.sqlite", "baseline.sqlite"}:
        parser.error("页数和数量必须为正数，采集请使用独立工作库")
    try:
        job = Job(args)
    except redis.RedisError:
        parser.error("Redis 无法连接，请检查本机服务和 REDIS_URL")
    start = time.monotonic()
    try:
        job.run(args.dynamic)
    except (RuntimeError, httpx.HTTPError, redis.RedisError) as exc:
        job.error(job.home, str(exc))
        raise SystemExit(str(exc)) from exc
    finally:
        job.record(time.monotonic() - start)


if __name__ == "__main__":
    main()
