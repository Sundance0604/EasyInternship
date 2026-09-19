"""Command-line entry point; UI is loaded only for the gui subcommand."""
import argparse
import asyncio
from datetime import datetime
import json
import logging
from pathlib import Path
from zoneinfo import ZoneInfo

from .config.loader import load_config
from .pipeline.orchestration import SyncService
from .storage.json_export import export_jsonl
from .storage.repositories import Repository
from .wechat.db import open_wechat
from .wechat.group_collector import WeChatGroupCollector

ROOT = Path(__file__).resolve().parents[1]


def parser():
    result = argparse.ArgumentParser(description='Internship Agent — 微信群本地增量采集')
    result.add_argument('--config', type=Path, default=ROOT / 'config.json')
    result.add_argument('--wechat-dir', type=Path)
    result.add_argument('--data-dir', type=Path)
    commands = result.add_subparsers(dest='command', required=True)
    web = commands.add_parser('web', help='打开 React 网页工作台')
    web.add_argument('--port', type=int, default=None)
    web.add_argument('--open', action='store_true', dest='open_browser', default=None)
    gmail=commands.add_parser('gmail',help='脚本直连 Gmail，只操作草稿')
    gmail.add_argument('action',choices=['status','authorize','sync'])
    gmail.add_argument('--client-json',type=Path)
    gmail.add_argument('--draft-id')
    commands.add_parser('check-config',help='检查本地配置，不连接微信、模型或邮箱')
    commands.add_parser('demo', help='导入虚构演示消息（不调用 AI）')
    screen = commands.add_parser('screen', help='用 AI 识别并筛选本地消息')
    screen.add_argument('--official',action='append',dest='official_accounts')
    screen.add_argument('--group', action='append', dest='groups')
    screen.add_argument('--since', required=True)
    screen.add_argument('--until', required=True)
    screen.add_argument('--force', action='store_true')
    search = commands.add_parser('search', help='搜索群名/关键词，展示所有匹配项')
    search.add_argument('names', nargs='+')
    sync = commands.add_parser('sync', help='同步所选群；没有 --group 时使用配置 presets')
    sync.add_argument('--group', action='append', dest='groups')
    sync.add_argument('--since', help='首次采集的起始时间；已有 checkpoint 时忽略')
    sync.add_argument('--until', help='历史补采的结束时间，仅配合 --backfill')
    sync.add_argument('--backfill', action='store_true', help='补采历史，不更改增量 checkpoint')
    sync.add_argument('--refresh-sources', action='store_true', help='重新搜索群名，绕过已缓存 wxid')
    official=commands.add_parser('official',help='公众号发现和增量正文采集')
    official.add_argument('action',choices=['search','sync'])
    official.add_argument('--account',action='append',dest='accounts')
    official.add_argument('--since')
    official.add_argument('--until')
    official.add_argument('--backfill',action='store_true')
    official.add_argument('--limit',type=int)
    export = commands.add_parser('export', help='仅查询本地数据库，不连接微信')
    export.add_argument('--source-id', help='来源的内部 SHA256 ID，不是 wxid')
    export.add_argument('--since')
    export.add_argument('--until')
    export.add_argument('--legacy', action='store_true', help='只输出 time/speaker/content')
    export.add_argument('--output', type=Path, required=True)
    return result


def parse_time(value, timezone_name):
    if not value:
        return None
    result = datetime.fromisoformat(value)
    return result if result.tzinfo else result.replace(tzinfo=ZoneInfo(timezone_name))


