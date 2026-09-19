import re
import unicodedata
from internship_agent.domain.jobs import Extraction, JobPosting
from internship_agent.domain.models import stable_id
from internship_agent.llm.prompts import EXTRACT


def compact(value):
    return re.sub(r'\s+', '', value or '').lower()


def restore_quote(quote, original):
    if quote in original:
        return quote
    def normalized_with_positions(text):
        chars=[]; positions=[]
        for index,char in enumerate(text):
            for normalized in unicodedata.normalize('NFKC',char):
                if not normalized.isspace():
                    chars.append(normalized); positions.append(index)
        return ''.join(chars),positions
    haystack,positions=normalized_with_positions(original)
    needle,_=normalized_with_positions(quote)
    location=haystack.find(needle) if needle else -1
    if location < 0:
        # Models sometimes shorten/reformat a long quote. Keep only a substantial
        # verbatim span that is demonstrably present; never invent replacement text.
        from difflib import SequenceMatcher
        match=SequenceMatcher(None,needle,haystack,autojunk=False).find_longest_match()
        if match.size < 80:
            raise ValueError('AI 原文片段无法追溯')
        return original[positions[match.b]:positions[match.b+match.size-1]+1]
    return original[positions[location]:positions[location+len(needle)-1]+1]


class JobExtractor:
    def __init__(self, provider):
        self.provider = provider

    async def extract(self, candidate):
        if len(candidate.raw_text) > 50000:
            raise ValueError('招聘片段过长，请手动拆分后重新导入')
        extracted = await self.provider.complete('extract', EXTRACT,
            {'candidate_text': candidate.raw_text, 'published_at': candidate.published_at.isoformat()}, Extraction)
        jobs = []
        for item in extracted.jobs:
            item.raw_text = restore_quote(item.raw_text, candidate.raw_text)
            if item.email and item.email.lower() not in candidate.raw_text.lower():
                item.email = None  # Never draft to an address unsupported by the source.
            fingerprint = stable_id(compact(item.company), compact(item.role),
                sorted(compact(c) for c in item.cities), compact(item.email), compact(item.raw_text))
            jobs.append(JobPosting(**item.model_dump(), id=fingerprint, fingerprint=fingerprint,
                candidate_id=candidate.id, source_type=candidate.source_type,
                source_name=candidate.source_name, source_published_at=candidate.published_at,
                source_url=candidate.source_url,source_status=candidate.source_status))
        return jobs
