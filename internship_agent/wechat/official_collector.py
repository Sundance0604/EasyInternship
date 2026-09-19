"""Incremental official-account cards using the verified Name2Id/MD5 mapping."""
from datetime import datetime, timezone
import html
from urllib.parse import urlsplit, parse_qs
from internship_agent.domain.models import CollectionBatch, RawSourceItem, ResolvedSource, ShardCheckpoint, SourceCheckpoint, stable_id, now
from . import official_parser as v7

def article_identity(url,account_id,title,published):
    if url:
        parsed=urlsplit(html.unescape(url));query=parse_qs(parsed.query)
        if parsed.hostname=='mp.weixin.qq.com' and all(query.get(k) for k in ('__biz','mid','idx')):
            return stable_id('official-wechat-article',query['__biz'][0],query['mid'][0],query['idx'][0])
        return stable_id('official-url',html.unescape(url).split('#')[0])
    return stable_id('official-no-url',account_id,title,published.isoformat())


class OfficialAccountCollector:
    def __init__(self, db):
        self.db=db
        self.accounts=None

    def mapped_accounts(self):
        if self.accounts is None:
            self.accounts,self.diagnostics=v7.load_biz_accounts(self.db,v7.load_contact_names(self.db))
        return self.accounts

    async def resolve_sources(self,names):
        found={}
        accounts=self.mapped_accounts()
        for name in names:
            matches=[a for a in accounts if name in (a['id'],a['name'])]
            if not matches: matches=[a for a in accounts if name.lower() in a['name'].lower()]
            for a in matches:
                s=ResolvedSource(source_type='wechat_official_account',source_name=a['name'],external_id=a['id'])
                found[s.id]=s
        return list(found.values())

    async def collect_batch(self,source,checkpoint,start=None,end=None):
        if source.source_type!='wechat_official_account': raise ValueError('Expected official account')
        cp=checkpoint.model_copy(deep=True) if checkpoint else SourceCheckpoint(source_id=source.id)
        if cp.source_id!=source.id: raise ValueError('Checkpoint mismatch')
        items={}
        mapped=[a for a in self.mapped_accounts() if a['id']==source.external_id]
        if not mapped: raise LookupError('Official account not found locally')
        for account in mapped:
            shard=str(account['rel']);previous=cp.shards.get(shard)
            conn=self.db._open(account['rel'])
            try:
                cols=v7.columns(conn,account['table'])
                local=v7.pick(cols,v7.LOCAL_ID_FIELDS);stamp=v7.pick(cols,v7.TIME_FIELDS)
                seq=v7.pick(cols,['sort_seq'])
                if not local or not stamp: raise ValueError('Missing incremental cursor/time')
                mode='sort_seq' if seq else 'local_id'
                if previous and previous.cursor_mode!=mode: raise ValueError('Cursor schema changed; backfill required')
                where=[];params=[]
                if previous:
                    if seq:
                        where.append(f'(COALESCE({v7.q(seq)},0)>? OR (COALESCE({v7.q(seq)},0)=? AND {v7.q(local)}> ?))')
                        params.extend([previous.last_sort_seq,previous.last_sort_seq,previous.last_local_id])
                    else: where.append(v7.q(local)+'>?');params.append(previous.last_local_id)
                ts=f'(CASE WHEN {v7.q(stamp)}>10000000000 THEN {v7.q(stamp)}/1000.0 ELSE {v7.q(stamp)} END)'
                for bound,op in [(start if not previous else None,'>='),(end,'<=')]:
                    if bound is not None: where.append(f'{ts}{op}?');params.append(bound.timestamp())
                sql=f'SELECT * FROM {v7.q(account["table"])}'
                if where:sql+=' WHERE '+' AND '.join(where)
                sql+=' ORDER BY '+(f'COALESCE({v7.q(seq)},0),' if seq else '')+v7.q(local)
                cursor=conn.execute(sql,params);columns=[c[0] for c in cursor.description]
                rows=[dict(zip(columns,r)) for r in cursor.fetchall()]
                for row in rows:
                    push,articles=v7.normalize_push(row,account,row[local])
                    timestamp=float(row[stamp]);timestamp=timestamp/1000 if timestamp>10000000000 else timestamp
                    published=datetime.fromtimestamp(timestamp,timezone.utc)
                    if not articles:
                        articles=[{'title':'未识别的公众号推送','url':'','abstract':'','position':1,'fetch_status':'manual_required'}]
                    for a in articles:
                        url=html.unescape(a.get('url') or '').strip() or None
                        key=article_identity(url,source.external_id,a.get('title'),published)
                        status=a.get('fetch_status') or ('pending' if url else 'no_url')
                        item=RawSourceItem(id=stable_id(source.id,key),source_type=source.source_type,source_id=source.id,source_name=source.source_name,
                            published_at=published,title=a.get('title') or '',url=url,content=a.get('abstract') or '',speaker=source.source_name,raw_type='article',
                            metadata={'article_key':key,'position':a.get('position',1),'author':a.get('author',''),
                                'push_local_id':row[local],'push_server_id':push.get('server_id'),'shard':shard,
                                'fetch_status':status,'content_chars':0,'abstract':a.get('abstract','')})
                        items.setdefault(item.id,item)
                if rows:
                    last=rows[-1];cp.shards[shard]=ShardCheckpoint(last_local_id=last[local],last_sort_seq=last.get(seq,0) or 0,cursor_mode=mode)
            finally:conn.close()
        cp.last_collected_at=now()
        return CollectionBatch(source=source,items=list(items.values()),checkpoint=cp)