async def run(args):
    overrides = {'paths': {}}
    for flag, field in [('wechat_dir', 'wechat_data_dir'), ('data_dir', 'data_dir')]:
        if getattr(args, flag) is not None:
            overrides['paths'][field] = str(getattr(args, flag).resolve())
    config = load_config(args.config, overrides)
    start = parse_time(getattr(args, 'since', None), config.app.timezone)
    end = parse_time(getattr(args, 'until', None), config.app.timezone)
    if start and end and start > end:
        raise ValueError('开始时间不能晚于结束时间')
    if args.command == 'sync' and end and not args.backfill:
        raise ValueError('--until 只能用于 --backfill')
    if args.command == 'check-config':
        from .config.check import check_config
        checks=check_config(config)
        print(json.dumps(checks,ensure_ascii=False,indent=2))
        return 1 if any(c['level']=='error' for c in checks) else 0
    from .storage.job_repository import JobRepository
    repo = JobRepository(config.paths.data_dir)
    logs = config.paths.data_dir / 'logs'
    logs.mkdir(exist_ok=True)
    logging.basicConfig(filename=logs / 'app.log', encoding='utf-8', level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(name)s %(message)s')
    if args.command == 'official':
        from threading import Event
        from .services.controller import Controller
        from .pipeline.official_service import OfficialService
        from .domain.jobs import ScreeningCriteria
        from .domain.models import now
        if args.limit is not None: config.crawler.max_articles_per_run=max(0,args.limit)
        service=Controller(config);names=args.accounts or config.sources.official_accounts.presets
        if not names: raise ValueError('请配置公众号名称')
        if args.action=='search':
            found=await service.search_official(names,Event(),lambda *a:None)
            print(json.dumps([s.model_dump() for s in found],ensure_ascii=False,indent=2));return 0
        criteria=ScreeningCriteria(start_time=start or config.screening.start_time or datetime(1970,1,1,tzinfo=ZoneInfo(config.app.timezone)),end_time=end or now())
        result=await OfficialService(open_wechat(config.paths.wechat_data_dir),service.repo,config,Event(),lambda *a:None).sync(names,criteria,args.backfill)
        print(result.model_dump_json(indent=2));return 1 if result.errors else 0
    if args.command == 'gmail':
        from .mail.gmail import GmailAccount, GmailAdapter
        account=GmailAccount(config)
        if args.client_json: account.import_client(args.client_json.read_bytes())
        if args.action=='authorize': result=await asyncio.to_thread(account.authorize)
        elif args.action=='sync':
            if not args.draft_id: raise ValueError('需要 --draft-id')
            result=(await asyncio.to_thread(GmailAdapter(repo,config).sync,args.draft_id)).model_dump(mode='json')
        else: result=account.status()
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0
    if args.command == 'demo':
        from .pipeline.demo import import_demo
        result = import_demo(repo)
        print(f"已导入 {result['inserted']} 条虚构演示消息。")
        return 0
    if args.command == 'screen':
        from .services.controller import Controller
        from .domain.jobs import ScreeningCriteria
        from threading import Event
        criteria = ScreeningCriteria(start_time=start, end_time=end, instructions=config.screening.instructions,
            filter_mode=config.screening.filter_mode, candidate_mode=config.screening.candidate_mode, cities=config.filters.cities,
            industries=config.filters.industries, include_subfields=config.filters.subfields.include,
            exclude_subfields=config.filters.subfields.exclude, minimum_score=config.screening.minimum_score)
        names = args.groups if args.groups is not None else ([] if args.official_accounts else config.sources.groups.presets)
        officials=args.official_accounts if args.official_accounts is not None else config.sources.official_accounts.presets
        if not names and not officials: raise ValueError('请指定群或公众号')
        report = await Controller(config).screen(names, criteria, Event(), lambda *args: None, args.force,officials)
        print(report.model_dump_json(indent=2))
        return 1 if report.failed else 0
    if args.command == 'export':
        count = export_jsonl(repo, args.output, legacy=args.legacy, source_id=args.source_id, start=start, end=end)
        print(f'已导出 {count} 条：{args.output.resolve()}')
        return 0
    names = args.names if args.command == 'search' else (args.groups if args.groups is not None else config.sources.groups.presets)
    if not names or any(not name.strip() for name in names):
        raise ValueError('请用 --group 指定群名，或填写 config.json 的 sources.groups.presets')
    collector = WeChatGroupCollector(open_wechat(config.paths.wechat_data_dir))
    if args.command == 'search':
        sources = await collector.resolve_sources(names)
        print(json.dumps([{**source.model_dump(), 'id': source.id} for source in sources], ensure_ascii=False, indent=2))
        return 0
    report = await SyncService(collector, repo).sync(names, start=start, end=end,
        backfill=args.backfill, refresh_sources=args.refresh_sources)
    print(report.model_dump_json(indent=2))
    return 1 if report.errors else 0


def main():
    args = parser().parse_args()
    if args.command == 'web':
        from .web.api import serve
        serve(args.config, args.port, args.open_browser)
        return 0
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        print('已中断。已提交的来源保留，下次同步可继续。')
        return 130
    except Exception as exc:
        from .mail.gmail import GmailError
        if isinstance(exc,GmailError):
            print(str(exc));return 1
        # Never echo external exception bodies (may include secrets / private paths).
        print(f'操作失败（{type(exc).__name__}）。请检查配置、微信登录状态及数据库访问权限。')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
