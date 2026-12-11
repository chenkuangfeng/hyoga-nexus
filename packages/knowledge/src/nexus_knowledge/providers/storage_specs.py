"""Storage provider catalog and configuration validation shared by API and Web.

The provider order and field names follow WeKnora ``storageallowlist`` and
``StorageBackendConfig``. A field may declare ``visible_when`` / ``required_when``
conditions; the API returns them as data so the settings page can render the same
provider-specific form without a second hard-coded table.
"""
from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any, Mapping

from .blob import BlobStoreError

STORAGE_PROVIDERS: tuple[str, ...] = ('local', 'minio', 'cos', 'tos', 's3', 'oss', 'ks3', 'obs')

STORAGE_DISPLAY_NAMES: dict[str, str] = {
    'local': '本地目录',
    'minio': 'MinIO',
    'cos': '腾讯云 COS',
    'tos': '火山引擎 TOS',
    's3': 'Amazon S3',
    'oss': '阿里云 OSS',
    'ks3': '金山云 KS3',
    'obs': '华为云 OBS',
}

_MAX_FIELD_COUNT = 64
_MAX_VALUE_LENGTH = 4096


def _condition(field: str, *, equals: Any = None, not_equals: Any = None) -> dict[str, Any]:
    out: dict[str, Any] = {'field': field}
    if equals is not None:
        out['equals'] = equals
    if not_equals is not None:
        out['not_equals'] = not_equals
    return out


def _field(name: str, description: str, *, group: str = 'connection', kind: str = 'string',
           required: bool = False, sensitive: bool = False, default: Any = None,
           options: list[str] | None = None, visible_when: list[dict[str, Any]] | None = None,
           required_when: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        'name': name,
        'type': kind,
        'required': required,
        'sensitive': sensitive,
        'description': description,
        'group': group,
        'visible_when': visible_when or [],
        'required_when': required_when or [],
    }
    if default is not None:
        out['default'] = default
    if options:
        out['options'] = options
    return out


_MINIO_REMOTE = [_condition('mode', not_equals='docker')]

STORAGE_FIELDS: dict[str, list[dict[str, Any]]] = {
    'local': [
        _field('path_prefix', 'Path Prefix', group='advanced'),
    ],
    'minio': [
        _field('mode', 'Deployment Mode', group='basic', kind='select', required=True,
               default='remote', options=['remote', 'docker']),
        _field('endpoint', 'Endpoint', required=True, visible_when=_MINIO_REMOTE,
               required_when=_MINIO_REMOTE),
        _field('access_key_id', 'Access Key / Secret ID', required=True, sensitive=True,
               visible_when=_MINIO_REMOTE, required_when=_MINIO_REMOTE),
        _field('secret_access_key', 'Secret Key', required=True, sensitive=True,
               visible_when=_MINIO_REMOTE, required_when=_MINIO_REMOTE),
        _field('bucket_name', 'Bucket', required=True),
        _field('path_prefix', 'Path Prefix', group='advanced'),
        _field('use_ssl', 'Use SSL', group='advanced', kind='boolean', default=True),
    ],
    'cos': [
        _field('region', 'Region', required=True),
        _field('access_key_id', 'Access Key / Secret ID', required=True, sensitive=True),
        _field('secret_access_key', 'Secret Key', required=True, sensitive=True),
        _field('bucket_name', 'Bucket', required=True),
        _field('app_id', 'App ID'),
        _field('path_prefix', 'Path Prefix', group='advanced'),
        _field('temp_bucket_name', 'Temporary Bucket', group='advanced'),
        _field('temp_region', 'Temporary Region', group='advanced'),
    ],
    'tos': [
        _field('endpoint', 'Endpoint', required=True),
        _field('region', 'Region', required=True),
        _field('access_key_id', 'Access Key / Secret ID', required=True, sensitive=True),
        _field('secret_access_key', 'Secret Key', required=True, sensitive=True),
        _field('bucket_name', 'Bucket', required=True),
        _field('path_prefix', 'Path Prefix', group='advanced'),
        _field('temp_bucket_name', 'Temporary Bucket', group='advanced'),
        _field('temp_region', 'Temporary Region', group='advanced'),
    ],
    's3': [
        _field('endpoint', 'Endpoint', required=True),
        _field('region', 'Region', required=True),
        _field('access_key_id', 'Access Key / Secret ID', required=True, sensitive=True),
        _field('secret_access_key', 'Secret Key', required=True, sensitive=True),
        _field('bucket_name', 'Bucket', required=True),
        _field('path_prefix', 'Path Prefix', group='advanced'),
        _field('force_path_style', 'Force Path Style', group='advanced', kind='boolean', default=False),
    ],
    'oss': [
        _field('endpoint', 'Endpoint', required=True),
        _field('region', 'Region', required=True),
        _field('access_key_id', 'Access Key / Secret ID', required=True, sensitive=True),
        _field('secret_access_key', 'Secret Key', required=True, sensitive=True),
        _field('bucket_name', 'Bucket', required=True),
        _field('path_prefix', 'Path Prefix', group='advanced'),
        _field('use_temp_bucket', 'Use Temporary Bucket', group='advanced', kind='boolean', default=False),
        _field('temp_bucket_name', 'Temporary Bucket', group='advanced',
               visible_when=[_condition('use_temp_bucket', equals=True)]),
        _field('temp_region', 'Temporary Region', group='advanced',
               visible_when=[_condition('use_temp_bucket', equals=True)]),
    ],
    'ks3': [
        _field('endpoint', 'Endpoint', required=True),
        _field('region', 'Region', required=True),
        _field('access_key_id', 'Access Key / Secret ID', required=True, sensitive=True),
        _field('secret_access_key', 'Secret Key', required=True, sensitive=True),
        _field('bucket_name', 'Bucket', required=True),
        _field('path_prefix', 'Path Prefix', group='advanced'),
    ],
    'obs': [
        _field('endpoint', 'Endpoint', required=True),
        _field('region', 'Region', required=True),
        _field('access_key_id', 'Access Key / Secret ID', required=True, sensitive=True),
        _field('secret_access_key', 'Secret Key', required=True, sensitive=True),
        _field('bucket_name', 'Bucket', required=True),
        _field('path_prefix', 'Path Prefix', group='advanced'),
    ],
}

