"""IM 文件元数据与有界下载；权限准入由平台在下载前执行。"""
from __future__ import annotations

import json
from urllib.parse import quote, urlsplit

import httpx

from nexus_core.egress import download
from .im import DeliveryError

MAX_BYTES = 32 * 1024 * 1024


def descriptors(kind: str, body: dict) -> tuple[dict, ...]:
    """只提取平台认证事件中的附件引用，绝不信任附件声明的权限或保存路径。"""
    if kind == 'wecom_app' and body.get('MsgType') in ('file', 'image'):
        return ({'key': body.get('MediaId'), 'name': body.get('FileName') or 'image.jpg'},)
    if kind == 'wecom_bot' and body.get('msgtype') in ('file', 'image'):
        item = body.get(body['msgtype'], {})
        return ({'url': item.get('url', ''), 'name': item.get('filename') or ('image.jpg' if body['msgtype'] == 'image' else 'file.txt'), 'aes_key': item.get('aeskey', ''), 'cipher': 'cbc'},)
    if kind == 'dingtalk' and body.get('msgtype') in ('file', 'picture'):
        item = body.get('content', {})
        if isinstance(item, str): item = json.loads(item)
        return ({'key': item.get('downloadCode') or item.get('pictureDownloadCode'), 'name': item.get('fileName') or 'image.jpg'},)
    if kind in ('feishu', 'lark'):
        msg = body.get('event', {}).get('message', {})
        if msg.get('message_type') in ('file', 'image'):
            item = json.loads(msg.get('content', '{}'))
            return ({'key': item.get('file_key') or item.get('image_key'), 'message': msg.get('message_id'),
                     'name': item.get('file_name') or 'image.jpg', 'type': msg['message_type']},)
    if kind == 'slack':
        return tuple({'url': item.get('url_private_download') or item.get('url_private'), 'name': item.get('name') or 'file.txt'} for item in body.get('event', {}).get('files', [])[:5])
    if kind == 'telegram':
        msg = body.get('message', {}); item = msg.get('document') or (msg.get('photo') or [{}])[-1]
        return ({'key': item['file_id'], 'name': item.get('file_name') or 'image.jpg'},) if item.get('file_id') else ()
    if kind == 'mattermost':
        ids = body.get('file_ids') or []
        if isinstance(ids, str):
            try: ids = json.loads(ids)
            except ValueError: ids = [value for value in ids.split(',') if value]
        return tuple({'key': key, 'name': 'attachment.txt'} for key in ids[:5])
    if kind == 'qq':
        return tuple({'url': item.get('url'), 'name': item.get('filename') or 'image.jpg'} for item in body.get('attachments', [])[:5])
    return ()


async def fetch(bot, item: dict) -> tuple[str, bytes]:
    """平台授权下载，重定向不转发秘密；32 MiB 上限由流式下载执行。"""
    from .extended import safe_request
    kind, c = bot.kind, bot.config
    name, url, headers = str(item.get('name') or 'attachment.txt'), item.get('url'), {}
    async with httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False) as client:
        if kind == 'wecom_app':
            base = str(c.get('api_base_url') or 'https://qyapi.weixin.qq.com').rstrip('/')
            info = await safe_request(client, 'GET', base + '/cgi-bin/gettoken', params={'corpid': c['corp_id'], 'corpsecret': c['agent_secret']})
            from urllib.parse import urlencode
            url = base + '/cgi-bin/media/get?' + urlencode({'access_token': info['access_token'], 'media_id': item['key']})
        elif kind in ('feishu', 'lark'):
            headers = await bot.headers(client)
            url = bot.base() + '/open-apis/im/v1/messages/' + quote(item['message'], safe='') + '/resources/' + quote(item['key'], safe='') + '?type=' + item['type']
        elif kind == 'dingtalk':
            info = await safe_request(client, 'POST', 'https://api.dingtalk.com/v1.0/robot/messageFiles/download',
                headers=await bot.headers(client), json={'robotCode': c['app_id'], 'downloadCode': item['key']})
            url = info['downloadUrl']
        elif kind == 'telegram':
            prefix = f"https://api.telegram.org/bot{c['bot_token']}"
            info = await safe_request(client, 'POST', prefix + '/getFile', json={'file_id': item['key']})
            path = info.get('result', {}).get('file_path', '')
            if not path or '..' in path.split('/'):
                raise DeliveryError('attachment_unavailable')
            url = f"https://api.telegram.org/file/bot{c['bot_token']}/" + path
        elif kind == 'mattermost':
            prefix = c['site_url'].rstrip('/') + '/api/v4/files/' + quote(item['key'], safe='')
            headers = await bot.headers(client)
            info = await safe_request(client, 'GET', prefix + '/info', headers=headers)
            name, url = info['name'], prefix
        elif kind == 'slack':
            host = urlsplit(url or '').hostname or ''
            if host != 'files.slack.com' and not host.endswith('.slack.com'):
                raise DeliveryError('attachment_destination_denied')
            headers = await bot.headers(client)
    if not isinstance(url, str) or not url.startswith('https://'):
        raise DeliveryError('attachment_unavailable')
    try:
        result = await download(url, max_bytes=MAX_BYTES, timeout=30, headers=headers, max_redirects=0, on_oversize='error')
        if result.status >= 300:
            raise DeliveryError('attachment_redirect_denied')
        return name, result.body
    except DeliveryError:
        raise
    except Exception:
        raise DeliveryError('attachment_download_failed') from None
