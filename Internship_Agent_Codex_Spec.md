# Internship Agent：微信实习信息自动采集、AI 筛选与 Gmail 草稿生成系统
## Codex 实现规格 / Architecture & Functional Specification

> 目标：基于现有微信群聊天记录读取脚本，开发一个模块化、本地优先、可增量更新的桌面应用。
>
> 核心工作流：
>
> **微信本地数据 → 群聊/公众号增量采集 → 招聘信息结构化 → 按用户条件 AI 逐条评估 → 保存筛选结果 → 通过 Gmail 集成生成邮件草稿 → 用户最终人工审核发送。**
>
> 本文档是给 Codex 的直接开发规格。请优先保证模块边界、可测试性、增量更新、幂等性与可替换性，不要把 UI、微信读取、LLM、邮件发送写成一个大脚本。

---

# 1. 项目目标

实现一个面向个人求职的 `Internship Agent`，自动处理用户已经接触到的微信实习信息。

主要信息源：

1. 微信群聊
2. 微信公众号 / 订阅号
3. 后续可扩展的信息源，例如邮件、网页、Telegram、招聘网站等

第一阶段只实现：

- 微信群聊
- 微信公众号
- AI 识别与筛选
- 本地存储
- Gmail 草稿生成
- 图形化 UI

系统必须支持：

- 用户指定多个微信群；
- 用户指定多个公众号；
- JSON 配置文件提供默认项；
- UI 可以选择 JSON 中预设的群/公众号，也可以临时新增；
- 用户指定筛选时间范围；
- 用户指定城市、行业、子领域、排除项；
- LLM API Key / Model / Base URL 从 JSON 读取，也允许 UI 覆盖；
- 每次 AI 筛选严格以“一条职位信息”为一个任务；
- 多条职位之间并发处理；
- 所有采集信息和筛选结果保存在项目根目录下的数据目录；
- 保存每个信息源的增量同步时间戳；
- 下一次运行只采集新增内容，但允许用户对历史已采集数据重新筛选；
- 通过 Gmail 集成创建 Draft；
- **默认不自动发送邮件**，最终发送动作由用户确认。

---

# 2. 现有代码基线

现有脚本：

```text
export_wechat_group_v1.py
```

该脚本已经解决微信群读取中的大部分底层问题，必须优先复用，而不是重写。

现有能力包括：

- 初始化 `WeChatDB`
- 读取本人微信信息
- 搜索微信群
- 读取联系人昵称
- 按微信群 `wxid` 计算消息表名
- 遍历 `message_*.db` shard
- 根据不同微信版本动态读取 message 表字段
- ZSTD 解压
- 识别发送者
- 从 `message_content / compress_content / source / packed_info_data` 中提取 sender
- 使用 `filehelper` 补充本人 sender id
- 清理文本消息
- 识别图片、语音、视频、卡片、系统消息等
- 输出规范化三字段：

```json
{
  "time": "2026-09-18 10:30:00",
  "speaker": "某同学",
  "content": "某券商深圳固收实习招聘……"
}
```

### 2.1 重构原则

不要直接继续向 `export_wechat_group_v1.py` 堆功能。

将其中可复用逻辑逐步抽出为：

```text
wechat/
├── db.py
├── common.py
├── group_resolver.py
├── sender_resolver.py
├── message_parser.py
└── group_collector.py
```

现有脚本保留为：

```text
legacy/export_wechat_group_v1.py
```

或改造成调用新模块的 CLI wrapper。

### 2.2 必须保持的兼容性

重构后，群聊采集模块至少应保持：

```json
{
  "time": "...",
  "speaker": "...",
  "content": "..."
}
```

这三个字段的语义不变。

允许新增：

```json
{
  "source_type": "wechat_group",
  "source_name": "...",
  "source_id": "...",
  "message_id": "...",
  "raw_type": 1,
  "collected_at": "..."
}
```

但不能破坏原始三字段兼容性。

---

# 3. 核心设计原则

## 3.1 强模块化

以下模块之间不得直接互相读取内部状态：

```text
Collector
    ↓
Normalizer
    ↓
Candidate Builder
    ↓
Job Extractor
    ↓
Filter Engine
    ↓
LLM Evaluator
    ↓
Result Store
    ↓
Mail Adapter
    ↓
UI
```

模块之间只通过明确的数据模型通信。

---

## 3.2 本地优先

以下内容默认只保存在本地：

- 微信原始消息
- 公众号文章正文
- 用户筛选条件
- LLM API Key
- 简历
- AI 筛选结果
- 邮件草稿元数据

只有明确需要 AI 判断的单条招聘信息，才发送给用户配置的大模型 API。

不要把整个聊天记录一次性上传。

---

## 3.3 一条职位 = 一个 AI 任务

**严格要求：职位匹配/评估阶段，每次 LLM 请求只允许包含一个 `JobPosting`。**

禁止：

```text
一次 prompt 输入 20 个岗位，再要求模型一起打分
```

必须：

```text
JobPosting A → Prompt A
JobPosting B → Prompt B
JobPosting C → Prompt C
```

然后通过并发控制提升速度。

---

## 3.4 增量采集与筛选时间范围必须分离

系统维护两种完全不同的时间概念。

### A. Source Checkpoint

表示：

> 某个微信群 / 公众号上次采集到哪里。

例如：

```json
{
  "source_id": "xxx@chatroom",
  "last_collected_at": "2026-09-18T15:33:20+08:00",
  "last_sort_seq": 188234123
}
```

用于增量采集。

### B. Screening Time Range

表示：

> 用户这次想筛选哪个时间范围内的招聘信息。

例如：

