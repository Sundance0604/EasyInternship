from wechatauto import WeChatDB
from pathlib import Path
from datetime import datetime
from collections import Counter, defaultdict
import hashlib
import json
import os
import re
import sys


# ============================================================
# 配置
# ============================================================

OUTPUT_DIR = Path(r"D:\download")

RED_PACKET_TYPE = 0x7D100000031

TYPE_LABELS = {
    1: "文本",
    3: "图片",
    34: "语音",
    43: "视频",
    47: "动画表情",
    48: "位置",
    49: "文件/链接/卡片",
    50: "音视频通话",
    10000: "系统消息",
    11000: "动画表情",
}


# ============================================================
# 基础工具
# ============================================================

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


# ============================================================
# 消息类型
# ============================================================

def get_base_type(local_type):
    if local_type == RED_PACKET_TYPE:
        return RED_PACKET_TYPE

    if local_type in TYPE_LABELS:
        return local_type

    if isinstance(local_type, int):
        low32 = local_type & 0xFFFFFFFF

        if low32 in TYPE_LABELS:
            return low32

        low8 = low32 & 0xFF

        if low8 in TYPE_LABELS:
            return low8

    return local_type


def type_label(local_type):
    if local_type == RED_PACKET_TYPE:
        return "红包"

    base = get_base_type(local_type)

    return TYPE_LABELS.get(
        base,
        f"类型{local_type}"
    )


# ============================================================
# ZSTD / bytes 解析
# ============================================================

def decode_payload(value):
    if value is None:
        return ""

    if isinstance(value, str):
        return value

    if not isinstance(value, bytes):
        return str(value)

    # 普通 UTF-8
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError:
        pass

    # 微信 4.x 很多 XML 使用 ZSTD
    magic = b"\x28\xb5\x2f\xfd"
    pos = value.find(magic)

    if pos >= 0:
        try:
            import zstandard as zstd

            dctx = zstd.ZstdDecompressor()

            result = dctx.decompress(
                value[pos:],
                max_output_size=5_000_000
            )

            return result.decode(
                "utf-8",
                errors="ignore"
            )

        except Exception:
            pass

    return ""


# ============================================================
# 联系人昵称
# ============================================================

def load_contact_names(db):
    """
    wxid -> 本机显示名（优先备注）
    """

    mapping = {}

    for rel, path, _ in db._db_files:

        if os.path.basename(path) != "contact.db":
            continue

        conn = db._open(rel)

        try:
            rows = conn.execute(
                """
                SELECT username, nick_name, remark
                FROM contact
                """
            ).fetchall()

        finally:
            conn.close()

        for row in rows:

            username = row[0]
            nick = row[1]
            remark = row[2]

            if username:
                mapping[username] = (
                    remark
                    or nick
                    or username
                )

        break

    return mapping


# ============================================================
# 群搜索
# ============================================================

def find_groups(db, keyword):
    groups = []

    try:
        all_groups = db.get_groups()
    except Exception:
        all_groups = []

    keyword_lower = keyword.lower()

    for g in all_groups:

        username = g.get("username", "")
        name = g.get("name", "") or username

        if (
            keyword_lower in name.lower()
            or keyword_lower in username.lower()
        ):
            groups.append({
                "username": username,
                "name": name,
                "member_count": g.get(
                    "member_count"
                )
            })

    # fallback：
    # 有历史消息但当前群信息不完整时尝试 contact
    if not groups:

        try:
            hits = db.search_contact(keyword)

            for h in hits:

                username = h.get(
                    "username",
                    ""
                )

                if not username.endswith(
                    "@chatroom"
                ):
                    continue

                name = (
                    h.get("remark")
                    or h.get("nick_name")
                    or username
                )

                groups.append({
                    "username": username,
                    "name": name,
                    "member_count": None
                })

        except Exception:
            pass

    # 去重
    result = {}

    for g in groups:
        result[g["username"]] = g

    return list(result.values())


# ============================================================
# 读取 message 表
# ============================================================

MESSAGE_FIELDS = [
    "local_id",
    "local_type",
    "real_sender_id",
    "create_time",
    "message_content",
    "source",
    "packed_info_data",
    "compress_content",
    "sort_seq",
]


