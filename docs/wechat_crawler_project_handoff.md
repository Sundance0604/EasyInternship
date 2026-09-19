# 微信公众号抓取代码与项目现状说明

## 1. 项目目标

当前项目用于自动发现和整理实习信息。

主要信息源：

```text
微信公众号推送
微信群聊
```

目标流程：

```text
微信本地数据
    ↓
提取招聘信息
    ↓
获取公众号文章正文
    ↓
LLM 判断是否符合目标岗位
    ↓
提取公司 / 部门 / 岗位 / 地点 / 邮箱 / 投递格式
    ↓
生成求职邮件
    ↓
Gmail Draft
    ↓
用户人工确认后发送
```

当前 MVP：

```text
TEXT ONLY
```

暂时不自动处理：

- 招聘信息只存在于图片中的情况
- 需要回复公众号关键词才能获得邮箱或投递方式的情况

这两类应保留记录并标记为 `manual_required` 或 `image_required`，不要直接丢弃。

---

## 2. 微信公众号本地数据库

核心依赖：

```python
from wechatauto import WeChatDB
```

当前微信 PC 端公众号消息的关键数据库：

```text
biz_message_0.db
```

---

## 3. 微信 4.x 公众号数据库结构

最初错误假设：

```text
所有公众号消息在一张表中
+
通过 talker 字段区分公众号
```

实际结构是：

```text
一个公众号 / 会话
≈
一张独立 Msg_xxxxxxxxx 表
```

`biz_message_0.db` 中存在：

```text
Name2Id
```

主要字段：

```text
user_name
is_session
```

同时存在大量：

```text
Msg_<32 hex chars>
```

消息表。

---

## 4. 已确认的公众号表映射关系

已经实测确认：

```python
md5(user_name.encode()).hexdigest()
```

对应：

```text
Msg_<md5>
```

实际测试结果：

```text
name2id_rows: 107
msg_table_count: 97
matched_by_md5: 97
unmatched_msg_tables: 0
```

即：

```text
97 / 97 完全映射成功
```

因此这一部分已经验证，不要重新设计。

---

## 5. Msg 表结构

典型表：

```text
Msg_18643782a61ce5f66c6e2054e5c19270
```

字段包括：

```text
local_id
server_id
local_type
sort_seq
real_sender_id
create_time
status
upload_status
download_status
server_seq
origin_source
source
message_content
compress_content
packed_info_data
WCDB_CT_message_content
WCDB_CT_source
```

当前主要使用：

```text
create_time
message_content
compress_content
```

---

## 6. 一条数据库记录不等于一篇公众号文章

公众号一次 push 可能包含：

```text
Push
├── Article 1 头条
├── Article 2 次条
├── Article 3 次条
...
```

所以：

```text
1 DB record
!=
1 article
```

必须解析 push XML 中全部 `<item>`。

旧版只读取第一篇头条的问题已经修复。

当前应拆分为：

```text
push
↓
article 1
article 2
article 3
...
```

每篇文章保存：

```text
push_time
position
title
url
abstract
author
```

其中：

```text
position = 1
```

表示头条。

```text
position = 2
```

表示第一篇次条。

---

## 7. 本地数据不是公众号完整历史库

`biz_message_0.db` 更准确的含义是：

```text
当前 PC 微信客户端本地收到并缓存的公众号 push
```

数据起点受以下因素影响：

```text
关注公众号时间
当前电脑开始使用微信的时间
本地数据是否被清理
```

因此公众号历史文章数量少，不一定是 bug。

---

## 8. 已放弃的网页抓取方案

最初尝试：

```text
requests
+
BeautifulSoup
```

实测：

```text
252 articles
Text fetched successfully: 0/252
Blocked / verification: 248
```

因此：

```text
不要重新使用 requests 作为微信公众号正文主抓取方式
```

问题不在 BeautifulSoup 本身，而在裸 HTTP 访问模型容易触发微信验证。

---

## 9. 当前正式正文抓取方案

使用：

```text
DrissionPage
+
Chromium
```

流程：

```text
article URL
↓
真实 Chromium
↓
加载微信公众号文章
↓
等待 DOM
↓
读取 #js_content
↓
.text
↓
得到纯文字正文
```

核心逻辑：

```python
node = tab.ele('#js_content', timeout=0)

if node:
    text = node.text
```

最终只保存：

```text
纯文字
```

不保存：

```text
HTML
CSS
JavaScript
图片
```

---

## 10. 不能一次性打开全部 URL

曾测试：

```text
252 URLs
→ 252 Chromium tabs
```

结果 Chromium / DrissionPage CDP 会卡死。

典型错误：

```text
TimeoutError
Page.getFrameTree
可能是浏览器卡了
```

因此禁止无界并发。

---

## 11. 当前稳定并发模型

当前方案：

```text
max_tabs = 20
```

采用：

```text
bounded concurrency
+
sliding window
```

不是固定 batch。

流程：

```text
先打开 20 个 URL
        ↓
持续轮询 active tabs
        ↓
某个 tab 正文加载完成
        ↓
读取 #js_content.text
        ↓
关闭该 tab
        ↓
立即补入下一个 URL
```

始终满足：

```text
active_tabs <= 20
```

不要改成：

```text
20 个一批
等待全部结束
再开下一批
```

