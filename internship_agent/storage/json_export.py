"""Rebuild exports from SQLite so retries never append duplicate records."""
import json
import os
import tempfile
from pathlib import Path


def export_jsonl(repository, output, *, legacy=False, source_id=None, start=None, end=None):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    items = repository.raw_items(source_id, start, end)
    items.sort(key=lambda item: (item.metadata.get('sort_seq', 0), item.metadata.get('local_id', 0),
                                item.metadata.get('shard', '')))
    fd, temp = tempfile.mkstemp(dir=output.parent, suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            for item in items:
                record = item.legacy_record() if legacy else {**item.model_dump(mode='json'), **item.legacy_record()}
                stream.write(json.dumps(record, ensure_ascii=False) + '\n')
        os.replace(temp, output)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return len(items)
