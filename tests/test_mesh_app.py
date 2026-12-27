# -*- encoding: utf-8 -*-
"""Branchement du mesh (conf.py, Flask, commandes) et robustesse face aux
données reçues des pairs."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from click.testing import CliRunner

from sphinxcontrib.osint.mesh import registry as registry_module
from sphinxcontrib.osint.mesh import routes
from sphinxcontrib.osint.mesh.registry import PeerRegistry, registry_from_config
from sphinxcontrib.osint.mesh.translation_memory import TranslationMemory
from sphinxcontrib.osint.plugins.flask import Flask as FlaskPlugin
from sphinxcontrib.osint.scripts import Common
from sphinxcontrib.osint.scripts import mesh as script

from test_flask_app import extra_conf, flask_module, site  # noqa: F401  (fixtures)


def config(**values):
    options = {name: default for name, default, _ in FlaskPlugin.config_values()}
    options.update(osint_mesh_enabled=True, osint_mesh_peer_id='me',
        osint_text_translate='fr')
    options.update({f'osint_mesh_{k}': v for k, v in values.items()})
    return SimpleNamespace(**options)


def peers_file(folder, *peers):
    path = folder / 'peers.json'
    path.write_text(json.dumps({'peers': list(peers)}), encoding='utf-8')
    return path


PEER = {'id': 'other', 'url': 'http://other.example', 'lang': 'en'}


class FakeSession:
    """Réponses JSON par fin d'adresse."""

    def __init__(self, **answers):
        self.answers = {'info': {}, 'keywords': {}, 'peers': {}, 'search': {}, **answers}
        self.sent = []

    def _answer(self, url, headers):
        self.sent.append((url, headers))
        value = self.answers[url.rsplit('/', 1)[1]]
        if isinstance(value, Exception):
            raise value
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: value)

    def get(self, url, headers, timeout):
        return self._answer(url, headers)

    def post(self, url, json, headers, timeout):
        return self._answer(url, headers)


def registry(session=None, **kwargs):
    reg = PeerRegistry(self_id='me', self_url='http://me.example', lang='en',
        session=session or FakeSession(), **kwargs)
    reg.add_peer('other', 'http://other.example/', 'en', source='bootstrap')
    return reg


# -- configuration -------------------------------------------------------

def test_mesh_is_disabled_by_default():
    defaults = {name: default for name, default, _ in FlaskPlugin.config_values()}
    assert defaults['osint_mesh_enabled'] is False


def test_registry_from_config_resolves_paths(tmp_path):
    peers_file(tmp_path, PEER)
    reg = registry_from_config(
        config(bootstrap='peers.json', translation_memory='memory.json', secret='s'),
        'xapian', srcdir=str(tmp_path))
    assert (reg.lang, reg.secret) == ('fr', 's')
    assert list(reg.known_peers()) == ['other']
    assert reg.translation_memory.path == str(tmp_path / 'memory.json')


def test_registry_from_config_without_files():
    reg = registry_from_config(config(lang='de'), None)
    assert reg.lang == 'de'
    assert reg.translation_memory.path is None
    assert not reg.known_peers()


def test_routes_build_registry_from_sphinx_config(app_factory, tmp_path):
    peers_file(tmp_path, PEER)
    app = app_factory(None)
    del app.extensions['osint_mesh']
    app.config['SPHINX'] = SimpleNamespace(
        config=config(bootstrap='peers.json'), srcdir=str(tmp_path))
    with app.app_context():
        found = routes.get_mesh_registry()
        assert found is routes.get_mesh_registry()
    assert list(found.known_peers()) == ['other']


def test_admin_sync(app_factory, monkeypatch):
    client = app_factory(registry()).test_client()
    monkeypatch.delenv('OSINT_ADMIN_TOKEN', raising=False)
    assert client.post('/mesh/v1/admin/sync').status_code == 404
    monkeypatch.setenv('OSINT_ADMIN_TOKEN', 'admin')
    assert client.post('/mesh/v1/admin/sync?token=no').status_code == 403
    answer = client.post('/mesh/v1/admin/sync', headers={'X-Admin-Token': 'admin'})
    assert answer.get_json() == {'status': 'ok', 'peers': {'other': True}, 'failed': []}


