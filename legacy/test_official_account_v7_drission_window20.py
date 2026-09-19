from wechatauto import WeChatDB
from pathlib import Path
from datetime import datetime
import csv
import hashlib
import html
import json
import os
import re
import time
import xml.etree.ElementTree as ET

try:
    from DrissionPage import Chromium, ChromiumOptions
except ImportError as e:
    raise SystemExit(
        "Missing dependency. Run: pip install DrissionPage"
    ) from e

OUTPUT_DIR = Path(__file__).resolve().parent / "official_account_output"


def q(name):
    return '"' + str(name).replace('"', '""') + '"'


def tables(conn):
    return [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()
    ]


def columns(conn, table):
    return [r[1] for r in conn.execute(f"PRAGMA table_info({q(table)})").fetchall()]


def pick(cols, names):
    lookup = {str(x).lower(): x for x in cols}
    for n in names:
        if n.lower() in lookup:
            return lookup[n.lower()]
    return None


def format_time(v):
    if v is None:
        return ""
    try:
        ts = float(v)
        if ts > 10_000_000_000:
            ts /= 1000
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(v)


def decode_payload(v):
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if not isinstance(v, bytes):
        return str(v)

    try:
        return v.decode("utf-8")
    except Exception:
        pass

    # WeChat 4.x message blobs can contain a ZSTD frame after a short prefix.
    magic = b"\x28\xb5\x2f\xfd"
    pos = v.find(magic)
    if pos >= 0:
        try:
            import zstandard as zstd

            out = zstd.ZstdDecompressor().decompress(
                v[pos:], max_output_size=50_000_000
            )
            return out.decode("utf-8", errors="ignore")
        except Exception:
            pass

    try:
        import lz4.frame

        return lz4.frame.decompress(v).decode("utf-8", errors="ignore")
    except Exception:
        pass

    # Preserve readable XML/text fragments if decompression is not available.
    for marker in (b"<?xml", b"<msg", b"<appmsg", b"<mmreader", b"<item"):
        pos = v.find(marker)
        if pos >= 0:
            return v[pos:].decode("utf-8", errors="ignore")

    return v.decode("utf-8", errors="ignore").strip()


def clean_text(value):
    if value is None:
        return ""
    value = re.sub(r"<[^>]+>", "", str(value))
    return html.unescape(" ".join(value.split()).strip())


def extract_tag(text, tag):
    if not text:
        return ""
    patterns = [
        rf"<{tag}[^>]*>\s*<!\[CDATA\[(.*?)\]\]>\s*</{tag}>",
        rf"<{tag}[^>]*>(.*?)</{tag}>",
    ]
    for p in patterns:
        m = re.search(p, text, flags=re.I | re.S)
        if m:
            return clean_text(m.group(1))
    return ""


def extract_url(text):
    if not text:
        return ""
    for tag in ("url", "pageurl", "content_url", "longurl", "shorturl"):
        x = extract_tag(text, tag)
        if x.startswith(("http://", "https://")):
            return html.unescape(x)

    m = re.search(r'https?://[^\s<>"\']+', text, flags=re.I)
    if m:
        return html.unescape(m.group(0))
    return ""


def xml_local_name(tag):
    return str(tag).split("}")[-1].lower()


def xml_value(element, names):
    wanted = {x.lower() for x in names}
    for node in element.iter():
        if xml_local_name(node.tag) not in wanted:
            continue
        text = "".join(node.itertext()) if node is not None else ""
        text = clean_text(text)
        if text:
            return text
    return ""


def parse_xml_root(text):
    """Best-effort XML parser for WeChat message payloads."""
    if not text:
        return None

    candidates = [text.strip()]

    # Some payloads have bytes/text before the actual XML root.
    starts = [
        p for p in (
            text.find("<?xml"),
            text.find("<msg"),
            text.find("<appmsg"),
            text.find("<mmreader"),
        )
        if p >= 0
    ]
    if starts:
        candidates.append(text[min(starts):].strip())

    for candidate in candidates:
        if not candidate:
            continue
        try:
            return ET.fromstring(candidate)
        except ET.ParseError:
            pass

        # If the payload contains multiple top-level fragments, wrapping can help.
        try:
            cleaned = re.sub(r"<\?xml[^>]*\?>", "", candidate, count=1).strip()
            return ET.fromstring("<root>" + cleaned + "</root>")
        except ET.ParseError:
            pass

    return None


