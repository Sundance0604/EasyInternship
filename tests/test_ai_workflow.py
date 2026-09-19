import asyncio
from datetime import timedelta
from threading import Event
from email import policy
from email.parser import BytesParser
import pytest
import httpx
from pydantic import ValidationError
from internship_agent.config.schema import Config
from internship_agent.config.loader import save_config
from internship_agent.domain.models import now, ResolvedSource, RawSourceItem, CollectionBatch, SourceCheckpoint, stable_id
from internship_agent.domain.jobs import Extraction, Evaluation, ScreeningCriteria, ResumeContext, MailDraftRequest
from internship_agent.storage.job_repository import JobRepository
from internship_agent.pipeline.candidate_builder import build_candidates
from internship_agent.pipeline.screening_service import ScreeningService
from internship_agent.pipeline.filter_engine import rejection_reasons
from internship_agent.pipeline.job_extractor import JobExtractor
from internship_agent.mail.simulated_gmail import SimulatedGmailAdapter
from internship_agent.llm.openai_compatible import OpenAICompatibleProvider, ProviderError


class FakeProvider:
    def __init__(self, fail_role=None):
        self.calls=[]; self.active=0; self.peak=0; self.fail_role=fail_role

    async def complete(self,task,system,payload,schema):
        self.calls.append((task,payload)); self.active+=1; self.peak=max(self.peak,self.active)
        try:
            await asyncio.sleep(0.005)
            if task=='extract':
                text=payload['candidate_text']
                jobs=[dict(company='样例公司',role=part.split('\n')[0],cities=['深圳'],industries=['金融'],
                    subfields=['固收'],email='hr@example.com',raw_text=part) for part in text.split('\n\n岗位分隔\n\n')]
                return Extraction.model_validate({'jobs':jobs})
            assert isinstance(payload['job'],dict) and 'jobs' not in payload
            if payload['job']['role']==self.fail_role: raise ProviderError('fixture failure')
            return Evaluation(matched=True,score=88,city_match=True,industry_match=True,subfield_match=True,
                detected_city=['深圳'],detected_industry=['金融'],detected_subfield=['固收'],
                reasons=['方向匹配'],risks=['尚需核实经历'],recommended_resume_focus=['真实研究经历'])
        finally: self.active-=1


def seed(repo,count=4):
    source=ResolvedSource(source_name='测试群',external_id='test@chatroom')
    stamp=now()-timedelta(days=1)
    items=[RawSourceItem(id=str(i),source_type='wechat_group',source_id=source.id,source_name=source.source_name,
        published_at=stamp+timedelta(minutes=i*5),speaker=f'用户{i}',content=f'招聘岗位{i}\n深圳固收实习 hr@example.com') for i in range(count)]
    repo.commit_batch(CollectionBatch(source=source,items=items,checkpoint=SourceCheckpoint(source_id=source.id)))
    return items


def criteria():
    return ScreeningCriteria(start_time=now()-timedelta(days=2),end_time=now(),cities=['深圳'],industries=['金融'],exclude_subfields=['投行'])


def test_merge_gate_and_multi_posting_split(tmp_path):
    repo=JobRepository(tmp_path); items=seed(repo,1)
    base=items[0]
    continuation=base.model_copy(update={'id':'next','published_at':base.published_at+timedelta(seconds=20),'content':'要求：每周三天'})
    chat=base.model_copy(update={'id':'chat','content':'收到谢谢','speaker':'其他人'})
    candidates=build_candidates([base,continuation,chat]); assert len(candidates)==1
    assert candidates[0].source_item_ids==['0','next']
    candidate=candidates[0].model_copy(update={'raw_text':'招聘甲\nhr@example.com\n\n岗位分隔\n\n招聘乙\nhr@example.com'})
    jobs=asyncio.run(JobExtractor(FakeProvider()).extract(candidate))
    assert len(jobs)==2 and jobs[0].id!=jobs[1].id
    assert '招聘乙' not in jobs[0].raw_text


def test_concurrency_failure_resume_and_cache(tmp_path):
    repo=JobRepository(tmp_path); seed(repo,8); config=Config(); config.app.max_concurrency=3
    rule=criteria(); resume=ResumeContext(); fake=FakeProvider(fail_role='招聘岗位2')
    report=asyncio.run(ScreeningService(repo,fake,config).run(rule,resume))
    assert report.evaluated==7 and report.failed==1 and fake.peak<=3
    assert len([c for c in fake.calls if c[0]=='evaluate'])==8
    assert len(repo.results())==8
    recovered=FakeProvider(); report=asyncio.run(ScreeningService(repo,recovered,config).run(rule,resume))
    assert report.cached==7 and report.evaluated==1 and len(recovered.calls)==1
    changed=FakeProvider(); resume.summary='用户更新的真实经历'
    report=asyncio.run(ScreeningService(repo,changed,config).run(rule,resume))
    assert report.evaluated==8 and all(c[0]=='evaluate' for c in changed.calls)


