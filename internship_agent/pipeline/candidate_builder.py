"""Local heuristic gate and conservative merging of adjacent fragments."""
import re
from internship_agent.domain.jobs import JobCandidate
from internship_agent.domain.models import stable_id

KEYWORDS = re.compile(r'招聘|实习|岗位|简历|投递|内推|招募|校招|intern(?:ship)?|hiring|\bJD\b', re.I)
EMAIL = re.compile(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}')
CONTINUATION = re.compile(r'要求|职责|邮箱|投递|地点|工作|简历|待遇|公司介绍|专业|每周|到岗|任职|负责|base|@', re.I)


def is_candidate(text):
    return bool(KEYWORDS.search(text) or EMAIL.search(text))


def build_candidates(items, broad=False):
    groups = {}
    result = []
    for item in sorted(items, key=lambda r: (r.source_id, r.published_at, r.id)):
        if item.source_type=='wechat_official_account':
            if item.metadata.get('fetch_status') in ('ok','manual_required','image_required') and item.content.strip():
                text=f"标题：{item.title or ''}\n链接：{item.url or ''}\n正文：\n{item.content}"
                result.append(JobCandidate(id=stable_id('article-candidate',item.id,text),source_item_ids=[item.id],
                    source_type=item.source_type,source_id=item.source_id,source_name=item.source_name,
                    published_at=item.published_at,raw_text=text,source_url=item.url,source_status=item.metadata.get('fetch_status')))
            continue
        sender = item.metadata.get('sender_wxid') or item.speaker or item.id
        groups.setdefault((item.source_id, sender), []).append(item)
    for source_items in groups.values():
        chunks = []
        for item in source_items:
            previous = chunks[-1][-1] if chunks else None
            sender = item.metadata.get('sender_wxid') or item.speaker
            prev_sender = (previous.metadata.get('sender_wxid') or previous.speaker) if previous else None
            related = broad or is_candidate(item.content) or CONTINUATION.search(item.content)
            if (previous and sender and sender == prev_sender and not sender.startswith('未识别')
                    and 0 <= (item.published_at - chunks[-1][0].published_at).total_seconds() <= 120
                    and related and (broad or any(is_candidate(r.content) for r in chunks[-1]))
                    and sum(len(r.content) for r in chunks[-1]) + len(item.content) < 24000):
                chunks[-1].append(item)
            else:
                chunks.append([item])
        for chunk in chunks:
            text = '\n\n'.join(r.content for r in chunk)
            if not (is_candidate(text) or (broad and len(text.strip()) >= 25 and not re.fullmatch(r"\[[^\]]+\]", text.strip()))):
                continue
            first = chunk[0]
            ids = [r.id for r in chunk]
            result.append(JobCandidate(id=stable_id('candidate-v1', *ids), source_item_ids=ids,
                source_type=first.source_type, source_id=first.source_id, source_name=first.source_name,
                published_at=first.published_at, raw_text=text))
    return result