def article_from_element(item):
    title = xml_value(item, ["title"])
    url = xml_value(item, ["url", "pageurl", "content_url", "longurl", "shorturl"])
    abstract = xml_value(
        item,
        ["digest", "des", "description", "tweaked_digest", "abstract", "summary"],
    )
    author = xml_value(item, ["author", "author_name", "nickname"])
    pub_time = xml_value(item, ["pub_time", "pubtime", "publish_time", "publish_time_ts"])

    if not url or not url.startswith(("http://", "https://")):
        url = ""

    return {
        "title": title,
        "url": html.unescape(url),
        "abstract": abstract,
        "author": author,
        "article_pub_time_raw": pub_time,
    }


def article_from_text(text):
    return {
        "title": extract_tag(text, "title"),
        "url": extract_url(text),
        "abstract": (
            extract_tag(text, "digest")
            or extract_tag(text, "des")
            or extract_tag(text, "description")
            or extract_tag(text, "tweaked_digest")
        ),
        "author": extract_tag(text, "author") or extract_tag(text, "author_name"),
        "article_pub_time_raw": (
            extract_tag(text, "pub_time")
            or extract_tag(text, "pubtime")
            or extract_tag(text, "publish_time")
        ),
    }


def article_key(article):
    url = (article.get("url") or "").strip()
    if url:
        # Strip XML escaping differences only; keep the actual URL intact in output.
        return ("url", html.unescape(url))
    title = (article.get("title") or "").strip()
    if title:
        return ("title", title)
    return None


def parse_articles(content):
    """
    Expand one WeChat push payload into all article cards inside that push.

    Strategy:
    1) Parse every XML <item> node that looks like an article.
    2) Also try regex <item> blocks as a fallback for malformed XML.
    3) Finally add the top-level article card if it was not already present.

    Duplicates are removed by URL first, then title.
    """
    found = []
    seen = set()

    def add(article, source):
        article = dict(article)
        title = (article.get("title") or "").strip()
        url = (article.get("url") or "").strip()

        # Ignore metadata-only <item> nodes.
        if not title and not url:
            return

        key = article_key(article)
        if key is not None and key in seen:
            return
        if key is not None:
            seen.add(key)

        article["parse_source"] = source
        found.append(article)

    root = parse_xml_root(content)
    if root is not None:
        for node in root.iter():
            if xml_local_name(node.tag) != "item":
                continue
            article = article_from_element(node)
            # A real article item normally has a title or a web URL.
            if article.get("title") or article.get("url"):
                add(article, "xml_item")

    # Fallback for malformed or partially decoded XML. This also catches simple
    # non-nested <item> blocks if ElementTree could not parse the payload.
    for m in re.finditer(r"<item(?:\s[^>]*)?>(.*?)</item>", content or "", flags=re.I | re.S):
        add(article_from_text(m.group(1)), "regex_item")

    # WeChat often repeats the lead article at the top-level <appmsg>. If the
    # <item> list did not include it, add it here; dedupe prevents double output.
    add(article_from_text(content), "top_level")

    for i, article in enumerate(found, 1):
        article["position"] = i

    return found


TIME_FIELDS = ["CreateTime", "create_time", "createTime", "time", "timestamp"]
CONTENT_FIELDS = ["StrContent", "str_content", "content", "Content", "message_content"]
COMPRESS_FIELDS = ["CompressContent", "compress_content", "compressed_content"]
LOCAL_ID_FIELDS = ["localId", "local_id", "LocalId"]
SERVER_ID_FIELDS = ["MsgSvrID", "msg_svr_id", "server_id"]


def load_contact_names(db):
    """Map WeChat username -> remark/nickname from contact.db."""
    result = {}
    for rel, path, *_ in db._db_files:
        if os.path.basename(path).lower() != "contact.db":
            continue
        conn = db._open(rel)
        try:
            ts = tables(conn)
            table = next((t for t in ts if t.lower() == "contact"), None)
            if not table:
                continue

            cols = columns(conn, table)
            username = pick(cols, ["username", "UserName"])
            nick = pick(cols, ["nick_name", "NickName", "nickname"])
            remark = pick(cols, ["remark", "Remark"])
            if not username:
                continue

            select = [f"{q(username)} AS username"]
            select.append(f"{q(nick)} AS nickname" if nick else "NULL AS nickname")
            select.append(f"{q(remark)} AS remark" if remark else "NULL AS remark")
            cur = conn.execute("SELECT " + ", ".join(select) + f" FROM {q(table)}")
            names = [x[0] for x in cur.description]
            for row in cur.fetchall():
                item = dict(zip(names, row))
                wxid = item.get("username")
                if wxid:
                    result[str(wxid)] = (
                        item.get("remark") or item.get("nickname") or str(wxid)
                    )
        finally:
            conn.close()
    return result


