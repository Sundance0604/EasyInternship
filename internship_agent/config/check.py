"""Offline deployment checks: report fields, never secret values."""
def check_config(config):
    rows=[]
    def add(field,level,message): rows.append(dict(field=field,level=level,message=message))
    add('llm.api_key','ok' if config.llm.api_key.get_secret_value() else 'warning','已配置' if config.llm.api_key.get_secret_value() else '未填写，AI 筛选暂不可用')
    for field,path in [('paths.resume_path',config.paths.resume_path),('paths.wechat_data_dir',config.paths.wechat_data_dir),('mail.oauth_client_path',config.mail.oauth_client_path)]:
        if path is None:
            add(field,'info','自动发现' if 'wechat' in field else '未指定，可稍后配置')
        elif not path.exists(): add(field,'warning','路径不存在，请检查本机路径')
        else: add(field,'ok','路径存在')
    add('sources.groups.presets','ok' if config.sources.groups.presets else 'warning','已配置' if config.sources.groups.presets else '请填写目标群名')
    add('mail.gmail_account','ok' if config.mail.gmail_account else 'warning','已配置' if config.mail.gmail_account else '未填写，Gmail 暂不可用')
    token=config.mail.token_path or config.paths.data_dir/'gmail'/'token.json'
    add('mail.token_path','ok' if token.exists() else 'info','已有本地令牌（有效性将在连接时核对）' if token.exists() else '首次授权后自动生成')
    return rows
