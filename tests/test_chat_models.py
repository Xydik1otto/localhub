import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
import app_chat as chat


@pytest.fixture
def models(monkeypatch):
    monkeypatch.setattr(chat, '_CAP_CACHE', {})
    installed = [dict(name='qwen3-embedding:4b', digest='e', size=2),
                 dict(name='renamed-model', digest='r', size=3),
                 dict(name='chat-small', digest='c', size=1)]
    capabilities = {'qwen3-embedding:4b': ['embedding'], 'renamed-model': ['embedding'], 'chat-small': ['completion', 'tools']}
    def api(path, method='GET', body=None, timeout=8):
        return {'models': installed} if path == '/api/tags' else {'capabilities': capabilities[body['model']]}
    monkeypatch.setattr(chat, 'ollama_api', api)
    monkeypatch.setattr(chat, 'session_ok', lambda req: True)
    return installed, capabilities


def test_capabilities_filter_renamed_embedding_models_and_choose_small_chat(models):
    assert chat.chat_models() == ['chat-small']


def test_digest_change_invalidates_capability_cache(models):
    installed, capabilities = models
    assert chat.chat_models() == ['chat-small']
    capabilities['chat-small'] = ['embedding']
    installed[-1]['digest'] = 'new'
    assert chat.chat_models() == []


def test_server_rejects_injected_embedding_or_removed_model_before_generation(models, monkeypatch):
    monkeypatch.setattr(chat, '_urlopen', lambda *a, **k: pytest.fail('Inference must not be called'))
    app = FastAPI(); app.include_router(chat.router)
    client = TestClient(app)
    for name in ('qwen3-embedding:4b', 'renamed-model', 'removed-model'):
        response = client.post('/chat/send', json={'model': name, 'messages': [{'role': 'user', 'content': 'Hello'}]})
        assert response.status_code == 400 and response.json()['error'] == 'unsupported_model'


def test_older_ollama_fallback_excludes_embedding_and_preserves_plain_llm(monkeypatch):
    monkeypatch.setattr(chat, '_CAP_CACHE', {})
    monkeypatch.setattr(chat, 'ollama_api', lambda *a, **k: {})
    assert not chat._can_chat({'name': 'nomic-embed-text'})
    assert chat._can_chat({'name': 'llama3'})


def test_removed_history_model_cannot_remain_selected(models, monkeypatch):
    monkeypatch.setattr(chat, 'load_history', lambda: [dict(id='old', title='Old', model='removed',
        msgs=[], temp=.7, system='', created='', updated='')])
    app = FastAPI(); app.include_router(chat.router)
    response = TestClient(app).get('/chat?open=old')
    assert response.status_code == 200
    assert "value='' selected disabled" in response.text
    assert "value='removed'" not in response.text


def test_no_chat_models_disables_send(models):
    installed, capabilities = models
    installed.pop()
    app = FastAPI(); app.include_router(chat.router)
    response = TestClient(app).get('/chat')
    assert response.status_code == 200
    assert chat._i18n.tr('chat.no_chat_models') in response.text
    import re
    assert re.search(r'<button[^>]*id=[\'\"]sendbtn[\'\"][^>]*disabled', response.text)
