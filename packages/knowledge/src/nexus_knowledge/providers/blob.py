"""Original-file storage backends.

Provider names, configuration keys and probe semantics follow WeKnora
``storageallowlist`` and ``StorageBackendConfig``. Keys are relative POSIX paths
built by the platform (``tenant/kb/document/version``); every store applies the
configured ``path_prefix`` and rejects absolute keys or ``..`` so a key cannot
escape the local directory or unexpectedly address an object outside the prefix.

Local writes go to a temporary file and are renamed into place. Remote stores
are thin, synchronous SDK adapters wrapped with :func:`asyncio.to_thread`.
"""
from __future__ import annotations

import asyncio
import ipaddress
import os
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path, PurePosixPath
from typing import Any, Mapping
from urllib.parse import urlsplit

from .. import capabilities


class BlobStoreError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class BlobStore(ABC):
    provider: str = ''

    @abstractmethod
    async def put(self, key: str, data: bytes) -> None: ...

    @abstractmethod
    async def get(self, key: str) -> bytes: ...

    @abstractmethod
    async def delete(self, key: str) -> None:
        """Delete a key; a missing key is not an error."""

    @abstractmethod
    async def ping(self) -> dict[str, Any]: ...


def _text(config: Mapping[str, Any], name: str, default: str = '') -> str:
    value = config.get(name, default)
    return str(value).strip() if value is not None else ''


def _required(config: Mapping[str, Any], name: str) -> str:
    value = _text(config, name)
    if not value:
        raise BlobStoreError('invalid_config', f'{name} is required')
    return value


def _normalized_key(key: str) -> str:
    if not isinstance(key, str) or not key:
        raise BlobStoreError('invalid_key', f'invalid storage key: {key!r}')
    pure = PurePosixPath(key.replace('\\', '/'))
    if pure.is_absolute() or '..' in pure.parts:
        raise BlobStoreError('invalid_key', f'invalid storage key: {key!r}')
    parts = [part for part in pure.parts if part not in ('', '.')]
    if not parts:
        raise BlobStoreError('invalid_key', f'invalid storage key: {key!r}')
    return '/'.join(parts)


def _prefixed(prefix: str, key: str) -> str:
    normalized = _normalized_key(key)
    prefix = (prefix or '').strip('/')
    return f'{prefix}/{normalized}' if prefix else normalized


def _endpoint(value: str, *, secure: bool = True) -> str:
    value = value.strip().rstrip('/')
    if '://' not in value:
        value = ('https://' if secure else 'http://') + value
    return value


def _provider_error(provider: str, action: str, *, code: str = '', status: int = 0) -> BlobStoreError:
    message = f'{provider} {action} failed'
    if code:
        message += f' ({code})'
    elif status:
        message += f' (HTTP {status})'
    error = 'connection_failed' if action == 'connectivity check' else 'provider_error'
    return BlobStoreError(error, message)


def _not_found(provider: str, key: str) -> BlobStoreError:
    return BlobStoreError('not_found', f'{provider} object is missing: {key}')


class LocalBlobStore(BlobStore):
    provider = 'local'

    def __init__(self, config: Mapping[str, Any]) -> None:
        base = _text(config, 'root') or _text(config, 'base_dir')
        if not base:
            raise BlobStoreError('invalid_config', 'local storage needs a root or base directory')
        self.prefix = _text(config, 'path_prefix').strip('/')
        root = Path(base)
        if self.prefix:
            pure = PurePosixPath(self.prefix)
            if pure.is_absolute() or '..' in pure.parts:
                raise BlobStoreError('invalid_config', 'path_prefix must be a relative path without parent traversal')
            root = root.joinpath(*[part for part in pure.parts if part not in ('', '.')])
        self.root = root.resolve()

    def _path(self, key: str) -> Path:
        pure = PurePosixPath(_normalized_key(key))
        return self.root.joinpath(*pure.parts)

    async def put(self, key: str, data: bytes) -> None:
        path = self._path(key)

        def work() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.upload-')
            try:
                with os.fdopen(fd, 'wb') as handle:
                    handle.write(data)
                os.replace(tmp, path)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise

        await asyncio.to_thread(work)

    async def get(self, key: str) -> bytes:
        path = self._path(key)
        try:
            return await asyncio.to_thread(path.read_bytes)
        except FileNotFoundError as exc:
            raise BlobStoreError('not_found', f'stored file is missing: {key}') from exc

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._path(key).unlink, True)

    async def ping(self) -> dict[str, Any]:
        def work() -> None:
            self.root.mkdir(parents=True, exist_ok=True)
            fd, probe = tempfile.mkstemp(dir=self.root, prefix='.nexus-probe-')
            os.close(fd)
            Path(probe).unlink(missing_ok=True)

        await asyncio.to_thread(work)
        return {'provider': 'local', 'path_prefix': self.prefix}