def find_biz_db(db):
    matches = []
    for rel, path, *_ in db._db_files:
        name = os.path.basename(path)
        if re.fullmatch(r"biz_message_\d+\.db", name, flags=re.I):
            matches.append((rel, path))
    return matches


def table_for_username(username):
    digest = hashlib.md5(str(username).encode("utf-8")).hexdigest()
    return "Msg_" + digest


def load_biz_accounts(db, contact_names):
    """
    WeChat 4.x biz_message DB stores one Msg_<md5(username)> table per account.
    Name2Id supplies the original username; the message table itself therefore
    does not need a talker column.
    """
    accounts = []
    diagnostics = []

    for rel, path in find_biz_db(db):
        db_name = os.path.basename(path)
        conn = db._open(rel)
        try:
            ts = tables(conn)
            msg_tables = {t for t in ts if re.fullmatch(r"Msg_[0-9a-fA-F]{32}", t)}
            name_table = next((t for t in ts if t.lower() == "name2id"), None)

            if not name_table:
                diagnostics.append({
                    "db": db_name,
                    "error": "Name2Id table not found",
                    "msg_table_count": len(msg_tables),
                })
                continue

            cols = columns(conn, name_table)
            user_col = pick(cols, ["user_name", "username", "UserName"])
            session_col = pick(cols, ["is_session", "isSession"])
            if not user_col:
                diagnostics.append({
                    "db": db_name,
                    "error": "Name2Id has no user_name column",
                    "columns": cols,
                })
                continue

            select = ["rowid AS _rowid", f"{q(user_col)} AS user_name"]
            select.append(
                f"{q(session_col)} AS is_session" if session_col else "NULL AS is_session"
            )
            cur = conn.execute(
                "SELECT " + ", ".join(select) + f" FROM {q(name_table)}"
            )
            rows = [dict(zip([x[0] for x in cur.description], r)) for r in cur.fetchall()]

            matched = 0
            for r in rows:
                username = str(r.get("user_name") or "")
                if not username:
                    continue
                table = table_for_username(username)
                if table not in msg_tables:
                    continue

                matched += 1
                try:
                    count = conn.execute(f"SELECT COUNT(*) FROM {q(table)}").fetchone()[0]
                except Exception:
                    count = None

                accounts.append({
                    "id": username,
                    "name": contact_names.get(username, username),
                    "count": count,
                    "db_name": db_name,
                    "rel": rel,
                    "table": table,
                    "is_session": r.get("is_session"),
                    "name2id_rowid": r.get("_rowid"),
                })

            diagnostics.append({
                "db": db_name,
                "name2id_rows": len(rows),
                "msg_table_count": len(msg_tables),
                "matched_by_md5": matched,
                "unmatched_msg_tables": len(msg_tables) - matched,
            })
        finally:
            conn.close()

    accounts.sort(key=lambda x: (-(x["count"] or 0), x["name"].lower()))
    return accounts, diagnostics


def choose_account(accounts):
    while True:
        keyword = input(
            "\nOfficial-account name keyword (blank = show all): "
        ).strip().lower()

        shown = accounts
        if keyword:
            shown = [
                x for x in accounts
                if keyword in str(x["name"]).lower()
                or keyword in str(x["id"]).lower()
            ]

        if not shown:
            print("No matching account. Try another keyword.")
            continue

        print("\nAccounts:")
        for i, x in enumerate(shown[:300], 1):
            print(
                f"[{i}] {x['name']} | {x['id']} | "
                f"{x['count']} push records | {x['table']}"
            )

        if len(shown) == 1:
            return shown[0]

        while True:
            raw = input("\nChoose number (or B to search again): ").strip()
            if raw.lower() == "b":
                break
            try:
                idx = int(raw)
                if 1 <= idx <= min(len(shown), 300):
                    return shown[idx - 1]
            except ValueError:
                pass
            print("Invalid number.")


