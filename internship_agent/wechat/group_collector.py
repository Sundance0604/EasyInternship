"""Multi-group collector, preserving the v1 sender and text rules."""
from collections import Counter, defaultdict
from datetime import datetime, timezone

from internship_agent.domain.models import (
    CollectionBatch, RawSourceItem, ResolvedSource, ShardCheckpoint,
    SourceCheckpoint, now, stable_id,
)
from .common import format_time, md5_username, normalize_sender_id, table_exists
from .db import read_message_rows
from .group_resolver import find_groups, load_contact_names
from .message_parser import clean_group_content, get_base_type
from .message_parser import decode_payload, extract_xml_text
from .sender_resolver import explicit_sender_from_row, filehelper_self_ids


class WeChatGroupCollector:
    def __init__(self, db):
        self.db = db

    async def resolve_sources(self, names):
        sources = {}
        for name in names:
            for group in find_groups(self.db, name):
                source = ResolvedSource(source_name=group['name'], external_id=group['username'])
                sources[source.id] = source
        return list(sources.values())

    async def collect(self, source, checkpoint):
        return (await self.collect_batch(source, checkpoint)).items

    async def collect_batch(self, source, checkpoint, start=None, end=None):
        if source.source_type not in ('wechat_group', 'wechat_private'):
            raise ValueError('WeChatGroupCollector only accepts groups')
        for bound in (start, end):
            if bound is not None and (bound.tzinfo is None or bound.utcoffset() is None):
                raise ValueError('Collection boundaries must be timezone-aware')
        if start and end and start > end:
            raise ValueError('Start must not exceed end')
        if checkpoint and checkpoint.source_id != source.id:
            raise ValueError('Checkpoint belongs to a different source')
        checkpoint = checkpoint.model_copy(deep=True) if checkpoint else SourceCheckpoint(source_id=source.id)
        self_id = self.db.get_self_info().get('username') or ''
        names = load_contact_names(self.db)
        names[self_id] = '我'
        try:
            for member in self.db.get_group_members(source.external_id):
                wxid = member.get('username')
                if wxid:
                    names[wxid] = member.get('remark') or member.get('nick_name') or wxid
        except Exception:
            pass  # Same optional enrichment fallback as v1.
        known = set(names)
        table = 'Msg_' + md5_username(source.external_id)
        items = []
        for rel in self.db._message_dbs():
            shard = str(rel)  # Full relative path, not basename: shard names can collide.
            conn = self.db._open(rel)
            try:
                if not table_exists(conn, table):
                    continue
                previous = checkpoint.shards.get(shard)
                # Learn historic sender evidence once; subsequent runs use persisted votes.
                if previous is None:
                    evidence_rows, mode = read_message_rows(conn, table)
                    rows = evidence_rows if start is None and end is None else read_message_rows(
                        conn, table, start=start, end=end)[0]
                else:
                    rows, mode = read_message_rows(conn, table, previous)
                    evidence_rows = rows
                votes = defaultdict(Counter)
                if previous:
                    for sid, counts in previous.sender_votes.items():
                        votes[sid].update(counts)
                for row in evidence_rows:
                    sid = normalize_sender_id(row.get('real_sender_id'))
                    if sid in ('', '0', 'None'):
                        continue
                    wxid = explicit_sender_from_row(row, known, source.external_id)
                    if wxid:
                        votes[sid][wxid] += 1
                sender_map = {}
                for sid, counts in votes.items():
                    ranked = counts.most_common()
                    if len(ranked) == 1 or ranked[0][1] > ranked[1][1]:
                        sender_map[sid] = ranked[0][0]
                for sid in filehelper_self_ids(conn):
                    sender_map.setdefault(sid, self_id)
                for row in rows:
                    sid = normalize_sender_id(row.get('real_sender_id'))
                    sender = explicit_sender_from_row(row, known, source.external_id) or sender_map.get(sid)
                    if not sender and get_base_type(row.get('local_type')) == 10000:
                        speaker = '系统'
                    elif sender:
                        speaker = '我' if sender == self_id else names.get(sender, sender)
                    else:
                        speaker = f'未识别成员#{sid}'
                    ts = float(row['create_time'])
                    if ts > 10_000_000_000:
                        ts /= 1000
                    card = decode_payload(row.get('message_content')) or decode_payload(row.get('compress_content')) or ''
                    url = extract_xml_text(card, 'url') if get_base_type(row.get('local_type')) == 49 else None
                    items.append(RawSourceItem(
                        id=stable_id(source.source_type, source.external_id, shard, row['local_id']),
                        source_type=source.source_type, source_id=source.id, source_name=source.source_name,
                        published_at=datetime.fromtimestamp(ts, timezone.utc), speaker=speaker,
                        content=clean_group_content(row, known, source.external_id), raw_type=row.get('local_type'),
                        url=url or None, title=extract_xml_text(card, 'title') if url else None,
                        metadata={'legacy_time': format_time(row['create_time']), 'shard': shard,
                                  'sort_seq': row.get('sort_seq') or 0, 'local_id': row['local_id'],
                                  'sender_id': sid, 'sender_wxid': sender or ''}))
                if rows:
                    last = rows[-1]
                    checkpoint.shards[shard] = ShardCheckpoint(
                        last_sort_seq=last.get('sort_seq') or 0, last_local_id=last['local_id'],
                        cursor_mode=mode, sender_votes={sid: dict(counts) for sid, counts in votes.items()})
                # An empty bounded first read must not create a cursor beyond unseen history.
            finally:
                conn.close()
        checkpoint.last_collected_at = now()
        items.sort(key=lambda item: (item.metadata['sort_seq'], item.metadata['local_id']))
        return CollectionBatch(source=source, items=items, checkpoint=checkpoint)
