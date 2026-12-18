"""动态列表只负责发现链接，详情仍由 Scrapy 限速下载。"""

import re
import time


def discover(links, more, pages):
    seen = {}
    additions = []
    for step in range(pages):
        if step:
            more()
        before = len(seen)
        seen.update(dict.fromkeys(links()))
        additions.append(len(seen) - before)
        # 异步列表偶尔一次滚动没有新增，连续两次才停止。
        if additions[-2:] == [0, 0]:
            break
    return list(seen), additions


def browser_links(url, pages, agent, permitted, extract, delay):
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
            if request.resource_type != "script":
                time.sleep(max(0, delay - (time.monotonic() - last)))
                last = time.monotonic()
            route.continue_()

        def more():
            button = page.locator("button:visible, a.loadMore:visible, .load-older-posts:visible").filter(
                has_text=re.compile(r"load (more|older)|show more", re.I)).first
            if button.is_visible():
                button.click(timeout=5000)
            else:
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            page.wait_for_timeout(int((delay + 1) * 1000))

        page.route("**/*", guard)
        page.on("response", lambda r: blocked.append(r.status) if r.status in (403, 429) else None)
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(2500)
        result = discover(lambda: extract(page.content()), more, pages)
        browser.close()
        if blocked:
            raise RuntimeError(f"站点拒绝请求，已停止 HTTP {blocked[0]}")
        return result
