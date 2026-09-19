"""Extracted from the verified v1 exporter; legacy semantics preserved."""
import re
import hashlib
from datetime import datetime


def safe_filename(name):
    name = re.sub(r'[\\/:*?"<>|]', "_", name)
    name = name.strip().strip(".")
    return name or "微信群"


def md5_username(username):
    return hashlib.md5(
        username.encode("utf-8")
    ).hexdigest()


def format_time(value):
    if value is None:
        return ""

    try:
        ts = float(value)

        if ts > 10_000_000_000:
            ts /= 1000

        return datetime.fromtimestamp(
            ts
        ).strftime("%Y-%m-%d %H:%M:%S")

    except Exception:
        return str(value)


def normalize_sender_id(value):
    if value is None:
        return ""

    return str(value)


def table_exists(conn, table_name):
    row = conn.execute(
        """
        SELECT 1
        FROM sqlite_master
        WHERE type='table'
          AND name=?
        LIMIT 1
        """,
        (table_name,)
    ).fetchone()

    return row is not None