```text
2026-09-01 ~ 2026-09-18
```

用户可以随时重新筛历史数据。

因此：

```text
Collection Checkpoint != Screening Time Range
```

绝不能因为 `last_sync_at` 已经到了 9 月 18 日，就阻止用户重新筛选 9 月 1 日的岗位。

---

## 3.5 幂等性

重复点击：

```text
同步
筛选
生成邮件
```

都不能制造重复数据。

每个对象必须有稳定的 dedupe key。

---

# 4. 推荐技术栈

优先 Python。

```text
Python >= 3.11

UI
├── PySide6（推荐）
└── 或 NiceGUI / Flet

Data
├── SQLite
├── JSON / JSONL
└── pathlib

Async
├── asyncio
├── httpx
└── asyncio.Semaphore

LLM
├── OpenAI-compatible API abstraction
└── provider adapter

WeChat
└── 现有 wechatauto / WeChatDB

Validation
└── pydantic

Logging
└── logging / structlog

Testing
└── pytest
```

### UI 推荐

优先：

```text
PySide6
```

原因：

- Windows 本地桌面应用更自然；
- 方便文件选择；
- 适合表格、下拉框、多选；
- 可以做后台线程 / async worker；
- 不依赖浏览器。

业务层禁止依赖 PySide6。

---

# 5. 项目目录结构

推荐：

```text
internship_agent/
│
├── app.py
├── config.json
├── README.md
├── requirements.txt
├── pyproject.toml
│
├── config/
│   ├── loader.py
│   ├── schema.py
│   └── defaults.py
│
├── domain/
│   ├── models.py
│   ├── enums.py
│   └── exceptions.py
│
├── wechat/
│   ├── db.py
│   ├── common.py
│   ├── message_parser.py
│   ├── sender_resolver.py
│   ├── group_resolver.py
│   ├── group_collector.py
│   ├── official_account_resolver.py
│   └── official_account_collector.py
│
├── collectors/
│   ├── base.py
│   └── registry.py
│
├── pipeline/
│   ├── normalizer.py
│   ├── candidate_builder.py
│   ├── job_extractor.py
│   ├── deduplicator.py
│   ├── filter_engine.py
│   ├── screening_service.py
│   └── orchestration.py
│
├── llm/
│   ├── base.py
│   ├── openai_compatible.py
│   ├── prompts.py
│   ├── evaluator.py
│   ├── parser.py
│   ├── retry.py
│   └── concurrency.py
│
├── storage/
│   ├── database.py
│   ├── repositories.py
│   ├── checkpoints.py
│   ├── json_export.py
│   └── migrations/
│
├── mail/
│   ├── base.py
│   ├── gmail_adapter.py
│   ├── draft_builder.py
│   └── outbound_queue.py
│
├── ui/
│   ├── main_window.py
│   ├── controllers.py
│   ├── workers.py
│   ├── pages/
│   │   ├── dashboard.py
│   │   ├── sources.py
│   │   ├── filters.py
│   │   ├── results.py
│   │   └── settings.py
│   └── widgets/
│
├── data/
│   ├── internship_agent.db
│   ├── raw/
│   │   ├── groups/
│   │   └── official_accounts/
│   ├── extracted/
│   ├── screening/
│   ├── mail_queue/
│   └── logs/
│
├── tests/
│   ├── unit/
│   ├── integration/
│   └── fixtures/
│
└── legacy/
    └── export_wechat_group_v1.py
```

---

# 6. 配置文件

默认配置文件：

```text
config.json
```

必须允许 UI 读取并展示。

示例：

```json
{
  "app": {
    "timezone": "Asia/Shanghai",
    "max_concurrency": 8,
    "request_timeout_seconds": 60,
    "retry_count": 3
  },

  "paths": {
    "wechat_data_dir": "D:\\WeChatData",
    "resume_path": ".\\resume.pdf",
    "data_dir": ".\\data"
  },

  "llm": {
    "provider": "openai_compatible",
    "base_url": "https://api.example.com/v1",
    "api_key": "YOUR_API_KEY",
    "model": "YOUR_MODEL",
    "temperature": 0.1
  },

  "sources": {
    "groups": {
      "presets": [
        "深圳实习群",
        "金融实习信息群",
        "量化求职群"
      ]
    },

    "official_accounts": {
      "presets": [
        "金融小伙伴",
        "CareerIn",
        "实习僧"
      ]
    }
  },

  "filters": {
    "cities": [
      "深圳",
      "北京"
    ],

    "industries": [
      "金融",
      "互联网"
    ],

    "subfields": {
      "include": [
        "AI投研",
        "固收"
      ],
      "exclude": [
        "投行"
      ]
    }
  },

  "screening": {
    "minimum_score": 70,
    "generate_draft_above_score": 80
  },

  "mail": {
    "provider": "gmail",
    "auto_send": false
  }
}
```

---

# 7. 配置优先级

配置优先级：

```text
UI 当前输入
    >
config.json
    >
代码默认值
```

例如：

`config.json`：

```json
{
  "filters": {
    "cities": ["深圳", "北京"]
  }
}
```

UI 默认显示：

```text
☑ 深圳
☑ 北京
```

用户本次临时改成：

```text
☑ 深圳
☐ 北京
☑ 上海
```

本次任务使用：

```json
["深圳", "上海"]
```

除非用户点击：

```text
保存为默认配置
```

否则不要自动覆盖 `config.json`。

---

# 8. API Key 安全要求

用户明确要求支持：

```text
从 JSON 读取 API KEY
```

必须支持。

但同时：

