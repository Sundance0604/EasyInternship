import asyncio
import hashlib
import sqlite3
from datetime import datetime,timezone
from pathlib import Path
from threading import Event
from internship_agent.config.schema import Config
from internship_agent.domain.jobs import ScreeningCriteria
from internship_agent.domain.models import ResolvedSource
from internship_agent.wechat.official_collector import OfficialAccountCollector
from internship_agent.wechat.official_parser import parse_articles
from internship_agent.storage.article_repository import ArticleRepository
from internship_agent.pipeline.official_service import OfficialService
from internship_agent.pipeline.candidate_builder import build_candidates

class DB:
    def __init__(self,root):
        self.path=root/'biz_message_0.db';self._db_files=[('biz_message_0.db',str(self.path))]
    def _open(self,rel): return sqlite3.connect(self.path)

def test_multi_article_incremental_cache_and_manual_queue(tmp_path,monkeypatch):
    db=DB(tmp_path);account='gh_test';table='Msg_'+hashlib.md5(account.encode()).hexdigest()
    xml='<msg><mmreader><category><item><title>甲招聘</title><url>https://mp.weixin.qq.com/s/a</url></item><item><title>乙招聘</title><url>https://mp.weixin.qq.com/s/b</url></item></category></mmreader></msg>'
    assert len(parse_articles(xml))==2
    with db._open('biz_message_0.db') as conn:
        conn.executescript(f'CREATE TABLE Name2Id(user_name TEXT,is_session INTEGER);CREATE TABLE {table}(local_id INTEGER,sort_seq INTEGER,create_time INTEGER,message_content TEXT,server_id INTEGER);')
        conn.execute('INSERT INTO Name2Id VALUES (?,1)',(account,))
        conn.execute(f'INSERT INTO {table} VALUES (1,100,1788998400,?,901)',(xml,))
    config=Config();config.paths.data_dir=tmp_path/'data';repo=ArticleRepository(config.paths.data_dir)
    criteria=ScreeningCriteria(start_time=datetime(2026,9,1,tzinfo=timezone.utc),end_time=datetime(2026,10,1,tzinfo=timezone.utc))
    calls=[]
    def fetch(rows,*args):
        callback=args[-1]
        for i,row in enumerate(rows):
            calls.append(row['url']);callback(row,{'fetch_status':'ok','content_text':'回复实习获取投递方式' if i else '北京债券承做实习 hr@example.com，岗位包括债券项目尽调、募集说明书、底稿核查、财务分析及其他项目支持。每周三天，三个月以上，可面试沟通到岗时间。有相关实习经验优先，欢迎在读硕士。','content_chars':30})
        return rows
    monkeypatch.setattr('internship_agent.crawler.wechat_article_browser.scrape_articles_browser_windowed',fetch)
    service=OfficialService(db,repo,config,Event(),lambda *a:None)
    first=asyncio.run(service.sync([account],criteria));second=asyncio.run(service.sync([account],criteria))
    assert first.inserted==2 and second.inserted==0 and len(calls)==2
    articles=repo.articles();assert len(articles)==2
    assert {a.metadata['position'] for a in articles}=={1,2}
    assert {a.metadata['fetch_status'] for a in articles}=={'ok','manual_required'}
    candidates=build_candidates(articles,broad=True)
    assert len(candidates)==2 and all(c.source_url and '标题：' in c.raw_text for c in candidates)
    assert candidates[0].id!=candidates[1].id
    source=ResolvedSource(source_type='wechat_official_account',source_name=account,external_id=account)
    assert repo.checkpoint(source.id).shards['biz_message_0.db'].last_local_id==1


def test_browser_window_refills_before_slowest_finishes(monkeypatch):
    from internship_agent.crawler import wechat_article_browser as browser
    events=[];active=set();polls={}
    class Options:
        def __getattr__(self,name):return lambda *a,**k:None
    class Tab:
        def __init__(self):
            self.url='';self.set=self;self.load_mode=self
        def none(self):pass
        def get(self,url,**kwargs):
            self.url=url;active.add(url);events.append(('open',url));assert len(active)<=2
        def close(self):active.discard(self.url);events.append(('close',self.url))
    class Browser:
        latest_tab=None
        def __init__(self,*a):pass
        def new_tab(self):return Tab()
        def quit(self):assert not active
    def extract(tab):
        polls[tab.url]=polls.get(tab.url,0)+1
        return ('text','ok') if tab.url.endswith(('2','3')) or polls[tab.url]>=3 else ('','content_not_ready')
    monkeypatch.setattr(browser,'ChromiumOptions',Options);monkeypatch.setattr(browser,'Chromium',Browser)
    monkeypatch.setattr(browser,'_extract_text_from_tab',extract);monkeypatch.setattr(browser,'_safe_tab_html',lambda t:'')
    rows=[{'url':f'https://mp.weixin.qq.com/s/{i}'} for i in (1,2,3)]
    results=browser.scrape_articles_browser_windowed(rows,max_tabs=2,poll_interval=0,refill_pause=0)
    assert all(r['fetch_status']=='ok' for r in results)
    assert events.index(('open',rows[2]['url']))<events.index(('close',rows[0]['url']))


def test_identity_ignores_chksm_without_changing_raw_ids():
    from internship_agent.wechat.official_collector import article_identity
    stamp=datetime(2026,9,10,tzinfo=timezone.utc)
    one='http://mp.weixin.qq.com/s?__biz=abc&mid=123&idx=1&chksm=old'
    two='https://mp.weixin.qq.com/s?__biz=abc&mid=123&idx=1&chksm=new'
    assert article_identity(one,'a','t',stamp)==article_identity(two,'a','t',stamp)
    assert article_identity(one,'a','t',stamp)!=article_identity(two.replace('idx=1','idx=2'),'a','t',stamp)
