import asyncio
from threading import Event
from types import SimpleNamespace

import pytest

from internship_agent.domain.models import RawSourceItem, ResolvedSource, CollectionBatch, SourceCheckpoint, stable_id
from internship_agent.domain.research import Digest
from internship_agent.pipeline.research_service import publisher_context, resolve_team
from internship_agent.tencent_docs.writer import csv_text
from test_ai_workflow import prepare, Provider, TEXT, TIME


def item(kind='wechat_official_account', name='中金固定收益研究', metadata=None):
    return RawSourceItem(id='one', source_type=kind, source_id='source', source_name=name,
        published_at=TIME, title='国债利率周报', content=TEXT, metadata=metadata or {})


def digest(**updates):
    values=asyncio.run(Provider().complete()).model_dump()
    values.update(updates)
    return Digest(**values)


def test_body_signature_wins_over_reposting_account_and_needs_exact_evidence():
    publisher=publisher_context(item())
    value=digest()
    assert resolve_team(value,TEXT,publisher)==('测试固收团队','body','署名：测试固收团队')
    value.team_evidence='本文由测试固收团队撰写'
    team,basis,evidence=resolve_team(value,TEXT,publisher)
    assert team=='中金固定收益研究（发布账号，未核实原作者）'
    assert basis=='publisher' and not evidence


@pytest.mark.parametrize('kind',['wechat_group','wechat_private'])
def test_forwarder_and_chat_names_never_become_a_team(kind):
    raw=item(kind,name='某证券固收研究群',metadata={'author':'转发者甲'})
    context=publisher_context(raw)
    assert not context['publisher_name'] and not context['article_author']
    assert resolve_team(digest(team='',team_basis='unknown',team_evidence=''),TEXT,context)==('','unknown','')
    raw.metadata.update(publisher_name='文章发布账号',publisher_source='article_header')
    assert resolve_team(digest(team='模型猜的机构'),TEXT,publisher_context(raw))[0]=='文章发布账号（发布账号，未核实原作者）'


def test_header_publisher_and_card_author_are_distinct():
    context=publisher_context(item(metadata={'publisher_name':'页头发布账号','author':'卡片作者'}))
    assert context=={'publisher_name':'页头发布账号','publisher_source':'article_header','article_author':'卡片作者'}


def test_browser_extracts_header_without_mixing_it_into_body(monkeypatch):
    from internship_agent.crawler import wechat_article_browser as browser
    class Tab:
        url='https://mp.weixin.qq.com/s/test'
        def ele(self,selector,**kwargs):
            return SimpleNamespace(text={'#js_name':'  中金固定收益研究\n ','#js_content':TEXT}[selector])
    tab=Tab()
    assert browser._extract_text_from_tab(tab)==(TEXT,'ok')
    result=browser._extract_publisher_from_tab(tab)
    assert result['publisher_name']=='中金固定收益研究' and result['publisher_metadata_version']==1
    tab.url='https://example.com/redirect'
    assert not browser._extract_publisher_from_tab(tab)['publisher_name']


def test_unknown_signature_uses_publisher_and_cache_is_separate_per_account(tmp_path,monkeypatch):
    config,service,criteria=prepare(tmp_path,monkeypatch)
    from internship_agent.pipeline import research_service as module
    calls=[]
    class Collector:
        def __init__(self,*args):pass
        async def resolve_sources(self,names):
            return [ResolvedSource(source_type='wechat_group' if n=='转发群' else 'wechat_official_account',source_name=n,external_id=n) for n in names]
        async def collect_batch(self,source,*args):
            raw=item(source.source_type,name=source.source_name,metadata={'author':'卡片作者'})
            raw.id=stable_id(source.id,'one');raw.source_id=source.id
            raw.content=TEXT.replace('署名：测试固收团队\n','')
            return CollectionBatch(source=source,items=[raw],checkpoint=SourceCheckpoint(source_id=source.id))
    class NoSignature(Provider):
        async def complete(self,task,prompt,payload,schema):
            calls.append(payload)
            assert '不得仅因缺少署名而拒绝' in prompt
            return (await super().complete()).model_copy(update={'team':'虚构研究所','team_basis':'publisher','team_evidence':''})
    monkeypatch.setattr(module,'WeChatGroupCollector',Collector)
    service.provider_factory=NoSignature
    # Collector fixture supplies official-account records without reading real WeChat.
    first=asyncio.run(service.execute(['中金固定收益研究'],[],[],criteria,Event(),lambda *a:None))
    second=asyncio.run(service.execute(['另一发布账号'],[],[],criteria,Event(),lambda *a:None))
    third=asyncio.run(service.execute(['另一发布账号'],[],[],criteria,Event(),lambda *a:None))
    assert len(calls)==2 and not first.errors and len(first.rows)==1
    row=first.rows[0]
    assert row['team']=='中金固定收益研究（发布账号，未核实原作者）'
    assert row['team_basis']=='publisher' and row['publisher_name']=='中金固定收益研究'
    assert row['analyst']=='' and '未核实原作者' in row['notes']
    assert row['team'] in csv_text(first.rows)
    assert second.rows[0]['team']=='另一发布账号（发布账号，未核实原作者）'
    assert third.rows==second.rows
    assert calls[0]['publisher_context']['article_author']=='卡片作者'
    combined=asyncio.run(service.execute(['转发群','中金固定收益研究'],[],[],criteria,Event(),lambda *a:None))
    assert len(combined.rows)==1 and combined.rows[0]['team']==row['team']
    assert any('没有公众号发布者信息' in skipped['reason'] for skipped in combined.skipped)


@pytest.mark.parametrize('refresh_ok',[True,False])
def test_old_shared_article_cache_refreshes_publisher_and_preserves_body_on_failure(tmp_path,monkeypatch,refresh_ok):
    config,service,criteria=prepare(tmp_path,monkeypatch)
    raw=item('wechat_group',name='转发群')
    raw.url='https://mp.weixin.qq.com/s/old'
    key=stable_id('shared',raw.url)
    service.repo.save_article_result(key,{'fetch_status':'ok','content_text':TEXT})
    calls=[]
    def fetch(rows,*args):
        calls.extend(rows)
        result={'fetch_status':'ok','content_text':TEXT,'publisher_name':'原发布账号',
            'publisher_source':'article_header','publisher_metadata_version':1} if refresh_ok else {'fetch_status':'timeout','content_text':''}
        args[-1](rows[0],result)
    monkeypatch.setattr('internship_agent.crawler.wechat_article_browser.scrape_articles_browser_windowed',fetch)
    asyncio.run(service.fetch_shared([raw],Event(),lambda *a:None))
    assert calls and raw.content==TEXT and raw.metadata['fetch_status']=='ok'
    if refresh_ok:
        assert publisher_context(raw)['publisher_name']=='原发布账号'
        calls.clear()
        asyncio.run(service.fetch_shared([raw],Event(),lambda *a:None))
        assert not calls
    else:
        assert not publisher_context(raw)['publisher_name']
        assert service.repo.article_cache(key)['content_text']==TEXT