- `config.json` 默认加入 `.gitignore`
- 日志严禁打印完整 API Key
- UI 中 API Key 使用 password mask
- 错误信息不得回显 Key
- Debug dump 不得保存 Key
- 可额外支持环境变量覆盖，但不能取消 JSON Key 支持

例如：

```python
api_key = (
    os.getenv("INTERNSHIP_AGENT_API_KEY")
    or config.llm.api_key
)
```

---

# 9. Domain Models

使用 Pydantic。

## 9.1 RawSourceItem

```python
class RawSourceItem(BaseModel):
    id: str
    source_type: Literal[
        "wechat_group",
        "wechat_official_account"
    ]

    source_id: str
    source_name: str

    published_at: datetime
    collected_at: datetime

    speaker: str | None = None
    title: str | None = None
    content: str

    url: str | None = None

    raw_type: str | int | None = None
    metadata: dict = {}
```

---

## 9.2 JobCandidate

表示“疑似一条招聘信息”。

```python
class JobCandidate(BaseModel):
    id: str

    source_item_ids: list[str]

    source_type: str
    source_name: str

    published_at: datetime

    raw_text: str

    title_hint: str | None = None
    url: str | None = None
```

---

## 9.3 JobPosting

结构化职位。

```python
class JobPosting(BaseModel):
    id: str

    company: str | None
    department: str | None
    role: str | None

    cities: list[str]
    industries: list[str]
    subfields: list[str]

    job_type: str | None

    requirements: list[str]
    responsibilities: list[str]

    email: str | None
    email_subject_rule: str | None

    deadline: datetime | None

    source_type: str
    source_name: str
    source_url: str | None
    source_published_at: datetime

    raw_text: str

    fingerprint: str
```

---

## 9.4 ScreeningCriteria

```python
class ScreeningCriteria(BaseModel):
    cities: list[str]
    industries: list[str]

    include_subfields: list[str]
    exclude_subfields: list[str]

    start_time: datetime
    end_time: datetime

    minimum_score: int = 0
```

### 子领域规则

如果：

```json
"include_subfields": []
```

含义：

```text
所有子领域均允许
```

不是：

```text
没有子领域匹配
```

例如：

```text
行业 = 金融
include_subfields = []
exclude_subfields = ["投行"]
```

含义：

> 金融行业全部都可以，但排除投行。

---

## 9.5 ScreeningResult

```python
class ScreeningResult(BaseModel):
    id: str

    job_id: str

    matched: bool
    score: int

    city_match: bool
    industry_match: bool
    subfield_match: bool

    detected_city: list[str]
    detected_industry: list[str]
    detected_subfield: list[str]

    reasons: list[str]
    risks: list[str]

    recommended_resume_focus: list[str]

    evaluated_at: datetime

    model_name: str
    prompt_version: str
```

---

# 10. 本地存储设计

推荐：

```text
SQLite = 真正的数据源
JSON/JSONL = 调试、审计和人工查看
```

不要把所有状态只存 JSON。

---

## 10.1 SQLite Tables

至少：

```text
sources
source_checkpoints
raw_items
job_candidates
job_postings
screening_runs
screening_results
mail_drafts
app_runs
```

---

## 10.2 sources

```text
id
source_type
source_name
external_id
enabled
created_at
updated_at
```

---

## 10.3 source_checkpoints

```text
source_id
last_collected_at
last_sort_seq
last_local_id
last_external_message_id
updated_at
```

不同来源可使用不同 checkpoint 字段。

---

## 10.4 raw_items

保存所有实际采集到的数据。

不管最后是否被识别为招聘，都保留。

---

## 10.5 数据文件

同时可导出：

```text
data/raw/groups/2026-09-18.jsonl
data/raw/official_accounts/2026-09-18.jsonl

data/extracted/jobs_2026-09-18.jsonl

data/screening/run_20260918_203011.json
```

---

# 11. Dedupe / Fingerprint

每条原始消息：

```text
source_type
+
source_id
+
message id / sort_seq / local_id
```

形成唯一键。

例如：

```python
sha256(
    f"{source_type}|{source_id}|{sort_seq}|{local_id}"
)
```

职位 dedupe：

```text
normalized company
+
normalized role
+
normalized city
+
normalized contact email
+
normalized raw text hash
```

不要仅按标题去重。

---

# 12. 微信群采集模块

## 12.1 接口

```python
class SourceCollector(Protocol):

    async def resolve_sources(
        self,
        names: list[str]
    ) -> list[ResolvedSource]:
        ...

    async def collect(
        self,
        source: ResolvedSource,
        checkpoint: SourceCheckpoint | None
    ) -> list[RawSourceItem]:
        ...
```

---

## 12.2 WeChatGroupCollector

优先复用现有代码。

不要复制粘贴整个旧脚本。

应该抽出：

```text
find_groups()
load_contact_names()
read_message_rows()
learn_shard_sender_map()
explicit_sender_from_row()
clean_group_content()
format_time()
```

并在 collector 中组合使用。

---

## 12.3 多群支持

当前旧脚本是：

```text
输入一个关键词
→ 选择一个群
→ 导出一个群
```

新版本必须支持：

```text
一次选择 N 个群
```

UI：

```text
[群聊来源]

预设群：
☑ 深圳实习群
☑ 金融实习信息群
☐ 量化求职群

添加群：
[____________________] [搜索]

搜索结果：
☑ 港中深实习群
```

最终：

```python
selected_groups: list[ResolvedSource]
```

---

## 12.4 群名解析

配置文件只保存：

```text
人类可读群名 / 搜索关键词
```

首次运行后应该在 `sources` 表缓存：

```text
name
wxid
```

例如：

