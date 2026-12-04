def check_config(config):
    result = []
    for field, value in [('llm.api_key', config.llm.api_key.get_secret_value()), ('tencent_docs.token', config.tencent_docs.token.get_secret_value())]:
        result.append({'field': field, 'level': 'ok' if value else 'warning', 'message': '已配置' if value else '未配置'})
    names = config.sources
    enabled = any((names.groups.presets, names.private_chats.presets, names.official_accounts.presets))
    result.append({'field': 'sources', 'level': 'ok' if enabled else 'warning', 'message': '已配置' if enabled else '请配置微信群、私聊或公众号'})
    return result
