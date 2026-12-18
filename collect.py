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
INTERACTIVE = "https://interactive.carbonbrief.org/"
# 清单中的一些旧路径已改版，采用实际的栏目页，避免跳到同名旧新闻。
SECTIONS = {
    "reality": ("/climate-101/blog", ("/blog/", "/article/", "/story/"), ".field--name-field-copy"),
    "dreams": ("/climate", "/news/", ".body-description"),
    "conservation": ("/news", "/news/", "main .rich-text.prose"),
    "carbonbrief": ("/topics/un-climate-talks", "/", ".site-main__content"),
    "ccn": ("/category/news/", "/20", ".post__content"),
}


def rules(status, text):
    if status == 200 and re.search(r"(?im)^user-agent\s*:", text):
        return Protego.parse(text)
    return None


def interactive_policy(status, text):
    # RFC 9309 §2.3.1.3。该独立专题域明确返回 404 时没有规则文件，403、429 和网络错误仍停止。
    if status == 404:
        return Protego.parse("User-agent: *\nAllow: /")
    return rules(status, text)


def allowed(url, source, policy):
    parts = urlsplit(url)
    return bool(policy and parts.scheme == "https" and parts.netloc == SITES[source][1]
                and policy.can_fetch(url, AGENT))


def seed_url(url, source):
    normalized = canonical(url)
    if urlsplit(normalized).netloc != SITES[source][1] or not normalized.startswith("https://"):
        raise ValueError("文章地址须与 --source 对应，且使用 HTTPS")
    return normalized


def links(response, source):
    selector = {
        "conservation": 'a[href*="/news/"]',
        "carbonbrief": "a.g-card__link",
        "dreams": ".infinite_posts_main a.widget__headline-text",
    }.get(source, "h2 a, h3 a, a.h2__link")
    found = {}
    for href in response.css(selector).xpath("@href").getall():
        url = response.urljoin(href)
        parts = urlsplit(url)
        if (parts.netloc == SITES[source][1] and parts.path.startswith(SECTIONS[source][1])
                and not parts.path.startswith(("/topics/", "/author/"))):
            if source == "carbonbrief":
                url = url.rstrip("/") + "/"  # 旧表保留末尾斜线，详情请求按新站格式发送。
            found[canonical(url)] = None
    return list(found)


def next_page(response):
    href = response.css('a[rel="next"]::attr(href), .pager__item--next a::attr(href), '
                        'a.next::attr(href), link[rel="next"]::attr(href), '
                        '.next.page-numbers::attr(href)').get()
    return response.urljoin(href) if href else None


def clean_paragraphs(parts, source):
    # Common Dreams 同时提供桌面和移动端段落，其他站点在正文容器末尾附推荐区。
    result = []
    for part in parts:
        text = " ".join(re.sub(r"&nbsp;?", " ", part).split())
        if (source, text) in {("carbonbrief", "Related"), ("conservation", "Recent posts:")}:
            break
        if not text or re.match(r"^(published under a cc license|subscribe to|donate now|sign up for)", text, re.I):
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
    if not day and source == "conservation":
        for label in response.css("main p::text").getall()[:10]:
            try:
                day = datetime.strptime(label.strip(), "%B %d, %Y").date().isoformat()
                break
            except ValueError:
                continue
    if response.url.startswith(INTERACTIVE):
        # 专题的段落可能分散在多个 article 中，按 DOM 顺序取一次。
        parts = response.xpath(
            "//body//*[self::p or self::h2 or self::h3 or self::h4 or self::li[not(.//p)]]"
            "[not(ancestor::nav or ancestor::footer or ancestor::script)]"
        ).xpath("normalize-space(.)").getall()
        if not day:
            for label in parts[:8]:
                try:
                    day = datetime.strptime(label, "%d %B %Y").date().isoformat()
                    break
                except ValueError:
                    continue
    else:
        blocks = response.css(SECTIONS[source][2])
        parts = blocks.css("p, li, h2, h3").xpath("normalize-space(.)").getall()
    summary = response.css('meta[name="description"]::attr(content)').get("")
    return dict(url=response.url, title=title, published=day[:10], summary=summary,
                body=clean_paragraphs(parts, source))


def archive_date(db, article):
    """旧表网址和标题完全相同，但网页首发早于研究期。保留离线副本及真实首发日期。"""
    try:
        published = datetime.strptime(article["published"], "%Y-%m-%d")
    except ValueError:
        return False
    row = db.execute("SELECT published FROM articles WHERE url=? AND title=?",
                     (article["url"], article["title"])).fetchone()
    if published.year >= 2024 or not row:
        return False
    article["page_date"], article["published"] = article["published"], row[0]
    return True


