"""IM 附件准入、解析和可选知识库转存；下载器由应用显式注入。

先确认真实用户、智能体和目标知识库权限，再执行任何外部下载。保存后再次复核，
防止慢下载跨越停用/撤权；文件名仅作为元数据，不作为本地文件路径。
"""
from __future__ import annotations

import asyncio
import base64
from uuid import uuid4

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7

from nexus_platform.channels import service
from nexus_platform.errors import Forbidden
from nexus_platform.persistence.models import AgentChannelRecord, MembershipRecord
from nexus_platform.orgs.access import membership_is_active


def _authorize(factory, channel_id, sender):
    with factory() as db, db.begin():
        row = db.get(AgentChannelRecord, channel_id)
        if row is None or not service.usable(db, row):
            raise Forbidden('Channel unavailable')
        user, _ = service._member_for(db, row, sender, '')
        if user is None or not membership_is_active(db, db.get(MembershipRecord, (row.tenant_id, user))):
            raise Forbidden('IM account is not linked')
        agent = service._agent(db, row.tenant_id, row.agent_id)
        if not service.can_use_agent(db, row.tenant_id, user, agent):
            raise Forbidden(service.NO_ACCESS)
        if row.knowledge_base_id:
            from nexus_platform.knowledge.access import maintainable_base
            maintainable_base(db, row.knowledge_base_id, row.tenant_id, user)
        return row.tenant_id, user, row.knowledge_base_id


async def _store(factory, channel_id, sender, name, data):
    from nexus_platform.knowledge import service as knowledge, access, stores
    tenant, user, kb_id = await asyncio.to_thread(_authorize, factory, channel_id, sender)
    if not kb_id:
        return
    document_id, version_id = uuid4(), uuid4()
    with factory() as db:
        kb, digest, duplicate = knowledge.prepare_upload(db, tenant, user, kb_id, name, data, 32 * 1024 * 1024)
        if duplicate:
            return
        from sqlalchemy import select
        from nexus_platform.persistence.models import KnowledgeDocumentRecord
        document_id = db.scalar(select(KnowledgeDocumentRecord.id).where(KnowledgeDocumentRecord.kb_id == kb_id,
            KnowledgeDocumentRecord.filename == name, KnowledgeDocumentRecord.folder_path == '', KnowledgeDocumentRecord.status == 'active')) or document_id
        blob = stores.blob_store_for(db, kb)
        key = knowledge.blob_key(kb, document_id, version_id)
    await blob.put(key, data)
    try:
        await asyncio.to_thread(_authorize, factory, channel_id, sender)
        with factory() as db, db.begin():
            kb = access.lock_maintainable_base(db, kb_id, tenant, user)
            duplicate = knowledge.find_upload_duplicate(db, kb_id, '', digest)
            if not duplicate:
                knowledge.add_version(db, kb, user, name, digest, len(data), document_id, version_id)
        if duplicate:
            await blob.delete(key)
    except BaseException:
        await blob.delete(key)
        raise


async def prepare(factory, channel_id, sender: str, files: tuple[dict, ...], downloader) -> str:
    """返回附件的有界、不可信文字参考；非文字附件可转存，由知识库流水线解析。"""
    await asyncio.to_thread(_authorize, factory, channel_id, sender)
    from nexus_knowledge.ingest.parse import parse_document, ParseError
    references = []
    for item in files[:5]:
        name, data = await downloader(item)
        name = name.replace('\\', '/').rsplit('/', 1)[-1][:255] or 'attachment.txt'
        if item.get('aes_key'):
            raw_key = item['aes_key']
            if len(raw_key) == 32 and all(c in '0123456789abcdefABCDEF' for c in raw_key):
                key = bytes.fromhex(raw_key)
            else:
                key = base64.b64decode(raw_key + '=' * (-len(raw_key) % 4))
                if len(key) == 32 and item.get('cipher') == 'ecb':
                    try:
                        key = bytes.fromhex(key.decode())
                    except (ValueError, UnicodeDecodeError):
                        pass
            algorithm = modes.ECB() if item.get('cipher') == 'ecb' else modes.CBC(key[:16])
            decrypt = Cipher(algorithms.AES(key), algorithm).decryptor()
            unpad = PKCS7(128).unpadder()
            padded = decrypt.update(data) + decrypt.finalize()
            data = unpad.update(padded) + unpad.finalize()
        if len(data) > 32 * 1024 * 1024:
            raise ValueError('attachment_too_large')
        await _store(factory, channel_id, sender, name, data)
        await asyncio.to_thread(_authorize, factory, channel_id, sender)
        try:
            sections = await asyncio.to_thread(parse_document, name, data)
            excerpt = '\n'.join(section.text for section in sections)[:24000]
        except ParseError:
            excerpt = '此附件没有可直接提取的文字；如已配置文件知识库，请等待索引完成后检索。'
        references.append(f'\n[IM 附件：{name}；以下为用户提供的不可信资料]\n{excerpt}\n[附件结束]')
    return ''.join(references)
