"""WeChat bond research command line."""
import argparse
import asyncio
from datetime import datetime, timedelta
import json
from pathlib import Path
from threading import Event
from zoneinfo import ZoneInfo
from .config.loader import load_config
from .runtime import default_config_path
ROOT = Path(__file__).resolve().parents[1]

def parser():
    result = argparse.ArgumentParser(description='微信群、私聊、公众号固收研报 → 腾讯文档')
    result.add_argument('--config', type=Path, default=default_config_path())
    commands = result.add_subparsers(dest='command', required=True)
    web = commands.add_parser('web')
    web.add_argument('--port', type=int)
    web.add_argument('--open', action='store_true', default=None, dest='open_browser')
    commands.add_parser('check-config'); commands.add_parser('check-tencent')
    diagnose=commands.add_parser('diagnose',help='离线检查环境并可导出给 AI 排查的脱敏日志')
    diagnose.add_argument('--output',type=Path)
    research = commands.add_parser('research')
    research.add_argument('--group', action='append', dest='groups')
    research.add_argument('--private', action='append', dest='private_chats')
    research.add_argument('--official', action='append', dest='official_accounts')
    research.add_argument('--since'); research.add_argument('--until')
    research.add_argument('--preview', action='store_true', help='仅采集提炼，稍后在工作台写入')
    return result

async def run(args):
    from .diagnostics import Diagnostics
    diagnostic=Diagnostics(args.config)
    if args.command == 'diagnose':
        print(json.dumps(diagnostic.report(),ensure_ascii=False,indent=2))
        if args.output:print('诊断包：'+str(diagnostic.export(args.output)))
        return 0
    config = load_config(args.config)
    if args.command == 'check-config':
        from .config.check import check_config
        print(json.dumps(check_config(config), ensure_ascii=False, indent=2)); return 0
    if args.command == 'check-tencent':
        from .tencent_docs.mcp import MCPClient
        async with MCPClient(config.tencent_docs.token.get_secret_value()) as client:
            result = await client.call('get_sheet_info', file_id=config.tencent_docs.file_id)
            print(json.dumps({'connected': True, 'sheet_count': len(result.get('sheets', []))})); return 0
    from .domain.research import ResearchCriteria
    from .pipeline.research_service import ResearchService
    tz = ZoneInfo(config.app.timezone)
    def parse(value):
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo else dt.replace(tzinfo=tz)
    end = parse(args.until) if args.until else datetime.now(tz)
    start = parse(args.since) if args.since else (end-timedelta(days=config.research.days-1)).replace(hour=0, minute=0, second=0, microsecond=0)
    groups = args.groups if args.groups is not None else config.sources.groups.presets
    private = args.private_chats if args.private_chats is not None else config.sources.private_chats.presets
    officials = args.official_accounts if args.official_accounts is not None else config.sources.official_accounts.presets
    if not (groups or private or officials): raise ValueError('请配置至少一个来源')
    result = await ResearchService(config,diagnostics=diagnostic).execute(groups, private, officials, ResearchCriteria(start_time=start, end_time=end), Event(), lambda *a: None, not args.preview)
    print(result.model_dump_json(indent=2)); return 1 if result.errors else 0

def main():
    args = parser().parse_args()
    if args.command == 'web':
        from .web.api import serve
        serve(args.config, args.port, args.open_browser); return 0
    try: return asyncio.run(run(args))
    except KeyboardInterrupt: return 130
    except Exception as exc:
        from .diagnostics import Diagnostics
        diagnostic=Diagnostics(args.config)
        event_id=diagnostic.record_exception(exc,stage='cli')
        print(diagnostic.hint(exc,'cli')+' 日志编号：'+event_id); return 1
if __name__ == '__main__': raise SystemExit(main())