```json
{
  "source_name": "深圳实习群",
  "external_id": "123456789@chatroom"
}
```

后续优先用 `wxid`。

群名变化时仍可识别。

---

## 12.5 群消息增量读取

不要每次完整导出 10 万条。

第一次：

```text
无 checkpoint
→ 读取用户筛选时间范围所需历史
```

后续：

```text
有 checkpoint
→ WHERE sort_seq > last_sort_seq
```

如果底层接口不方便 SQL 条件读取，至少先按 shard 缩小范围，再过滤。

成功持久化数据以后，才更新 checkpoint。

顺序：

```text
collect
→ normalize
→ DB commit
→ update checkpoint
```

不能：

```text
collect
→ update checkpoint
→ DB 写入失败
```

否则会丢数据。

---

# 13. 公众号采集模块

必须和群聊模块独立：

```text
OfficialAccountCollector
```

不要把公众号逻辑写入：

```text
WeChatGroupCollector
```

---

## 13.1 UI 交互

与群聊一致。

```text
[公众号来源]

预设：
☑ 金融小伙伴
☑ CareerIn
☐ 某招聘公众号

添加：
[____________________] [搜索]
```

JSON 中已有项：

```text
自动出现在多选下拉 / checklist
```

UI 新输入项：

```text
只作用于当前 session
```

用户可以点击：

```text
保存到默认配置
```

---

## 13.2 Resolver

提供：

```python
OfficialAccountResolver.search(keyword)
```

返回：

```python
ResolvedSource(
    source_type="wechat_official_account",
    source_name="金融小伙伴",
    external_id="gh_xxxxx"
)
```

---

## 13.3 Collector

目标是从本地微信已有数据中读取：

- 公众号名称
- 文章标题
- 发布时间
- URL
- 摘要
- 正文，如果本地存在
- 唯一消息 id

输出：

```python
RawSourceItem
```

---

## 13.4 文章正文获取

若本地只有：

```text
title + url
```

则由：

```text
OfficialArticleFetcher
```

负责获取正文。

该组件仍属于采集层。

接口：

```python
class ArticleFetcher:

    async def fetch(
        self,
        url: str
    ) -> ArticleContent:
        ...
```

它不应该了解：

- AI
- 用户求职偏好
- Gmail
- 筛选规则

---

## 13.5 公众号增量同步

每个公众号独立维护 checkpoint。

禁止使用一个全局：

```text
last_public_account_sync
```

因为不同公众号的数据更新时间不同。

应该：

```text
公众号 A → checkpoint A
公众号 B → checkpoint B
公众号 C → checkpoint C
```

---

# 14. Candidate Builder

微信群招聘信息常有以下情况：

### 情况 A

一条消息就是完整 JD。

### 情况 B

同一个人在 30 秒内连续发：

```text
消息 1：公司介绍
消息 2：岗位要求
消息 3：投递邮箱
```

如果直接每条消息送 AI，会把一个岗位拆坏。

因此先建立：

```text
CandidateBuilder
```

用规则聚合。

例如：

```text
same source
AND
same speaker
AND
time gap <= 120 seconds
AND
招聘关键词 / 联系方式 / 卡片关联
```

组合为一个：

```python
JobCandidate
```

这一步优先使用确定性规则。

---

# 15. 招聘信息初筛

不要把微信群所有：

```text
“哈哈哈”
“收到”
“谢谢”
```

发送给 LLM。

先做低成本 heuristic。

关键词示例：

```text
招聘
实习
intern
internship
岗位
简历
投递
招聘邮箱
base
日常实习
暑期
量化
研究
固收
开发
```

邮箱 regex：

```text
xxx@xxx.com
```

职位关键词：

```text
研究员
实习生
开发
交易
研究
quant
engineer
```

如果：

```text
无招聘关键词
无邮箱
无招聘卡片
```

则默认不进入 AI extractor。

必须允许未来调整。

---

# 16. Job Extractor

负责：

```text
JobCandidate
→
JobPosting
```

可能一条公众号文章包含多个岗位。

因此 `JobExtractor` 可以输出：

```python
list[JobPosting]
```

注意：

> “一次 prompt 只读一条职位信息”的硬约束主要作用于 **Screening / Evaluation**。

对于一篇包含多个职位的公众号文章，Extractor 的职责是先拆分为独立 `JobPosting`。

拆分完成后：

```text
Job A
Job B
Job C
```

后续任何匹配评估都必须独立调用。

---

# 17. 基础规则筛选

在调用 LLM 之前，先应用确定性规则。

例如用户条件：

```text
城市：
深圳 + 北京

行业：
金融 + 互联网

子领域 include：
AI投研 + 固收

子领域 exclude：
投行
```

规则：

## 17.1 城市

职位城市明显为：

```text
上海
```

并且用户仅允许：

```text
深圳 / 北京
```

则：

```text
hard reject
```

无需调用昂贵 LLM evaluator。

如果职位城市未知：

```text
进入 AI
```

---

## 17.2 行业

明确为：

```text
制造业
```

但用户仅允许：

```text
金融 / 互联网
```

则可以 hard reject。

不确定则 AI。

---

## 17.3 子领域 include

如果 include：

```text
["AI投研", "固收"]
```

代表：

```text
优先接受这些方向。
```

如果为空：

```text
[]
```

代表：

```text
不限制子领域。
```

---

## 17.4 子领域 exclude

例如：

```text
["投行"]
```

如果明确属于投行：

```text
reject
```

exclude 优先级高于 include。

---

# 18. AI Screening Service

## 18.1 一职位一 Prompt

严格：

