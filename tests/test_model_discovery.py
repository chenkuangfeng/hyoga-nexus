"""Upstream discovery bounds, shared credential ownership and draft-only enterprise queries."""
import asyncio

import httpx
import pytest

from nexus_core.runtime import RuntimeFault
from nexus_runtimes.native.models import discovery
from test_model_settings import settings_client, database  # noqa: F401


def mock_transport(monkeypatch, handler):
    monkeypatch.setattr(discovery, 'provider_client', lambda *args, **kwargs:
                        httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def test_model_ids_are_bounded_deduplicated_and_do_not_reflect_the_key(monkeypatch):
    def handler(request):
        assert str(request.url) == 'https://models.example/v1/models'
        assert request.headers['authorization'] == 'Bearer secret-marker'
        return httpx.Response(200, json={'data': [{'id': name} for name in
            ['zeta', 'alpha', 'alpha', '', 'bad\nname', 'x' * 161, 'secret-marker']] + [None, {}]})
    mock_transport(monkeypatch, handler)
    assert asyncio.run(discovery.discover_models(base_url='https://models.example/v1/',
        api_key='secret-marker', protocol='openai_chat_completions')) == (['alpha', 'zeta'], False)


def test_anthropic_uses_its_headers_and_bounded_same_origin_pagination(monkeypatch):
    cursors = []
    def handler(request):
        assert request.headers['x-api-key'] == 'secret-marker'
        assert request.headers['anthropic-version'] == '2023-06-01'
        assert 'authorization' not in request.headers and request.url.host == 'models.example'
        cursors.append(request.url.params.get('after_id'))
        return httpx.Response(200, json={'data': [{'id': f'model-{len(cursors)}'}],
            'has_more': True, 'last_id': f'cursor-{len(cursors)}'})
    mock_transport(monkeypatch, handler)
    models, truncated = asyncio.run(discovery.discover_models(base_url='https://models.example/v1',
        api_key='secret-marker', protocol='anthropic_messages'))
    assert cursors == [None, 'cursor-1', 'cursor-2'] and len(models) == 3 and truncated


@pytest.mark.parametrize('status,code', [(404, 'model_discovery_unsupported'), (405, 'model_discovery_unsupported'),
    (401, 'model_authentication_failed'), (500, 'model_provider_unavailable')])
def test_provider_errors_are_sanitized(monkeypatch, status, code):
    mock_transport(monkeypatch, lambda _: httpx.Response(status, text='secret-marker upstream detail'))
    with pytest.raises(RuntimeFault) as error:
        asyncio.run(discovery.discover_models(base_url='https://models.example/v1',
            api_key='secret-marker', protocol='openai_responses'))
    assert error.value.code == code and 'secret-marker' not in str(error.value)


def test_oversized_and_malformed_responses_are_rejected(monkeypatch):
    monkeypatch.setattr(discovery, 'MAX_RESPONSE_BYTES', 16)
    mock_transport(monkeypatch, lambda _: httpx.Response(200, content=b'x' * 17))
    with pytest.raises(RuntimeFault, match='model_response_too_large'):
        asyncio.run(discovery.discover_models(base_url='https://models.example/v1',
            api_key='key', protocol='openai_chat_completions'))
    mock_transport(monkeypatch, lambda _: httpx.Response(200, content=b'bad json'))
    with pytest.raises(RuntimeFault, match='model_stream_invalid'):
        asyncio.run(discovery.discover_models(base_url='https://models.example/v1',
            api_key='key', protocol='openai_chat_completions'))


def test_list_cap_and_empty_response(monkeypatch):
    mock_transport(monkeypatch, lambda _: httpx.Response(200, json={'data': [{'id': str(i)} for i in range(1001)]}))
    models, truncated = asyncio.run(discovery.discover_models(base_url='https://models.example/v1',
        api_key='secret-marker', protocol='openai_chat_completions'))
    assert len(models) == 1000 and truncated
    mock_transport(monkeypatch, lambda _: httpx.Response(200, json={'data': []}))
    assert asyncio.run(discovery.discover_models(base_url='https://models.example/v1',
        api_key='secret-marker', protocol='openai_chat_completions')) == ([], False)


def test_enterprise_discovery_reuses_only_same_address_shared_key(settings_client, monkeypatch):
    from nexus_api.http import model_settings
    client, path, _, _, _, _ = settings_client
    provider = client.post(path + '/providers', json={'name': 'Shared', 'scope': 'tenant',
        'base_url': 'https://models.example/v1', 'api_key': 'secret-marker'}).json()
    calls = []
    async def fake(**kwargs):
        calls.append(kwargs)
        return ['model-a'], False
    monkeypatch.setattr(model_settings, 'discover_models', fake)
    route = path.replace('/model-settings', '/admin/model-settings') + '/discover-models'
    payload = {'provider_id': provider['id'], 'base_url': 'https://models.example/v1'}
    reply = client.post(route, json=payload)
    assert reply.status_code == 200 and reply.json() == {'ok': True, 'models': ['model-a'], 'truncated': False}
    assert calls[0]['api_key'] == 'secret-marker' and 'secret-marker' not in reply.text
    assert client.post(route, json={**payload, 'base_url': 'https://other.example/v1'}).status_code == 422
    assert len(calls) == 1
    assert client.post(route, json={**payload, 'base_url': 'https://other.example/v1', 'api_key': 'replacement'}).status_code == 200
    assert calls[-1]['api_key'] == 'replacement'
    # Discovery is read-only with respect to provider/model configuration.
    providers = client.get(path).json()['providers']
    assert len(providers) == 1 and providers[0]['models'] == [] and providers[0]['base_url'] == payload['base_url']


def test_enterprise_discovery_rejects_member_personal_and_cross_tenant_providers(settings_client, database, monkeypatch):
    from nexus_api.http import model_settings
    client, path, identity, owner, member, _ = settings_client
    async def unexpected(**kwargs):
        pytest.fail('unauthorized discovery must never reach the provider')
    monkeypatch.setattr(model_settings, 'discover_models', unexpected)
    route = path.replace('/model-settings', '/admin/model-settings') + '/discover-models'
    payload = {'base_url': 'https://models.example/v1', 'api_key': 'secret-marker'}
    identity[0] = member
    assert client.post(route, json=payload).status_code == 403
    identity[0] = owner
    personal = client.post(path + '/providers', json={'name': 'Private', 'scope': 'personal', **payload}).json()
    assert client.post(route, json={**payload, 'provider_id': personal['id']}).status_code == 404
    assert client.post(route, json={**payload, 'provider_id': '00000000-0000-0000-0000-000000000001'}).status_code == 404
    from nexus_platform.tenants.service import create_tenant
    with database() as db:
        other = create_tenant(db, owner, 'Other enterprise')
    foreign = client.post(f'/api/v1/tenants/{other.id}/model-settings/providers',
        json={'name': 'Other shared', 'scope': 'tenant', **payload}).json()
    assert client.post(route, json={**payload, 'provider_id': foreign['id']}).status_code == 404


def test_enterprise_discovery_failure_does_not_echo_supplier_content(settings_client, monkeypatch):
    from nexus_api.http import model_settings
    client, path, *_ = settings_client
    async def fake(**kwargs):
        raise RuntimeFault('model_discovery_unsupported')
    monkeypatch.setattr(model_settings, 'discover_models', fake)
    reply = client.post(path.replace('/model-settings', '/admin/model-settings') + '/discover-models',
        json={'base_url': 'https://models.example/v1', 'api_key': 'secret-marker'})
    assert reply.status_code == 200 and reply.json()['code'] == 'model_discovery_unsupported'
    assert 'secret-marker' not in reply.text