def read_account_rows(db, account):
    conn = db._open(account["rel"])
    try:
        cols = columns(conn, account["table"])
        time_col = pick(cols, TIME_FIELDS)
        order = f" ORDER BY {q(time_col)} ASC" if time_col else ""
        cur = conn.execute(f"SELECT * FROM {q(account['table'])}{order}")
        names = [x[0] for x in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()], cols
    finally:
        conn.close()


def safe_value(v):
    if isinstance(v, bytes):
        return {"type": "bytes", "length": len(v)}
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


def normalize_push(row, account, push_index):
    cols = list(row.keys())
    content_col = pick(cols, CONTENT_FIELDS)
    compress_col = pick(cols, COMPRESS_FIELDS)
    time_col = pick(cols, TIME_FIELDS)
    local_id_col = pick(cols, LOCAL_ID_FIELDS)
    server_id_col = pick(cols, SERVER_ID_FIELDS)

    raw1 = decode_payload(row.get(content_col)) if content_col else ""
    raw2 = decode_payload(row.get(compress_col)) if compress_col else ""

    content = max(
        [x for x in (raw1, raw2) if x] or [""],
        key=lambda x: (
            "<mmreader" in x.lower(),
            "<item" in x.lower(),
            "<appmsg" in x.lower(),
            "<title" in x.lower(),
            "http" in x.lower(),
            len(x),
        ),
    )

    push_time = format_time(row.get(time_col)) if time_col else ""
    local_id = safe_value(row.get(local_id_col)) if local_id_col else None
    server_id = safe_value(row.get(server_id_col)) if server_id_col else None

    parsed_articles = parse_articles(content)
    article_count = len(parsed_articles)

    articles = []
    for article in parsed_articles:
        article = dict(article)
        article.update({
            "account": account["name"],
            "account_id": account["id"],
            "push_index": push_index,
            "push_time": push_time,
            "push_local_id": local_id,
            "push_server_id": server_id,
            "article_count_in_push": article_count,
        })
        articles.append(article)

    push = {
        "push_index": push_index,
        "time": push_time,
        "account": account["name"],
        "account_id": account["id"],
        "local_id": local_id,
        "server_id": server_id,
        "article_count": article_count,
        "content": content,
        "raw_row": {k: safe_value(v) for k, v in row.items()},
    }

    return push, articles


def write_articles_csv(path, articles):
    fields = [
        "account",
        "account_id",
        "push_index",
        "push_time",
        "push_local_id",
        "push_server_id",
        "article_count_in_push",
        "position",
        "title",
        "url",
        "abstract",
        "author",
        "article_pub_time_raw",
        "parse_source",
    ]
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(articles)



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


def scrape_articles_browser_windowed(
    articles,
    max_tabs=20,
    page_timeout=35,
    poll_interval=0.25,
    refill_pause=0.05,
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
        if not url or not url.startswith(("http://", "https://")):
            item.update(empty_fetch_result("no_url" if not url else "invalid_url"))
            continue
        url_to_indices.setdefault(url, []).append(i)

    unique_urls = list(url_to_indices)
    if not unique_urls:
        return scraped

    max_tabs = max(1, int(max_tabs))
    print(
        f"  {len(unique_urls)} unique URLs; keeping at most {max_tabs} Chromium tabs open ..."
    )

    co = ChromiumOptions()
    # none = navigation returns quickly while Chromium continues loading in the
    # background, so the bounded set of tabs can make progress concurrently.
    co.set_load_mode('none')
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
        while queue and len(pending) < max_tabs:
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
                        }
                    else:
                        result = empty_fetch_result("timeout")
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

def write_scraped_csv(path, articles):
    fields = [
        "account",
        "account_id",
        "push_time",
        "position",
        "title",
        "url",
        "content_text",
        "content_chars",
        "http_status",
        "fetch_status",
        "fetched_at",
    ]
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(articles)

