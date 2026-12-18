"""从课程清单的现行栏目发现网址。按栏目记录页数和结束原因。"""

import re
import time
from urllib.parse import urljoin
from xml.etree import ElementTree

import httpx
from scrapy.http import HtmlResponse

from collect import AGENT, SECTIONS, links, next_page
from store import SITES

# 对应工作簿中 24 个有网址的 Carbon Brief 栏目，保留改版后的路径。
CARBON = """coal emissions nuclear oil-and-gas renewables technology
food-farming nature-policy plants-and-forests wildlife
china-policy eu-policy international-policy national-policy uk-policy un-climate-talks us-policy
climate-modelling extreme-weather ice ipcc ocean people global-temperature""".split()


def sections(source):
    if source == "carbonbrief":
        return ["/topics/" + name for name in CARBON]
    if source == "reality":
        return ["/climate-101/blog", "/articles"]
    if source == "conservation":
        return ["/sitemap.xml"]
    return [SECTIONS[source][0]]


def news_urls(xml):
    root = ElementTree.fromstring(xml)
    return [node.text.strip() for node in root.findall("{*}url/{*}loc")
            if node.text and node.text.startswith("https://www.conservation.org/news/")]


def page_years(page, source):
    selectors = {"carbonbrief": ".g-card__date", "reality": ".c-basic-card__date"}
    if source not in selectors:
        return []
    return [int(y) for text in page.css(selectors[source]).xpath("normalize-space(.)").getall()
            for y in re.findall(r"\b20\d{2}\b", text)]


def walk(source, url, get):
    seen, pages, stats = {}, set(), dict(url=url, pages=[], stop="")
    while url:
        if url in pages:
            stats["stop"] = "列表重复"
            break
        pages.add(url)
        try:
            page = get(url)
        except httpx.HTTPError as exc:
            stats.update(stop=str(exc), failed=url)
            break
        if source == "conservation":
            found = news_urls(page.text)
            stats.update(pages=[len(found)], stop="站点地图" if found else "地图为空")
            return found, stats

        urls = links(page, source)
        years = page_years(page, source)
        if years and len(years) == len(urls) and max(years) < 2024:
            stats["stop"] = "早于研究期"
            break
        before = len(seen)
        seen.update(dict.fromkeys(urls))
        stats["pages"].append(len(seen) - before)
        if len(seen) == before:
            stats["stop"] = "列表重复" if urls else "未发现文章"
            break
        url = next_page(page)
        if not url:
            stats["stop"] = "未发现下一页"
    return list(seen), stats


def discover(job, delay):
    root = "https://" + SITES[job.source][1]
    log = job.report["sections"] = []
    found = {}
    last = 0
    with httpx.Client(headers={"User-Agent": AGENT}, timeout=25) as client:
        def get(url):
            nonlocal last
            for _ in range(4):
                if not job.permitted(url):
                    raise httpx.HTTPError("地址或规则不允许")
                time.sleep(max(0, delay - (time.monotonic() - last)))
                last = time.monotonic()
                res = client.get(url)
                if res.status_code in (403, 429):
                    raise RuntimeError(f"栏目返回 {res.status_code}，已停止该站 {url}")
                if res.is_redirect:
                    url = urljoin(url, res.headers["location"])
                    continue
                res.raise_for_status()
                return HtmlResponse(url, body=res.content, encoding="utf8")
            raise httpx.HTTPError("重定向过多")

        paths = ["/topics/" + s for s in job.section] if job.section else sections(job.source)
        for path in paths:
            urls, status = walk(job.source, root + path, get)
            log.append(status)
            found.update(dict.fromkeys(urls))
            job.checkpoint(list(found))
            print(path, len(urls), status["stop"], flush=True)
    job.report["discovered"] = len(found)
    return list(found)