def recover_url(db, article):
    """保护组织改版后部分链接失效。仅同日且标题唯一匹配的空记录可接续，原址留在 origins。"""
    def simple(text):
        return re.sub(r"[^a-z0-9]", "", text.lower())

    rows = db.execute("""SELECT id, title, url FROM articles
                         WHERE source='conservation' AND published=? AND body_id IS NULL""",
                      (article["published"],))
    matches = [r for r in rows if simple(r["title"]) == simple(article["title"])]
    if len(matches) != 1 or matches[0]["url"] == article["url"]:
        return None
    with db:
        cursor = db.execute("UPDATE OR IGNORE articles SET url=? WHERE id=? AND body_id IS NULL",
                            (article["url"], matches[0]["id"]))
    return matches[0]["url"] if cursor.rowcount else None


def persist(db, client, key, article):
    status = save(db, article, dict(kind="live", locator=article.get("resolved", article["url"]), section="详情页"))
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
            return
        self.pages += 1
        before = len(self.seen)
        self.seen.update(dict.fromkeys(links(response, job.source)))
        job.report["pages"].append(len(self.seen) - before)
        url = next_page(response)
        if url and self.pages < job.pages and len(self.seen) > before and job.permitted(url):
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
            target = url.rstrip("/") if job.source == "carbonbrief" else url
            if not job.permitted(target):
                self.release()
                job.error(target, "规则限制")
                continue
            return self.request(target, url, 0)

    def request(self, url, original, hops):
        return scrapy.Request(url, self.parse_detail, errback=self.failed,
                              meta=dict(original=original, hops=hops), dont_filter=True)

    def parse_detail(self, response):
        job = self.job
        url, hops = response.meta["original"], response.meta["hops"]
        if response.status in (301, 302, 303, 307, 308) and hops < 3:
            target = response.urljoin(response.headers.get("Location", b"").decode("latin1"))
            if target != response.url and job.follow(target):
                return self.request(target, url, hops + 1)
        try:
            if response.status == 200:
                article = detail(response, job.source)
                if response.url.startswith(INTERACTIVE):
                    article["resolved"] = response.url
                article["url"] = url
                job.counts["downloaded"] += 1
                if not article["published"]:
                    old = job.db.execute("SELECT published FROM articles WHERE url=?", (url,)).fetchone()
                    if old:
                        article["published"] = old[0]
                        job.counts["date_from_index"] += 1
                if not article["published"]:
                    job.error(url, "缺日期")
                elif not in_window(article["published"]) and not archive_date(job.db, article):
                    job.client.sadd(job.outside, url)
                    job.counts["outside"] += 1
                elif not article["title"] or not article["body"]:
                    job.error(url, "标题或正文为空")
                else:
                    if "page_date" in article:
                        job.report.setdefault("reading_only", []).append(url)
                    if len(article["body"]) < 300:
                        job.report.setdefault("short", []).append(url)
                    if job.source == "conservation":
                        old_url = recover_url(job.db, article)
                        if old_url:
                            job.report.setdefault("moved", {})[old_url] = url
                    status = persist(job.db, job.client, job.done, article)
                    job.counts[status] += 1
            else:
                job.error(url, response.status)
        finally:
            self.release()
        if job.counts["downloaded"] and job.counts["downloaded"] % 20 == 0:
            print(job.source, dict(job.counts), flush=True)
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