def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    print("=" * 72)
    print("WeChat official-account local extraction test v7")
    print("MULTI-ARTICLE + DRISSIONPAGE WINDOWED TEXT SCRAPING / READ ONLY")
    print("=" * 72)

    db = WeChatDB()

    try:
        info = db.get_self_info()
        print(
            "\nCurrent account:",
            info.get("remark")
            or info.get("nick_name")
            or info.get("username")
            or "unknown",
        )
    except Exception:
        pass

    print("\nLooking for biz_message_*.db ...")
    biz_dbs = find_biz_db(db)
    for _, path in biz_dbs:
        print("  ", os.path.basename(path))

    if not biz_dbs:
        print("No biz_message_*.db found.")
        return

    contact_names = load_contact_names(db)
    accounts, diagnostics = load_biz_accounts(db, contact_names)

    diag_path = OUTPUT_DIR / "biz_account_mapping_diagnostic.json"
    with open(diag_path, "w", encoding="utf-8") as f:
        json.dump(diagnostics, f, ensure_ascii=False, indent=2)

    print("\nMapping diagnostics:")
    for d in diagnostics:
        print("  ", d)

    if not accounts:
        print("\nNo account -> Msg_<md5(username)> mapping was found.")
        print("Diagnostic:", diag_path)
        return

    print(f"\nMapped {len(accounts)} account message tables.")
    account = choose_account(accounts)

    rows, cols = read_account_rows(db, account)
    print("\nSelected:")
    print("  account:", account["name"])
    print("  account_id:", account["id"])
    print("  DB:", account["db_name"])
    print("  table:", account["table"])
    print("  push records:", len(rows))
    print("  columns:", ", ".join(cols))

    pushes = []
    articles = []
    for push_index, row in enumerate(rows, 1):
        push, push_articles = normalize_push(row, account, push_index)
        pushes.append(push)
        articles.extend(push_articles)

    safe_name = re.sub(r'[\\/:*?"<>|]', "_", str(account["name"])).strip() or "account"
    out_json = OUTPUT_DIR / f"official_account_{safe_name}_multi_article.json"
    out_csv = OUTPUT_DIR / f"official_account_{safe_name}_articles.csv"

    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(
            {
                "account": {k: v for k, v in account.items() if k != "rel"},
                "source_db": account["db_name"],
                "source_table": account["table"],
                "push_count": len(pushes),
                "article_count": len(articles),
                "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "pushes": pushes,
                "articles": articles,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )

    write_articles_csv(out_csv, articles)

    with_articles = sum(p["article_count"] > 0 for p in pushes)
    multi_article_pushes = sum(p["article_count"] > 1 for p in pushes)
    counts = [p["article_count"] for p in pushes]
    nonempty_title = sum(bool(x.get("title")) for x in articles)
    nonempty_url = sum(bool(x.get("url")) for x in articles)

    print("\nArticle-card extraction finished:")
    print("  JSON:", out_json)
    print("  CSV :", out_csv)
    print(f"  Push records: {len(pushes)}")
    print(f"  Detected articles: {len(articles)}")
    print(f"  Parsed fields: title {nonempty_title}/{len(articles)}, url {nonempty_url}/{len(articles)}")

    print("\nFetching article URLs and extracting TEXT ONLY ...")
    scraped_articles = scrape_articles_browser_windowed(articles, max_tabs=20)

    scraped_json = OUTPUT_DIR / f"official_account_{safe_name}_articles_with_text.json"
    scraped_csv = OUTPUT_DIR / f"official_account_{safe_name}_articles_with_text.csv"

    # Keep URL and extracted text together in each article object.
    with open(scraped_json, "w", encoding="utf-8") as f:
        json.dump(
            {
                "account": account["name"],
                "account_id": account["id"],
                "article_count": len(scraped_articles),
                "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "articles": scraped_articles,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )

    write_scraped_csv(scraped_csv, scraped_articles)

    ok = sum(x.get("fetch_status") in ("ok", "cached:ok") for x in scraped_articles)
    blocked = sum(
        "blocked_or_verification" in str(x.get("fetch_status"))
        for x in scraped_articles
    )
    total_chars = sum(int(x.get("content_chars") or 0) for x in scraped_articles)

    print("\nWeb-text export finished:")
    print("  JSON:", scraped_json)
    print("  CSV :", scraped_csv)
    print(f"  Text fetched successfully: {ok}/{len(scraped_articles)}")
    print(f"  Blocked / verification pages: {blocked}")
    print(f"  Total extracted text chars: {total_chars}")
    print("  Articles per push:", counts)
    print(
        "\nThe scraped output stores title + url + content_text together. "
        "content_text contains plain text only; HTML, images, scripts and styles are discarded."
    )


if __name__ == "__main__":
    main()