def test_filter_unknown_empty_and_exclude(tmp_path):
    repo=JobRepository(tmp_path); items=seed(repo,1)
    job=asyncio.run(JobExtractor(FakeProvider()).extract(build_candidates(items)[0]))[0]
    rule=criteria(); assert rejection_reasons(job,rule)==[]
    job.cities=[]; assert rejection_reasons(job,rule)==[]
    job.cities=['上海']; assert any('城市' in r for r in rejection_reasons(job,rule))
    job.cities=['深圳']; job.subfields=['IBD']; rule.include_subfields=['投行']
    assert any('排除' in r for r in rejection_reasons(job,rule))


def test_stop_does_not_submit_new_jobs(tmp_path):
    repo=JobRepository(tmp_path); seed(repo,5); config=Config(); config.app.max_concurrency=1
    stop=Event(); fake=FakeProvider()
    def progress(stage,current,total,message):
        if stage=='evaluate' and current==1: stop.set()
    report=asyncio.run(ScreeningService(repo,fake,config,stop,progress).run(criteria(),ResumeContext()))
    assert report.cancelled and len([c for c in fake.calls if c[0]=='evaluate'])==1
    assert len([r for r in repo.results() if r['state']=='succeeded'])==1


def test_local_draft_is_idempotent_and_has_attachment(tmp_path):
    repo=JobRepository(tmp_path/'data'); items=seed(repo,1)
    candidate=build_candidates(items)[0]; repo.save_candidate(candidate)
    jobs=asyncio.run(JobExtractor(FakeProvider()).extract(candidate)); repo.save_jobs(candidate,jobs)
    attachment=tmp_path/'resume.txt'; attachment.write_text('Actual resume facts')
    request=MailDraftRequest(job_id=jobs[0].id,to=['hr@example.com'],subject='姓名-学校-岗位',body='真实经历',attachment_paths=[str(attachment)],attachment_names=['岗位-简历.txt'],from_address='applicant@example.com',cc=['cc@example.com'])
    adapter=SimulatedGmailAdapter(repo)
    first=asyncio.run(adapter.create_draft(request)); second=asyncio.run(adapter.create_draft(request))
    assert first.id==second.id and len(repo.drafts())==1 and first.simulated
    from pathlib import Path
    message=BytesParser(policy=policy.default).parsebytes(Path(first.eml_path).read_bytes())
    assert message['To']=='hr@example.com'
    assert message['From']=='applicant@example.com' and message['Cc']=='cc@example.com'
    assert next(message.iter_attachments()).get_filename()=='岗位-简历.txt'
    assert next(message.iter_attachments()).get_payload(decode=True)==attachment.read_bytes()
    assert not hasattr(adapter,'send')
    with pytest.raises(ValidationError):
        MailDraftRequest(job_id='x',to=['hr@example.com\nBcc: attacker@example.com'],subject='s',body='b')


def test_provider_json_retry_and_redacted_error():
    async def exercise():
        config=Config(); config.llm.api_key='test-secret'; config.app.retry_count=1
        # Validate assignment explicitly because Config is assembled externally in production.
        config=Config.model_validate(config.model_dump())
        provider=OpenAICompatibleProvider(config)
        await provider.client.aclose()
        attempts=[]
        def handler(request):
            attempts.append(request)
            if len(attempts)==1: return httpx.Response(500,json={'error':'test-secret'})
            return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'{"jobs":[]}'}}]})
        provider.client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        async with provider:
            assert (await provider.complete('extract','JSON',{},Extraction)).jobs==[]
        assert len(attempts)==2
        provider=OpenAICompatibleProvider(config); await provider.client.aclose()
        provider.client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(401,text='test-secret')))
        async with provider:
            with pytest.raises(ProviderError) as caught: await provider.complete('extract','JSON',{},Extraction)
        assert 'test-secret' not in str(caught.value)
    asyncio.run(exercise())


def test_flexible_preferences_and_explicit_deadline(tmp_path):
    from internship_agent.llm.evaluator import Evaluator, review_deadline
    repo=JobRepository(tmp_path); items=seed(repo,1)
    job=asyncio.run(JobExtractor(FakeProvider()).extract(build_candidates(items)[0]))[0]
    rule=criteria(); rule.cities=['北京']; rule.filter_mode='ai_flexible'
    rule.instructions='探索相关方向；每周3天，3个月以上，到岗面议'
    fake=FakeProvider()
    result=asyncio.run(Evaluator(fake,'fixture').evaluate(job,rule,ResumeContext(),'test'))
    assert result.matched and fake.calls[0][1]['criteria']['instructions']==rule.instructions
    job.deadline=rule.end_time-timedelta(days=1)
    assert not review_deadline(result,job,rule).matched
    assert any('日期复核' in text for text in result.risks)


def test_quote_recovery_never_invents_source():
    from internship_agent.pipeline.job_extractor import restore_quote
    original='招聘：每周３天，持续三个月。'
    assert restore_quote('招聘:每周3天，持续三个月。',original)==original
    with pytest.raises(ValueError): restore_quote('虚构文字',original)