class _S3CompatibleBlobStore(BlobStore):
    """Shared boto3 adapter for MinIO, S3, KS3 and OBS."""

    def __init__(self, config: Mapping[str, Any], *, provider: str, endpoint: str, region: str,
                 access_key: str, secret_key: str, bucket: str, path_prefix: str,
                 addressing_style: str, signature_version: str = 's3v4') -> None:
        import boto3
        from botocore.config import Config

        self.provider = provider
        self.bucket = bucket
        self.prefix = path_prefix.strip('/')
        self.client = boto3.client(
            's3',
            endpoint_url=endpoint,
            region_name=region or 'us-east-1',
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            config=Config(
                signature_version=signature_version,
                s3={'addressing_style': addressing_style},
                request_checksum_calculation='when_required',
                connect_timeout=10,
                read_timeout=30,
                retries={'max_attempts': 1},
            ),
        )

    @staticmethod
    def _code(exc: Any) -> tuple[str, int]:
        response = getattr(exc, 'response', None) or {}
        code = str((response.get('Error') or {}).get('Code') or '')
        try:
            status = int((response.get('ResponseMetadata') or {}).get('HTTPStatusCode') or 0)
        except (TypeError, ValueError):
            status = 0
        return code, status

    def _translate(self, exc: Any, action: str, key: str | None = None) -> BlobStoreError:
        from botocore.exceptions import ClientError

        if isinstance(exc, ClientError):
            code, status = self._code(exc)
            if key is not None and (status == 404 or code in {'NoSuchKey', 'NotFound', 'NoSuchBucket'}):
                return _not_found(self.provider, key)
            if status in {401, 403}:
                return BlobStoreError('permission_denied', f'{self.provider} access denied')
            return _provider_error(self.provider, action, code=code, status=status)
        if key is not None and isinstance(exc, FileNotFoundError):
            return _not_found(self.provider, key)
        return _provider_error(self.provider, action)

    async def put(self, key: str, data: bytes) -> None:
        target = _prefixed(self.prefix, key)

        def work() -> None:
            self.client.put_object(Bucket=self.bucket, Key=target, Body=data)

        try:
            await asyncio.to_thread(work)
        except Exception as exc:
            raise self._translate(exc, 'upload') from None

    async def get(self, key: str) -> bytes:
        target = _prefixed(self.prefix, key)

        def work() -> bytes:
            response = self.client.get_object(Bucket=self.bucket, Key=target)
            body = response['Body']
            try:
                return body.read()
            finally:
                body.close()

        try:
            return await asyncio.to_thread(work)
        except Exception as exc:
            raise self._translate(exc, 'download', key) from None

    async def delete(self, key: str) -> None:
        target = _prefixed(self.prefix, key)

        def work() -> None:
            try:
                self.client.delete_object(Bucket=self.bucket, Key=target)
            except Exception as exc:
                from botocore.exceptions import ClientError

                if isinstance(exc, ClientError):
                    _, status = self._code(exc)
                    if status == 404:
                        return
                raise

        try:
            await asyncio.to_thread(work)
        except Exception as exc:
            raise self._translate(exc, 'delete') from None

    async def ping(self) -> dict[str, Any]:
        def work() -> None:
            self.client.head_bucket(Bucket=self.bucket)

        try:
            await asyncio.to_thread(work)
        except Exception as exc:
            raise self._translate(exc, 'connectivity check') from None
        return {'provider': self.provider, 'bucket': self.bucket}