```python
async def evaluate_job(
    job: JobPosting,
    criteria: ScreeningCriteria,
    resume_context: ResumeContext
) -> ScreeningResult:
    ...
```

禁止传：

```python
jobs: list[JobPosting]
```

给单次 evaluator。

---

## 18.2 并发

假设需要筛 100 个岗位。

禁止：

```text
Job 1 完成后才开始 Job 2
```

使用：

```python
asyncio
+
Semaphore
```

例如：

```python
semaphore = asyncio.Semaphore(
    config.app.max_concurrency
)
```

默认：

```text
8
```

用户可配置。

---

## 18.3 并发要求

每个 job 是独立 task：

```text
Task 1 → Job A
Task 2 → Job B
Task 3 → Job C
...
```

收集：

```python
await asyncio.gather(...)
```

但必须：

- 限流
- timeout
- retry
- backoff
- 单个失败不能让整批失败

状态：

```text
pending
running
success
failed
retrying
```

---

# 19. LLM Provider 抽象

不要把 OpenAI SDK 写死在业务逻辑。

定义：

```python
class LLMClient(Protocol):

    async def structured_completion(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[BaseModel]
    ) -> BaseModel:
        ...
```

实现：

```text
OpenAICompatibleClient
```

配置：

```json
{
  "base_url": "...",
  "api_key": "...",
  "model": "..."
}
```

这样以后可以换：

- OpenAI
- DeepSeek
- Qwen
- Gemini compatible gateway
- 本地模型
- 其他 OpenAI-compatible provider

---

# 20. Prompt：职位筛选

建议保存在：

```text
llm/prompts.py
```

并带版本号：

```text
SCREENING_PROMPT_VERSION = "1.0"
```

示例 System Prompt：

```text
你是一个职位匹配分析器。

你每次只会收到一个职位。
必须严格依据输入职位和用户筛选条件判断。
不要把不存在的信息补充出来。

输出必须符合指定 JSON Schema。

判断顺序：
1. 城市
2. 行业
3. 子领域
4. 排除项
5. 用户履历与岗位要求匹配程度

如果信息未知，明确标记 unknown，不要猜测。
```

User Prompt：

```text
[职位]

公司：
{company}

岗位：
{role}

城市：
{cities}

行业：
{industries}

子领域：
{subfields}

岗位要求：
{requirements}

岗位职责：
{responsibilities}

原始招聘信息：
{raw_text}


[用户筛选条件]

城市：
{target_cities}

行业：
{target_industries}

优先子领域：
{include_subfields}

排除子领域：
{exclude_subfields}


[用户简历摘要]

{resume_context}
```

输出：

```json
{
  "matched": true,
  "score": 87,

  "city_match": true,
  "industry_match": true,
  "subfield_match": true,

  "detected_city": [
    "深圳"
  ],

  "detected_industry": [
    "金融"
  ],

  "detected_subfield": [
    "固收"
  ],

  "reasons": [
    "..."
  ],

  "risks": [
    "..."
  ],

  "recommended_resume_focus": [
    "..."
  ]
}
```

---

# 21. AI 评分原则

LLM score 只是辅助排序。

建议：

```text
0-100
```

但系统不能只保存总分。

必须保存：

```text
为什么匹配
为什么不匹配
风险
识别出的城市
识别出的行业
识别出的子领域
```

方便用户检查 AI 是否误判。

---

# 22. 时间范围

UI 必须支持：

```text
开始时间
结束时间
```

例如：

```text
2026-09-01 00:00
~
2026-09-18 23:59
```

筛选 SQL 优先：

```sql
WHERE source_published_at >= ?
AND source_published_at <= ?
```

不是重新请求微信。

如果该时间范围本地尚未采集：

```text
UI 提示：
当前本地数据不完整，是否同步该时间范围？
```

---

# 23. UI 设计

主窗口建议分五页。

```text
Dashboard
Sources
Filters
Results
Settings
```

---

## 23.1 Dashboard

显示：

```text
今日新增微信消息：1,281
今日公众号文章：34

疑似招聘信息：83
结构化岗位：57

通过基础规则：21
AI 推荐：12

已生成 Gmail 草稿：6
```

显示最近一次：

```text
同步时间
筛选时间
错误数
```

按钮：

```text
[同步微信]
[运行筛选]
[同步并筛选]
```

---

## 23.2 Sources 页面

两个区域：

### 群聊

```text
预设群聊
☑ 深圳实习群
☑ 金融实习信息群
☐ 港中深就业群

[添加群名]
[搜索]
```

### 公众号

```text
预设公众号
☑ 金融小伙伴
☑ CareerIn
☐ 实习僧

[添加公众号]
[搜索]
```

每项显示：

```text
名称
解析后的 wxid / gh_id
最后同步
新增条数
状态
```

---

## 23.3 Filters 页面

### 时间

```text
[2026-09-01] ~ [2026-09-18]
```

### 城市

可输入 tag：

```text
深圳
北京
```

### 行业

```text
金融
互联网
```

### 子领域 include

```text
AI投研
固收
```

### 子领域 exclude

```text
投行
```

说明：

```text
如果“优先子领域”为空，则不限制子领域。
排除项始终优先。
```

---

## 23.4 Results 页面

Table：

```text
Score | 公司 | 岗位 | 城市 | 行业 | 子领域 | 来源 | 时间 | 邮件
```

例如：

```text
92 | 中金财富 | 固收研究实习 | 深圳 | 金融 | 固收 | 微信群 | 09-18 | Draft
88 | XX私募   | AI研究实习   | 深圳 | 金融 | AI投研 | 公众号 | 09-18 | -
```

支持：

