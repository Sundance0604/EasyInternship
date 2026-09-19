"""UI facade. No SQL or provider state leaks into widgets."""
from internship_agent.storage.article_repository import ArticleRepository as JobRepository
from internship_agent.pipeline.screening_service import ScreeningService
from internship_agent.llm.openai_compatible import OpenAICompatibleProvider
from internship_agent.pipeline.orchestration import SyncService
from internship_agent.wechat.db import open_wechat
from internship_agent.wechat.group_collector import WeChatGroupCollector
from internship_agent.resume.parser import load_resume
from internship_agent.mail.draft_builder import build_draft
from internship_agent.mail.simulated_gmail import SimulatedGmailAdapter
from internship_agent.pipeline.demo import import_demo


class Controller:
    def __init__(self, config):
        self.config=config
        self.repo=JobRepository(config.paths.data_dir)

    async def search(self,names,stop,progress):
        collector=WeChatGroupCollector(open_wechat(self.config.paths.wechat_data_dir))
        sources=await collector.resolve_sources(names)
        for source in sources:
            self.repo.cache_sources(source.source_name,[source])
            self.repo.cache_sources(source.external_id,[source])
        return sources

    async def search_official(self,names,stop,progress):
        from internship_agent.wechat.official_collector import OfficialAccountCollector
        sources=await OfficialAccountCollector(open_wechat(self.config.paths.wechat_data_dir)).resolve_sources(names)
        for source in sources:
            self.repo.cache_sources('official:'+source.source_name,[source])
            self.repo.cache_sources('official:'+source.external_id,[source])
        return sources

    async def sync(self,names,criteria,stop,progress,official_names=None):
        from internship_agent.domain.models import SyncReport
        from internship_agent.pipeline.official_service import OfficialService
        names=[n for n in names if not n.startswith(('demo-', '演示'))]
        if not names and not official_names: raise ValueError('请选择真实微信群或公众号')
        report=SyncReport()
        if names:
            try:
                collector=WeChatGroupCollector(open_wechat(self.config.paths.wechat_data_dir))
                progress('sync',0,0,'正在读取所选微信群')
                report=await SyncService(collector,self.repo).sync(names,start=criteria.start_time)
            except Exception as exc:report.errors['groups']=type(exc).__name__+': 微信群读取失败'
        if official_names and not stop.is_set():
            try:
                official=await OfficialService(open_wechat(self.config.paths.wechat_data_dir),self.repo,self.config,stop,progress).sync(official_names,criteria)
                report.inserted+=official.inserted;report.per_source.update(official.per_source);report.errors.update(official.errors)
            except Exception as exc:report.errors['official']=type(exc).__name__+': 公众号读取失败'
        return report

    def selected_source_ids(self,names,official_names=None):
        ids=set()
        for kind,selected,prefix in [('wechat_group',names,''),('wechat_official_account',official_names or [],'official:')]:
            ids.update(s.id for s in self.repo.sources() if s.source_type==kind and (s.external_id in selected or s.source_name in selected))
            for name in selected:
                ids.update(s.id for s in self.repo.cached_sources(prefix+name) if s.source_type==kind)
        if not ids: raise ValueError('所选来源暂无本地数据，请先同步')
        return ids

    async def screen(self,names,criteria,stop,progress,force=False,official_names=None):
        source_ids=self.selected_source_ids(names,official_names)
        resume=load_resume(self.config)
        async with OpenAICompatibleProvider(self.config,stop) as provider:
            return await ScreeningService(self.repo,provider,self.config,stop,progress).run(criteria,resume,source_ids,force)

    async def sync_and_screen(self,names,criteria,stop,progress,force=False,official_names=None):
        sync=await self.sync(names,criteria,stop,progress,official_names)
        if sync.errors: progress('error',0,0,'部分来源读取失败，继续筛选已保存的文字；公众号失败与人工事项保留在文章列表')
        if stop.is_set(): return sync
        return await self.screen(names,criteria,stop,progress,force,official_names)

    def draft_request(self,job_id):
        request=build_draft(self.repo.job(job_id),load_resume(self.config),self.config.paths.resume_path)
        request.from_address=self.config.mail.gmail_account or None
        return request

    async def create_draft(self,request,stop,progress):
        return await SimulatedGmailAdapter(self.repo).create_draft(request)

    async def demo(self,stop,progress):
        return import_demo(self.repo)

    def stats(self): return self.repo.stats()
    def results(self): return self.repo.results()
    def drafts(self): return self.repo.drafts()
    def sources(self): return self.repo.sources()
    def audit(self,job_id): return self.repo.audit_raw(job_id)
    def mark(self,job_id,state): self.repo.mark_job(job_id,state)