class MinioBlobStore(_S3CompatibleBlobStore):
    provider = 'minio'

    def __init__(self, config: Mapping[str, Any]) -> None:
        mode = _text(config, 'mode', 'remote').lower() or 'remote'
        if mode == 'docker':
            endpoint = os.getenv('MINIO_ENDPOINT', '').strip()
            access_key = os.getenv('MINIO_ACCESS_KEY_ID', '').strip()
            secret_key = os.getenv('MINIO_SECRET_ACCESS_KEY', '').strip()
            bucket = _text(config, 'bucket_name') or os.getenv('MINIO_BUCKET_NAME', '').strip()
            if not endpoint or not access_key or not secret_key:
                raise BlobStoreError('invalid_config',
                                     'MinIO docker mode needs MINIO_ENDPOINT, MINIO_ACCESS_KEY_ID and '
                                     'MINIO_SECRET_ACCESS_KEY')
        else:
            endpoint = _required(config, 'endpoint')
            access_key = _required(config, 'access_key_id')
            secret_key = _required(config, 'secret_access_key')
            bucket = _required(config, 'bucket_name')
        use_ssl = config.get('use_ssl', True) is not False
        super().__init__(
            config,
            provider='minio',
            endpoint=_endpoint(endpoint, secure=use_ssl),
            region=_text(config, 'region') or 'us-east-1',
            access_key=access_key,
            secret_key=secret_key,
            bucket=bucket,
            path_prefix=_text(config, 'path_prefix'),
            addressing_style='path',
        )


class S3BlobStore(_S3CompatibleBlobStore):
    provider = 's3'

    def __init__(self, config: Mapping[str, Any]) -> None:
        endpoint = _endpoint(_required(config, 'endpoint'))
        host = (urlsplit(endpoint).hostname or '').lower()
        force_path = config.get('force_path_style') is True
        if force_path:
            addressing_style = 'path'
        elif host.endswith('amazonaws.com') or host.endswith('.myqcloud.com'):
            addressing_style = 'virtual'
        else:
            addressing_style = 'path'
        super().__init__(
            config,
            provider='s3',
            endpoint=endpoint,
            region=_required(config, 'region'),
            access_key=_required(config, 'access_key_id'),
            secret_key=_required(config, 'secret_access_key'),
            bucket=_required(config, 'bucket_name'),
            path_prefix=_text(config, 'path_prefix'),
            addressing_style=addressing_style,
        )


class KS3BlobStore(_S3CompatibleBlobStore):
    provider = 'ks3'

    def __init__(self, config: Mapping[str, Any]) -> None:
        super().__init__(
            config,
            provider='ks3',
            endpoint=_endpoint(_required(config, 'endpoint')),
            region=_required(config, 'region'),
            access_key=_required(config, 'access_key_id'),
            secret_key=_required(config, 'secret_access_key'),
            bucket=_required(config, 'bucket_name'),
            path_prefix=_text(config, 'path_prefix'),
            addressing_style='virtual',
            signature_version='s3',
        )


class OBSBlobStore(_S3CompatibleBlobStore):
    provider = 'obs'

    def __init__(self, config: Mapping[str, Any]) -> None:
        endpoint = _endpoint(_required(config, 'endpoint'))
        host = urlsplit(endpoint).hostname or ''
        try:
            path_style = bool(ipaddress.ip_address(host))
        except ValueError:
            path_style = False
        super().__init__(
            config,
            provider='obs',
            endpoint=endpoint,
            region=_required(config, 'region'),
            access_key=_required(config, 'access_key_id'),
            secret_key=_required(config, 'secret_access_key'),
            bucket=_required(config, 'bucket_name'),
            path_prefix=_text(config, 'path_prefix'),
            addressing_style='path' if path_style else 'virtual',
        )


