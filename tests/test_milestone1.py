import asyncio
import importlib.util
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from internship_agent.domain.models import ResolvedSource
from internship_agent.pipeline.orchestration import SyncService
from internship_agent.storage.repositories import Repository
from internship_agent.wechat.common import format_time, md5_username
from internship_agent.wechat.group_collector import WeChatGroupCollector
from internship_agent.wechat.message_parser import clean_group_content, decode_payload


class FakeDB:
    def __init__(self, root):
        self.root = root
        self._db_files = []

    def _message_dbs(self):
        return ['message_0.db', 'message_1.db']

    def _open(self, rel):
        return sqlite3.connect(self.root / rel)

    def get_self_info(self):
        return {'username': 'wxid_self'}

    def get_groups(self):
        return [{'username': 'a@chatroom', 'name': '实习群 A'},
                {'username': 'b@chatroom', 'name': '实习群 B'}]

    def get_group_members(self, wxid):
        return [{'username': 'wxid_alice', 'nick_name': 'Alice'}]


@pytest.fixture
def db(tmp_path):
    db = FakeDB(tmp_path)
    for rel in db._message_dbs():
        with db._open(rel) as conn:
            for group in ['a@chatroom', 'b@chatroom']:
                conn.execute(f'CREATE TABLE Msg_{md5_username(group)} '
                             '(local_id INTEGER PRIMARY KEY, local_type INTEGER, '
                             'real_sender_id INTEGER, create_time INTEGER, '
                             'message_content BLOB, sort_seq INTEGER)')
    return db


def add(db, count, start=1, shard='message_0.db', group='a@chatroom', seq=None):
    with db._open(shard) as conn:
        conn.executemany(f'INSERT INTO Msg_{md5_username(group)} VALUES (?,?,?,?,?,?)',
                         [(i, 1, 7, 1700000000 + i, 'wxid_alice:\n实习招聘',
                           i if seq is None else seq) for i in range(start, start + count)])


def test_incremental_dedupe_and_history(db, tmp_path):
    add(db, 100)
    repo = Repository(tmp_path / 'data')
    service = SyncService(WeChatGroupCollector(db), repo)
    assert asyncio.run(service.sync(['实习群 A'])).inserted == 100
    add(db, 5, start=101)
    assert asyncio.run(service.sync(['实习群 A'])).inserted == 5
    assert asyncio.run(service.sync(['实习群 A'])).inserted == 0
    assert len(repo.raw_items()) == 105
    assert len(repo.raw_items(start=datetime.fromtimestamp(1700000001, timezone.utc),
                              end=datetime.fromtimestamp(1700000005, timezone.utc))) == 5


def test_shard_cursor_and_tied_sequence(db, tmp_path):
    add(db, 2, seq=100)
    add(db, 1, shard='message_1.db', seq=1)
    repo = Repository(tmp_path / 'data')
    service = SyncService(WeChatGroupCollector(db), repo)
    assert asyncio.run(service.sync(['实习群'])).inserted == 3
    add(db, 1, start=3, seq=100)
    add(db, 1, start=2, shard='message_1.db', seq=2)
    assert asyncio.run(service.sync(['实习群'])).inserted == 2


def test_legacy_parsing_equivalence():
    spec = importlib.util.spec_from_file_location('legacy_reference',
        Path(__file__).parents[1] / 'legacy/export_wechat_group_v1.py')
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    import zstandard
    payloads = [None, '你好', b'hello', zstandard.ZstdCompressor().compress('你好'.encode())]
    for payload in payloads:
        assert decode_payload(payload) == old.decode_payload(payload)
    for stamp in [None, 1700000000, 1700000000000, 'invalid']:
        assert format_time(stamp) == old.format_time(stamp)
    for kind in [1, 3, 34, 43, 47, 49, 10000, old.RED_PACKET_TYPE, 999]:
        row = {'local_type': kind, 'message_content': 'wxid_alice:\n实习招聘'}
        assert clean_group_content(row, {'wxid_alice'}, 'a@chatroom') == old.clean_group_content(
            row, {'wxid_alice'}, 'a@chatroom')


def test_failed_shard_does_not_advance_checkpoint(db, tmp_path):
    add(db, 1)
    repo = Repository(tmp_path / 'data')
    service = SyncService(WeChatGroupCollector(db), repo)
    asyncio.run(service.sync(['实习群 A']))
    source = repo.cached_sources('实习群 A')[0]
    before = repo.checkpoint(source.id)
    add(db, 1, start=2)
    original = db._open
    def broken(rel):
        if rel == 'message_1.db':
            raise RuntimeError('fixture failure')
        return original(rel)
    db._open = broken
    report = asyncio.run(service.sync(['实习群 A']))
    assert report.errors
    assert repo.checkpoint(source.id) == before
    assert len(repo.raw_items()) == 1


def test_sender_cache_and_three_fields(db, tmp_path):
    add(db, 1)
    repo = Repository(tmp_path / 'data')
    service = SyncService(WeChatGroupCollector(db), repo)
    asyncio.run(service.sync(['实习群 A']))
    add(db, 1, start=2)
    with db._open('message_0.db') as conn:
        conn.execute(f'UPDATE Msg_{md5_username("a@chatroom")} SET message_content=? WHERE local_id=2',
                     ('无发送者前缀的后续消息',))
    asyncio.run(service.sync(['实习群 A']))
    item = repo.raw_items()[-1]
    assert item.speaker == 'Alice'
    assert item.legacy_record() == {'time': format_time(1700000002),
                                  'speaker': 'Alice', 'content': '无发送者前缀的后续消息'}


