import requests

import qsmith.app.routes.runtime as runtime


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


def test_provider_models_route_is_registered(client):
    response = client.get('/api/settings/provider-models/unknown')

    assert response.status_code == 200
    assert response.json() == {'configured': False, 'models': []}


def test_provider_models_returns_complete_ids_without_auth_for_magpie(monkeypatch):
    monkeypatch.setenv('MAGPIE_BASE_URL', 'http://127.0.0.1:3425/v1')
    monkeypatch.delenv('MAGPIE_API_KEY', raising=False)
    captured = {}

    def fake_get(url, **kwargs):
        captured.update({'url': url, **kwargs})
        return _FakeResponse({'data': [
            {'id': 'auto/deepseek-v4-pro'},
            {'id': 'ai8888-1/gpt-6-astra'},
            {'id': 'auto/deepseek-v4-pro'},
        ]})

    monkeypatch.setattr(runtime, 'robust_request_get', fake_get)

    result = runtime.get_provider_models('MAGPIE')

    assert result == {
        'configured': True,
        'models': ['auto/deepseek-v4-pro', 'ai8888-1/gpt-6-astra'],
    }
    assert captured['url'] == 'http://127.0.0.1:3425/v1/models'
    assert captured['headers'] == {}
    assert captured['timeout'] == 5
    assert captured['proxies'] == {'http': None, 'https': None}


def test_provider_models_adds_bearer_for_configured_key(monkeypatch):
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'test-key')
    monkeypatch.setenv('DEEPSEEK_API_BASE', 'https://example.invalid/v1')
    captured = {}

    def fake_get(url, **kwargs):
        captured.update(kwargs)
        return _FakeResponse({'data': [{'id': 'deepseek-flash'}]})

    monkeypatch.setattr(runtime, 'robust_request_get', fake_get)

    assert runtime.get_provider_models('deepseek') == {
        'configured': True,
        'models': ['deepseek-flash'],
    }
    assert captured['headers'] == {'Authorization': 'Bearer test-key'}


def test_provider_models_falls_back_to_unconfigured_for_unknown_missing_or_failed(monkeypatch):
    def unexpected_get(*args, **kwargs):
        raise AssertionError('HTTP must not run for unknown or unconfigured providers')

    monkeypatch.setattr(runtime, 'robust_request_get', unexpected_get)
    assert runtime.get_provider_models('unknown') == {
        'configured': False,
        'models': [],
    }
    monkeypatch.delenv('SILICONFLOW_API_KEY', raising=False)
    assert runtime.get_provider_models('siliconflow') == {
        'configured': False,
        'models': [],
    }

    monkeypatch.setenv('DEEPSEEK_API_KEY', 'test-key')

    def failing_get(*args, **kwargs):
        raise requests.exceptions.Timeout('timeout')

    monkeypatch.setattr(runtime, 'robust_request_get', failing_get)
    assert runtime.get_provider_models('deepseek') == {
        'configured': False,
        'models': [],
    }


def test_provider_models_treats_empty_or_invalid_lists_as_unconfigured(monkeypatch):
    monkeypatch.setenv('MAGPIE_BASE_URL', 'http://127.0.0.1:3425/v1')
    monkeypatch.delenv('MAGPIE_API_KEY', raising=False)

    monkeypatch.setattr(
        runtime, 'robust_request_get', lambda *args, **kwargs: _FakeResponse({'data': []}),
    )
    assert runtime.get_provider_models('magpie') == {
        'configured': False,
        'models': [],
    }
    monkeypatch.setattr(
        runtime, 'robust_request_get',
        lambda *args, **kwargs: _FakeResponse({'data': [{'id': ''}, {'id': None}]}),
    )
    assert runtime.get_provider_models('magpie') == {
        'configured': False,
        'models': [],
    }


def test_provider_models_post_uses_draft_form_credentials(client, monkeypatch):
    monkeypatch.delenv('ZHONGZHAN_GPT_API_KEY', raising=False)
    monkeypatch.delenv('ZHONGZHAN_GPT_BASE_URL', raising=False)
    captured = {}

    def fake_get(url, **kwargs):
        captured.update({'url': url, **kwargs})
        return _FakeResponse({'data': [{'id': 'gpt-draft-model'}]})

    monkeypatch.setattr(runtime, 'robust_request_get', fake_get)

    response = client.post(
        '/api/settings/provider-models/zhongzhan_gpt',
        data={
            'api_key': 'draft-key',
            'api_base_url': 'https://gateway.example/v1',
        },
        headers={'X-Local-Token': runtime._core.LOCAL_TOKEN},
    )

    assert response.status_code == 200
    assert response.json() == {
        'configured': True,
        'models': ['gpt-draft-model'],
    }
    assert captured['url'] == 'https://gateway.example/v1/models'
    assert captured['headers'] == {'Authorization': 'Bearer draft-key'}


def test_provider_models_post_ignores_masked_draft_key(client, monkeypatch):
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'saved-key')
    monkeypatch.setenv('DEEPSEEK_API_BASE', 'https://example.invalid/v1')
    captured = {}

    def fake_get(url, **kwargs):
        captured.update({'url': url, **kwargs})
        return _FakeResponse({'data': [{'id': 'deepseek-flash'}]})

    monkeypatch.setattr(runtime, 'robust_request_get', fake_get)

    response = client.post(
        '/api/settings/provider-models/deepseek',
        data={'api_key': 'save••••key'},
        headers={'X-Local-Token': runtime._core.LOCAL_TOKEN},
    )

    assert response.status_code == 200
    assert captured['url'] == 'https://example.invalid/v1/models'
    assert captured['headers'] == {'Authorization': 'Bearer saved-key'}


def test_provider_models_post_allows_keyless_explicit_local_base(client, monkeypatch):
    monkeypatch.delenv('ZHONGZHAN_CLAUDE_API_KEY', raising=False)
    monkeypatch.delenv('ZHONGZHAN_CLAUDE_BASE_URL', raising=False)
    captured = {}

    def fake_get(url, **kwargs):
        captured.update({'url': url, **kwargs})
        return _FakeResponse({'data': [{'id': 'local-model'}]})

    monkeypatch.setattr(runtime, 'robust_request_get', fake_get)

    response = client.post(
        '/api/settings/provider-models/zhongzhan_claude',
        data={'api_base_url': 'http://127.0.0.1:9999/v1'},
        headers={'X-Local-Token': runtime._core.LOCAL_TOKEN},
    )

    assert response.status_code == 200
    assert captured['headers'] == {}
