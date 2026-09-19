"""The only adapter that constructs WeChatDB; upstream SQL reads stay read-only."""
import re

MESSAGE_FIELDS = ['local_id', 'local_type', 'real_sender_id', 'create_time',
                  'message_content', 'source', 'packed_info_data', 'compress_content', 'sort_seq']


def open_wechat(db_dir=None):
    from wechatauto import WeChatDB
    return WeChatDB(db_dir=str(db_dir) if db_dir else None)


def read_message_rows(conn, table, cursor=None, start=None, end=None):
    if not re.fullmatch(r'Msg_[a-fA-F0-9]{32}', table):
        raise ValueError('Invalid message table name')
    existing = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}
    if 'local_id' not in existing:
        raise ValueError('Message table lacks a stable local_id; checkpoint not advanced')
    parts = [f'"{f}"' if f in existing else f'NULL AS "{f}"' for f in MESSAGE_FIELDS]
    where, params = [], []
    mode = 'sort_seq' if 'sort_seq' in existing else 'local_id'
    if cursor:
        if cursor.cursor_mode != mode:
            raise ValueError('Message schema changed; perform an explicit historical backfill')
        if mode == 'sort_seq':
            where.append('(COALESCE(sort_seq,0) > ? OR (COALESCE(sort_seq,0) = ? AND local_id > ?))')
            params.extend([cursor.last_sort_seq, cursor.last_sort_seq, cursor.last_local_id])
        else:
            where.append('local_id > ?')
            params.append(cursor.last_local_id)
    if start is not None or end is not None:
        if 'create_time' not in existing:
            raise ValueError('Message table lacks create_time')
        stamp = '(CASE WHEN create_time > 10000000000 THEN create_time / 1000.0 ELSE create_time END)'
        for bound, op in [(start, '>='), (end, '<=')]:
            if bound is not None:
                where.append(f'{stamp} {op} ?')
                params.append(bound.timestamp())
    sql = f'SELECT {", ".join(parts)} FROM "{table}"'
    if where:
        sql += ' WHERE ' + ' AND '.join(where)
    sql += ' ORDER BY ' + ('COALESCE(sort_seq,0), ' if mode == 'sort_seq' else '') + 'local_id'
    cur = conn.execute(sql, params)
    columns = [c[0] for c in cur.description]
    return [dict(zip(columns, row)) for row in cur], mode