class CosBlobStore(BlobStore):
    provider = 'cos'

    def __init__(self, config: Mapping[str, Any]) -> None:
        from qcloud_cos import CosConfig, CosS3Client

        self.bucket = _required(config, 'bucket_name')
        self.prefix = _text(config, 'path_prefix').strip('/')
        self.client = CosS3Client(CosConfig(
            Region=_required(config, 'region'),
            SecretId=_required(config, 'access_key_id'),
            SecretKey=_required(config, 'secret_access_key'),
            Scheme='https',
            Timeout=10,
        ))

    @staticmethod
    def _error(exc: Any) -> tuple[str, int]:
        try:
            code = str(exc.get_error_code() or '')
        except Exception:
            code = ''
        try:
            status = int(exc.get_status_code() or 0)
        except Exception:
            status = 0
        return code, status

    def _translate(self, exc: Any, action: str, key: str | None = None) -> BlobStoreError:
        from qcloud_cos.cos_exception import CosClientError, CosServiceError

        if isinstance(exc, CosServiceError):
            code, status = self._error(exc)
            if key is not None and (status == 404 or code in {'NoSuchKey', 'NotFound', 'NoSuchBucket'}):
                return _not_found(self.provider, key)
            if status in {401, 403}:
                return BlobStoreError('permission_denied', 'cos access denied')
            return _provider_error(self.provider, action, code=code, status=status)
        if isinstance(exc, CosClientError):
            return _provider_error(self.provider, action)
        return _provider_error(self.provider, action)

    async def put(self, key: str, data: bytes) -> None:
        target = _prefixed(self.prefix, key)

        def work() -> None:
            self.client.put_object(Bucket=self.bucket, Body=data, Key=target)

        try:
            await asyncio.to_thread(work)
        except Exception as exc:
            raise self._translate(exc, 'upload') from None

    async def get(self, key: str) -> bytes:
        target = _prefixed(self.prefix, key)

        def work() -> bytes:
            response = self.client.get_object(Bucket=self.bucket, Key=target)
            stream = response['Body'].get_raw_stream()
            try:
                return stream.read()
            finally:
                stream.close()

        try:
            return await asyncio.to_thread(work)
        except Exception as exc:
            raise self._translate(exc, 'download', key) from None

    async def delete(self, key: str) -> None:
        target = _prefixed(self.prefix, key)
        try:
            await asyncio.to_thread(self.client.delete_object, Bucket=self.bucket, Key=target)
        except Exception as exc:
            if self._error(exc)[1] == 404:
                return
            raise self._translate(exc, 'delete') from None

    async def ping(self) -> dict[str, Any]:
        try:
            await asyncio.to_thread(self.client.head_bucket, Bucket=self.bucket)
        except Exception as exc:
            raise self._translate(exc, 'connectivity check') from None
        return {'provider': 'cos', 'bucket': self.bucket}


class TosBlobStore(BlobStore):
    provider = 'tos'

    def __init__(self, config: Mapping[str, Any]) -> None:
        from tos import TosClientV2

        self.bucket = _required(config, 'bucket_name')
        self.prefix = _text(config, 'path_prefix').strip('/')
        self.client = TosClientV2(
            ak=_required(config, 'access_key_id'),
            sk=_required(config, 'secret_access_key'),
            endpoint=_endpoint(_required(config, 'endpoint')),
            region=_required(config, 'region'),
            request_timeout=30,
            connection_time=10,
        )

    @staticmethod
    def _error(exc: Any) -> tuple[str, int]:
        code = str(getattr(exc, 'code', '') or '')
        try:
            status = int(getattr(exc, 'status_code', 0) or 0)
        except (TypeError, ValueError):
            status = 0
        return code, status

    def _translate(self, exc: Any, action: str, key: str | None = None) -> BlobStoreError:
        from tos.exceptions import TosServerError

        if isinstance(exc, TosServerError):
            code, status = self._error(exc)
            if key is not None and (status == 404 or code in {'NoSuchKey', 'NotFound', 'NoSuchBucket'}):
                return _not_found(self.provider, key)
            if status in {401, 403}:
                return BlobStoreError('permission_denied', 'tos access denied')
            return _provider_error(self.provider, action, code=code, status=status)
        return _provider_error(self.provider, action)

    async def put(self, key: str, data: bytes) -> None:
        target = _prefixed(self.prefix, key)
        try:
            await asyncio.to_thread(self.client.put_object, bucket=self.bucket, key=target, content=data)
        except Exception as exc:
            raise self._translate(exc, 'upload') from None

    async def get(self, key: str) -> bytes:
        target = _prefixed(self.prefix, key)

        def work() -> bytes:
            return self.client.get_object(bucket=self.bucket, key=target).read()

        try:
            return await asyncio.to_thread(work)
        except Exception as exc:
            raise self._translate(exc, 'download', key) from None

    async def delete(self, key: str) -> None:
        target = _prefixed(self.prefix, key)
        try:
            await asyncio.to_thread(self.client.delete_object, bucket=self.bucket, key=target)
        except Exception as exc:
            if self._error(exc)[1] == 404:
                return
            raise self._translate(exc, 'delete') from None

    async def ping(self) -> dict[str, Any]:
        try:
            await asyncio.to_thread(self.client.head_bucket, bucket=self.bucket)
        except Exception as exc:
            raise self._translate(exc, 'connectivity check') from None
        return {'provider': 'tos', 'bucket': self.bucket}