```text
按分数排序
按时间排序
按城市过滤
按行业过滤
只看推荐
只看有邮箱
只看未生成邮件
```

点击职位：

```text
左侧：原始招聘信息
中间：结构化 JobPosting
右侧：AI 匹配解释
```

按钮：

```text
[生成邮件草稿]
[忽略]
[标记已投]
[重新评估]
```

---

# 24. 邮件模块

邮件必须是独立模块：

```text
mail/
```

业务层只产生：

```python
MailDraftRequest
```

例如：

```python
class MailDraftRequest(BaseModel):
    job_id: str

    to: list[str]
    subject: str
    body: str

    attachment_paths: list[str]
```

---

# 25. Gmail 集成

目标流程：

```text
ScreeningResult
    ↓
DraftBuilder
    ↓
MailDraftRequest
    ↓
GmailAdapter
    ↓
Gmail Draft
```

默认：

```text
auto_send = false
```

永远优先创建 Draft。

---

## 25.1 重要边界

ChatGPT / Codex 环境中的 Gmail 插件或连接器：

```text
不是普通 Python package
```

因此本地项目不得写：

```python
import gmail_plugin
```

应定义：

```python
class MailAdapter(Protocol):

    async def create_draft(
        self,
        request: MailDraftRequest
    ) -> MailDraftResult:
        ...
```

然后根据实际运行环境提供实现。

### 模式 A：支持 Gmail Connector 的宿主环境

使用 Gmail connector：

```text
create draft
```

### 模式 B：本地独立应用

可实现：

```text
Gmail API + OAuth
```

### 模式 C：暂时没有 Gmail 权限

保存：

```text
data/mail_queue/*.json
```

由外部 Gmail connector 消费。

---

# 26. 邮件正文生成

邮件生成也应使用单岗位上下文。

输入：

```text
JobPosting
ScreeningResult
ResumeContext
邮件主题规则
```

输出：

```text
To
Subject
Body
Attachments
```

---

## 26.1 Subject

如果招聘信息明确要求：

```text
姓名-学校-岗位-可实习时间
```

必须优先遵守。

如果没有：

默认：

```text
{姓名}-{学校}-{岗位}-实习申请
```

---

## 26.2 正文

邮件应：

- 简短；
- 针对该岗位；
- 不虚构经历；
- 不虚构技能；
- 使用简历已有信息；
- 引用 2-3 个最相关经历；
- 不生成过长求职信。

---

# 27. Resume 模块

不要每次 AI 请求都重新完整读取 PDF。

首次：

```text
resume.pdf
→
ResumeParser
→
ResumeContext
```

缓存：

```text
data/resume_context.json
```

如果文件 hash 没变化：

```text
直接复用
```

结构：

```json
{
  "education": [],
  "internships": [],
  "projects": [],
  "skills": [],
  "finance_experience": [],
  "software_experience": []
}
```

筛选 prompt 使用压缩后的 ResumeContext。

---

# 28. Pipeline Orchestrator

主流程：

```python
async def sync_and_screen(request):
    ...
```

逻辑：

```text
1. Load Config
2. Resolve Sources
3. Load Source Checkpoints

4. Concurrent Collect
    ├── Groups
    └── Official Accounts

5. Normalize
6. Persist Raw Items
7. Update Checkpoints

8. Build Candidates
9. Extract JobPostings
10. Dedupe

11. Apply Screening Time Range
12. Apply Deterministic Filters

13. Concurrent LLM Evaluate
    Job 1 → Request 1
    Job 2 → Request 2
    ...

14. Persist Screening Results

15. For jobs above threshold:
    Build mail draft request

16. User review
17. Create Gmail drafts
```

---

# 29. 并发策略

可以有三层并发，但分别限流。

## 29.1 微信来源并发

例如：

```text
Group A
Group B
Official A
Official B
```

不要无限并发访问同一个 SQLite DB。

SQLite / WeChatDB 如果线程安全性不确定：

```text
采集层使用有限 worker
或串行 DB read
```

AI 层可以高度并发。

---

## 29.2 文章正文抓取并发

建议：

```text
max 4~8
```

---

## 29.3 AI 并发

默认：

```text
8
```

配置：

```json
{
  "app": {
    "max_concurrency": 8
  }
}
```

失败处理：

```text
429
5xx
timeout
network error
```

使用 exponential backoff。

例如：

```text
1s
2s
4s
```

带 jitter。

---

# 30. 状态保存

每个 job 的 AI 状态：

```text
not_started
queued
running
succeeded
failed
```

UI 可实时显示：

```text
AI 筛选：37 / 83
```

---

# 31. 中断恢复

如果运行到：

```text
37 / 83
```

程序退出。

重启后：

```text
已经成功的 37 条不重新请求
剩余 46 条继续
```

除非用户点击：

```text
强制重新评估
```

---

# 32. Prompt Cache

计算：

```text
job fingerprint
+
criteria hash
+
resume hash
+
model
+
prompt version
```

如果完全一致：

```text
复用已有 ScreeningResult
```

避免重复付费。

---

# 33. 日志

日志保存：

```text
data/logs/app.log
```

至少：

```text
timestamp
level
module
action
source
job_id
message
```

绝不记录：

```text
完整 API Key
Gmail token
```

---

# 34. 错误隔离

例如：

```text
公众号 A 抓取失败
```

不能导致：

```text
微信群 A / B
公众号 B
AI 筛选
```

全部停止。

每个 source 独立失败。

每个 job 独立失败。

---

# 35. 数据库事务

采集时：

```text
raw items insert
+
checkpoint update
```

最好放同一事务。

只有 raw data 持久化成功后才能推进 checkpoint。

---