def read_message_rows(conn, table):
    """
    不同微信小版本的列可能略有差异，
    不存在的列自动补 NULL。
    """

    info = conn.execute(
        f"PRAGMA table_info({table})"
    ).fetchall()

    existing = {
        row[1]
        for row in info
    }

    select_parts = []

    for field in MESSAGE_FIELDS:

        if field in existing:
            select_parts.append(field)
        else:
            select_parts.append(
                f"NULL AS {field}"
            )

    sql = (
        "SELECT "
        + ", ".join(select_parts)
        + f" FROM {table}"
        + " ORDER BY sort_seq ASC, local_id ASC"
    )

    cur = conn.execute(sql)

    columns = [
        x[0]
        for x in cur.description
    ]

    result = []

    for row in cur.fetchall():

        result.append(
            dict(zip(columns, row))
        )

    return result


# ============================================================
# 从群消息中直接寻找 wxid
# ============================================================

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


# ============================================================
# 同一 shard 中利用 filehelper 识别本人 sender_id
# ============================================================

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


# ============================================================
# 每个数据库分片独立学习 sender_id -> wxid
# ============================================================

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


# ============================================================
# XML / 卡片摘要
# ============================================================

def extract_xml_text(text, tag):
    if not text:
        return ""

    patterns = [
        rf"<{tag}>"
        rf"<!\[CDATA\[(.*?)\]\]>"
        rf"</{tag}>",

        rf"<{tag}>(.*?)</{tag}>",
    ]

    for p in patterns:

        m = re.search(
            p,
            text,
            re.I | re.S
        )

        if m:

            value = re.sub(
                r"<[^>]+>",
                "",
                m.group(1)
            )

            return " ".join(
                value.split()
            ).strip()

    return ""


def summarize_system(text):
    if not text:
        return "[系统消息]"

    content = extract_xml_text(
        text,
        "content"
    )

    if content:
        return f"[系统消息] {content}"

    return "[系统消息]"


def summarize_card(text):
    if not text:
        return "[文件/链接/卡片]"

    title = extract_xml_text(
        text,
        "title"
    )

    des = extract_xml_text(
        text,
        "des"
    )

    if title and des:
        return (
            f"[卡片] {title} - {des}"
        )

    if title:
        return f"[卡片] {title}"

    if des:
        return f"[卡片] {des}"

    return "[文件/链接/卡片]"


def summarize_red_packet(text):
    des = extract_xml_text(
        text,
        "des"
    )

    if des:
        return f"[红包] {des}"

    title = extract_xml_text(
        text,
        "sendertitle"
    )

    if title:
        return f"[红包] {title}"

    return "[红包]"


# ============================================================
# 消息正文清理
# ============================================================

def clean_group_content(
    row,
    known_ids,
    group_wxid
):
    local_type = row.get(
        "local_type"
    )

    base_type = get_base_type(
        local_type
    )

    raw = decode_payload(
        row.get("message_content")
    )

    compress = decode_payload(
        row.get("compress_content")
    )

    # 优先使用 message_content
    text = raw or compress or ""

    # 去掉 wxid 前缀
    _, cut = sender_prefix(
        text,
        known_ids,
        group_wxid
    )

    if cut:
        text = text.lstrip(
            "\ufeff"
        )[cut:].strip()

    # 文本
    if base_type == 1:

        if text:
            return text

        return "[文本]"

    # 媒体
    if base_type == 3:
        return "[图片]"

    if base_type == 34:
        return "[语音]"

    if base_type == 43:
        return "[视频]"

    if base_type in (
        47,
        11000
    ):
        return "[动画表情]"

    if base_type == 48:
        return "[位置]"

    if base_type == 50:
        return "[音视频通话]"

    if base_type == 10000:
        return summarize_system(
            text
        )

    if local_type == RED_PACKET_TYPE:
        return summarize_red_packet(
            text or compress
        )

    if base_type == 49:
        return summarize_card(
            text or compress
        )

    # 未知类型：短文本可以保留
    if (
        text
        and len(text) < 500
        and not text.lstrip().startswith("<")
    ):
        return text

    return f"[{type_label(local_type)}]"


# ============================================================
# 主程序
# ============================================================

