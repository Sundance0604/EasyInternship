"""URL cache plus durable raw article records; failures survive checkpoint advancement."""
import json
import re
from internship_agent.domain.models import RawSourceItem
from .job_repository import JobRepository

SUCCESS={'ok','manual_required','image_required'}
RETAINED=SUCCESS|{'blocked_or_verification'}

def classify_article(result):
    result=dict(result)
    text=result.get('content_text') or ''
    status=result.get('fetch_status','pending')
    if status=='ok':
        if re.search(r'回复.{0,25}(获取|获得|领取|投递|简历|邮箱)|后台.{0,12}回复',text):
            result['fetch_status']='manual_required';result['manual_reason']='原文要求回复关键词；需人工获取或核对投递方式'
        elif len(text)<180 and re.search(r'详情.{0,5}(图|海报)|见.{0,5}(图|海报)|扫码|二维码',text):
            result['fetch_status']='image_required';result['manual_reason']='正文信息较少，需人工查看图片或二维码'
        elif len(text)<80:
            result['fetch_status']='manual_required';result['manual_reason']='正文过短或仅含公众号页尾，需人工打开原文检查图片或其他招聘信息'
    if result.get('fetch_status')=='image_required':result.setdefault('manual_reason','岗位信息可能位于图片中，文字模式无法完整解析')
    return result

def unique_articles(items):
    # Read-only identity consolidation: original rows, IDs and audit links remain intact.
    from internship_agent.wechat.official_collector import article_identity
    selected={}
    for original in items:
        item=original.model_copy(deep=True)
        result=classify_article({**item.metadata,'content_text':item.content})
        result.pop('content_text',None);item.metadata.update(result)
        key=(item.source_id,article_identity(item.url,item.source_id,item.title,item.published_at))
        old=selected.get(key)
        rank=lambda r:(r.metadata.get('fetch_status') in RETAINED,len(r.content))
        if old is None or rank(item)>rank(old): selected[key]=item
    return list(selected.values())


class ArticleRepository(JobRepository):
    def __init__(self,data_dir):
        super().__init__(data_dir)
        with self.connect() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS official_article_cache(article_key TEXT PRIMARY KEY,payload TEXT NOT NULL)')

    def article_cache(self,key):
        with self.connect() as conn:
            row=conn.execute('SELECT payload FROM official_article_cache WHERE article_key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else None

    def articles(self):
        with self.connect() as conn:
            rows=conn.execute("SELECT r.payload FROM raw_items r JOIN sources s ON s.id=r.source_id WHERE s.source_type='wechat_official_account' ORDER BY r.published_at DESC").fetchall()
        return unique_articles([RawSourceItem.model_validate_json(r[0]) for r in rows])

    def raw_items(self,source_id=None,start=None,end=None):
        rows=super().raw_items(source_id,start,end)
        return [r for r in rows if r.source_type!='wechat_official_account']+unique_articles([r for r in rows if r.source_type=='wechat_official_account'])

    def save_article_result(self,key,result):
        result=classify_article(result)
        with self.connect() as conn:
            conn.execute('INSERT INTO official_article_cache VALUES (?,?) ON CONFLICT(article_key) DO UPDATE SET payload=excluded.payload',(key,json.dumps(result,ensure_ascii=False)))
            rows=conn.execute("SELECT payload FROM raw_items WHERE json_extract(payload,'$.metadata.article_key')=?",(key,)).fetchall()
            for row in rows:
                item=RawSourceItem.model_validate_json(row[0]);item.metadata.update(result)
                # Only plain text is stored, never browser HTML or image bytes.
                item.content=result.get('content_text') or item.metadata.get('abstract','')
                item.metadata.pop('content_text',None)
                conn.execute('UPDATE raw_items SET payload=? WHERE id=?',(item.model_dump_json(),item.id))