# 36. UI 不得阻塞

禁止：

```text
点击“筛选”
→ 界面冻结 10 分钟
```

使用：

```text
QThread
async worker
signal/slot
```

UI 只负责：

```text
发起任务
显示进度
取消任务
显示结果
```

---

# 37. 取消任务

用户可以点击：

```text
[停止]
```

要求：

- 不再提交新的 LLM 请求；
- 已经完成的结果保存；
- 已经发出的请求允许完成；
- 不破坏数据库；
- 下次可以继续。

---

# 38. 推荐的执行状态机

```text
IDLE
  ↓
COLLECTING
  ↓
NORMALIZING
  ↓
EXTRACTING
  ↓
FILTERING
  ↓
AI_SCREENING
  ↓
SAVING
  ↓
DONE
```

错误：

```text
PARTIAL_FAILURE
```

不是所有错误都进入：

```text
FAILED
```

---

# 39. UI 首次启动流程

如果找不到：

```text
config.json
```

打开 Setup Wizard。

步骤：

```text
1. 微信数据库路径
2. LLM Provider
3. Base URL
4. API Key
5. Model
6. 简历路径
7. 默认群
8. 默认公众号
9. 默认城市
10. 默认行业
11. 默认子领域
```

完成后：

```text
生成 config.json
```

---

# 40. 群 / 公众号下拉逻辑

用户要求：

> JSON 中设置的在输入界面为下拉可选。

建议不是单选 ComboBox，而是：

```text
可搜索 MultiSelect / Checkable ComboBox
```

因为用户要一次选择多个群和公众号。

行为：

```text
JSON preset
→ 默认出现在列表

UI 新输入
→ 临时加入列表

[保存]
→ 写入 JSON presets
```

---

# 41. 筛选条件 UI 输入

城市、行业、子领域全部使用：

```text
tag input
```

例如：

```text
城市：
[深圳 ×] [北京 ×] [+ 添加]

行业：
[金融 ×] [互联网 ×]

子领域：
[AI投研 ×] [固收 ×]

排除：
[投行 ×]
```

支持：

```text
中文逗号
英文逗号
+
Enter
```

解析。

例如：

```text
深圳+北京
```

转换：

```python
["深圳", "北京"]
```

---

# 42. AI Job Classification 建议

行业和子领域不建议完全依赖关键词。

可以先规则：

```text
“固收”
→ subfield 固收

“债券”
→ subfield 固收

“IBD”
→ subfield 投行
```

不确定才交给 AI。

LLM 输出：

```json
{
  "industry": [
    "金融"
  ],

  "subfields": [
    "固收"
  ],

  "confidence": 0.91
}
```

---

# 43. 不要混淆“识别招聘”与“匹配职位”

两个阶段：

## Stage A

```text
这是不是招聘信息？
```

## Stage B

```text
这个招聘是否适合用户？
```

不要用一个巨型 prompt 同时完成所有工作。

---

# 44. 数据审计

任何 AI 结果都必须能追溯：

```text
ScreeningResult
    ↓
JobPosting
    ↓
JobCandidate
    ↓
RawSourceItem
```

UI 点击：

```text
查看原文
```

必须能看到微信原始文本。

---

# 45. 来源标签

结果中显示：

```text
微信群：深圳实习群
```

或：

```text
公众号：金融小伙伴
```

方便用户判断信息可信度。

---

# 46. 邮件状态

```text
not_generated
draft_ready
draft_created
sent
failed
ignored
```

系统第一阶段只负责到：

```text
draft_created
```

`sent` 可由 Gmail 后续同步。

---

# 47. 第一版不做的事情

MVP 暂不实现：

```text
自动点击招聘网站投递
自动填写网页表单
自动发送 Gmail
BOSS 自动沟通
LinkedIn 自动投递
简历自动改写 PDF
```

保留接口即可。

---

# 48. 测试要求

## Unit Tests

至少：

```text
test_format_time
test_decode_payload
test_group_resolver
test_sender_resolution
test_message_cleaning
test_candidate_builder
test_job_dedupe
test_filter_city
test_filter_industry
test_filter_subfield_empty_means_all
test_filter_exclude_wins
test_checkpoint
test_config_precedence
test_prompt_cache
```

---

## Integration Tests

### Test 1

给定现有微信群 fixture：

```text
能正确解析出已知消息
```

### Test 2

首次同步：

```text
100 条
```

第二次新增：

```text
5 条
```

结果：

```text
总数 105
且无重复
```

### Test 3

重新筛历史：

```text
checkpoint = 09-18
screening range = 09-01 ~ 09-05
```

仍然可以读取本地历史并筛选。

### Test 4

AI 并发：

```text
20 jobs
max_concurrency = 4
```

任何时间在途请求：

```text
<= 4
```

### Test 5

一个职位失败：

```text
其他 19 个仍完成
```

---

# 49. MVP 开发阶段

## Milestone 1：重构微信群模块

完成：

```text
旧脚本功能保持
+
多群
+
SQLite 保存
+
checkpoint
```

此阶段不做 UI。

---

## Milestone 2：公众号

完成：

```text
公众号搜索
公众号增量采集
文章元数据
正文获取
```

---

## Milestone 3：Job Pipeline

完成：

```text
Candidate Builder
Job Extractor
Dedupe
Filter Engine
```

---

## Milestone 4：LLM

完成：

```text
OpenAI Compatible Adapter
单职位 prompt
并发
retry
cache
结果保存
```

---

## Milestone 5：UI

完成：

```text
Sources
Filters
Progress
Results
Settings
```

---

## Milestone 6：Gmail

完成：

```text
DraftBuilder
MailAdapter
Gmail Draft
```

