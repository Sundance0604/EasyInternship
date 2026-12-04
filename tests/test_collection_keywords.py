import asyncio
import csv
import io
import json
from threading import Event
import pytest
from internship_agent.config.schema import ResearchSettings
from internship_agent.config.loader import load_config, save_config
from internship_agent.pipeline.research_service import qualified, rejection_reason
from internship_agent.domain.models import RawSourceItem, CollectionBatch, SourceCheckpoint, stable_id
from internship_agent.domain.research import ResearchRun
from internship_agent.tencent_docs import writer
from test_ai_workflow import prepare, TEXT, TIME


def test_legacy_sample_limits_ignored_and_removed_on_save(tmp_path):
    path=tmp_path/'config.json'
    path.write_text(json.dumps({'research':{'sample_min':1,'sample_max':100}}))
    config=load_config(path)
    assert 'sample_max' not in config.research.model_dump()
    save_config(path,config)
    assert 'sample_min' not in json.loads(path.read_text(encoding='utf-8'))['research']
    assert 'sample_max' not in json.loads(path.read_text(encoding='utf-8'))['research']


def test_keyword_rules_and_empty_lists():
    settings=ResearchSettings(include_keywords=[' DR007 ','dr007',' '],exclude_keywords=[])
    assert settings.include_keywords==['DR007']
    text='dr007 '*6+'固收研究观点。'*100
    assert qualified('Dr007资金面周报',text,settings)
    assert not qualified('本周研究',text,settings)
    settings.require_title_keyword=False
    assert qualified('本周研究',text,settings)
    settings.exclude_keywords=['广告']
    assert qualified('本周研究',text+'广告',settings)
    settings.exclude_in_body=True
    assert not qualified('本周研究',text+'广告',settings)
    assert '排除关键词' in rejection_reason('本周研究',text+'广告',settings)
    settings.include_keywords=[];settings.exclude_keywords=[]
    assert qualified('本周研究','固收研究观点。'*100,settings)
    assert not qualified('本周研究','短文',settings)
    with pytest.raises(ValueError):ResearchSettings(include_keywords=['x'*81])


def test_all_sixty_qualified_reports_are_retained_without_sampling(tmp_path,monkeypatch):
    config,service,criteria=prepare(tmp_path,monkeypatch)
    from internship_agent.pipeline import research_service as module
    original=module.WeChatGroupCollector
    class Collector(original):
        async def collect_batch(self,source,cp,start,end):
            items=[RawSourceItem(id=stable_id(source.id,i),source_type=source.source_type,source_id=source.id,
                source_name=source.source_name,published_at=TIME,content=f'国债周报 第{i}篇\n'+TEXT) for i in range(60)]
            return CollectionBatch(source=source,items=items,checkpoint=SourceCheckpoint(source_id=source.id))
    monkeypatch.setattr(module,'WeChatGroupCollector',Collector)
    run=asyncio.run(service.execute(['A'],[],[],criteria,Event(),lambda *a:None))
    assert run.collection_mode=='all' and len(run.rows)==run.qualified_pool_size==60
    assert run.seed is None and run.target is None and not run.errors
    assert run.filter_settings['include_keywords']==config.research.include_keywords
    assert len({row['id'] for row in run.rows})==60


def test_changed_keywords_apply_to_next_run_even_when_digest_was_cached(tmp_path,monkeypatch):
    config,service,criteria=prepare(tmp_path,monkeypatch)
    first=asyncio.run(service.execute(['A'],[],[],criteria,Event(),lambda *a:None))
    assert len(first.rows)==1
    config.research.include_keywords=['二永债']
    second=asyncio.run(service.execute(['A'],[],[],criteria,Event(),lambda *a:None))
    assert not second.rows and second.skipped
    assert second.filter_settings['include_keywords']==['二永债']


def test_large_publish_expands_grid_batches_csv_and_verifies_every_row(tmp_path,monkeypatch):
    config,service,criteria=prepare(tmp_path,monkeypatch)
    config.tencent_docs=type(config.tencent_docs)(token='test-token')
    rows=[{'id':str(i),'team':f'Team{i}','stance':'震荡','logic':'资金面平稳','strategy':'观察国债','analyst':''} for i in range(4001)]
    run=ResearchRun(id='bulk',window_start=TIME.isoformat(),window_end=TIME.isoformat(),collection_mode='all',rows=rows)
    service.repo.save_run(run)
    state={'created':False,'row_count':2,'col_count':2,'cells':[],'csv_calls':0,'data_reads':0,'style_reads':0}
    original_batches=writer.csv_batches
    monkeypatch.setattr(writer,'csv_batches',lambda records:original_batches(records,max_bytes=70_000))
    class Client:
        def __init__(self,*args):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def call(self,name,/,**args):
            if name=='get_sheet_info':
                return {'sheets':[dict(sheet_id='NEW',sheet_name='new',row_count=state['row_count'],col_count=state['col_count'])] if state['created'] else []}
            if name=='add_sheet':state['created']=True;return {'sheet_id':'NEW'}
            if name=='insert_dimension':state[args['dimension_type']+'_count']+=args['count'];return {}
            if name=='set_range_value_by_csv':
                state['csv_calls']+=1
                records=list(csv.reader(io.StringIO(args['csv_data'])))
                assert args['start_row']==len(state['cells'])
                state['cells'].extend(records)
                assert len(state['cells'])<=state['row_count'] and state['col_count']>=5
            if name=='get_cell_data':
                state['data_reads']+=1
                assert (args['end_row']-args['start_row']+1)*5<=20000
                return {'csv_data':writer.encode_csv(state['cells'][args['start_row']:args['end_row']+1])}
            if name=='get_cell_style':
                state['style_reads']+=1
                return {'cells':[{'wrap_text':True}]*((args['end_row']-args['start_row']+1)*3)}
            return {}
    publication=asyncio.run(writer.publish_run(config,service.repo,run,Event(),lambda *a:None,Client))
    assert publication['verified'] and publication['rows']==4001
    assert state['csv_calls']>1 and state['data_reads']==state['style_reads']==2
    assert len(state['cells'])==4002 and state['cells'][-1][0]=='Team4000'


def test_csv_batch_limit_uses_utf8_bytes_and_rejects_oversize_single_row():
    records=[writer.HEADERS]+[['测试','含逗号,和换行\n下一行','甲'*100,'策略',''] for _ in range(12)]
    batches=list(writer.csv_batches(records,max_bytes=1000))
    actual=[]
    for start,text in batches:
        assert start==len(actual)
        assert len(json.dumps(text,ensure_ascii=False).encode('utf-8'))<=1000
        actual.extend(csv.reader(io.StringIO(text)))
    assert actual==records
    with pytest.raises(writer.DocsError):list(writer.csv_batches([['甲'*1000]],max_bytes=1000))
