"""Clearly labelled synthetic records; safe for end-to-end demonstrations."""
from datetime import timedelta
from internship_agent.domain.models import ResolvedSource, RawSourceItem, CollectionBatch, SourceCheckpoint, stable_id, now


def import_demo(repo):
    source=ResolvedSource(source_name='演示 · 实习信息群',external_id='demo-internship@chatroom')
    published=now().replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=1)
    texts=[
        '【虚构演示】星河证券｜固收研究实习生\n地点：深圳。行业：金融；方向：固收。\n职责：跟踪债券市场，整理研究数据。要求：每周到岗3天，熟悉 Python 者优先。\n投递邮箱：careers@example.com\n邮件主题：姓名-学校-岗位-可实习时间',
        '【虚构演示】云帆科技｜AI 产品实习生\n地点：北京。行业：互联网。\n职责：参与 AI 产品需求分析和用户访谈。要求：有产品项目经验，每周4天。\n投递邮箱：intern@example.com',
        '【虚构演示】远山资本｜投行实习生\n地点：上海。行业：金融，方向：投行。\n职责：整理申报材料，进行行业分析。\n投递邮箱：jobs@example.com',
        '收到，谢谢分享！'
    ]
    items=[RawSourceItem(id=stable_id('demo-message-v1',i),source_type='wechat_group',source_id=source.id,
        source_name=source.source_name,published_at=published+timedelta(minutes=i*5),speaker=f'演示用户{i+1}',
        content=text,raw_type=1,metadata={'demo':True,'sender_wxid':f'demo-{i}','sort_seq':i,'local_id':i}) for i,text in enumerate(texts)]
    repo.cache_sources(source.source_name,[source])
    count=repo.commit_batch(CollectionBatch(source=source,items=items,checkpoint=SourceCheckpoint(source_id=source.id)),advance=False)
    return {'inserted':count,'source':source}