# -- données invalides ---------------------------------------------------

@pytest.mark.parametrize('body', ['[1]', '"q"', '{"q": 3}', '{"q": ["a"]}', 'x', ''])
def test_search_route_rejects_bad_payload(app_factory, body):
    client = app_factory(registry()).test_client()
    answer = client.post('/mesh/v1/search', data=body, content_type='application/json')
    assert answer.status_code == 400


def test_search_route_with_infinite_limit(app_factory):
    reg = registry(local_search_fn=lambda query, limit: [{'title': str(limit)}])
    answer = app_factory(reg).test_client().post('/mesh/v1/search',
        data='{"q": "a", "limit": 1e999}', content_type='application/json')
    assert answer.get_json()['results'] == [{'title': '10'}]


@pytest.mark.parametrize('name', ['info', 'keywords', 'peers'])
def test_sync_with_invalid_answer(name):
    reg = registry(FakeSession(**{name: ['not', 'a', 'dict']}))
    assert reg.sync_all() == {'other': False}


def test_sync_ignores_invalid_values():
    reg = registry(FakeSession(
        info={'lang': 4},
        keywords={'keywords': 'abc', 'entities': ['Acme', None]},
        peers={'peers': ['x', {'id': 5, 'url': 'http://five'}, {'id': 'nourl'},
            {'id': 'file', 'url': 'file:///etc'}, {'id': 'good', 'url': 'http://good',
            'lang': ['en']}]}))
    assert reg.sync_peer('other')
    known = reg.known_peers()
    assert sorted(known) == ['good', 'other']
    assert known['good']['lang'] is None
    assert known['other']['lang'] == 'en'
    assert known['other']['keywords'] == set()
    assert known['other']['entities'] == {'acme'}


def test_peer_cannot_redirect_a_bootstrap_peer():
    reg = registry()
    reg.add_peer('other', 'http://evil.example', source='peer')
    assert reg.known_peers()['other']['url'] == 'http://other.example'
    reg.add_peer('other', 'http://moved.example', source='bootstrap')
    assert reg.known_peers()['other']['url'] == 'http://moved.example'


def test_bootstrap_ignores_incomplete_entries(tmp_path):
    reg = registry()
    reg.load_bootstrap(peers_file(tmp_path, 'x', {'id': 'a'}, {'url': 'http://b'},
        {'id': 'c', 'url': 'http://c'}))
    assert sorted(reg.known_peers()) == ['c', 'other']


@pytest.mark.parametrize('payload', [[], 'x', {'results': 'x'}, {'results': None}])
def test_search_peer_with_invalid_answer(payload):
    assert registry(FakeSession(search=payload))._search_peer('other', 'q', 5) == []


def test_malformed_remote_results_do_not_break_the_search():
    remote = {'results': ['x',
        {'title': 7, 'url': 9, 'score': 'high', 'description': None},
        {'title': 'nan', 'url': 'javascript:x', 'score': 'nan'},
        {'title': 'ok', 'url': 'https://ok', 'score': '3'}]}
    reg = registry(FakeSession(search=remote),
        local_search_fn=lambda query, limit: [{'title': 'mine', 'score': 1}])
    found = {r['title']: r for r in reg.mesh_search('q', mode='deep')}
    assert set(found) == {'', 'nan', 'ok', 'mine'}
    assert found['ok']['url'] == 'https://ok'
    assert found['nan']['url'] == found['']['url'] == ''


def test_search_survives_failing_peer_and_local_search():
    def broken(query, limit):
        raise RuntimeError('boom')
    reg = registry(FakeSession(search=requests.ConnectionError()), local_search_fn=broken)
    assert reg.mesh_search('q', mode='deep') == []
    assert reg.sync_peer('unknown') is False
    assert reg._search_peer('unknown', 'q', 1) == []
    assert reg._select_peers_for_query('  ') == []


@pytest.mark.parametrize('content', ['[]', '{"fr": 1}', 'not json'])
def test_translation_memory_with_unexpected_content(tmp_path, content):
    path = tmp_path / 'memory.json'
    path.write_text(content, encoding='utf-8')
    assert TranslationMemory(str(path)).get('fr', 'a') is None


