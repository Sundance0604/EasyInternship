"""Verified v7 mapping and multi-article parsing copied from user handoff."""
from datetime import datetime
import hashlib
import html
import os
import re
import xml.etree.ElementTree as ET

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