---

# 50. Codex 实现要求

Codex 开发时必须遵守：

### 1

不要一次重写整个项目。

每个 milestone 独立 commit。

### 2

现有微信群脚本视为：

```text
已验证参考实现
```

重构过程中必须确保输出一致。

### 3

先写测试，再逐步移动功能。

### 4

任何 provider-specific 逻辑必须藏在 adapter 中。

### 5

UI 不得直接执行 SQL。

UI：

```text
Controller
→ Service
→ Repository
```

### 6

AI 模块不得访问微信数据库。

### 7

微信模块不得知道 AI API Key。

### 8

邮件模块不得直接读取微信。

### 9

所有时间统一 timezone-aware datetime。

### 10

所有外部输入使用 Pydantic 验证。

---

# 51. 最终用户体验

用户打开程序。

### Step 1

程序读取：

```text
config.json
```

自动加载：

```text
微信路径
API Key
Model
预设群
预设公众号
默认城市
默认行业
默认子领域
```

### Step 2

用户在 UI 选择：

```text
群：
☑ 深圳实习群
☑ 金融实习群

公众号：
☑ 金融小伙伴
☑ CareerIn
```

### Step 3

设置：

```text
时间：
2026-09-01 ~ 2026-09-18

城市：
深圳 + 北京

行业：
金融 + 互联网

子领域：
AI投研 + 固收

排除：
投行
```

### Step 4

点击：

```text
[同步并筛选]
```

### Step 5

程序自动：

```text
读取微信新增信息
↓
更新本地数据库
↓
提取招聘信息
↓
结构化职位
↓
基础规则过滤
↓
每个职位独立发给 LLM
↓
并发评分
↓
保存结果
```

### Step 6

用户看到：

```text
92  中金财富  固收研究实习  深圳
88  XX私募    AI投研实习    深圳
84  某互联网  AI Strategy    北京
```

### Step 7

点击某职位：

```text
查看原招聘信息
查看 AI 分析
查看邮箱
查看邮件主题要求
```

### Step 8

点击：

```text
[生成 Gmail 草稿]
```

生成：

```text
To
Subject
Body
CV attachment
```

### Step 9

用户进入 Gmail / UI 最终确认：

```text
Send
```

系统本身默认不自动发送。

---

# 52. Definition of Done

第一版本完成的标准：

- [ ] 可从 JSON 读取微信路径
- [ ] 可从 JSON 读取 LLM Base URL / API Key / Model
- [ ] UI 可覆盖配置
- [ ] 支持多个微信群
- [ ] 支持多个公众号
- [ ] JSON preset 在 UI 可多选
- [ ] UI 可新增群 / 公众号
- [ ] 群消息可增量同步
- [ ] 公众号可增量同步
- [ ] 每个 source 独立 checkpoint
- [ ] 数据保存在项目目录 `data/`
- [ ] SQLite 中无重复记录
- [ ] 用户可选择历史筛选时间范围
- [ ] 城市支持多值
- [ ] 行业支持多值
- [ ] 子领域 include 为空 = 全部
- [ ] 子领域支持 exclude
- [ ] 基础规则先筛
- [ ] 每个 JobPosting 独立 LLM 请求
- [ ] LLM 请求支持可配置并发
- [ ] 支持 retry / timeout / rate limit
- [ ] 单个 AI 任务失败不会中断全局
- [ ] 筛选结果持久化
- [ ] UI 可查看原文和 AI 判断
- [ ] 可创建 Gmail Draft
- [ ] 默认不自动发送
- [ ] 所有模块有清晰边界
- [ ] 核心逻辑有 pytest
- [ ] 程序中断后可恢复
- [ ] API Key 不进入日志
- [ ] README 包含安装和首次配置说明

---

# 53. 最重要的架构约束

如果 Codex 只能记住以下十条，优先遵守：

```text
1. 不要把所有功能塞进一个 Python 文件。
2. 保留现有微信群读取逻辑，先封装，再扩展。
3. 群聊和公众号是两个 Collector。
4. Collector 只负责采集，不负责 AI。
5. 原始数据永久保存，AI 结果可重新生成。
6. Collection Checkpoint 与 Screening Time Range 分离。
7. 一个 JobPosting 对应一次 AI Screening 请求。
8. 多个 JobPosting 使用受控并发。
9. Gmail 通过 MailAdapter 接入，默认只创建 Draft。
10. UI 只是操作界面，业务逻辑必须可以脱离 UI 单独测试。
```

---

# 54. 推荐 Codex 第一条任务

不要直接让 Codex“一次实现整个系统”。

第一条开发任务建议是：

```text
请先阅读现有 export_wechat_group_v1.py。

不要修改其行为。

完成 Milestone 1：

1. 建立新的模块化目录。
2. 将微信群数据库读取、群搜索、sender 识别、消息正文解析逻辑提取成独立模块。
3. 创建 WeChatGroupCollector。
4. 支持一次解析多个群。
5. 引入 SQLite repository。
6. 为每个群保存独立 checkpoint。
7. 实现增量同步。
8. 保持原三字段 time / speaker / content 输出语义完全一致。
9. 为重构后的核心函数编写 pytest。
10. 原脚本保留在 legacy/ 作为回归基准。

完成后运行测试，并给出：
- 改动文件列表
- 模块依赖关系
- 测试结果
- 与旧脚本输出的一致性检查
- 下一阶段公众号模块的接口设计

在 Milestone 1 完成且测试通过以前，不要开始 UI、AI 或 Gmail。
```

这样可以显著降低 Codex 一次性改坏已有微信群读取逻辑的风险。
