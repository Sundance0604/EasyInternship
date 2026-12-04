# 腾讯文档接入记录

2026-12-04，本机已完成：

- 下载用户指定的 `https://cdn.addon.tencentsuite.com/static/tencent-docs.zip`，检查技能入口、鉴权说明和接口文档；版本 1.0.42。
- 安装至用户 Codex skills 目录下的 `tencent-docs`。新技能在下一轮可用，MCP 服务重新加载可能需重启 Codex。
- 注册 `tencent-docs`、`sheet-mcp`、`doc-mcp`、`slide-mcp`、`form-mcp` 五个个人版服务。Codex 的 `env_http_headers.Authorization` 引用 `TENCENT_DOCS_TOKEN`，不写入 Token 字面值。
- 官方技能依赖的 mcporter 0.8.1 安装在工作区旁的 `tencent-docs-tools`，其 bin 目录加入用户 PATH。`~/.mcporter/mcporter.json` 同样引用环境变量。
- 按用户要求，将 Token 保存到用户环境变量及项目忽略的 `config.json`；没有写入仓库模板。
- 真实只读验证：官方 MCP 能返回工具定义、读取指定文档的 27 个子表、读取已有表头样式；mcporter 通道也能列出表格工具。

包中 setup.sh 面向 bash/mcporter。Windows 已通过原生配置完成等效服务注册，无需重复运行授权流程。修改用户 PATH 或环境变量后重新打开终端、Codex。

当前项目只依赖通用服务和表格服务，直接通过 Python MCP 客户端工作。WorkBuddy 自带技能依赖宿主注入的票据，不需要复制其内部凭证；本次使用用户提供的个人 Token。

随后在用户明确授权后完成指定微信来源与 DeepSeek 的真实联调，合格摘要写入新日期子表，数据与换行回读通过。未以测试内容创建或修改真实子表。运行记录保存在忽略的本地数据目录，未公开微信正文与摘要。使用前可以运行 `python -m internship_agent check-tencent`。

历史的 `wechat_crawler_project_handoff.md` 描述改造前的实习岗位工作流；当前启动和配置以根目录 README 为准。
