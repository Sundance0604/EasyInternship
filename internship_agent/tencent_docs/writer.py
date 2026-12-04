"""Append one dated sheet, batch values, style, and read back before success."""
import csv
import io
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo
from .mcp import MCPClient, DocsError

HEADERS = ['团队', '多空判断', '分析逻辑', '策略', '姓名']
FIELDS = ['team', 'stance', 'logic', 'strategy', 'analyst']
LOGIC_TERMS = ['资金面', 'DR001', 'DR007', 'MLF', '期限利差', '信用利差', '二永债', '城投债', '理财赎回', '股债跷跷板', '久期', '票息', '国债', '收益率']
STRATEGY_TERMS = ['关注', '建议', '配置', '优先', '买入', '卖出', '增持', '减持', '观察', '核验', '城投债', '二永债', '国开债', '国债期货', '利率互换', '中短久期', '利率债', '信用债']

def rich(text, strategy=False):
    terms = STRATEGY_TERMS if strategy else LOGIC_TERMS
    pattern = '(' + '|'.join(re.escape(x) for x in sorted(terms, key=len, reverse=True))
    if not strategy: pattern += r'|\d+(?:\.\d+)?(?:%|BP|bp|年|天|个月)?'
    pattern += ')'
    return [{'text': piece, 'bold': bool(re.fullmatch(pattern, piece)),
             'font_color': 'FFFF0000' if strategy and re.fullmatch(pattern, piece) else 'FF000000',
             'font_name': 'Microsoft YaHei'} for piece in re.split(pattern, text) if piece]

def csv_text(rows):
    output = io.StringIO(newline='')
    writer = csv.writer(output, lineterminator='\n')
    writer.writerow(HEADERS)
    for row in rows:
        values = [row[k] if k != 'analyst' else '' for k in FIELDS]
        # External/model text must remain text in spreadsheets.
        writer.writerow(["'"+v if v.lstrip().startswith(('=', '+', '-', '@')) else v for v in values])
    return output.getvalue()

async def publish_run(config, repo, run, stop, progress, client_factory=MCPClient):
    token = config.tencent_docs.token.get_secret_value()
    if not token: raise DocsError('请先配置腾讯文档 Token。')
    if stop.is_set(): raise DocsError('已停止，尚未开始写入。')
    async with client_factory(token) as sheet, client_factory(token, 'tencent-docs') as main:
        if hasattr(sheet, 'tools'):
            required = ['get_sheet_info', 'add_sheet', 'set_range_value_by_csv', 'set_cell_style',
                'set_dimension_size', 'set_border', 'set_freeze', 'get_cell_data', 'get_cell_style']
            if any(not any(x in sheet.tools for x in (name, 'sheet.'+name)) for name in required) or 'sheet.set_range_value' not in main.tools:
                raise DocsError('腾讯文档工具未就绪，尚未创建子表。')
        info = await sheet.call('get_sheet_info', file_id=config.tencent_docs.file_id)
        names = {x['sheet_name'] for x in info['sheets']}
        day = datetime.now(ZoneInfo(config.app.timezone))
        base = f'{day.month}.{day.day}'
        name, number = base, 2
        while name in names:
            name = f'{base}({number})'; number += 1
        # Persist intent BEFORE the mutation; unknown network outcome must never lead to blind retries.
        run.publication = {'name': name, 'stage': 'creating', 'verified': False}
        repo.save_run(run)
        try:
            added = await sheet.call('add_sheet', file_id=config.tencent_docs.file_id, name=name, append_index=True)
            sheet_id = added.get('sheet_id') or added.get('id')
            if not sheet_id:
                refreshed = await sheet.call('get_sheet_info', file_id=config.tencent_docs.file_id)
                sheet_id = next(x['sheet_id'] for x in refreshed['sheets'] if x['sheet_name'] == name)
            common = {'file_id': config.tencent_docs.file_id, 'sheet_id': sheet_id}
            run.publication.update(sheet_id=sheet_id, stage='writing', url=config.tencent_docs.file_url.split('?')[0]+'?tab='+sheet_id)
            repo.save_run(run)
            if stop.is_set(): raise DocsError('已停止，新子表已建立但尚未写入。')
            await sheet.call('set_range_value_by_csv', **common, start_row=0, start_col=0, csv_data=csv_text(run.rows))
            n = len(run.rows)
            area = dict(start_row=0, end_row=n, start_col=0, end_col=4)
            await sheet.call('set_cell_style', **common, **area, font_family='Microsoft YaHei', vertical_align='center', bold=False, wrap_text=False, font_color='FF000000')
            await sheet.call('set_cell_style', **common, start_row=0, end_row=0, start_col=0, end_col=4,
                bg_color='FF8CDDFA', horizontal_align='center')
            dimensions = [{'dimension_type': 'col', 'index': i, 'size': width} for i, width in enumerate([237, 336, 456, 251, 181])]
            # API row size is pt; the requested layout uses pixels at 96 dpi.
            dimensions += [{'dimension_type': 'row', 'index': 0, 'size': 18}]
            dimensions += [{'dimension_type': 'row', 'index': i, 'size': max(220, len(row['logic'])*1.1)*0.75}
                           for i, row in enumerate(run.rows, 1)]
            await sheet.call('set_dimension_size', **common, dimensions=dimensions)
            await sheet.call('set_border', **common, **area, border_color='000000', border_style='BORDER_STYLE_THIN',
                border_positions=['BORDER_POS_'+p for p in ['TOP', 'BOTTOM', 'LEFT', 'RIGHT', 'INNER_VERTICAL', 'INNER_HORIZONTAL']])
            await sheet.call('set_freeze', **common, row_count=1, col_count=0)
            values = []
            async def flush():
                if values:
                    await main.call('sheet.set_range_value', **common, values=list(values))
                    values.clear()
            for i, row in enumerate(run.rows, 1):
                for col, field in [(2, 'logic'), (3, 'strategy')]:
                    value = {'row': i, 'col': col, 'value_type': 'RICH_STRING', 'rich_string': rich(row[field], col == 3)}
                    if len(json.dumps(values+[value], ensure_ascii=False)) > 18000: await flush()
                    values.append(value)
            await flush()
            # Rich text resets wrapping: this MUST follow all rich writes.
            wrapped = dict(start_row=1, end_row=n, start_col=1, end_col=3)
            await sheet.call('set_cell_style', **common, **wrapped, wrap_text=True, vertical_align='center')
            data = await sheet.call('get_cell_data', **common, **area, return_csv=True)
            actual = list(csv.reader(io.StringIO(data['csv_data'])))
            expected = list(csv.reader(io.StringIO(csv_text(run.rows))))
            # Tencent may omit the trailing empty surname column in CSV readback.
            normalize = lambda rows: [(r+['']*5)[:5] for r in rows]
            if normalize(actual) != normalize(expected): raise DocsError('数据已写入，但回读值不一致，请核对新子表。')
            styles = await sheet.call('get_cell_style', **common, **wrapped)
            cells = styles.get('cells', [])
            if len(cells) < n*3 or any(not x.get('wrap_text', x.get('style', {}).get('wrap_text', False)) for x in cells):
                raise DocsError('数据已写入，但自动换行回读未通过，请核对新子表。')
            run.publication.update(stage='complete', verified=True, rows=n)
            run.state = 'published'
            repo.save_run(run)
            progress('published', n, n, '腾讯文档写入与回读完成')
            return run.publication
        except BaseException:
            run.state = 'publish_failed'
            repo.save_run(run)
            raise
