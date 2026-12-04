"""User-verified v7 sliding window, with persistence/cancellation/config hooks."""
from datetime import datetime
import html
import time
from urllib.parse import urlsplit
from DrissionPage import Chromium, ChromiumOptions

def normalize_web_text(text):
    """Keep only readable article text and normalize whitespace."""
    if not text:
        return ""
    text = html.unescape(str(text)).replace("\xa0", " ")
    lines = []
    for line in text.splitlines():
        line = " ".join(line.split()).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)

def looks_like_wechat_block_page(page_html):
    """Detect common WeChat anti-bot / verification pages."""
    t = (page_html or "").lower()
    markers = [
        "环境异常",
        "访问过于频繁",
        "操作频繁",
        "请在微信客户端打开链接",
        "请完成验证",
        "verify",
        "captcha",
    ]
    return any(m.lower() in t for m in markers)

def empty_fetch_result(status):
    return {
        "http_status": None,
        "fetch_status": status,
        "content_text": "",
        "content_chars": 0,
        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

def _safe_tab_html(tab):
    try:
        return tab.html or ""
    except Exception:
        return ""

def _extract_text_from_tab(tab):
    """Return (text, status) using the real Chromium DOM. Text only."""
    try:
        node = tab.ele('#js_content', timeout=0)
    except Exception:
        node = None

    if node:
        try:
            text = normalize_web_text(node.text)
        except Exception:
            text = ""
        if text:
            return text, "ok"

    # Fallback selectors for non-WeChat pages or changed markup.
    for selector in ('.rich_media_content', 'tag:article', 'tag:main'):
        try:
            node = tab.ele(selector, timeout=0)
        except Exception:
            node = None
        if not node:
            continue
        try:
            text = normalize_web_text(node.text)
        except Exception:
            text = ""
        if text:
            return text, "ok"

    return "", "content_not_ready"

def _extract_publisher_from_tab(tab):
    """Read the publisher header, separately from the article's authorship."""
    result = {'publisher_name': '', 'publisher_source': '', 'publisher_metadata_version': 1}
    try:
        if urlsplit(tab.url).hostname != 'mp.weixin.qq.com':
            return result
        node = tab.ele('#js_name', timeout=0)
        name = ' '.join(normalize_web_text(node.text).split()) if node else ''
        if name and len(name) <= 200:
            result.update(publisher_name=name, publisher_source='article_header')
    except Exception:
        pass
    return result


def scrape_articles_browser_windowed(
    articles,
    max_tabs=20,
    page_timeout=35,
    poll_interval=0.25,
    refill_pause=0.05,
    settings=None, stop=None, on_result=None,
):
    """
    Scrape with a bounded sliding window instead of opening every URL at once.

    At most ``max_tabs`` Chromium tabs are alive at any moment. As soon as one
    tab succeeds, is blocked, errors, or times out, it is closed and the next
    queued URL is opened immediately. This keeps concurrency high without
    exhausting Chromium/DrissionPage resources.
    """
    from collections import deque

    scraped = [dict(x) for x in articles]

    # Keep output aligned with the original article list while avoiding duplicate
    # browser work for repeated URLs.
    url_to_indices = {}
    for i, item in enumerate(scraped):
        url = (item.get("url") or "").strip()
        if not url or urlsplit(url).scheme not in ("http", "https") or urlsplit(url).hostname != "mp.weixin.qq.com":
            result=empty_fetch_result("no_url" if not url else "invalid_url")
            item.update(result)
            if on_result: on_result(item,result)
            continue
        url_to_indices.setdefault(url, []).append(i)

    unique_urls = list(url_to_indices)
    if not unique_urls:
        return scraped

    max_tabs = min(20, max(1, int(max_tabs)))
    print(
        f"  {len(unique_urls)} unique URLs; keeping at most {max_tabs} Chromium tabs open ..."
    )

    co = ChromiumOptions()
    # none = navigation returns quickly while Chromium continues loading in the
    # background, so the bounded set of tabs can make progress concurrently.
    co.set_load_mode('none')
    co.auto_port()
    co.headless(settings.headless if settings else True)
    if settings and settings.browser_path:
        co.set_browser_path(str(settings.browser_path))
    browser = Chromium(co)

    try:
        controller = browser.latest_tab
    except Exception:
        controller = None

    queue = deque(unique_urls)
    pending = {}
    completed = 0
    total_unique = len(unique_urls)

    def apply_result(url, result):
        nonlocal completed
        for idx in url_to_indices[url]:
            scraped[idx].update(result)
        completed += 1
        if on_result:
            on_result(scraped[url_to_indices[url][0]], result)

    def close_job(url):
        job = pending.pop(url, None)
        if not job:
            return
        try:
            job["tab"].close()
        except Exception:
            pass

    def open_one(url):
        nonlocal completed
        tab = None
        try:
            tab = browser.new_tab()
            tab.set.load_mode.none()
            tab.get(url, retry=0, timeout=8)
            pending[url] = {
                "tab": tab,
                "started": time.monotonic(),
                "last_block_check": 0.0,
            }
            return True
        except Exception as e:
            apply_result(url, empty_fetch_result(f"open_error:{type(e).__name__}"))
            try:
                if tab is not None:
                    tab.close()
            except Exception:
                pass
            print(f"  [{completed}/{total_unique}] OPEN ERROR: {url}")
            return False

    def refill():
        # Sliding-window refill: never wait for the slowest tab in a rigid batch.
        while queue and len(pending) < max_tabs and not (stop and stop.is_set()):
            url = queue.popleft()
            open_one(url)
            if refill_pause:
                time.sleep(refill_pause)

    try:
        refill()
        print(
            f"  Started {len(pending)} tabs. As each finishes, the next URL is opened automatically."
        )

        while pending or queue:
            if stop and stop.is_set():
                break
            if not pending:
                refill()
                if not pending:
                    break

            loop_now = time.monotonic()
            finished_urls = []

            for url, job in list(pending.items()):
                tab = job["tab"]
                elapsed = loop_now - job["started"]

                text, _ = _extract_text_from_tab(tab)
                if text:
                    result = {
                        "http_status": None,
                        "fetch_status": "ok",
                        "content_text": text,
                        "content_chars": len(text),
                        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        **_extract_publisher_from_tab(tab),
                    }
                    apply_result(url, result)
                    finished_urls.append(url)
                    print(
                        f"  [{completed}/{total_unique}] OK ({len(text)} chars): "
                        f"{scraped[url_to_indices[url][0]].get('title') or '(no title)'}"
                    )
                    continue

                # HTML inspection is heavier; do it at most once per second/tab.
                if loop_now - job["last_block_check"] >= 1.0:
                    job["last_block_check"] = loop_now
                    page_html = _safe_tab_html(tab)
                    if page_html and looks_like_wechat_block_page(page_html):
                        apply_result(url, empty_fetch_result("blocked_or_verification"))
                        finished_urls.append(url)
                        print(
                            f"  [{completed}/{total_unique}] BLOCKED: "
                            f"{scraped[url_to_indices[url][0]].get('title') or '(no title)'}"
                        )
                        continue

                if elapsed >= page_timeout:
                    # One last DOM read before declaring timeout.
                    text, _ = _extract_text_from_tab(tab)
                    if text:
                        result = {
                            "http_status": None,
                            "fetch_status": "ok",
                            "content_text": text,
                            "content_chars": len(text),
                            "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            **_extract_publisher_from_tab(tab),
                        }
                    else:
                        result = empty_fetch_result("timeout")
                        try:
                            node=tab.ele('#js_content',timeout=0)
                            if node and node.eles('tag:img',timeout=0):
                                result=empty_fetch_result('image_required')
                        except Exception:
                            pass
                    apply_result(url, result)
                    finished_urls.append(url)
                    print(
                        f"  [{completed}/{total_unique}] {result['fetch_status'].upper()}: "
                        f"{scraped[url_to_indices[url][0]].get('title') or '(no title)'}"
                    )

            # Close completed tabs first, then refill only the freed slots.
            for url in finished_urls:
                close_job(url)

            if finished_urls:
                refill()

            if pending:
                time.sleep(poll_interval)

    finally:
        for url in list(pending):
            close_job(url)
        try:
            if controller is not None:
                controller.close()
        except Exception:
            pass
        try:
            browser.quit()
        except Exception:
            pass

    return scraped
