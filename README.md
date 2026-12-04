# 微信固收研报 → 腾讯文档

Windows 本地工作台：读取指定微信群、私聊和公众号推送，抓取分享的公众号文章全文，筛选债券/固收研究观点，按「团队、多空判断、分析逻辑、策略、姓名」五列写入腾讯文档。

React + FastAPI + SQLite。邮件草稿、Gmail 授权、简历上传和简历识别已从运行入口移除；邮件和简历模块已删除。原有共享岗位处理代码保留作历史兼容，不接入当前运行流程。

## Windows EXE（推荐）

从 [GitHub Releases](https://github.com/Sundance0604/EasyInternship/releases) 下载 Windows x64 ZIP，解压后双击 `EasyInternship.exe`。程序内置 Python、后端与网页，无需安装 Python、Node.js，也不依赖 Codex、WorkBuddy 或其他 Agent。

首次启动在 EXE 旁创建 `config.json`，自动打开本地工作台。在页面中填写微信来源、模型 Key、腾讯文档 Token；本机仍需安装 Chrome/Edge，并能访问兼容的微信历史数据库。没有凭证的干净发布包可以分享给他人。

启动窗口显示配置路径和网页地址，请保持窗口打开；关闭窗口或按 Ctrl+C 停止程序。重复双击时打开已有工作台。若所在目录不可写，配置改存到 `%LOCALAPPDATA%/EasyInternship/`。不要从 ZIP 中直接运行，先完整解压。

升级只替换 EXE，保留 `config.json` 和 `data/`。这两个位置可能含有个人凭证和微信内容，不要上传 GitHub 或随软件转发。默认不把用户凭证嵌入 EXE。

高级启动参数（可选）：

```powershell
.\EasyInternship.exe --config "D:/my-settings/config.json" --port 8766
.\EasyInternship.exe --no-browser
.\EasyInternship.exe --check-runtime
```

`--check-runtime` 只检查内置依赖与网页，不读取微信、不连接模型或腾讯文档。

## 安装和启动

需要 Windows、Python 3.11+、Node.js 22.12+、Chrome 或 Edge，以及 `wechatauto-replica` 支持的本地微信数据库。

1. 双击 `setup.bat`，安装依赖并构建网页。已有 `config.json` 不会被覆盖。
2. 编辑 `config.json`，配置模型、微信来源和腾讯文档 Token。
3. 双击 `start_web.bat`，打开 [本地工作台](http://127.0.0.1:8765)。
4. 填写来源并开始采集；默认提炼后直接写入腾讯文档。也可取消自动写入，审阅后点击「写入腾讯文档」。

关闭启动终端或按 Ctrl+C 停止服务。关浏览器标签不会停止任务。

## 配置

以 `config.example.json` 为模板。真正配置写在被 Git 忽略的 `config.json` 中。

| 字段 | 说明 |
| --- | --- |
| `sources.groups.presets` | 群名或群 wxid，可配置多个 |
| `sources.private_chats.presets` | 联系人完整备注名或 wxid；精确匹配，避免误读其他会话 |
| `sources.official_accounts.presets` | 公众号名称或 `gh_` ID |
| `paths.wechat_data_dir` | 微信数据库根目录；null 自动发现 |
| `llm.provider` | `deepseek` 或 `openai_compatible` |
| `llm.base_url` / `model` / `api_key` | 模型 API 地址、模型 ID、Key |
| `tencent_docs.token` | 腾讯文档个人 Token，可改用环境变量 `TENCENT_DOCS_TOKEN` |
| `tencent_docs.file_id` / `file_url` | 目标表格 ID 与链接，二者须指向同一文档 |
| `research.days` | 默认最近 7 个自然日（含今天，北京时间） |
| `research.include_keywords` | 主题词列表；正文按累计命中次数筛选，留空关闭关键词预筛选 |
| `research.exclude_keywords` | 排除词列表；任一命中即跳过，留空关闭排除词 |
| `research.require_title_keyword` | 默认 true，标题也必须命中至少一个主题词 |
| `research.exclude_in_body` | 默认 false，只检查标题排除词；true 同时检查正文 |
| `research.minimum_chinese_chars` | 正文最低有效中文字符，默认 500 |
| `research.minimum_bond_hits` | 正文固收关键词最低命中数，默认 6 |

环境变量 `INTERNSHIP_AGENT_API_KEY` / `TENCENT_DOCS_TOKEN` 优先于 JSON。设置页密码框留空会保留已有凭证；API 不返回凭证明文。修改环境变量后重新启动服务。

微信群与私聊读取本机历史缓存；公众号读取推送卡片并获取正文。群聊、私聊中的公众号分享链接也会抓取全文。纯文字长研报可直接分析；PDF/图片附件、需登录页面、验证码和被删除文章不会被当作已取得全文，不绕过访问限制。目前网页抓取只允许 `mp.weixin.qq.com`。

## 研报筛选与输出

按本项目需求，来源为微信，沿用给定 Skill 的债券固收主题和输出规范：

- 标题与正文两层过滤，排除个股、权益、日报晨报、广告等，再由模型判断是否为研究观点。
- 原文证据必须逐字出现在正文；报告日期有明确证据才采用，否则记录使用消息/推送日期及不确定性。
- 团队优先采用正文明确署名，并校验包含该名称的逐字证据。无署名时使用公众号页头发布账号或本机推送账号，标注“发布账号，未核实原作者”；转载不把发布者当作原研究团队，群名、联系人和转发者不用于团队回退。公众号卡片作者只作识别线索，姓名列仍留空。
- 群聊/私聊分享文章的发布者从文章页头获取；旧正文缓存会补取发布者，补取失败保留原正文。摘要缓存区分发布账号与识别规则，升级后旧的署名拒绝结果会在下次采集重新识别，历史记录与已写入子表不变。
- 本次日期范围内所有通过筛选与证据检查的内容去重后全部收录，不再随机抽样，也不设 5–8 篇或 50 篇的收录上限。相同正文、相同标题/团队/日期去重后只保留一篇。
- 页面“筛选与收录规则”可调整主题词、排除词、标题要求、正文排除范围、日期天数、正文长度、命中次数和额外要求。关键词按普通文本匹配，不区分英文大小写；各关键词出现次数累计，重复出现计数。留空主题词后仍保留正文质量与 AI 固收观点检查。
- 旧配置的 sample_min/sample_max 自动忽略，保存时清除。每次运行保留实际筛选规则，历史抽样记录仍可查看；新规则在下一次采集时生效。
- 每篇一行，姓名列永远留空；来源、日期、原文和证据另存本机记录，不增加表格列。
- 默认目标为指定《周报观点》文档。每次追加当天 `月.日` 子表，同名自动增加 `(2)`、`(3)`，不会覆盖已有子表。
- 小批量一次 CSV 写入五列，大批量按请求字节限制分批写入并自动补足行列，再设置宽高、微软雅黑、表头颜色、细黑边框与冻结首行。回读按接口单次单元格数量限制分批校验。行高按 API 的 pt 单位换算。
- 分析逻辑的术语和数字局部加粗，策略动作与品种关键词局部加粗标红。富文本后重新设置 B–D 列自动换行，并回读数据与换行样式。

SQLite 中保留运行、跳过原因、失败和筛选记录。写入前先保存意图；网络失败或回读失败时保留目标子表记录，不自动重复建表。看到「待核对」时打开目标子表核对，不要盲目重跑写入。模型摘要仍应结合原文审阅。

## 腾讯文档 MCP / Skill

项目直接连接腾讯文档官方 MCP，无需安装第三方代理服务，也不要求日常运行 Codex 或 WorkBuddy。

| 服务 | 地址 | 用途 |
| --- | --- | --- |
| `sheet-mcp` | `https://docs.qq.com/api/v6/sheet/mcp` | 子表、批量内容、样式、回读 |
| `tencent-docs` | `https://docs.qq.com/openapi/mcp` | `sheet.set_range_value` 富文本 |

鉴权 Header 为 `Authorization: <个人Token>`。获取方式见 [腾讯文档官方 MCP 指南](https://developer.cloud.tencent.com/mcp/server/11803)。Token 不能写入公开配置模板、源码、日志或 Git。

官方 [腾讯文档技能包](https://cdn.addon.tencentsuite.com/static/tencent-docs.zip) 可解压到 Codex 的用户 skills 目录。包中的脚本面向 mcporter；本机安装记录、版本与验证见 [接入说明](docs/tencent-docs-setup.md)。

## 命令行

```powershell
python -m internship_agent check-config
python -m internship_agent check-tencent
python -m internship_agent research --group "固收研究群" --private "wxid_example" --official "固收研究公众号"
python -m internship_agent research --group "固收研究群" --since "2026-12-01T00:00:00+08:00" --until "2026-12-04T23:59:59+08:00" --preview
python -m internship_agent web
```

不传来源参数时使用配置；不传时间使用默认最近七天。`--preview` 只保存本地记录，之后在工作台写入。

## 错误日志与 AI 排查

页面新增“环境检查与错误日志”：可离线检查本机路径、浏览器、CA 证书和 SSL 环境变量，再导出脱敏 ZIP。发生错误时建议使用新版复现一次后导出；旧版本未保存的调用栈无法恢复。日志默认存放在 config.json 旁的 diagnostics/，应用重启后保留，不自动上传。

EXE 也支持 `--diagnose` 和 `--export-diagnostics [ZIP路径]`，源码支持 `python -m internship_agent diagnose --output support.zip`。可将 ZIP 交给 Agent 排查，详见 [Agent 排查流程](docs/agent-debugging.md)。不要发送整个配置文件或微信数据库。

## 验证

```powershell
python -m pytest -q
npm --prefix frontend ci
npm --prefix frontend run build
```

测试只使用合成内容和模拟 MCP，不向真实文档写测试数据。微信数据库、模型 API、腾讯文档网络与权限应分别在使用机器上检查。

## 从源码构建 EXE

在 Windows x64 上先运行 `setup.bat`，再双击 `build_exe.bat`。或者在已安装运行依赖的 Python 3.12 环境执行：

```powershell
python -m pip install -r requirements-build.txt
python scripts/build_exe.py
python scripts/verify_exe.py
```

Node.js 只用于构建机器编译网页。产物位于 `dist/`：单文件 `EasyInternship.exe`、便携 ZIP 和 `SHA256SUMS.txt`。打包采用文件白名单，包含空凭证模板，不包含真实 `config.json`、数据库或运行日志；构建后会执行冻结版本依赖自检。

`verify_exe.py` 将 EXE 复制到中文路径，使用空配置和不含 Python/Node 的 PATH 检查实际启动、网页资源、配置保存位置与重复启动行为，不调用外部模型或腾讯文档。

仓库包含 Windows GitHub Actions 构建流程，推送或打开 PR 时运行测试、构建、EXE 启动检查并上传附件。
推送 `v*` 标签时，全部检查通过后自动创建 GitHub 预发布版本并上传便携 ZIP 与校验文件；构建失败不会发布。
