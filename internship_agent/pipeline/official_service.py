"""Persist cards/cursors first, then fetch pending URLs with streaming persistence."""
import asyncio
from internship_agent.domain.models import SyncReport
from internship_agent.storage.article_repository import SUCCESS, RETAINED
from internship_agent.wechat.official_collector import OfficialAccountCollector

class OfficialService:
    def __init__(self,db,repo,config,stop,progress,diagnostics=None,run_id=None):
        self.collector=OfficialAccountCollector(db);self.repo=repo;self.config=config;self.stop=stop;self.progress=progress
        self.diagnostics=diagnostics;self.run_id=run_id

    def log_error(self,exc,stage):
        if self.diagnostics:self.diagnostics.record_exception(exc,stage=stage,run_id=self.run_id)

    async def sync(self,names,criteria,backfill=False):
        report=SyncReport();selected={}
        for name in dict.fromkeys(names):
            try:
                matches=await self.collector.resolve_sources([name])
                if not matches:raise LookupError('No matching official account')
                self.repo.cache_sources('official:'+name,matches)
                selected.update({s.id:s for s in matches})
            except Exception as exc:
                report.errors[name]=type(exc).__name__+': 公众号解析失败'
                self.log_error(exc,'official_resolve')
        for source in selected.values():
            if self.stop.is_set():break
            try:
                previous=self.repo.checkpoint(source.id)
                batch=await self.collector.collect_batch(source,None if backfill else previous,criteria.start_time,criteria.end_time)
                count=self.repo.commit_batch(batch,advance=not backfill,expected=previous)
                report.inserted+=count;report.per_source[source.id]=count
            except Exception as exc:
                report.errors[source.id]=type(exc).__name__+': 公众号本地读取失败'
                self.log_error(exc,'official_read')
        targets={}
        for item in self.repo.articles():
            if item.source_id not in selected or not criteria.start_time<=item.published_at<=criteria.end_time:continue
            key=item.metadata['article_key'];cached=self.repo.article_cache(key)
            if cached and cached.get('fetch_status') in RETAINED:
                self.repo.save_article_result(key,cached);continue
            if item.metadata.get('fetch_status') in RETAINED or not item.url:continue
            targets.setdefault(key,dict(article_key=key,title=item.title,url=item.url))
        rows=list(targets.values());limit=self.config.crawler.max_articles_per_run
        if limit:rows=rows[:limit]
        if rows and not self.stop.is_set():
            from internship_agent.crawler.wechat_article_browser import scrape_articles_browser_windowed
            completed=0
            def persist(article,result):
                nonlocal completed
                self.repo.save_article_result(article['article_key'],result);completed+=1
                if result['fetch_status'] not in SUCCESS:report.errors[article['article_key']]='正文抓取：'+result['fetch_status']
                self.progress('articles',completed,len(rows),'公众号正文抓取（文字模式）')
            try:
                c=self.config.crawler
                await asyncio.to_thread(scrape_articles_browser_windowed,rows,c.max_tabs,c.page_timeout,c.poll_interval,c.refill_pause,c,self.stop,persist)
            except Exception as exc:
                report.errors['browser']=type(exc).__name__+': 浏览器抓取中断，已完成文章已保存'
                self.log_error(exc,'official_browser')
        return report
