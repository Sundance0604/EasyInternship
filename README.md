# Internship Agent 使用指南

一个在自己电脑运行的实习信息工作台：读取本机微信群和公众号推送，用 AI 提取、筛选岗位，整理申请邮件，并由本地 Python 脚本保存为 Gmail 草稿。

界面使用 React，后端使用 Python + FastAPI，数据存入本地 SQLite。**日常使用不需要 Codex 或 Gmail 插件；程序没有发送邮件的功能。**

## 1. 第一次使用：安装 → 改 JSON → 启动

适用环境：Windows，Python 3.11+，Node.js 22.12+，以及本机 Chrome 或 Edge。

1. 安装 Python 时勾选 **Add Python to PATH**。安装 Node.js 后重新打开终端。
2. 将项目完整放到自己的目录，例如 `D:/projects/internship-agent`。不要只复制 Python 文件；需要保留 `frontend/`、`scripts/` 和启动脚本。
3. 双击项目根目录的 **`setup.bat`**。它会安装依赖、构建网页，并在没有主配置时创建 `config.json`，不会覆盖已有配置。
4. 用 VS Code、记事本等编辑 **`config.json`**，保存为 UTF-8。至少填写自己的 API Key、信息来源和简历信息；需要 Gmail 时再填写邮箱及 OAuth 客户端路径。
5. 双击 **`start_web.bat`**。默认打开 [本地工作台](http://127.0.0.1:8765)。启动终端要保持运行。
6. 在网页中选择来源、设置日期，点击“同步并筛选”。先核对结果，再生成邮件草稿。

启动器依次使用：已激活的虚拟环境 → 项目 `.venv` → 本机 `pavane` 环境；都没有时使用 `python` 创建项目 `.venv`。**其他用户不必创建名为 pavane 的环境。** 首次直接运行 `start_web.bat` 也会安装依赖和构建网页。

微信采集组件的安装包名为 **`wechatauto-replica`**，代码导入名为 `wechatauto`，二者不同；不要执行 `pip install wechatauto`。微信采集依赖本机 `wechatauto / WeChatDB` 能读取的兼容数据库。填写群名或公众号名不能代替微信登录、数据库访问和本地历史缓存。安装依赖、调用模型、访问公众号和 Google API 均需要相应网络连接。

### 日常启动与停止

- 启动：双击 `start_web.bat`。同一配置的服务已运行时，启动器直接打开现有网页，不重复占用端口。
- 停止：回到启动终端按 `Ctrl+C`。
- 仅关闭浏览器标签页不会停止后端任务。
- 更新源码后再次启动，启动器会根据依赖和前端源文件变化安装／构建；需要重做安装时运行 `setup.bat`。

## 2. 所有手动设置集中在 config.json

| 文件 | 用途 | 是否需要手动填写 |
| --- | --- | --- |
| `config.example.json` | 可分享的通用模板，含 `_说明` 字段 | 通常不修改 |
| `config.json` | 自己的主配置：模型、路径、来源、筛选和邮箱 | **需要** |
| Google 下载的 `credentials.json` | Gmail 桌面应用 OAuth 客户端身份 | 不改内部内容，在主配置中填写其路径 |
| `data/gmail/token.json` | 首次授权生成的登录令牌 | 不手写，由程序生成和刷新 |

只需编辑主配置，不需要修改源码。JSON 使用双引号，不允许 `//` 注释或最后一项后的多余逗号；模板中的 `_说明` 是合法 JSON 字段，程序不会把它当作运行参数。

下面是可参考的完整配置。**所有人名、邮箱、文件路径和 Key 都是示例，需要替换。已有真实配置时不要整份覆盖。**

```json
{
  "app": {
    "timezone": "Asia/Shanghai",
    "max_concurrency": 8,
    "request_timeout_seconds": 90,
    "retry_count": 3,
    "web_port": 8765,
    "open_browser": true
  },
  "paths": {
    "wechat_data_dir": null,
    "data_dir": "data",
    "resume_path": "D:/download/我的简历.pdf"
  },
  "sources": {
    "groups": {
      "presets": [
        "你的实习信息群"
      ]
    },
    "official_accounts": {
      "presets": [
        "你关注的招聘公众号"
      ]
    }
  },
  "llm": {
    "provider": "deepseek",
    "base_url": "https://api.deepseek.com",
    "api_key": "填写你自己的 API Key",
    "model": "deepseek-v4-pro",
    "temperature": 0.1
  },
  "filters": {
    "cities": [
      "北京"
    ],
    "industries": [
      "金融"
    ],
    "subfields": {
      "include": [
        "投行"
      ],
      "exclude": []
    }
  },
  "screening": {
    "minimum_score": 70,
    "generate_draft_above_score": 80,
    "filter_mode": "ai_flexible",
    "candidate_mode": "broad",
    "instructions": "优先北京金融行业的投行业务，按职责判断，不只匹配关键词；保留相关方向并说明偏差。每周3天，3个月及以上，到岗日期面试沟通；出勤要求更高的岗位注明需要协商。",
    "start_time": null
  },
  "profile": {
    "name": "张三",
    "school": "你的学校",
    "availability": "每周3天，持续3个月及以上，到岗日期面试沟通",
    "resume_summary": "请填写真实的专业、项目、实习经历和技能。"
  },
  "mail": {
    "provider": "simulated_gmail",
    "auto_send": false,
    "gmail_account": "yourname@gmail.com",
    "oauth_client_path": "D:/documents/gmail/credentials.json",
    "token_path": "data/gmail/token.json"
  },
  "crawler": {
    "max_tabs": 20,
    "page_timeout": 35,
    "poll_interval": 0.25,
    "refill_pause": 0.05,
    "headless": true,
    "browser_path": null,
    "max_articles_per_run": 0
  }
}
```

### 主要字段怎么填

| 字段 | 填写内容 |
| --- | --- |
| `llm.api_key` | 你自己的模型 API Key，不是 Gmail 密码 |
| `llm.base_url` | 模型服务的 HTTPS API 根地址；DeepSeek 默认 `https://api.deepseek.com` |
| `llm.model` | 账户可调用的模型 ID；项目模板默认 `deepseek-v4-pro`，不能访问时改为服务商为你开放的模型 |
| `paths.resume_path` | 本地简历文件路径；暂不使用简历时可为 `null` |
| `paths.wechat_data_dir` | 本机微信数据库根目录；`null` 表示由底层库自动发现 |
| `sources.groups.presets` | 多个微信群名称或 wxid；不用群聊时填 `[]` |
| `sources.official_accounts.presets` | 多个公众号名称或 `gh_` 标识；不用公众号时填 `[]` |
| `profile` | 真实姓名、学校、可实习时间和简历摘要，用于评估与邮件初稿 |
| `mail.gmail_account` | 最终保存草稿的 Gmail 邮箱，与授权账户保持一致 |
| `mail.oauth_client_path` | Google 下载的桌面应用客户端 JSON 的路径 |
| `mail.token_path` | 程序保存授权令牌的位置；通常保留 `data/gmail/token.json` |
| `app.web_port` | 网页端口；8765 被占用时可改为 8766 |
| `app.open_browser` | 启动时是否自动打开浏览器 |
| `app.max_concurrency` | AI 并发请求数；限流或电脑负载较高时调低 |

`mail.provider` 保留模板中的 `simulated_gmail` 即可：网页“保存本地草稿”和“保存到 Gmail”是两个显式操作，真实 Gmail 按钮会直接调用 Python Gmail 适配器。此字段不会自动上传邮件。`mail.auto_send` 只能为 `false`。

`screening.generate_draft_above_score` 是保留配置项，目前不会自动触发 Gmail 草稿创建；需要在网页中审阅并点击保存。

### 指定其他位置的配置文件

在项目根目录打开 PowerShell：

```powershell
.\setup.bat "D:\my-settings\config.json"
.\start_web.bat "D:\my-settings\config.json"
```

该路径不存在时，启动器会复制模板到这里；存在时不会覆盖。

手动命令也支持统一配置入口，**`--config` 放在子命令之前**：

```powershell
python -m internship_agent --config "D:/my-settings/config.json" check-config
python -m internship_agent --config "D:/my-settings/config.json" web
```

网页“保存默认配置”写回启动时使用的同一份 JSON。手动修改 JSON 后刷新网页；修改端口、数据目录或自动打开浏览器设置后，应停止并重新启动服务。

## 3. API Key 怎么设置

1. 在自己的模型服务商账户中创建 API Key，并确认账户有可用额度、模型权限及网络连接。
2. 将 Key 填入 `llm.api_key`；将服务商提供的 API 地址和模型 ID 填入 `llm.base_url`、`llm.model`。
3. DeepSeek 使用 `provider: "deepseek"`；其他支持相同接口格式的服务使用 `provider: "openai_compatible"`。
4. 启动网页后，“设置 → 模型连接”应显示 **Key 已配置**。这只表示配置非空，是否有效要以真实请求结果为准。

`base_url` 填 API 根地址，不填聊天网页地址，也不附加 `/chat/completions`。不要在 URL 中包含用户名、密码或 Key。

也可以在网页输入新 Key 并保存默认配置。网页不会返回已保存 Key 的明文；输入框留空表示保留现有 Key。

如果不想将 Key 写入 JSON，可以在当前 PowerShell 会话设置环境变量后启动：

```powershell
$env:INTERNSHIP_AGENT_API_KEY = "你自己的 API Key"
.\start_web.bat
```

配置加载顺序是 JSON → 环境变量 → 本次显式覆盖值；环境变量会覆盖 JSON 的 Key。网页执行“保存默认配置”时会把当前生效 Key 写入主配置，因此这不是只存内存的密钥模式。

## 4. 简历和外部文件：填写本地路径，不是网页分享链接

简历、Gmail 客户端 JSON、浏览器程序均可以放在项目目录外。主配置只需引用文件，无需把简历复制进源码目录。

### Windows 路径的正确写法

推荐在 JSON 中使用正斜杠，中文和空格可以保留：

```json
{
  "paths": {
    "resume_path": "D:/求职资料/张三 简历.pdf"
  },
  "mail": {
    "oauth_client_path": "D:/求职资料/Google/credentials.json"
  },
  "crawler": {
    "browser_path": "C:/Program Files/Google/Chrome/Application/chrome.exe"
  }
}
```

以上是字段片段，合并到原配置相应位置即可，不要将整个主配置替换成这个片段。浏览器路径只是示例，应以自己电脑上的实际位置为准；自动发现正常时保留 `null`。

如果使用反斜杠，每个反斜杠必须写成两个：

```json
{"resume_path": "D:\\求职资料\\张三 简历.pdf"}
```

不要把普通 Windows 路径中的单个反斜杠直接粘进 JSON 字符串；使用 `/` 最方便。文件路径字符串内部也不需要再加一层引号。

### 相对路径以 JSON 所在目录为基准

例如配置保存在 `D:/my-settings/config.json`：

```json
{
  "paths": {
    "data_dir": "data",
    "resume_path": "files/resume.pdf"
  },
  "mail": {
    "oauth_client_path": "secrets/credentials.json",
    "token_path": "data/gmail/token.json"
  }
}
```

对应实际文件分别位于 `D:/my-settings/data`、`D:/my-settings/files/resume.pdf`、`D:/my-settings/secrets/credentials.json` 和 `D:/my-settings/data/gmail/token.json`，与启动终端当前目录无关。

### 简历格式与在线链接

- 推荐使用可以选中文字的 PDF。支持 PDF、TXT、Markdown；扫描件或图片 PDF 不会自动 OCR。
- 网页“设置 → 简历与申请资料”也可以上传文件，最大 15 MB。文件保存到配置的数据目录下 `uploads/`，保存默认配置后记录路径。
- `resume_path` 必须是本地文件路径。**不支持直接填写 Google Drive、网盘、飞书分享 URL 或 `https://.../resume.pdf` 并自动下载。** 请先下载到本机，再填本地路径。
- 云盘同步目录中的文件可以使用，但须确保已实际下载，Python 能读取；仅在线的占位文件可能不可用。
- Gmail 附件使用该文件的实际内容。修改本地文件后，应重新保存本地草稿，再更新 Gmail 草稿；仅改路径不会自动替换已存在的邮件附件。
- `profile.resume_summary` 非空时优先用于 AI 评估；更换简历后也要更新摘要，避免评估继续使用旧经历。邮件附件仍使用指定文件。

公众号原文的 `https://mp.weixin.qq.com/...` 是另一类网页链接：程序会从本机推送中提取并抓正文，岗位和文章页面保留“打开原文”。目前没有任意网页链接批量导入功能。

## 5. Gmail 首次授权：完成一次，之后由脚本调用

Gmail 授权与模型 API Key 是两套独立凭据。程序通过 Google OAuth 登录，不填写 Gmail 密码，也不依赖 Codex 插件的登录状态。

1. 在 [Google Cloud](https://console.cloud.google.com/) 创建自己的项目，启用 **Gmail API**。
2. 在 Google Auth platform 配置应用信息；个人 Gmail 使用 **External**。应用处于 Testing 时，将自己的 Gmail 添加到测试用户。
3. 创建 OAuth Client，应用类型选择 **Desktop app / 桌面应用**，下载客户端 JSON。文件外层应为 `installed`，而不是 `web`。
4. 将文件放到任意可读目录，把路径填写到 `mail.oauth_client_path`，并在 `mail.gmail_account` 填写自己的邮箱。不要把客户端 JSON 的全部内容粘到 `config.json` 中。
5. 启动网页，在“设置 → Gmail · 脚本直接连接”点击 **在浏览器授权 Gmail**。也可以导入客户端 JSON 文件。
6. 在 Google 页面选择同一邮箱，确认允许 **Manage drafts and send emails**。若权限以复选框显示，需要勾选后继续；未勾选会导致草稿功能不可用。
7. 返回工作台确认已授权。程序自动生成 `mail.token_path` 指向的令牌文件，后续可自动刷新；令牌被撤销或失效时重新授权。

Google 的 `gmail.compose` 范围同时涵盖草稿和发送；本程序只调用创建、查询、更新草稿的接口，没有发送按钮或发送接口。另使用 email/openid 核对账户身份。参考 [Google 官方桌面应用授权说明](https://developers.google.com/workspace/gmail/api/quickstart/python#authorize_credentials_for_a_desktop_application)。

不打开网页也可完成授权：

```powershell
python -m internship_agent gmail status
python -m internship_agent gmail authorize
```

已经在主配置填写客户端路径时无需再传路径；也可显式导入：

```powershell
python -m internship_agent gmail authorize --client-json "D:/documents/gmail/credentials.json"
```

授权过程中保持程序运行。浏览器回调等待最多5分钟；失败时重新发起授权，并查看程序或 Google 页面提示。`gmail status` 的令牌存在状态不等于已验证所有权限，真正访问时还会校验账户。

## 6. 从信息采集到邮件草稿

1. **设置**：确认 Key、简历、姓名、学校、可实习时间及 Gmail 配置。
2. **信息来源**：勾选微信群和公众号。可搜索本机来源或手动添加；点击“保存所选为默认来源”才会写入 JSON。
3. **筛选条件**：选择日期、城市、行业、子领域和补充 Prompt。
4. **工作台**：首次点击“同步并筛选”。仅改变偏好、暂不采集新消息时用“筛选本地消息”。
5. **公众号文章**：查看文字、原文链接、失败或人工处理状态。公众号数据库只包含本机收到并缓存的推送，不是完整历史库。
6. **职位列表**：查看岗位原文、匹配理由、风险和邮箱。开放模式可能保留外地或相邻方向，不代表所有条件都符合。
7. **生成申请草稿**：核对收件人、抄送、标题格式、正文、发件人和简历附件，先保存本地草稿。
8. **Gmail 草稿**：点击“保存到 Gmail”，由本地 Python 上传；修改后点击“更新 Gmail 草稿”。只有本地保存不会出现在真实 Gmail 中。

本地邮件可导出 `.eml`。已同步草稿保留 Gmail ID，更新时复用原草稿；如果已被发送或删除，程序会报错，不自动重建。

默认邮件生成器只能填充部分标题占位符，复杂命名要求、简历文件名和抄送仍需结合招聘原文核对。模型不得代替申请人承诺更高出勤天数或虚构经历。

### 筛选模式

- `ai_flexible` + `broad`：按职责和补充 Prompt 做开放判断，保留相关方向；模型调用量通常更多。
- `strict` + `heuristic`：使用基础约束与招聘关键词初筛，减少候选数量。
- `screening.instructions`：自然语言偏好，适合写“每周3天、至少3个月、到岗面议、允许相关方向但说明偏差”。
- `screening.start_time`：可指定默认起始日期，例如 `2026-09-10T00:00:00+08:00`；`null` 使用网页默认范围，结束时间默认当前时间。

### 公众号抓取设置

`crawler.max_tabs` 默认20、上限20，采用滑动窗口：一篇完成立即补入下一篇。`browser_path` 可指定 Chrome/Edge 程序路径；`headless: true` 使用独立无界面浏览器。`max_articles_per_run: 0` 表示不限制本轮篇数；初次试跑可设为3。

文章按 URL 身份去重，成功结果缓存；再次同步会续抓未完成内容。图片、关键词回复、验证页和缺失链接保留为人工事项，不自动 OCR、回复公众号或绕过验证。已遇验证的页面不会自动重复打开。

## 7. 配置检查、手动启动和命令行

在项目根目录、正确的 Python 环境中运行：

```powershell
python -m internship_agent check-config
```

该命令检查配置字段和本地路径，不调用模型、微信或 Gmail，不输出 Key；“Key 已配置”只检查非空，路径警告按需修正。它不会验证 API 额度或 Gmail 授权是否有效。

已有 conda `pavane` 时可以手动启动：

```powershell
conda activate pavane
python -m pip install -r requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
python -m internship_agent web
```

使用自动创建的项目环境且未激活时，将 `python` 替换为 `.\.venv\Scripts\python.exe`。

常用采集命令（示例日期按自己的需要替换）：

```powershell
python -m internship_agent search "实习群"
python -m internship_agent sync --group "目标群" --since "2026-09-10T00:00:00+08:00"
python -m internship_agent official search --account "目标公众号"
python -m internship_agent official sync --account "目标公众号" --since "2026-09-10T00:00:00+08:00"
python -m internship_agent screen --official "目标公众号" --since "2026-09-10T00:00:00+08:00" --until "2026-09-20T00:00:00+08:00"
```

已经同步后想补采更早历史，使用 `sync` 或 `official sync` 的 `--backfill`；仅修改筛选日期不会补回尚未采集的数据。历史补采不回退正常增量游标。

已存在本地草稿时可以单独上传：

```powershell
python -m internship_agent gmail sync --draft-id "本地草稿ID"
```

本地草稿 ID 可在配置的数据目录下 `mail_queue/*.json` 的 `id` 字段找到，不是 Gmail 返回的远程 draft ID。

## 8. 常见问题

| 问题 | 处理方式 |
| --- | --- |
| `python` 或 `npm` 找不到 | 安装相应软件、检查 PATH，重新打开终端后重试 |
| JSON 解析失败 | 检查双引号、多余逗号和反斜杠；Windows 路径优先用 `/` |
| 文件不存在 | 路径换成自己电脑的实际路径；检查相对路径对应的是 JSON 所在目录 |
| 8765 端口被占用 | 修改 `app.web_port`，停止并重启服务 |
| 模型返回 401／403 | 检查 Key、接口地址及模型权限；检查环境变量是否覆盖了 JSON |
| 模型限流或额度不足 | 检查服务商账户额度，调低 `app.max_concurrency`；重跑可复用相同输入的成功结果 |
| 找不到群／公众号 | 确认该账户本机确有来源与消息，检查名称／wxid、微信登录和数据库可读性 |
| 公众号历史不完整 | 本机只缓存已接收推送；程序不能凭空补全公众号全部历史 |
| 公众号无法启动浏览器 | 安装 Chrome/Edge，或填写实际 `crawler.browser_path` |
| Gmail 授权拒绝／权限不足 | 确认启用 Gmail API、桌面应用客户端、测试用户和正确邮箱，并勾选草稿权限 |
| Gmail 发件人不一致 | 草稿发件人、`mail.gmail_account` 和 OAuth 登录账户保持一致 |
| 本地有草稿，Gmail 没有 | 还需点击“保存到 Gmail”；“保存本地草稿”不会上传 |
| 换了简历但邮件附件未变 | 重新生成／编辑并保存本地草稿，然后更新 Gmail 草稿；同时更新手写简历摘要 |

## 9. 数据保存位置与分享项目

默认数据目录是主配置所在目录下的 `data/`，可用 `paths.data_dir` 修改：

| 位置 | 内容 |
| --- | --- |
| `data/internship_agent.db` | 消息、文章、游标、岗位、评估和邮件回执 |
| `data/screening/` | 筛选运行报告 |
| `data/mail_queue/` | 本地邮件 JSON 和带附件的 EML |
| `data/uploads/` | 网页上传的简历 |
| `data/resume_context.json` | 简历文字缓存 |
| `mail.token_path` 指向的文件 | Google OAuth 令牌 |

候选招聘文字会发给配置的模型服务，岗位评估还会使用个人资料及简历摘要；只有点击保存到 Gmail 才会上传邮件及附件。

分享项目时提供源码和 `config.example.json`。不要打包自己的 `config.json`、`data/`、简历、`credentials.json` 或 `token.json`。默认文件已被 Git 忽略，但手动压缩项目不会自动遵守 `.gitignore`；自定义配置文件名也应单独排除。

## 10. 开发者参考

模块关系：React → FastAPI → Controller → 微信采集／公众号浏览器／AI 筛选／Gmail → Repository。

公众号原始验证脚本保留在 `legacy/test_official_account_v7_drission_window20.py`，交接说明在 `docs/wechat_crawler_project_handoff.md`。运行应用使用模块化代码，不直接运行历史测试脚本。

```powershell
python -m pytest -q -p no:cacheprovider --basetemp data/qa/pytest-local
npm --prefix frontend run build
```

前端开发可另外运行 `npm --prefix frontend run dev`；开发代理默认指向8765。生产／日常使用直接由 Python 服务提供构建后的 React 页面。