# -- commandes -----------------------------------------------------------

def test_commands_are_registered():
    assert {'mesh-sync', 'mesh-keywords', 'mesh-search', 'mesh-translation-set'} \
        <= set(script.cli.commands)
    tomllib = pytest.importorskip('tomllib')
    project = Path(__file__).parent.parent / 'pyproject.toml'
    scripts = tomllib.loads(project.read_text(encoding='utf-8'))['project']['scripts']
    assert scripts['osint_mesh'] == 'sphinxcontrib.osint.scripts.mesh:cli'


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Lance une commande sur un projet dont la configuration est donnée."""
    session = FakeSession(keywords={'keywords': ['acme']},
        search={'results': [{'title': 'Remote', 'url': 'http://r', 'score': 1}]})
    monkeypatch.setattr(registry_module.requests, 'Session', lambda: session)
    monkeypatch.setattr(PeerRegistry, '_xapian_local_search', lambda *a, **k: [])
    monkeypatch.setattr(script, 'parser_makefile', lambda docdir: ('src', str(tmp_path)))

    def _run(command, *args, code=0, **options):
        app = SimpleNamespace(config=config(**options), srcdir=str(tmp_path))
        monkeypatch.setattr(script, 'get_app', lambda **kwargs: app)
        result = CliRunner().invoke(getattr(script, command), list(args),
            obj=Common(str(tmp_path)))
        assert result.exit_code == code, result.output + repr(result.exception)
        return result.output

    _run.session = session
    peers_file(tmp_path, PEER)
    return _run


@pytest.mark.parametrize('command, args', [('mesh_sync', ()), ('mesh_keywords', ()),
    ('mesh_search_cmd', ('acme',))])
def test_commands_when_disabled(run, command, args):
    assert 'not enabled' in run(command, *args, code=2, enabled=False)


@pytest.mark.parametrize('command, args', [('mesh_sync', ()), ('mesh_search_cmd', ('a',))])
def test_commands_without_bootstrap(run, command, args):
    assert 'bootstrap is not configured' in run(command, *args, code=2)


def test_sync_command(run, tmp_path):
    assert '1 peer(s) synced' in run('mesh_sync', bootstrap='peers.json')
    run.session.answers['info'] = requests.ConnectionError('down')
    assert 'other: FAILED' in run('mesh_sync', code=1, bootstrap='peers.json')
    peers_file(tmp_path)
    assert 'nothing to sync' in run('mesh_sync', bootstrap='peers.json')


def test_keywords_command(run):
    assert '0 keyword(s)' in run('mesh_keywords')


def test_keywords_command_lists_terms(run, monkeypatch):
    monkeypatch.setattr(PeerRegistry, 'local_keywords', lambda self, force: (['war'], 1))
    monkeypatch.setattr(PeerRegistry, 'local_entities', lambda self, force: (['Acme'], 1))
    output = run('mesh_keywords', '--force')
    assert '  war' in output and '  Acme' in output


def test_search_command(run):
    output = run('mesh_search_cmd', 'acme', bootstrap='peers.json')
    assert '[other] (1.00) Remote' in output and 'http://r' in output
    assert 'No results' in run('mesh_search_cmd', 'nothing', bootstrap='peers.json')


def test_translation_set_without_language(run, monkeypatch):
    app = SimpleNamespace(config=config(translation_memory='m.json'), srcdir='.')
    app.config.osint_text_translate = None
    monkeypatch.setattr(script, 'get_app', lambda **kwargs: app)
    result = CliRunner().invoke(script.mesh_translation_set, ['a', 'b'], obj=Common('.'))
    assert result.exit_code == 2 and 'No source language' in result.output


def test_translation_set_command(run, tmp_path):
    assert 'not configured' in run('mesh_translation_set', 'a', 'b', code=2)
    run('mesh_translation_set', 'a', 'b', translation_memory='m.json')
    run('mesh_translation_set', ' Guerre ', 'War', translation_memory='m.json')
    assert TranslationMemory(str(tmp_path / 'm.json')).get('fr', 'guerre') == 'war'


# -- application Flask ----------------------------------------------------

def test_app_without_mesh(site):
    assert site.client.get('/searchmesh.html').status_code == 404
    assert site.client.get('/mesh/v1/info').status_code == 404


class TestEnabled:

    @pytest.fixture
    def extra_conf(self):
        return ("osint_mesh_enabled = True\nosint_mesh_peer_id = 'me'\n"
            "osint_mesh_secret = 'token'\n")

    def test_peer_routes(self, site):
        assert site.client.get('/mesh/v1/info').status_code == 401
        answer = site.client.get('/mesh/v1/info', headers={'X-Mesh-Token': 'token'})
        assert answer.get_json()['id'] == 'me'

    def test_page(self, site, monkeypatch):
        assert 'name="q"' in site.client.get('/searchmesh.html').get_data(as_text=True)
        results = [{'title': '<b>x</b>', 'url': 'http://x', 'peer_id': 'me',
            'normalized_score': 1.0, 'description': 'd', 'type': 't', 'country': 'FR'}]
        calls = []
        monkeypatch.setattr(PeerRegistry, 'mesh_search',
            lambda self, query, **options: calls.append(options['mode']) or results)
        page = site.client.get('/searchmesh.html?q=%3Ci%3E&m=deep').get_data(as_text=True)
        assert '&lt;b&gt;x&lt;/b&gt;' in page and '<i>' not in page
        assert calls == ['deep']

    def test_page_reports_errors(self, site, monkeypatch):
        def broken(self, query, **options):
            raise RuntimeError('secret detail')
        monkeypatch.setattr(PeerRegistry, 'mesh_search', broken)
        page = site.client.get('/searchmesh.html?q=a').get_data(as_text=True)
        assert 'mesh a échoué' in page and 'secret detail' not in page


def test_warns_when_open(flask_module, caplog):
    from flask import Flask
    app = Flask('open')
    flask_module.register_mesh(app, config())
    assert 'open to anyone' in caplog.text
    assert 'osint_mesh' in app.blueprints


# -- traductions et index en échec ----------------------------------------

def test_default_translator_is_the_text_plugin(monkeypatch):
    from sphinxcontrib.osint.plugins.text import Text
    monkeypatch.setattr(Text, 'translate',
        lambda text, dest, src_lang: (True, f'{src_lang}>{dest}:{text}', src_lang))
    assert PeerRegistry._default_translate_fn('a', 'en', 'fr') == (True, 'fr>en:a')


@pytest.mark.parametrize('answer, expected', [
    ((True, 'One\nTwo'), ['One', 'Two']),
    ((True, 'One'), ['un', 'deux']),
    ((False, ''), ['un', 'deux']),
    (RuntimeError(), ['un', 'deux']),
])
def test_result_titles_translation(answer, expected):
    def translate(text, dest, src):
        if isinstance(answer, Exception):
            raise answer
        return answer
    reg = PeerRegistry(self_id='me', self_url='', lang='fr', translate_fn=translate)
    found = reg._translate_result_titles([{'title': 'un'}, {'title': 'deux'}])
    assert [r['title'] for r in found] == expected


def test_stemmer_language_name(monkeypatch):
    def name(lang):
        return PeerRegistry(self_id='me', self_url='', lang=lang)._stemmer_language_name()
    assert name(None) is None

    def broken(alpha_2):
        raise RuntimeError
    import sys
    monkeypatch.setitem(sys.modules, 'pycountry',
        SimpleNamespace(languages=SimpleNamespace(get=broken)))
    assert name('fr') is None


@pytest.mark.parametrize('method, extractor', [
    ('local_keywords', 'extract_top_terms'),
    ('local_entities', 'extract_canonical_labels')])
def test_unreadable_index_keeps_the_previous_list(monkeypatch, method, extractor):
    reg = PeerRegistry(self_id='me', self_url='', lang='en', xapian_dir='x')
    monkeypatch.setattr(registry_module, extractor, lambda *a, **k: ['old'])
    assert getattr(reg, method)()[0] == ['old']

    def broken(*args, **kwargs):
        raise OSError
    monkeypatch.setattr(registry_module, extractor, broken)
    assert getattr(reg, method)(force=True)[0] == ['old']
