import asyncio
from datetime import datetime, timezone
from threading import Event
from internship_agent.config.schema import Config
from internship_agent.domain.models import CollectionBatch, SourceCheckpoint, ResolvedSource, RawSourceItem, stable_id
from internship_agent.domain.research import ResearchCriteria, Digest
from internship_agent.pipeline.research_service import ResearchService, qualified
from internship_agent.tencent_docs.writer import publish_run, rich, csv_text

TEXT = '国债利率周报\n署名：测试固收团队\n' + '国债收益率震荡，资金面平稳，关注久期与票息，信用利差仍需观察。'*35
TIME = datetime(2026,12,4,9,tzinfo=timezone.utc)

class Provider:
    def __init__(self, *args): pass
    async def __aenter__(self): return self
    async def __aexit__(self,*args): pass
    async def complete(self,*args):
        return Digest(eligible=True,reason='',team='测试固收团队',team_basis='body',team_evidence='署名：测试固收团队',stance='债市震荡，原文未提供明确量化锚',logic='(1)资金面平稳。(2)关注久期。(3)观察信用利差。',strategy='观察国债收益率与信用利差（模型归纳）。',report_date=None,date_evidence='',evidence=['国债收益率震荡','资金面平稳'])

def prepare(tmp_path, monkeypatch):
    config=Config();config.paths.data_dir=tmp_path
    from internship_agent.pipeline import research_service as module
    class Collector:
        def __init__(self,*args):pass
        async def resolve_sources(self,names):
            return [ResolvedSource(source_name=n,external_id=n+'@chatroom') for n in names]
        async def collect_batch(self,source,cp,start,end):
            item=RawSourceItem(id=stable_id(source.id,'1'),source_type=source.source_type,source_id=source.id,source_name=source.source_name,published_at=TIME,content=TEXT)
            return CollectionBatch(source=source,items=[item],checkpoint=SourceCheckpoint(source_id=source.id))
    monkeypatch.setattr(module,'WeChatGroupCollector',Collector)
    service=ResearchService(config,db_factory=lambda _:object(),provider_factory=Provider)
    criteria=ResearchCriteria(start_time=TIME.replace(hour=0),end_time=TIME.replace(hour=23))
    return config,service,criteria

def test_dedup_evidence_and_selected_source_scope(tmp_path,monkeypatch):
    config,service,criteria=prepare(tmp_path,monkeypatch)
    run=asyncio.run(service.execute(['A','B'],[],[],criteria,Event(),lambda *a:None))
    assert len(run.rows)==1 and run.qualified_pool_size==1
    assert run.rows[0]['raw_text']==TEXT and run.rows[0]['analyst']==''
    assert run.rows[0]['title']=='国债利率周报' and run.rows[0]['published_date']=='2026-12-04'
    assert any(x['reason']=='重复正文' for x in run.skipped)
    assert not run.errors and run.collection_mode=='all' and service.repo.run(run.id).rows==run.rows

def test_quality_gate_and_rich_segments():
    assert qualified('国债周报',TEXT,Config().research)
    assert not qualified('公司点评',TEXT,Config().research)
    assert not qualified('国债周报','收益率',Config().research)
    segments=rich('关注国开债，等待资金面改善。',True)
    assert ''.join(x['text'] for x in segments)=='关注国开债，等待资金面改善。'
    assert {x['text'] for x in segments if x['font_color']=='FFFF0000'}=={'关注','国开债'}

def test_publish_appends_and_wraps_after_rich_with_readback(tmp_path,monkeypatch):
    config,service,criteria=prepare(tmp_path,monkeypatch)
    config.tencent_docs=type(config.tencent_docs)(token='test-token')
    run=asyncio.run(service.execute(['A'],[],[],criteria,Event(),lambda *a:None))
    calls=[]
    class Client:
        def __init__(self,token,service='sheet-mcp'):self.service=service;self.created=False
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def call(self,name,/,**args):
            calls.append((name,args))
            if name=='get_sheet_info':return {'sheets':[{'sheet_name':'new','sheet_id':'NEW','row_count':200,'col_count':26}] if self.created else []}
            if name=='add_sheet':self.created=True;return {'sheet_id':'NEW'}
            if name=='get_cell_data':return {'csv_data':csv_text(run.rows)}
            if name=='get_cell_style':return {'cells':[{'wrap_text':True}]*3}
            return {}
    result=asyncio.run(publish_run(config,service.repo,run,Event(),lambda *a:None,Client))
    assert result['verified'] and result['sheet_id']=='NEW'
    assert next(args for name,args in calls if name=='add_sheet')['append_index'] is True
    rich_index=max(i for i,(name,args) in enumerate(calls) if name=='sheet.set_range_value')
    wrap_index=next(i for i,(name,args) in enumerate(calls) if name=='set_cell_style' and args.get('wrap_text'))
    assert wrap_index>rich_index
    assert sum(name=='set_range_value_by_csv' for name,args in calls)==1
    assert service.repo.run(run.id).state=='published'

def test_private_resolver_exact_and_no_groups_or_officials():
    from internship_agent.wechat.private_collector import WeChatPrivateCollector
    class DB:
        def search_contact(self,name):return [{'username':'wxid_a','remark':'张老师'},{'username':'wxid_b','remark':'张老师2'},{'username':'g@chatroom','remark':'张老师'},{'username':'gh_a','remark':'张老师'}]
    rows=asyncio.run(WeChatPrivateCollector(DB()).resolve_sources(['张老师']))
    assert len(rows)==1 and rows[0].external_id=='wxid_a' and rows[0].source_type=='wechat_private'

def test_publish_failure_keeps_intent_and_prevents_blind_retry(tmp_path,monkeypatch):
    import pytest
    from internship_agent.tencent_docs.mcp import DocsError
    config,service,criteria=prepare(tmp_path,monkeypatch)
    config.tencent_docs=type(config.tencent_docs)(token='test-token')
    run=asyncio.run(service.execute(['A'],[],[],criteria,Event(),lambda *a:None))
    class Client:
        def __init__(self,*args):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def call(self,name,/,**args):
            if name=='get_sheet_info':return {'sheets':[]}
            raise DocsError('unknown outcome')
    with pytest.raises(DocsError):
        asyncio.run(publish_run(config,service.repo,run,Event(),lambda *a:None,Client))
    persisted=service.repo.run(run.id)
    assert persisted.state=='publish_failed' and persisted.publication['stage']=='creating'
    with pytest.raises(ValueError):
        asyncio.run(service.publish(run.id,Event(),lambda *a:None))