def test_transaction_rollback(db, tmp_path):
    add(db, 1)
    repo = Repository(tmp_path / 'data')
    collector = WeChatGroupCollector(db)
    source = asyncio.run(collector.resolve_sources(['实习群 A']))[0]
    batch = asyncio.run(collector.collect_batch(source, None))
    with repo.connect() as conn:
        conn.execute("CREATE TRIGGER reject_checkpoint BEFORE INSERT ON source_checkpoints "
                     "BEGIN SELECT RAISE(ABORT, 'fixture'); END")
    with pytest.raises(sqlite3.IntegrityError):
        repo.commit_batch(batch)
    assert repo.raw_items() == []
    assert repo.checkpoint(source.id) is None


def test_backfill_preserves_checkpoint_and_cached_wxid(db, tmp_path):
    add(db, 10)
    repo = Repository(tmp_path / 'data')
    service = SyncService(WeChatGroupCollector(db), repo)
    assert asyncio.run(service.sync(['实习群 A'], start=datetime.fromtimestamp(
        1700000006, timezone.utc))).inserted == 5
    source = repo.cached_sources('实习群 A')[0]
    checkpoint = repo.checkpoint(source.id)
    db.get_groups = lambda: []  # A renamed/unlisted group still resolves via its cached wxid.
    assert asyncio.run(service.sync(['实习群 A'], backfill=True,
        start=datetime.fromtimestamp(1700000001, timezone.utc),
        end=datetime.fromtimestamp(1700000005, timezone.utc))).inserted == 5
    assert repo.checkpoint(source.id) == checkpoint
    assert asyncio.run(service.sync(['实习群 A'])).inserted == 0
    assert len(repo.raw_items()) == 10


def test_config_precedence_and_no_write(tmp_path):
    from internship_agent.config.loader import load_config
    path = tmp_path / 'config.json'
    text = '{"sources":{"groups":{"presets":["A"]}},"paths":{"data_dir":"custom"}}'
    path.write_text(text)
    config = load_config(path, {'sources': {'groups': {'presets': ['B']}}})
    assert config.sources.groups.presets == ['B']
    assert config.paths.data_dir == tmp_path / 'custom'
    assert config.app.timezone == 'Asia/Shanghai'
    assert path.read_text() == text


def test_missing_sort_sequence_and_filehelper_self(db, tmp_path):
    table = 'Msg_' + md5_username('a@chatroom')
    with db._open('message_0.db') as conn:
        conn.execute(f'DROP TABLE {table}')
        conn.execute(f'CREATE TABLE {table} (local_id INTEGER PRIMARY KEY, local_type INTEGER, '
                     'real_sender_id INTEGER, create_time INTEGER, message_content TEXT)')
        conn.execute(f'INSERT INTO {table} VALUES(1,1,8,1700000001,"本人消息")')
        helper = 'Msg_' + md5_username('filehelper')
        conn.execute(f'CREATE TABLE {helper}(real_sender_id INTEGER)')
        conn.execute(f'INSERT INTO {helper} VALUES(8)')
    repo = Repository(tmp_path / 'data')
    service = SyncService(WeChatGroupCollector(db), repo)
    assert asyncio.run(service.sync(['实习群 A'])).inserted == 1
    assert repo.raw_items()[0].speaker == '我'
    with db._open('message_0.db') as conn:
        conn.execute(f'INSERT INTO {table} VALUES(2,10000,NULL,1700000002,"")')
    assert asyncio.run(service.sync(['实习群 A'])).inserted == 1
    assert repo.raw_items()[-1].speaker == '系统'


def test_source_failure_isolation(db, tmp_path):
    add(db, 1, group='b@chatroom')
    class PartiallyFailingCollector(WeChatGroupCollector):
        async def collect_batch(self, source, *args, **kwargs):
            if source.external_id == 'a@chatroom':
                raise RuntimeError('sensitive exception details')
            return await super().collect_batch(source, *args, **kwargs)
    repo = Repository(tmp_path / 'data')
    report = asyncio.run(SyncService(PartiallyFailingCollector(db), repo).sync(['实习群']))
    assert len(report.errors) == 1
    assert report.inserted == 1
    assert 'sensitive' not in report.model_dump_json()


def test_full_legacy_export_matches_collector(db, tmp_path, monkeypatch):
    import json
    from internship_agent.storage.json_export import export_jsonl
    spec = importlib.util.spec_from_file_location('legacy_full',
        Path(__file__).parents[1] / 'legacy/export_wechat_group_v1.py')
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    add(db, 3)
    add(db, 2, start=4, shard='message_1.db')
    with db._open('message_0.db') as conn:
        table = 'Msg_' + md5_username('a@chatroom')
        conn.execute(f'UPDATE {table} SET message_content="无前缀消息" WHERE local_id=2')
        conn.execute(f'UPDATE {table} SET local_type=49, message_content=? WHERE local_id=3',
                     ('<appmsg><title><![CDATA[实习岗位]]></title><des>招聘详情</des></appmsg>',))
    monkeypatch.setattr(old, 'WeChatDB', lambda: db)
    monkeypatch.setattr(old, 'OUTPUT_DIR', tmp_path / 'legacy')
    monkeypatch.setattr('builtins.input', lambda _: '实习群 A')
    old.main()
    reference = json.loads(next((tmp_path / 'legacy').glob('*_clean.json')).read_text(encoding='utf-8'))['messages']
    repo = Repository(tmp_path / 'data')
    asyncio.run(SyncService(WeChatGroupCollector(db), repo).sync(['实习群 A']))
    export = tmp_path / 'new.jsonl'
    export_jsonl(repo, export, legacy=True)
    assert [json.loads(line) for line in export.read_text(encoding='utf-8').splitlines()] == reference