_INTERNAL_FIELDS = frozenset({'root'})
_ALL_FIELDS = frozenset({field['name'] for fields in STORAGE_FIELDS.values() for field in fields})
_BOOLEAN_FIELDS = frozenset({'use_ssl', 'force_path_style', 'use_temp_bucket'})


def normalize_provider(provider: str) -> str:
    """Return the canonical lower-case provider name or raise ``invalid_config``."""
    value = (provider or '').strip().lower()
    if value not in STORAGE_PROVIDERS:
        raise BlobStoreError('invalid_config', f'unsupported storage provider: {provider!r}')
    return value


def _conditions_match(conditions: list[dict[str, Any]], config: Mapping[str, Any]) -> bool:
    for condition in conditions:
        value = config.get(condition['field'])
        if 'equals' in condition and value != condition['equals']:
            return False
        if 'not_equals' in condition and value == condition['not_equals']:
            return False
    return True


def field_visible(field: Mapping[str, Any], config: Mapping[str, Any]) -> bool:
    """Whether a catalog field applies to the current configuration."""
    return _conditions_match(list(field.get('visible_when') or []), config)


def field_required(field: Mapping[str, Any], config: Mapping[str, Any]) -> bool:
    """Whether a field is required under the current configuration."""
    return bool(field.get('required')) and _conditions_match(list(field.get('required_when') or []), config)


def _has_value(value: Any) -> bool:
    return value is not None and (not isinstance(value, str) or bool(value.strip()))


def _normalize_prefix(value: Any) -> str:
    if value is None:
        return ''
    if not isinstance(value, str):
        raise BlobStoreError('invalid_config', 'path_prefix must be a string')
    prefix = value.strip().replace('\\', '/')
    if not prefix:
        return ''
    pure = PurePosixPath(prefix)
    if pure.is_absolute() or '..' in pure.parts:
        raise BlobStoreError('invalid_config', 'path_prefix must be a relative path without parent traversal')
    parts = [part for part in pure.parts if part not in ('', '.')]
    if not parts:
        return ''
    return '/'.join(parts)


def validate_storage_config(provider: str, config: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize one provider configuration.

    Only catalog fields plus the legacy local-only ``root`` key are accepted. Hidden
    conditional fields are dropped, defaults for visible fields are applied, and
    secrets are left untouched for the platform encryption layer. The deployment
    ``files_dir`` is injected by the platform as ``root`` and never comes from a
    request body.
    """
    provider = normalize_provider(provider)
    if not isinstance(config, Mapping):
        raise BlobStoreError('invalid_config', 'storage config must be an object')
    if len(config) > _MAX_FIELD_COUNT:
        raise BlobStoreError('invalid_config', f'storage config accepts at most {_MAX_FIELD_COUNT} fields')

    allowed = _ALL_FIELDS | _INTERNAL_FIELDS if provider == 'local' else _ALL_FIELDS
    out: dict[str, Any] = {}
    for key, value in config.items():
        if not isinstance(key, str) or not key or len(key) > 64:
            raise BlobStoreError('invalid_config', 'storage field names must be 1-64 characters')
        if key not in allowed:
            raise BlobStoreError('invalid_config', f'unknown storage field: {key}')
        if not _has_value(value):
            continue
        if isinstance(value, str):
            value = value.strip()
            if len(value) > _MAX_VALUE_LENGTH:
                raise BlobStoreError('invalid_config', f'{key} is too long')
        elif not isinstance(value, bool):
            raise BlobStoreError('invalid_config', f'{key} must be a string or boolean')
        if key in _BOOLEAN_FIELDS and not isinstance(value, bool):
            raise BlobStoreError('invalid_config', f'{key} must be a boolean')
        out[key] = value

    if provider == 'minio':
        mode = str(out.get('mode') or 'remote').strip().lower()
        if mode not in {'remote', 'docker'}:
            raise BlobStoreError('invalid_config', 'mode must be remote or docker')
        out['mode'] = mode

    if 'path_prefix' in out:
        prefix = _normalize_prefix(out['path_prefix'])
        if prefix:
            out['path_prefix'] = prefix
        else:
            out.pop('path_prefix', None)

    fields = STORAGE_FIELDS[provider]
    for field in fields:
        if not field_visible(field, out) and field['name'] in out:
            out.pop(field['name'])
    for field in fields:
        if not field_visible(field, out):
            continue
        name = field['name']
        if 'default' in field and name not in out:
            out[name] = field['default']
        if field.get('options') and name in out and out[name] not in field['options']:
            raise BlobStoreError('invalid_config', f"{name} must be one of {', '.join(field['options'])}")
        if field_required(field, out) and not _has_value(out.get(name)):
            raise BlobStoreError('invalid_config', f'{name} is required')

    if provider == 'local':
        for key in ('root', 'base_dir'):
            if key in out and not isinstance(out[key], str):
                raise BlobStoreError('invalid_config', f'{key} must be a string')
    return out
