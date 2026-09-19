from internship_agent.domain.jobs import Evaluation, ScreeningResult
from internship_agent.pipeline.filter_engine import normalized
from .prompts import EVALUATE, EVALUATION_VERSION


def review_deadline(value, job, criteria):
    # Explicit dates are deterministic even when an LLM misreads today's date.
    if job.deadline and job.deadline < criteria.end_time:
        value.matched = False
        note = f'日期复核：招聘截止日期 {job.deadline.date()} 已早于本次筛选日期 {criteria.end_time.date()}，保留记录但不推荐投递。'
        if note not in value.risks:
            value.risks.append(note)
    return value


class Evaluator:
    def __init__(self, provider, model_name):
        self.provider = provider
        self.model_name = model_name

    async def evaluate(self, job, criteria, resume, cache_key):
        # The interface accepts one JobPosting, never a list.
        payload = {'job': job.model_dump(mode='json'), 'criteria': criteria.model_dump(mode='json'),
                   'resume': resume.model_dump(mode='json', exclude={'file_hash'})}
        value = await self.provider.complete('evaluate', EVALUATE, payload, Evaluation)
        if criteria.filter_mode == 'ai_flexible':
            value.matched = value.matched and value.score >= criteria.minimum_score
            if not (value.city_match and value.industry_match and value.subfield_match):
                value.risks.append('部分偏好尚不完全匹配，作为扩展选择保留，请人工核对。')
        else:
            excluded = normalized(value.detected_subfield + job.subfields) & normalized(criteria.exclude_subfields)
            disallowed = any(allowed and detected and normalized(allowed).isdisjoint(normalized(detected))
                for allowed, detected in [(criteria.cities, value.detected_city), (criteria.industries, value.detected_industry)])
            value.matched = (value.matched and value.city_match and value.industry_match and value.subfield_match
                             and not excluded and not disallowed and value.score >= criteria.minimum_score)
            if excluded:
                value.reasons.append('程序复核：命中排除子领域，排除优先。')
            if disallowed:
                value.reasons.append('程序复核：识别出的城市或行业不符合约束。')
        if job.source_status in ('manual_required','image_required'):
            value.risks.append('公众号投递方式或图片信息需人工核对，不自动回复公众号或推测邮箱。')
        value = review_deadline(value, job, criteria)
        return ScreeningResult(**value.model_dump(), id=cache_key, job_id=job.id,
            model_name=self.model_name, prompt_version=EVALUATION_VERSION)
