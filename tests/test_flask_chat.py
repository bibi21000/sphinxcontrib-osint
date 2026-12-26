# -*- encoding: utf-8 -*-
"""Tests des routes de discussion et de l'historique."""
import json
import sys
import time
from types import SimpleNamespace

import pytest

pytest.importorskip('flask')

from flask import Flask

from fake_openwebui import error
from sphinxcontrib.osint import chat_history_store
from sphinxcontrib.osint.chat_history_store import MemoryHistoryStore, RedisHistoryStore
from sphinxcontrib.osint.flask_chat_routes import VISITOR_COOKIE, chat_bp


class FakeRedis:
    def __init__(self, **kwargs):
        self.kwargs, self.data, self.ttl = kwargs, {}, None

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, ex=None):
        self.data[key], self.ttl = value, ex

    def delete(self, key):
        self.data.pop(key, None)


@pytest.fixture
def chat(fake_openwebui, monkeypatch):
    clients = []

    def redis(**kwargs):
        clients.append(FakeRedis(**kwargs))
        return clients[-1]

    monkeypatch.setitem(sys.modules, 'redis', SimpleNamespace(Redis=redis))
    kid = fake_openwebui.add_knowledge('doc')
    app = Flask(__name__)
    app.register_blueprint(chat_bp)
    app.config['SPHINX'] = SimpleNamespace(config=SimpleNamespace(
        osint_webui_chat_url='http://owui.test', osint_webui_chat_token='admin-key',
        osint_webui_chat_knowledge={'base': {'id': kid}},
        osint_webui_chat_prompts={'medor': {'prompt': 'p', 'model': 'mistral:latest'}},
        osint_webui_chat_connect_timeout=1, osint_webui_chat_read_timeout=2,
        osint_webui_chat_history_ttl=60, osint_webui_chat_redis_prefix='h:',
        osint_flask_redis_host='h', osint_flask_redis_port=1, osint_flask_redis_db=2,
        osint_flask_redis_password=None))
    return SimpleNamespace(app=app, client=app.test_client(), server=fake_openwebui,
        redis=clients)


def ask(chat, question='q', url='/chat/medor/base'):
    return chat.client.post(url, json={'question': question})


def history(chat):
    (value,) = chat.redis[0].data.values()
    return json.loads(value)


def test_answer_and_history(chat):
    ret = ask(chat, 'première')
    assert ret.status_code == 200 and ret.get_json() == {'answer': 'doc-0.txt'}
    cookie = ret.headers['Set-Cookie']
    assert VISITOR_COOKIE in cookie and 'HttpOnly' in cookie and 'SameSite=Lax' in cookie
    ask(chat, 'seconde')
    assert [m['content'] for m in history(chat)] == ['première', 'doc-0.txt',
        'seconde', 'doc-0.txt']
    assert len(chat.redis) == 1 and chat.redis[0].ttl == 60


def test_history_is_bounded(chat):
    for i in range(12):
        ask(chat, str(i))
    assert len(history(chat)) == 20 and history(chat)[0]['content'] == '2'


def test_visitors_do_not_share_history(chat):
    ask(chat)
    other = chat.app.test_client()
    other.post('/chat/medor/base', json={'question': 'q'})
    assert len(chat.redis[0].data) == 2


def test_reset(chat):
    ask(chat)
    assert chat.client.post('/chat/medor/base/reset').status_code == 204
    assert chat.redis[0].data == {}


@pytest.mark.parametrize('payload', [None, {}, {'question': ''}])
def test_missing_question(chat, payload):
    assert chat.client.post('/chat/medor/base', json=payload).status_code == 400


@pytest.mark.parametrize('url', ['/chat/nope/base', '/chat/medor/nope'])
def test_unknown_agent_or_knowledge(chat, url):
    assert ask(chat, url=url).status_code == 404


def test_backend_errors(chat):
    import requests

    path = ('POST', '/api/chat/completions')
    chat.server.failures[path] = error(400, 'secret interne')
    ret = ask(chat)
    assert ret.status_code == 502 and ret.get_json() == {'error': 'chat backend error'}
    chat.server.failures[path] = requests.exceptions.Timeout('lent')
    assert ask(chat).status_code == 502
    assert chat.redis[0].data == {}


def test_redis_is_required_at_first_request(chat, monkeypatch):
    monkeypatch.setitem(sys.modules, 'redis', None)
    chat.app.testing = True
    with pytest.raises(ImportError, match='pip install redis'):
        ask(chat)


def test_redis_store_survives_an_outage(caplog):
    def down(*args, **kwargs):
        raise ConnectionError('down')

    store = RedisHistoryStore(SimpleNamespace(get=down, set=down, delete=down))
    assert store.get('k') == []
    store.set('k', [])
    store.delete('k')
    assert caplog.text.count('Redis unavailable') == 3
    assert RedisHistoryStore(FakeRedis()).get('absent') == []


def test_memory_store(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(chat_history_store, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    store = MemoryHistoryStore(ttl=10)
    assert store.get('k') == []
    store.set('k', ['a'])
    assert store.get('k') == ['a']
    now[0] = 11
    assert store.get('k') == []
    store.set('k', ['a'])
    store.delete('k')
    store.delete('k')
    assert store.get('k') == []
    store.close()


def test_memory_store_sweeps_expired_entries():
    store = MemoryHistoryStore(ttl=-1, sweep_interval=0.01)
    store.set('k', ['a'])
    for _ in range(200):
        if not store._data:
            break
        time.sleep(0.01)
    assert store._data == {}
    store.close()
    store._sweeper.join(2)
    assert not store._sweeper.is_alive()


@pytest.mark.parametrize('body', [['q'], 'q', {'question': ['q']}])
def test_body_that_is_not_a_question(chat, body):
    assert chat.client.post('/chat/medor/base', json=body).status_code == 400
