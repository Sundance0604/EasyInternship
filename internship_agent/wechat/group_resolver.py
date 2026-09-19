"""Extracted from the verified v1 exporter; legacy semantics preserved."""
import os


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
