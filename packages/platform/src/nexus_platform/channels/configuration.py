"""WeKnora IM 配置契约的 Python 映射；不依赖连接器或 SDK。

凭据在服务中加密，此模块只负责平台/模式字段验证及安全的表单元数据。
空白秘密表示编辑时保留，非秘密端点仍需连接器在每次请求时校验。
"""
from __future__ import annotations

from urllib.parse import urlsplit

from nexus_platform.errors import InvalidConfiguration

KINDS = ('wecom_app', 'wecom_bot', 'wechat', 'qq', 'dingtalk', 'feishu', 'lark', 'slack', 'telegram', 'mattermost', 'yunzhijia')
#: 产品入口分类；企业微信的两种实现共享企业归属。
PERSONAL_CHANNEL_KINDS = frozenset(('wechat', 'qq', 'telegram'))
ENTERPRISE_CHANNEL_KINDS = frozenset(KINDS) - PERSONAL_CHANNEL_KINDS

MODES = {
    'wecom_app': ('webhook',), 'wecom_bot': ('websocket',), 'wechat': ('longpoll',),
    'qq': ('websocket', 'webhook'), 'dingtalk': ('websocket',), 'feishu': ('websocket', 'webhook'),
    'lark': ('websocket', 'webhook'), 'slack': ('websocket', 'webhook'),
    'telegram': ('websocket', 'webhook'), 'mattermost': ('webhook',), 'yunzhijia': ('webhook', 'websocket'),
}
THREADS = frozenset(('feishu', 'lark', 'slack', 'telegram', 'mattermost', 'yunzhijia'))
FIELDS = {
    'wecom_app': ('corp_id', 'agent_secret', 'token', 'encoding_aes_key', 'corp_agent_id', 'api_base_url'),
    'wecom_bot': ('bot_id', 'secret', 'ws_endpoint'),
    'wechat': (), 'qq': ('app_id', 'app_secret', 'api_base_url', 'gateway_url', 'transport'),
    'dingtalk': ('app_id', 'app_secret', 'card_template_id'),
    'feishu': ('app_id', 'app_secret', 'api_base_url', 'verification_token', 'encrypt_key'),
    'lark': ('app_id', 'app_secret', 'api_base_url', 'verification_token', 'encrypt_key'),
    'slack': ('bot_token', 'app_token', 'signing_secret'),
    'telegram': ('bot_token', 'secret_token'),
    'mattermost': ('site_url', 'bot_token', 'outgoing_token', 'bot_user_id', 'post_to_main'),
    'yunzhijia': ('send_msg_url', 'secret', 'app_id', 'app_secret', 'timeout_seconds', 'allowed_webhook_host_suffix'),
}
PUBLIC = frozenset(('bot_id', 'app_id', 'api_base_url', 'ws_endpoint', 'gateway_url', 'corp_id', 'corp_agent_id',
                    'site_url', 'bot_user_id', 'post_to_main', 'timeout_seconds', 'allowed_webhook_host_suffix'))


def normalize(kind: str, mode: str | None, config: dict | None, *, existing: dict | None = None) -> tuple[str, dict]:
    """返回经校验模式和完整配置；未知字段、无效模式或缺失凭据抛出 InvalidConfiguration。"""
    if kind not in KINDS:
        raise InvalidConfiguration('Unknown channel kind')
    mode = mode or ('webhook' if kind in ('feishu', 'qq') else MODES[kind][0])
    if mode not in MODES[kind]:
        raise InvalidConfiguration('Unsupported channel mode')
    supplied = dict(config or {})
    if set(supplied) - set(FIELDS[kind]):
        raise InvalidConfiguration('Unknown channel configuration field')
    merged = dict(existing or {})
    for key, value in supplied.items():
        if not isinstance(value, (str, bool, int)) or len(str(value)) > 2048:
            raise InvalidConfiguration('Invalid channel configuration value')
        if value != '' or key in PUBLIC:
            merged[key] = value.strip() if isinstance(value, str) else value
    required = {
        'wecom_app': ('corp_id', 'agent_secret', 'token', 'encoding_aes_key', 'corp_agent_id'),
        'wecom_bot': ('bot_id', 'secret'), 'wechat': (), 'qq': ('app_id', 'app_secret'),
        'dingtalk': ('app_id', 'app_secret'), 'feishu': ('app_id', 'app_secret'), 'lark': ('app_id', 'app_secret'),
        'slack': ('bot_token', 'app_token' if mode == 'websocket' else 'signing_secret'),
        'telegram': ('bot_token',) + (('secret_token',) if mode == 'webhook' else ()),
        'mattermost': ('site_url', 'bot_token', 'outgoing_token'), 'yunzhijia': ('send_msg_url', 'secret'),
    }[kind]
    if kind in ('feishu', 'lark') and mode == 'webhook':
        required += ('verification_token', 'encrypt_key')
    if any(not isinstance(merged.get(key), str) or not merged[key].strip() for key in required):
        raise InvalidConfiguration('Required channel credentials are missing')
    if existing and any(key in supplied and supplied[key] and supplied[key] != existing.get(key) for key in ('api_base_url', 'site_url', 'ws_endpoint', 'gateway_url')):
        secrets = [key for key in required if key not in PUBLIC]
        if any(not supplied.get(key) for key in secrets):
            raise InvalidConfiguration('Changing the endpoint requires re-entering channel secrets')
    for key in ('api_base_url', 'site_url', 'send_msg_url', 'ws_endpoint', 'gateway_url'):
        value = merged.get(key)
        if value:
            url = urlsplit(value)
            if url.scheme != ('wss' if key in ('ws_endpoint', 'gateway_url') else 'https') or not url.hostname or url.username or url.password or url.fragment:
                raise InvalidConfiguration('Invalid channel endpoint')
    if kind == 'wecom_app' and len(merged.get('encoding_aes_key', '')) != 43:
        raise InvalidConfiguration('EncodingAESKey must have 43 characters')
    if kind == 'yunzhijia':
        suffix = str(merged.get('allowed_webhook_host_suffix') or 'yunzhijia.com').lower().strip('.')
        host = urlsplit(merged['send_msg_url']).hostname or ''
        if not suffix or not (host == suffix or host.endswith('.' + suffix)):
            raise InvalidConfiguration('Yunzhijia webhook host does not match allowed suffix')
        if mode == 'websocket':
            from urllib.parse import parse_qs
            if not parse_qs(urlsplit(merged['send_msg_url']).query).get('yzjtoken'):
                raise InvalidConfiguration('Yunzhijia websocket requires yzjtoken')
        timeout = merged.get('timeout_seconds', 10)
        if not isinstance(timeout, int) or isinstance(timeout, bool) or not 1 <= timeout <= 60:
            raise InvalidConfiguration('Invalid channel timeout')
    if kind == 'qq':
        merged['transport'] = mode
    return mode, merged


def public_config(config: dict) -> dict:
    """只返回可显示字段；秘密、带 token 的 URL 和内部状态均不回传。"""
    return {key: value for key, value in config.items() if key in PUBLIC}


def identity(kind: str, config: dict) -> str:
    """连接唯一标识输入；令牌型平台使用散列结果，不公开秘密。"""
    if kind == 'wecom_app':
        return f"{config.get('corp_id', '')}:{config.get('corp_agent_id', '')}"
    if kind == 'mattermost':
        return f"{config.get('site_url', '')}:{config.get('bot_token', '')}"
    return str(config.get('app_id') or config.get('bot_id') or config.get('bot_token') or config.get('send_msg_url') or '')
