"""Extracted from the verified v1 exporter; legacy semantics preserved."""
import re
from collections import Counter, defaultdict
from .common import normalize_sender_id, md5_username, table_exists


FROM_PATTERNS = [
    re.compile(
        r'fromusername\s*=\s*"([^"]+)"',
        re.I
    ),
    re.compile(
        r"fromusername\s*=\s*'([^']+)'",
        re.I
    ),
    re.compile(
        r"<fromusername>"
        r"<!\[CDATA\[(.*?)\]\]>"
        r"</fromusername>",
        re.I | re.S
    ),
    re.compile(
        r"<fromusername>(.*?)</fromusername>",
        re.I | re.S
    ),
]


def valid_sender_candidate(
    candidate,
    known_ids,
    group_wxid
):
    if not candidate:
        return False

    candidate = candidate.strip()

    if candidate == group_wxid:
        return False

    if candidate in known_ids:
        return True

    # 历史成员可能已经不在 contact.db，
    # wxid 前缀仍可直接识别
    if candidate.startswith("wxid_"):
        return True

    return False


def sender_prefix(text, known_ids, group_wxid):
    """
    微信 4.x 群聊常见：
        wxid_xxxxx: 正文
    或：
        wxid_xxxxx:
        正文
    """

    if not text:
        return None, 0

    text = text.lstrip("\ufeff")

    m = re.match(
        r"^([^:\r\n]{1,160}):\s*",
        text
    )

    if not m:
        return None, 0

    candidate = m.group(1).strip()

    if valid_sender_candidate(
        candidate,
        known_ids,
        group_wxid
    ):
        return candidate, m.end()

    return None, 0


def xml_sender(text, known_ids, group_wxid):
    if not text:
        return None

    for pattern in FROM_PATTERNS:

        m = pattern.search(text)

        if not m:
            continue

        candidate = m.group(1).strip()

        if valid_sender_candidate(
            candidate,
            known_ids,
            group_wxid
        ):
            return candidate

    return None


def explicit_sender_from_row(
    row,
    known_ids,
    group_wxid
):
    from .message_parser import decode_payload

    """
    按可靠性：
    1. message_content 前缀
    2. XML fromusername
    3. compress/source/packed_info 中的 fromusername
    """

    fields = [
        "message_content",
        "compress_content",
        "source",
        "packed_info_data",
    ]

    decoded = {}

    for field in fields:
        decoded[field] = decode_payload(
            row.get(field)
        )

    # message_content 前缀优先
    wxid, _ = sender_prefix(
        decoded["message_content"],
        known_ids,
        group_wxid
    )

    if wxid:
        return wxid

    # 所有字段搜索 XML fromusername
    for field in fields:

        wxid = xml_sender(
            decoded[field],
            known_ids,
            group_wxid
        )

        if wxid:
            return wxid

    return None


def filehelper_self_ids(conn):
    table = (
        "Msg_"
        + md5_username("filehelper")
    )

    if not table_exists(
        conn,
        table
    ):
        return set()

    try:
        rows = conn.execute(
            f"""
            SELECT DISTINCT real_sender_id
            FROM {table}
            WHERE real_sender_id IS NOT NULL
            """
        ).fetchall()

    except Exception:
        return set()

    result = set()

    for row in rows:

        sid = normalize_sender_id(
            row[0]
        )

        if sid not in (
            "",
            "0",
            "None"
        ):
            result.add(sid)

    return result


def learn_shard_sender_map(
    rows,
    conn,
    known_ids,
    group_wxid,
    self_wxid
):
    candidates = defaultdict(Counter)

    # 从明确带 wxid 的消息学习
    for row in rows:

        sid = normalize_sender_id(
            row.get("real_sender_id")
        )

        if sid in (
            "",
            "0",
            "None"
        ):
            continue

        wxid = explicit_sender_from_row(
            row,
            known_ids,
            group_wxid
        )

        if wxid:
            candidates[sid][wxid] += 1

    sender_map = {}
    evidence = {}

    # 每个 sender_id 独立选择
    for sid, counter in candidates.items():

        ranked = counter.most_common()

        if not ranked:
            continue

        best_wxid, best_count = ranked[0]

        # 如果出现冲突，只有明显领先才采用
        if len(ranked) > 1:

            second_count = ranked[1][1]

            if best_count <= second_count:
                continue

        sender_map[sid] = best_wxid

        evidence[sid] = {
            "method": "content_wxid",
            "candidates": dict(counter)
        }

    # filehelper 只用于补本人
    self_ids = filehelper_self_ids(
        conn
    )

    for sid in self_ids:

        if sid in sender_map:
            # 明确群消息证据优先
            continue

        sender_map[sid] = self_wxid

        evidence[sid] = {
            "method": "filehelper",
            "candidates": {
                self_wxid: 1
            }
        }

    return sender_map, evidence