因为慢页面会拖累整个 batch。

正确行为是：

```text
谁先完成
谁释放 slot
谁立即被下一个 URL 替换
```

---

## 12. 当前实测结果

测试公众号：

```text
清北资源
```

一次运行结果：

```text
Total articles: 252

Text fetched successfully:
248 / 252

Blocked / verification:
0

Total extracted text chars:
155874
```

Articles per push 示例：

```text
[7, 7, 7, 7, 7, 7, ...]
```

说明：

1. 多文章解析正常
2. DrissionPage 抓正文正常
3. 20-tab sliding window 正常
4. 没有触发 verification
5. 抓取链路已可投入 LLM 阶段

不要大改当前已经跑通的抓取逻辑。

---

## 13. 当前输出文件

输出目录：

```text
D:\download\official_account_output\
```

主要文件：

```text
official_account_<公众号>_articles_with_text.json
official_account_<公众号>_articles_with_text.csv
```

建议：

```text
JSON → 后续 LLM pipeline 主要输入
CSV  → 人工查看
```

---

## 14. 每篇文章建议结构

```json
{
  "account": "清北资源",
  "account_id": "gh_xxxxx",
  "push_time": "2026-09-19 12:00:00",
  "position": 3,
  "title": "某证券公司固收研究实习生招聘",
  "url": "https://mp.weixin.qq.com/s/xxxx",
  "content_text": "纯文字正文……",
  "content_chars": 3241,
  "fetch_status": "ok"
}
```

---

## 15. 去重策略

文章层优先：

```text
URL
```

作为 unique key。

如果 URL 缺失：

```text
account_id
+
title
+
push_time
```

Push 层还可以保留：

```text
server_id
```

用于去重。

---

## 16. 后续必须支持增量读取

测试阶段可以全量扫描。

长期运行不要每天重复抓全部文章。

应保存：

```text
processed URLs
```

或：

```text
last processed server_id
```

或：

```text
last processed timestamp
```

推荐使用 SQLite：

```text
articles
jobs
drafts
processing_state
```

例如：

```text
articles
--------
id
account
title
url UNIQUE
push_time
content_text
fetch_status
processed_at
```

后续只抓新的 URL。

---

## 17. 图片与关键词回复处理

MVP：

```text
TEXT ONLY
```

如果正文类似：

```text
详情见下图
```

且正文无法提供足够岗位信息：

```text
status = image_required
```

如果正文类似：

```text
回复公众号“实习”获取投递方式
```

则：

```text
status = manual_required
```

建议结构：

```json
{
  "title": "...",
  "url": "...",
  "status": "manual_required",
  "reason": "需要回复公众号关键词获得投递方式",
  "keyword": "实习"
}
```

不要尝试自动回复公众号。

---

## 18. 下一阶段：LLM Job Extraction

输入：

```text
title
+
url
+
content_text
```

LLM 输出严格 JSON。

建议 schema：

```json
{
  "is_job_posting": true,
  "company": "",
  "department": "",
  "position": "",
  "location": [],
  "job_type": "internship",
  "job_category": [],
  "requirements": [],
  "email": [],
  "application_method": "",
  "email_subject_requirement": "",
  "resume_filename_requirement": "",
  "deadline": null,
  "manual_required": false,
  "manual_reason": null,
  "source_url": ""
}
```

---

## 19. 当前岗位筛选方向

当前主要关注：

```text
深圳
+
固收 / Fixed Income / FICC / 债券 / 信用 / 利率
```

以及：

```text
量化 / Quant
```

可以保留相关金融投研岗位。

但筛选规则必须配置化，不要写死进 crawler。

Crawler 只负责：

```text
获取信息
```

LLM / Matcher 负责：

```text
理解与筛选
```

---

## 20. 推荐模块边界

建议目录：

```text
wechat/
    db_reader.py
    official_account.py
    group_chat.py

crawler/
    wechat_article_browser.py

parser/
    article_cleaner.py
    job_extractor.py

matcher/
    job_matcher.py

email/
    gmail_auth.py
    gmail_draft.py
    email_builder.py

storage/
    database.py

config/
    settings.py
```

原则：

```text
模块隔离
低耦合
可单独测试
```

不要把微信数据库、浏览器抓取、LLM、Gmail 全写进一个脚本。

---

## 21. 当前开发原则

1. 已跑通的微信数据库映射不要重写。
2. 已跑通的多文章解析不要重写。
3. 已跑通的 DrissionPage 20-tab sliding window 不要换回 requests。
4. 第一版只处理文字。
5. 图片和公众号关键词回复进入人工队列。
6. 所有文章按 URL 去重。
7. 后续必须支持增量处理。
8. 爬虫与 Gmail 完全解耦。
9. LLM 输入使用 title + url + content_text。
10. 所有过程应支持断点续跑和失败重试。

---

## 22. 给 Codex 的关键提醒

不要重新设计公众号抓取部分。

现有链路：

```text
WeChatDB
→ Name2Id / MD5
→ 多文章拆分
→ DrissionPage
→ 20-tab sliding window
→ #js_content.text
```

已经实测：

```text
252 篇文章
248 篇正文抓取成功
0 个 verification
155874 字纯文本
```

当前任务应建立在现有逻辑上继续开发，而不是重构已经验证成功的抓取层。
