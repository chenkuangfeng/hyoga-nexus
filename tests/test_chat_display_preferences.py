"""个人显示偏好的严格校验、局部合并、认证及账号隔离。"""
import pytest
from test_platform import database  # noqa: F401
from test_auth import client, _bootstrap_owner, _login, CSRF  # noqa: F401


def test_chat_display_merge_clear_and_account_isolation(client):
    _bootstrap_owner(client.factory)
    _bootstrap_owner(client.factory, 'other-owner')
    _login(client, 'owner-one')
    url = '/api/v1/auth/me/preferences'
    assert client.put(url, json={'chat_display': {'mode': 'verbose'}}, headers=CSRF).status_code == 200
    result = client.put(url, json={'chat_display': {'auto_collapse': False}, 'gallery': {'mode': 'all'}}, headers=CSRF)
    assert result.json()['data']['preferences']['chat_display'] == {'mode': 'verbose', 'auto_collapse': False}
    assert client.get('/api/v1/auth/me').json()['data']['user']['preferences']['chat_display']['mode'] == 'verbose'
    _login(client, 'other-owner')
    assert 'chat_display' not in client.get('/api/v1/auth/me').json()['data']['user']['preferences']
    _login(client, 'owner-one')
    cleared = client.put(url, json={'chat_display': None}, headers=CSRF).json()['data']['preferences']
    assert 'chat_display' not in cleared
    assert cleared['gallery'] == {'mode': 'all'}


@pytest.mark.parametrize('display', [
    {'mode': 'broken'}, {'mode': None}, {'auto_collapse': 'true'},
    {'friendly_tool_labels': 1}, {'unexpected': True},
])
def test_invalid_display_values_are_rejected(client, display):
    _bootstrap_owner(client.factory)
    _login(client, 'owner-one')
    assert client.put('/api/v1/auth/me/preferences', json={'chat_display': display}, headers=CSRF).status_code == 422


def test_display_write_requires_authentication_and_csrf(client):
    assert client.put('/api/v1/auth/me/preferences', json={'chat_display': {'mode': 'off'}}).status_code == 401
    _bootstrap_owner(client.factory)
    _login(client, 'owner-one')
    assert client.put('/api/v1/auth/me/preferences', json={'chat_display': {'mode': 'off'}}).status_code == 403
