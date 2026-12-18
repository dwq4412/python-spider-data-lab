"""动态列表只负责发现链接，详情仍由 Scrapy 限速下载。"""

from itertools import count
import re
import time


def discover(links, more, pages, finished=lambda: False, checkpoint=None):
    seen = {}
    additions = []
    for step in count() if pages is None else range(pages):
        if step:
            more()
        before = len(seen)
        seen.update(dict.fromkeys(links()))
        additions.append(len(seen) - before)
        if checkpoint and additions[-1]:
            checkpoint(list(seen))
        # 异步列表偶尔一次滚动没有新增，连续两次才停止。
        if pages is None:
            print("栏目累计", len(seen), "新增", additions[-1], flush=True)
        if additions[-2:] == [0, 0] or finished():
            break
    return list(seen), additions


def fetch_once(route, blocked):
    # 浏览器默认会沿重定向请求下一站。每个请求只允许当前已核准的地址。
    from playwright.sync_api import TimeoutError

    for attempt in range(3):
        try:
            response = route.fetch(max_redirects=0, timeout=35000)
            break
        except TimeoutError:
            if attempt == 2:
                blocked.append("timeout")
                return route.abort()
            time.sleep(4 * (attempt + 1))
    if response.status in (403, 429):
        blocked.append(response.status)
    if 300 <= response.status < 400 or blocked:
        return route.abort()
    return route.fulfill(response=response)


def browser_links(url, pages, agent, permitted, extract, delay, checkpoint=None):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(user_agent=agent, service_workers="block")
        last = 0
        blocked = []

        def guard(route):
            nonlocal last
            request = route.request
            if (blocked or request.method != "GET" or not permitted(request.url)
                    or request.resource_type not in {"document", "script", "xhr", "fetch"}):
                return route.abort()
            time.sleep(max(0, delay - (time.monotonic() - last)))
            last = time.monotonic()
            return fetch_once(route, blocked)

        def current():
            if pages is not None:
                return extract(page.content())
            # 长列表仅取气候栏目标题，避免每次向 Python 传输不断增长的整页 HTML。
            return page.locator(".infinite_posts_main a.widget__headline-text").evaluate_all(
                "items => items.map(a => a.href).filter(u => u.startsWith('https://www.commondreams.org/news/'))")

        def past_window():
            if pages is not None:
                return False
            tail = page.locator(".infinite_posts_main .widget__body").evaluate_all(
                "items => items.slice(-8).map(x => x.textContent.slice(0, 700))")
            dates = [re.search(r"[A-Z][a-z]{2,8} \d{1,2}, (20\d\d)", line) for line in tail]
            return len(dates) >= 5 and all(m and int(m[1]) < 2024 for m in dates)

        def more():
            buttons = ("button:visible, a.loadMore:visible, a.btn-load-more:visible, "
                       ".load-older-posts:visible, .button-load-more:visible")
            before = len(current())
            button = page.locator(buttons).filter(has_text=re.compile(r"load (more|older)|show more|see more", re.I)).first
            if button.is_visible():
                button.click(timeout=5000)
            else:
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            # 首屏脚本加载较慢。等到真正出现新文章再判断本轮是否有新增。
            deadline = time.monotonic() + (max(18, 3 * delay) if delay >= 1 else 1)
            while time.monotonic() < deadline and not blocked:
                page.wait_for_timeout(650)
                if len(current()) > before:
                    break

        page.route("**/*", guard)
        page.goto(url, wait_until="commit", timeout=45000)
        page.wait_for_timeout(4500)
        result = discover(current, more, pages, past_window, checkpoint)
        page.unroute_all(behavior="wait")
        browser.close()
        if blocked:
            raise RuntimeError(f"列表请求已停止，状态 {blocked[0]}")
        return result