def main():

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    print("=" * 70)
    print("微信群完整聊天记录导出工具 v1")
    print("三字段 JSON：time / speaker / content")
    print("逐 message_*.db 分片识别群成员")
    print("=" * 70)

    # --------------------------------------------------------
    # 初始化
    # --------------------------------------------------------

    print(
        "\n正在连接微信数据库……"
    )

    try:
        db = WeChatDB()

    except Exception as e:

        print(
            "\nWeChatDB 初始化失败："
        )

        print(e)

        sys.exit(1)

    self_info = db.get_self_info()

    self_wxid = (
        self_info.get("username")
        or ""
    )

    self_name = (
        self_info.get("remark")
        or self_info.get("nick_name")
        or "我"
    )

    print(
        f"\n当前微信：{self_name}"
    )

    print(
        f"微信 ID：{self_wxid}"
    )

    # --------------------------------------------------------
    # 搜索群
    # --------------------------------------------------------

    keyword = input(
        "\n请输入群名关键词："
    ).strip()

    if not keyword:

        print("没有输入群名。")
        return

    matches = find_groups(
        db,
        keyword
    )

    if not matches:

        print(
            "\n没有找到匹配的群。"
        )

        return

    print("\n搜索结果：")

    for i, group in enumerate(
        matches,
        start=1
    ):

        members = group.get(
            "member_count"
        )

        member_text = (
            f"{members} 人"
            if members is not None
            else "成员数未知"
        )

        print(
            f"[{i}] "
            f"{group['name']}"
            f" | {member_text}"
            f" | {group['username']}"
        )

    if len(matches) == 1:

        group = matches[0]

        print(
            "\n只有一个结果，已自动选择。"
        )

    else:

        while True:

            try:
                choice = int(
                    input(
                        "\n请选择群编号："
                    )
                )

                if (
                    1
                    <= choice
                    <= len(matches)
                ):

                    group = matches[
                        choice - 1
                    ]

                    break

            except ValueError:
                pass

            print(
                "输入无效，请重新输入。"
            )

    group_wxid = group[
        "username"
    ]

    group_name = group[
        "name"
    ]

    print(
        "\n"
        + "=" * 70
    )

    print(
        f"正在导出群：{group_name}"
    )

    print(
        f"群 ID：{group_wxid}"
    )

    print(
        "=" * 70
    )

    # --------------------------------------------------------
    # 名称表
    # --------------------------------------------------------

    name_map = load_contact_names(
        db
    )

    name_map[self_wxid] = "我"

    # 当前群成员补强
    try:

        members = db.get_group_members(
            group_wxid
        )

        for member in members:

            wxid = member.get(
                "username"
            )

            if not wxid:
                continue

            name = (
                member.get("remark")
                or member.get("nick_name")
                or wxid
            )

            name_map[wxid] = name

    except Exception:
        members = []

    known_ids = set(
        name_map.keys()
    )

    known_ids.add(
        self_wxid
    )

    # --------------------------------------------------------
    # 找群消息表
    # --------------------------------------------------------

    target_table = (
        "Msg_"
        + md5_username(
            group_wxid
        )
    )

    all_messages = []

    mapping_report = []

    shard_count = 0

    # --------------------------------------------------------
    # 逐 message shard
    # --------------------------------------------------------

    for rel in db._message_dbs():

        conn = None

        try:

            conn = db._open(rel)

            if not table_exists(
                conn,
                target_table
            ):
                continue

            rows = read_message_rows(
                conn,
                target_table
            )

            if not rows:
                continue

            shard_count += 1

            shard_name = Path(
                rel
            ).name

            print(
                f"\n[{shard_name}]"
            )

            print(
                f"  消息数：{len(rows):,}"
            )

            # ----------------------------------------------
            # 本 shard 独立学习 sender map
            # ----------------------------------------------

            sender_map, evidence = (
                learn_shard_sender_map(
                    rows,
                    conn,
                    known_ids,
                    group_wxid,
                    self_wxid
                )
            )

            sender_counts = Counter(
                normalize_sender_id(
                    r.get(
                        "real_sender_id"
                    )
                )
                for r in rows
            )

            resolved = 0
            unresolved = 0

            shard_messages = []

            for row in rows:

                sid = normalize_sender_id(
                    row.get(
                        "real_sender_id"
                    )
                )

                # 每条消息仍然优先直接解析 wxid
                explicit_wxid = (
                    explicit_sender_from_row(
                        row,
                        known_ids,
                        group_wxid
                    )
                )

                sender_wxid = (
                    explicit_wxid
                    or sender_map.get(sid)
                )

                base_type = get_base_type(
                    row.get(
                        "local_type"
                    )
                )

                # 系统消息
                if (
                    not sender_wxid
                    and base_type == 10000
                ):

                    speaker = "系统"

                    resolved += 1

                elif sender_wxid:

                    if sender_wxid == self_wxid:

                        speaker = "我"

                    else:

                        speaker = name_map.get(
                            sender_wxid,
                            sender_wxid
                        )

                    resolved += 1

                else:

                    speaker = (
                        f"未识别成员#{sid}"
                    )

                    unresolved += 1

                content = clean_group_content(
                    row,
                    known_ids,
                    group_wxid
                )

                shard_messages.append({
                    "_sort_seq": (
                        row.get(
                            "sort_seq"
                        )
                        or 0
                    ),
                    "_local_id": (
                        row.get(
                            "local_id"
                        )
                        or 0
                    ),
                    "_shard": shard_name,
                    "_sender_id": sid,
                    "_sender_wxid": (
                        sender_wxid
                        or ""
                    ),
                    "time": format_time(
                        row.get(
                            "create_time"
                        )
                    ),
                    "speaker": speaker,
                    "content": content,
                })

            all_messages.extend(
                shard_messages
            )

            print(
                f"  已识别：{resolved:,}"
            )

            print(
                f"  未识别：{unresolved:,}"
            )

            print(
                "  sender 映射："
            )

            for sid, wxid in sorted(
                sender_map.items(),
                key=lambda x: x[0]
            ):

                name = (
                    "我"
                    if wxid == self_wxid
                    else name_map.get(
                        wxid,
                        wxid
                    )
                )

                print(
                    f"    {sid}"
                    f" -> {name}"
                    f" ({wxid})"
                )

            mapping_report.append({
                "shard": shard_name,
                "message_count": len(
                    rows
                ),
                "sender_counts": dict(
                    sender_counts
                ),
                "sender_map": {
                    sid: {
                        "wxid": wxid,
                        "name": (
                            "我"
                            if wxid == self_wxid
                            else name_map.get(
                                wxid,
                                wxid
                            )
                        ),
                        "evidence": evidence.get(
                            sid
                        ),
                    }
                    for sid, wxid
                    in sender_map.items()
                },
                "resolved": resolved,
                "unresolved": unresolved,
            })

        except Exception as e:

            print(
                f"\n读取 {rel} 失败："
            )

            print(e)

        finally:

            if conn is not None:

                try:
                    conn.close()
                except Exception:
                    pass

    if not all_messages:

        print(
            "\n没有找到该群的本地聊天记录。"
        )

        return

    # --------------------------------------------------------
    # 时间排序
    # --------------------------------------------------------

    all_messages.sort(
        key=lambda m: (
            m["_sort_seq"],
            m["_local_id"]
        )
    )

    # --------------------------------------------------------
    # 检查总数
    # --------------------------------------------------------

    expected_count = None

    try:

        chats = db.list_message_chats()

        chat_info = next(
            (
                x
                for x in chats
                if x.get("username")
                == group_wxid
            ),
            None
        )

        if chat_info:

            expected_count = (
                chat_info.get(
                    "message_count"
                )
            )

    except Exception:
        pass

    actual_count = len(
        all_messages
    )

    # --------------------------------------------------------
    # 三字段 clean JSON
    # --------------------------------------------------------

    clean_messages = [
        {
            "time": m["time"],
            "speaker": m["speaker"],
            "content": m["content"],
        }
        for m in all_messages
    ]

    # --------------------------------------------------------
    # 统计
    # --------------------------------------------------------

    speaker_stats = Counter(
        m["speaker"]
        for m in clean_messages
    )

    unresolved_count = sum(
        count
        for speaker, count
        in speaker_stats.items()
        if speaker.startswith(
            "未识别成员#"
        )
    )

    # --------------------------------------------------------
    # 文件名
    # --------------------------------------------------------

    safe_group = safe_filename(
        group_name
    )

    clean_path = (
        OUTPUT_DIR
        / (
            f"微信群聊天记录_"
            f"{safe_group}_clean.json"
        )
    )

    md_path = (
        OUTPUT_DIR
        / (
            f"微信群聊天记录_"
            f"{safe_group}.md"
        )
    )

    stats_path = (
        OUTPUT_DIR
        / (
            f"微信群聊天记录_"
            f"{safe_group}_stats.json"
        )
    )

    mapping_path = (
        OUTPUT_DIR
        / (
            f"微信群聊天记录_"
            f"{safe_group}_sender_mapping.json"
        )
    )

    # --------------------------------------------------------
    # 写 clean JSON
    # --------------------------------------------------------

    with open(
        clean_path,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            {
                "messages": clean_messages
            },
            f,
            ensure_ascii=False,
            indent=2
        )

    # --------------------------------------------------------
    # 写统计
    # --------------------------------------------------------

    stats = [
        {
            "speaker": speaker,
            "message_count": count,
        }
        for speaker, count
        in speaker_stats.most_common()
    ]

    with open(
        stats_path,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            {
                "group": group_name,
                "group_id": group_wxid,
                "total_messages": actual_count,
                "speakers": stats,
            },
            f,
            ensure_ascii=False,
            indent=2
        )

    # --------------------------------------------------------
    # 写 sender mapping 报告
    # --------------------------------------------------------

    with open(
        mapping_path,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            mapping_report,
            f,
            ensure_ascii=False,
            indent=2
        )

    # --------------------------------------------------------
    # Markdown
    # --------------------------------------------------------

    with open(
        md_path,
        "w",
        encoding="utf-8-sig"
    ) as f:

        f.write(
            f"# 微信群聊天记录："
            f"{group_name}\n\n"
        )

        f.write(
            f"- 总消息："
            f"{actual_count:,}\n"
        )

        f.write(
            f"- 识别出的发言者："
            f"{len(speaker_stats)}\n"
        )

        if unresolved_count:

            f.write(
                f"- 未识别发送者消息："
                f"{unresolved_count:,}\n"
            )

        f.write("\n---\n\n")

        previous_date = None

        for m in clean_messages:

            time_text = m["time"]

            date_text = (
                time_text[:10]
                if len(time_text) >= 10
                else ""
            )

            if (
                date_text
                and date_text
                != previous_date
            ):

                f.write(
                    f"\n## "
                    f"{date_text}\n\n"
                )

                previous_date = (
                    date_text
                )

            f.write(
                f"**{time_text}"
                f" · {m['speaker']}**"
                f"\n\n"
            )

            f.write(
                m["content"]
            )

            f.write(
                "\n\n"
            )

    # --------------------------------------------------------
    # 结果
    # --------------------------------------------------------

    print(
        "\n"
        + "=" * 70
    )

    print(
        "导出完成"
    )

    print(
        "=" * 70
    )

    print(
        f"\n消息分片："
        f"{shard_count}"
    )

    print(
        f"实际读取："
        f"{actual_count:,}"
    )

    if expected_count is not None:

        print(
            f"数据库统计："
            f"{expected_count:,}"
        )

        if (
            actual_count
            == expected_count
        ):

            print(
                "✓ 消息总数完全一致"
            )

        else:

            print(
                "⚠ 消息总数不一致"
            )

    print(
        f"\n未识别发送者："
        f"{unresolved_count:,}"
    )

    print(
        "\n发言人数统计（前 20）："
    )

    for speaker, count in (
        speaker_stats.most_common(20)
    ):

        print(
            f"  {speaker}: "
            f"{count:,}"
        )

    print(
        "\n三字段 JSON："
    )

    print(clean_path)

    print(
        "\nMarkdown："
    )

    print(md_path)

    print(
        "\n成员发言统计："
    )

    print(stats_path)

    print(
        "\nSender 映射报告："
    )

    print(mapping_path)

    if unresolved_count:

        print(
            "\n注意：存在未识别成员。"
        )

        print(
            "不要手工把他们随便归到某个人；"
            "把 sender_mapping.json 的结果给我，"
            "我们可以继续补齐。"
        )


if __name__ == "__main__":
    main()