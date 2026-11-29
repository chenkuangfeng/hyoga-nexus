"""QQ 官方 Webhook 验签与校验应答，按腾讯 botgo interaction 等价实现。"""
import json
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from nexus_platform.errors import Forbidden


def verify_event(raw: bytes, headers, config: dict) -> tuple[dict, dict | None]:
    """所有操作（含 op=13）先验签，避免未认证的挑战成为签名预言机。"""
    try:
        secret = config['app_secret'].encode()
        if not secret:
            raise ValueError()
        seed = (secret * (32 // len(secret) + 1))[:32]
        key = Ed25519PrivateKey.from_private_bytes(seed)
        timestamp = headers.get('x-signature-timestamp', '')
        if abs(time.time() - int(timestamp)) > 300:
            raise ValueError()
        signature = bytes.fromhex(headers.get('x-signature-ed25519', ''))
        key.public_key().verify(signature, timestamp.encode() + raw)
        if headers.get('x-bot-appid') != config['app_id']:
            raise ValueError()
        event = json.loads(raw)
        if event.get('op') == 13:
            data = event['d']
            plain, ts = data['plain_token'], data['event_ts']
            if not isinstance(plain, str) or not isinstance(ts, str) or len(plain) > 4096:
                raise ValueError()
            return event, {'plain_token': plain, 'signature': key.sign((ts + plain).encode()).hex()}
        return event, None
    except (ValueError, KeyError, TypeError, AttributeError, InvalidSignature):
        raise Forbidden('Invalid IM callback') from None
