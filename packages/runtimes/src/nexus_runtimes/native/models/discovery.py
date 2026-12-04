"""Bounded, read-only upstream model discovery using the same controlled transport as inference."""
from __future__ import annotations

import asyncio
import json

import httpx

from nexus_core.runtime import RuntimeFault
from .errors import failure
from .network import provider_client

MAX_RESPONSE_BYTES = 1024 * 1024
MAX_MODELS = 1000
MAX_PAGES = 3


async def discover_models(*, base_url: str, api_key: str, protocol: str) -> tuple[list[str], bool]:
    """Return unique model IDs and whether the bounded response is incomplete.

    No model generation or configuration write occurs. Authentication stays server-side; neither
    raw upstream errors nor additional model metadata are returned. Pagination stays on the same
    validated endpoint. Unsupported endpoints and malformed/oversized responses raise stable faults.
    """
    if protocol not in ('openai_chat_completions', 'openai_responses', 'anthropic_messages'):
        raise RuntimeFault('model_configuration_invalid')
    if not api_key or not api_key.strip():
        raise RuntimeFault('model_configuration_invalid')
    anthropic = protocol == 'anthropic_messages'
    headers = ({'x-api-key': api_key, 'anthropic-version': '2023-06-01'} if anthropic
               else {'Authorization': 'Bearer ' + api_key})
    models: set[str] = set()
    cursor: str | None = None
    truncated = False
    try:
        async with asyncio.timeout(15), provider_client(base_url, timeout=10) as client:
            for page in range(MAX_PAGES):
                params = {'limit': '100'} if anthropic else {}
                if cursor:
                    params['after_id'] = cursor
                async with client.stream('GET', base_url.rstrip('/') + '/models', headers=headers, params=params) as response:
                    if response.status_code in (404, 405):
                        raise RuntimeFault('model_discovery_unsupported')
                    if not 200 <= response.status_code < 300:
                        raise failure(status=response.status_code)
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                            raise RuntimeFault('model_response_too_large')
                        body.extend(chunk)
                try:
                    data = json.loads(body)
                except (ValueError, UnicodeDecodeError):
                    raise RuntimeFault('model_stream_invalid') from None
                if not isinstance(data, dict) or not isinstance(data.get('data'), list):
                    raise RuntimeFault('model_stream_invalid')
                for item in data['data']:
                    value = item.get('id') if isinstance(item, dict) else None
                    if not isinstance(value, str):
                        continue
                    value = value.strip()
                    if not value or len(value) > 160 or any(ord(c) < 32 or ord(c) == 127 for c in value):
                        continue
                    if api_key in value:  # A broken/malicious endpoint must not reflect the credential.
                        continue
                    if value not in models and len(models) >= MAX_MODELS:
                        truncated = True
                        break
                    models.add(value)
                if truncated:
                    break
                if data.get('has_more') is not True:
                    break
                next_cursor = data.get('last_id')
                if (not anthropic or not isinstance(next_cursor, str) or not next_cursor
                        or len(next_cursor) > 256 or api_key in next_cursor
                        or any(ord(c) < 32 for c in next_cursor)
                        or next_cursor == cursor or page == MAX_PAGES - 1):
                    truncated = True
                    break
                cursor = next_cursor
    except (TimeoutError, httpx.TimeoutException):
        raise RuntimeFault('model_timeout') from None
    except httpx.RequestError:
        raise RuntimeFault('model_provider_unavailable') from None
    return sorted(models), truncated