class OssBlobStore(BlobStore):
    provider = 'oss'

    def __init__(self, config: Mapping[str, Any]) -> None:
        import oss2

        self.bucket_name = _required(config, 'bucket_name')
        self.prefix = _text(config, 'path_prefix').strip('/')
        endpoint = _endpoint(_required(config, 'endpoint'))
        self.bucket = oss2.Bucket(
            oss2.Auth(_required(config, 'access_key_id'), _required(config, 'secret_access_key')),
            endpoint,
            self.bucket_name,
            connect_timeout=10,
        )

    @staticmethod
    def _error(exc: Any) -> tuple[str, int]:
        code = str(getattr(exc, 'code', '') or '')
        try:
            status = int(getattr(exc, 'status', 0) or 0)
        except (TypeError, ValueError):
            status = 0
        return code, status

    def _translate(self, exc: Any, action: str, key: str | None = None) -> BlobStoreError:
        import oss2

        if isinstance(exc, oss2.exceptions.OssError):
            code, status = self._error(exc)
            if key is not None and (status == 404 or isinstance(exc, oss2.exceptions.NoSuchKey)):
                return _not_found(self.provider, key)
            if status in {401, 403}:
                return BlobStoreError('permission_denied', 'oss access denied')
            return _provider_error(self.provider, action, code=code, status=status)
        return _provider_error(self.provider, action)

    async def put(self, key: str, data: bytes) -> None:
        target = _prefixed(self.prefix, key)
        try:
            await asyncio.to_thread(self.bucket.put_object, target, data)
        except Exception as exc:
            raise self._translate(exc, 'upload') from None

    async def get(self, key: str) -> bytes:
        target = _prefixed(self.prefix, key)

        def work() -> bytes:
            response = self.bucket.get_object(target)
            try:
                return response.read()
            finally:
                response.close()

        try:
            return await asyncio.to_thread(work)
        except Exception as exc:
            raise self._translate(exc, 'download', key) from None

    async def delete(self, key: str) -> None:
        target = _prefixed(self.prefix, key)
        try:
            await asyncio.to_thread(self.bucket.delete_object, target)
        except Exception as exc:
            if self._error(exc)[1] == 404:
                return
            raise self._translate(exc, 'delete') from None

    async def ping(self) -> dict[str, Any]:
        try:
            await asyncio.to_thread(self.bucket.get_bucket_info)
        except Exception as exc:
            raise self._translate(exc, 'connectivity check') from None
        return {'provider': 'oss', 'bucket': self.bucket_name}


_PROVIDERS: dict[str, type[BlobStore]] = {
    'local': LocalBlobStore,
    'minio': MinioBlobStore,
    'cos': CosBlobStore,
    'tos': TosBlobStore,
    's3': S3BlobStore,
    'oss': OssBlobStore,
    'ks3': KS3BlobStore,
    'obs': OBSBlobStore,
}

capabilities.mark_available('storage_provider', 'local')
for _provider in ('minio', 'cos', 'tos', 's3', 'oss', 'ks3', 'obs'):
    capabilities.mark_available('storage_provider', _provider, verified=False)


def open_blob_store(provider: str, config: Mapping[str, Any]) -> BlobStore:
    """Validate ``config`` and open a provider. No network request is made here."""
    from .storage_specs import normalize_provider, validate_storage_config

    canonical = normalize_provider(provider)
    normalized = validate_storage_config(canonical, config)
    return _PROVIDERS[canonical](normalized)
