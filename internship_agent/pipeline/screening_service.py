import asyncio
from threading import Event
from internship_agent.domain.jobs import ScreeningReport, ScreeningResult
from internship_agent.domain.models import stable_id
from internship_agent.llm.prompts import EXTRACTION_VERSION, EVALUATION_VERSION
from internship_agent.llm.evaluator import Evaluator, review_deadline
from internship_agent.llm.openai_compatible import ProviderError
from .candidate_builder import build_candidates
from .job_extractor import JobExtractor
from .filter_engine import rejection_reasons, normalized


def cache_key(job, criteria, resume, config):
    return stable_id(job.fingerprint, criteria.model_dump(mode='json'), resume.model_dump(mode='json'),
        config.llm.provider, config.llm.base_url, config.llm.model, config.llm.temperature, EVALUATION_VERSION)


class ScreeningService:
    def __init__(self, repository, provider, config, stop=None, progress=None):
        self.repo=repository; self.provider=provider; self.config=config
        self.stop=stop or Event(); self.progress=progress or (lambda *args: None)

    async def run(self, criteria, resume, source_ids=None, force=False):
        report=ScreeningReport(run_id=self.repo.start_screening(criteria))
        items=self.repo.raw_items(start=criteria.start_time,end=criteria.end_time)
        if source_ids is not None:
            items=[r for r in items if r.source_id in source_ids]
        candidates=build_candidates(items, broad=criteria.candidate_mode=="broad")
        report.candidates=len(candidates)
        extractor=JobExtractor(self.provider)
        evaluator=Evaluator(self.provider,self.config.llm.model)
        slots=asyncio.Semaphore(self.config.app.max_concurrency)
        job_map={}
        raw_by_id={item.id:item for item in items}
        finished=0

        async def extract(candidate):
            nonlocal finished
            async with slots:
                if self.stop.is_set():
                    return
                self.repo.save_candidate(candidate)
                key=stable_id(candidate.id,candidate.raw_text,self.config.llm.base_url,self.config.llm.model,
                              self.config.llm.temperature,EXTRACTION_VERSION)
                try:
                    jobs=None if force else self.repo.extraction(key)
                    if jobs is None:
                        self.repo.extraction_state(key,'running')
                        try:
                            jobs=await extractor.extract(candidate)
                        except ProviderError:
                            # Recover oversized multi-message replies at original message boundaries.
                            if len(candidate.source_item_ids) < 2:
                                raise
                            jobs=[]
                            ids=candidate.source_item_ids
                            for offset in range(0,len(ids),3):
                                if self.stop.is_set():
                                    raise ProviderError('任务已停止')
                                text='\n\n'.join(raw_by_id[i].content for i in ids[offset:offset+3])
                                jobs.extend(await extractor.extract(candidate.model_copy(update={'raw_text':text})))
                        self.repo.save_jobs(candidate,jobs)
                        self.repo.extraction_state(key,'succeeded',jobs)
                    else:
                        self.repo.save_jobs(candidate,jobs)
                    for job in jobs:
                        job_map[job.id]=job
                except Exception as exc:
                    report.failed+=1
                    error=str(exc) if isinstance(exc,ProviderError) else '抽取失败：'+type(exc).__name__
                    self.repo.extraction_state(key,'failed',error=error)
                    self.progress('error',finished,len(candidates),error)
                finally:
                    finished+=1
                    self.progress('extract',finished,len(candidates),'招聘识别与岗位拆分')

        await asyncio.gather(*(extract(c) for c in candidates))
        report.jobs=len(job_map)
        finished=0
        async def evaluate(job):
            nonlocal finished
            async with slots:
                key=cache_key(job,criteria,resume,self.config)
                self.repo.link_run_job(report.run_id,job,key)
                cached=None if force else self.repo.evaluation(key)
                if cached:
                    cached = review_deadline(cached, job, criteria)
                    self.repo.evaluation_state(key, job.id, 'succeeded', cached)
                    report.cached+=1
                    finished+=1
                    self.progress('evaluate',finished,len(job_map),'复用已完成的岗位评估')
                    return
                if self.stop.is_set():
                    return
                self.repo.evaluation_state(key,job.id,'running')
                try:
                    reasons=[] if criteria.filter_mode=="ai_flexible" else rejection_reasons(job,criteria)
                    if reasons:
                        result=ScreeningResult(id=key,job_id=job.id,matched=False,score=0,
                            city_match=not any('城市' in r for r in reasons),
                            industry_match=not any('行业' in r for r in reasons),
                            subfield_match=not any('子领域' in r for r in reasons),
                            detected_city=job.cities,detected_industry=job.industries,detected_subfield=job.subfields,
                            reasons=reasons,risks=[],recommended_resume_focus=[],model_name='local-rules',
                            prompt_version=EVALUATION_VERSION)
                        report.rejected+=1
                    else:
                        result=await evaluator.evaluate(job,criteria,resume,key)
                        report.evaluated+=1
                    self.repo.evaluation_state(key,job.id,'succeeded',result)
                except Exception as exc:
                    report.failed+=1
                    error=str(exc) if isinstance(exc,ProviderError) else '评估失败：'+type(exc).__name__
                    self.repo.evaluation_state(key,job.id,'failed',error=error)
                    self.progress('error',finished,len(job_map),error)
                finally:
                    finished+=1
                    self.progress('evaluate',finished,len(job_map),'逐岗位 AI 筛选')
        await asyncio.gather(*(evaluate(job) for job in job_map.values()))
        report.cancelled=self.stop.is_set()
        self.repo.finish_screening(report)
        from internship_agent.storage.files import atomic_text
        atomic_text(self.repo.data_dir/'screening'/f'run_{report.run_id}.json', report.model_dump_json(indent=2))
        return report
