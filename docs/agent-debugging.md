# 将错误交给 Agent 排查

独立 EXE 新增诊断模式，可以把同一份结构化错误交给 Codex、WorkBuddy 或其他能读取 ZIP/JSON 的 Agent，无需另装一个运行版本。

1. 使用最新 EXE 复现一次失败。
2. 在页面点击“检查本机环境”，再点击“导出诊断日志”。
3. 把生成的 ZIP 交给 Agent，并说明实际操作、Windows/微信版本。包中有 AI 排查说明。
4. 如需修改代码，在 Agent 中打开本仓库对应版本，再导入诊断 ZIP；要求先按失败阶段和调用栈复现，再提出修改与测试。

网页无法打开时，在 EXE 所在目录运行：

```powershell
.\EasyInternship.exe --diagnose
.\EasyInternship.exe --export-diagnostics
.\EasyInternship.exe --export-diagnostics "D:/support.zip"
```

源码运行方式：

```powershell
python -m internship_agent --config config.json diagnose --output support.zip
```

日志包含失败阶段、关联任务/运行 ID、异常类型、调用栈文件/行号/函数名，以及可用的 errno、缺失文件名。文件路径会脱敏；原始异常消息、源代码行、局部变量、请求正文和响应正文不写入日志。环境报告只导出凭证是否配置、来源数量和运行计数，不导出凭证值、来源名称、文章内容或 SQLite 文件。

程序不会自动把诊断包发送给 DeepSeek 或其他服务。使用者自行选择是否将导出的包提供给 Agent。不要将整个 config.json 或微信数据库作为错误日志发送。

`FileNotFoundError` 本身不能证明缺少的是微信文件还是浏览器/CA 证书。先看阶段和环境检查，再根据调用栈判断；“无本机缓存消息”也不等于“公众号没有发布”。v0.3.0 及更早版本未记录的异常无法仅凭截图还原，需升级后复现。