class Job:
    def __init__(self, args):
        replay = json.loads(args.replay.read_text(encoding="utf-8")) if args.replay else None
        self.source = replay["source"] if replay else args.source
        self.full = args.all
        self.section = args.section
        self.pages, self.limit, self.offset = args.pages, args.limit, args.offset
        self.seeds = replay["candidates"] if replay else None
        if args.url:
            self.seeds = [seed_url(args.url, self.source)]
        root = "https://" + SITES[self.source][1]
        self.home = root + SECTIONS[self.source][0]
        self.robots = root + "/robots.txt"
        self.client = redis.from_url(os.getenv("REDIS_URL", "redis://127.0.0.1:16379/0"),
                                     socket_connect_timeout=4, socket_timeout=5)
        self.client.ping()
        self.prefix = "climate:" + sha256(str(args.db.resolve()).encode()).hexdigest()[:16] + ":"
        self.done = self.prefix + "done"
        self.outside = self.prefix + "outside:2024-2026"
        self.db = connect(args.db)
        self.counts = Counter()
        self.report = dict(source=self.source, started=datetime.now().isoformat(timespec="seconds"),
                           robots=self.robots, candidates=[], pages=[], counts=self.counts, errors=[])

    def permitted(self, url):
        return allowed(url, self.source, self.policy)

    def follow(self, url):
        if self.source != "carbonbrief" or not url.startswith(INTERACTIVE):
            return self.permitted(url)
        if "interactive_status" not in self.report:
            try:
                res = httpx.get(INTERACTIVE + "robots.txt", headers={"User-Agent": AGENT}, timeout=20)
                self.report["interactive_status"] = res.status_code
                self.interactive = interactive_policy(res.status_code, res.text)
            except httpx.HTTPError:
                self.report["interactive_status"] = "网络异常"
                self.interactive = None
        return bool(self.interactive and self.interactive.can_fetch(url, AGENT))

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
        if getattr(self, "full", False):
            urls = dict.fromkeys(found) | urls
        else:
            urls.update(dict.fromkeys(found))
        # 已采和超出年份的详情不能反复占用下一批名额。
        complete = {r[0] for r in self.db.execute(
            "SELECT url FROM articles WHERE source=? AND body_id IS NOT NULL", (self.source,))}
        batch = []
        for url in urls:
            if url not in complete and not self.client.sismember(self.outside, url):
                batch.append(url)
                if self.limit and len(batch) == self.limit + self.offset:
                    break
        return batch[self.offset:]

    def checkpoint(self, urls):
        # 仅保存可重放的网址，网络中断后可用 --replay 补采已经发现的部分。
        path = DATA / f"{self.source}-links.json"
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(dict(source=self.source, candidates=urls)), encoding="utf8")
        temp.replace(path)

    def run(self, dynamic):
        r = httpx.get(self.robots, headers={"User-Agent": AGENT}, timeout=20)
        self.policy = rules(r.status_code, r.text)
        self.report["robots_status"] = r.status_code
        if not self.permitted(self.home):
            raise RuntimeError("无法核实规则或栏目禁止采集")
        delay = max(2, self.policy.crawl_delay(AGENT) or 0, 10 if self.source == "carbonbrief" else 0)
        self.report["interval"] = delay
        time.sleep(delay)
        if self.full:
            self.limit = None
        if self.full and self.source != "dreams":
            from catalog import discover

            found = discover(self, delay)
            self.seeds = self.candidates(found)
            self.report["pending"] = len(self.seeds)
            self.checkpoint(self.seeds)
            print("去重后待下载", len(self.seeds), flush=True)
            time.sleep(delay)
        if dynamic or (self.full and self.source == "dreams"):
            from dynamic import browser_links
            try:
                from playwright.sync_api import Error as BrowserError
            except ImportError as exc:
                raise RuntimeError("动态加载需要安装 playwright 和本机 Chrome") from exc

            def extract(html):
                page = HtmlResponse(self.home, body=html, encoding="utf8")
                return links(page, self.source)

            try:
                found, additions = browser_links(self.home, None if self.full else self.pages,
                                                 AGENT, self.permitted, extract, delay,
                                                 self.checkpoint if self.full else None)
            except BrowserError as exc:
                raise RuntimeError(f"动态列表读取失败，已停止采集。{exc}") from exc
            self.report["pages"] = additions
            self.report["discovered"] = len(found)
            self.report["stop"] = "连续两次无新增" if additions[-2:] == [0, 0] else "早于研究期" if self.full else "轮数上限"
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
        self.report["scrapy_requests"] = stats.get("downloader/request_count", 0)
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
    parser.add_argument("--section", nargs="+", help="仅重查指定的 Carbon Brief 专题并补齐缺失正文")
    parser.add_argument("--pages", type=int, default=2)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--offset", type=int, default=0, help="跳过指定数量的待采链接")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--all", action="store_true", help="遍历本站栏目，补齐全部可访问候选")
    mode.add_argument("--replay", type=Path)
    mode.add_argument("--url", help="只下载本站的一篇指定报道")
    mode.add_argument("--dynamic", action="store_true", help="用本机 Chrome 滚动或点击加载")
    args = parser.parse_args()
    if args.section:
        from catalog import CARBON
        if not args.all or args.source != "carbonbrief" or not set(args.section) <= set(CARBON):
            parser.error("--section 仅适用于 --source carbonbrief --all 和清单中有效的专题名")
    if min(args.pages, args.limit) < 1 or args.offset < 0:
        parser.error("页数和数量必须为正数，偏移量不能为负数")
    if args.db.name.lower() in {"sample.sqlite", "baseline.sqlite"}:
        parser.error("采集请使用独立工作库")
    try:
        job = Job(args)
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))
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
