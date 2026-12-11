"""Vector store credentials are submitted as separate fields and composed by the engines."""
import asyncio

from nexus_knowledge.index.milvus import MilvusVectorIndex
from nexus_knowledge.index.postgres import PostgresVectorIndex
from nexus_platform.knowledge.stores import _endpoint_key


def test_postgres_builds_dsn_from_separate_fields():
    index = PostgresVectorIndex({'host': 'db.example.com', 'port': 5433, 'database': 'knowledge db',
                                 'username': 'user@example.com', 'password': 'p@ss:word'})
    assert index.dsn == ('postgresql://user%40example.com:p%40ss%3Aword@db.example.com:5433/'
                         'knowledge%20db')


def test_postgres_keeps_legacy_dsn():
    dsn = 'postgresql://legacy:secret@db.example.com:5432/knowledge'
    assert PostgresVectorIndex({'dsn': dsn}).dsn == dsn


def test_milvus_combines_separate_credentials():
    index = MilvusVectorIndex({'url': 'http://milvus.example.com:19530', 'username': 'root',
                               'password': 'Milvus'})
    try:
        assert index.client._client.headers['authorization'] == 'Bearer root:Milvus'
    finally:
        asyncio.run(index.client.close())


def test_milvus_keeps_legacy_token():
    index = MilvusVectorIndex({'url': 'http://milvus.example.com:19530', 'token': 'api-key'})
    try:
        assert index.client._client.headers['authorization'] == 'Bearer api-key'
    finally:
        asyncio.run(index.client.close())


def test_structured_endpoint_uses_host_port_and_database():
    assert _endpoint_key({'host': 'db.example.com', 'port': 5433, 'database': 'knowledge'}) == (
        'db.example.com:5433/knowledge')
