# -*- encoding: utf-8 -*-
"""Fonctions utilitaires, rôles et crochets de plugins de sphinxcontrib.osint."""
import json
from types import SimpleNamespace as NS

import pytest

from sphinxcontrib import osint
from sphinxcontrib.osint import osintlib


@pytest.fixture
def quest():
    q = osint.OSIntQuest()
    q.add_org('org1', 'Org Un', sources='s1')
    q.add_source('s1', 'S', url='https://u.example')
    return q


@pytest.fixture
def env(quest):
    config = NS(osint_extsrc_text='label')
    return NS(config=config, domains={'osint': NS(quest=quest)})


def role(env, text):
    return NS(env=env, text=text, rawtext=text, options={})


@pytest.fixture
def no_plugins(monkeypatch):
    monkeypatch.setattr(osint, 'osint_plugins', {})


@pytest.mark.parametrize('kind', [
    'org', 'ident', 'relation', 'event', 'link', 'quote', 'source', 'graph',
    'report', 'csv', 'city', 'country', 'sourcelist', 'unknown',
])
def test_get_xref_data_missing_key(env, no_plugins, kind):
    assert osint.get_xref_data(role(env, ''), kind, f'{kind}.none') is None


@pytest.mark.parametrize('attr', ['url', 'youtube', 'bsky', 'link'])
def test_external_source_url_priority(env, quest, attr):
    source = quest.sources['source.s1']
    for name in ('url', 'youtube', 'bsky', 'link'):
        setattr(source, name, None)
    setattr(source, attr, 'https://x.example')
    obj = quest.orgs['org.org1']
    assert osint.get_external_src_text(env, obj) == ('Org Un', 'https://x.example')
    assert osint.get_external_src_text(env, obj, 'name')[0] == 'org.org1'


def test_external_source_without_source(env):
    assert osint.get_external_src_text(env, object()) == (None, None)


@pytest.mark.parametrize('text, display', [
    ('org.org1', 'Org Un'),
    ('Mon texte <org.org1>', 'Mon texte'),
    ('Voir <<org.org1>>', 'Voir Org Un'),
])
def test_get_external_src_data(env, no_plugins, text, display):
    assert osint.get_external_src_data(env, role(env, text)) == (
        display, 'https://u.example')


@pytest.mark.parametrize('role_type, attribute, expected', [
    ('OsintExternalSourceRole', None, 'Org Un'),
    ('OsintExternalSourceRole', 'url', 'https://u.example'),
    ('OsintExternalUrlRole', None, 'https://u.example'),
    ('OsintExternalUrlRole', 'url', 'https://u.example'),
    ('OsintEventRole', None, 'Org Un'),
])
def test_future_role(env, no_plugins, role_type, attribute, expected):
    future = osint.OsintFutureRole(env, 'raw', 'org.org1', role_type)
    node = future.process(attribute=attribute)
    assert node['refuri'] == 'https://u.example'
    assert node.astext() == expected


def test_future_role_unknown_type(env, no_plugins):
    assert osint.OsintFutureRole(env, '', 'org.org1', 'x').process() is None


def test_get_link_data_plain(env):
    url = 'https://a.example'
    assert osint.get_link_data(env, role(env, url)) == (url, url)


def test_get_link_data_with_title(env):
    assert osint.get_link_data(env, role(env, 'T <https://a.example>')) == (
        'T', 'https://a.example')


def test_get_link_data_with_prefix(env):
    assert osint.get_link_data(env, role(env, 'T <<https://a.example>>')) == (
        'T https://a.example', 'https://a.example')


class Plugin:
    name = 'fake'

    def process_xref(self, env, osinttyp, key):
        return 'found' if osinttyp == 'fake' else None

    def related(self):
        return []

    def init(self, env):
        env.initialised = True


def test_plugin_hooks(monkeypatch, env):
    monkeypatch.setattr(osint, 'osint_plugins', {'directive': [Plugin()]})
    assert osint.get_xref_data(role(env, ''), 'fake', 'fake.a') == 'found'
    osint.OSIntEnvBeforeReadDocs(None, env, [])
    assert env.initialised


def test_call_and_check_plugin():
    obj = NS(do_fake=lambda x: x * 2, attr_fake=1)
    assert osint.call_plugin(obj, Plugin(), 'do_%s', 3) == 6
    assert osint.call_plugin(obj, Plugin(), 'attr_%s') is None
    assert osint.call_plugin(obj, Plugin(), 'missing_%s') is None
    assert osint.check_plugin(obj, Plugin(), 'do_%s') is True
    assert osint.check_plugin(obj, Plugin(), 'missing_%s') is False


@pytest.mark.xfail(strict=True, raises=AttributeError,
                   reason='_imp_urllib importe urllib et non urllib.parse')
def test_imp_urllib_exposes_urlparse(monkeypatch):
    monkeypatch.setattr(osint.OSIntDomain, '_imp_urllib', __import__('urllib'))
    monkeypatch.delattr(__import__('urllib'), 'urlparse', raising=False)
    env = NS(config=NS(osint_auths=[('example.com', 'u', 'p', 'k')]))
    object.__new__(osint.OSIntDomain).get_auth(env, 'https://example.com')


@pytest.mark.parametrize('apikey, expected', [
    (False, ('user', 'password')), (True, ('user', 'key'))])
def test_get_auth(apikey, expected, monkeypatch):
    # contourne le bug ci-dessus pour tester la sélection des identifiants
    import urllib.parse
    monkeypatch.setattr(osint.OSIntDomain, '_imp_urllib', urllib.parse)
    domain = object.__new__(osint.OSIntDomain)
    env = NS(config=NS(osint_auths=[('example.com', 'user', 'password', 'key')]))
    assert domain.get_auth(env, 'https://www.example.com/a', apikey) == expected
    assert domain.get_auth(env, 'https://other.org/a') is None
    env.config.osint_auths = []
    assert domain.get_auth(env, 'https://www.example.com/a') is None


@pytest.fixture
def json_domain(tmp_path):
    (tmp_path / 'store').mkdir()
    (tmp_path / 'cache').mkdir()
    domain = object.__new__(osint.OSIntDomain)
    domain.env = NS(config=NS(osint_text_store=str(tmp_path / 'store'),
                              osint_text_cache=str(tmp_path / 'cache')))
    return domain, tmp_path


@pytest.mark.parametrize('folder, data, expected', [
    ('store', {'text': 'abc'}, 'abc'),
    ('cache', {'yt_text': 'yt', 'text': 'abc'}, 'yt'),
    ('cache', {'text': None}, ''),
])
def test_source_json_load(json_domain, folder, data, expected):
    domain, tmp = json_domain
    (tmp / folder / 's.json').write_text(json.dumps(data))
    assert domain.source_json_load('s') == expected


def test_source_json_missing_and_duplicated(json_domain):
    domain, tmp = json_domain
    assert domain.source_json_file('s') == (None, None)
    assert domain.source_json_load('s') == ''
    for folder in ('store', 'cache'):
        (tmp / folder / 's.json').write_text('{"text": "a"}')
    assert domain.source_json_file('s')[0].endswith('s.json')


def test_build_done_skips_on_error(tmp_path):
    app = NS(builder=NS(doctreedir=str(tmp_path)))
    osint.OSIntBuildDone(app, RuntimeError())
    assert not list(tmp_path.iterdir())


def test_related_outdated_is_silent_by_default(monkeypatch):
    calls = []
    monkeypatch.setattr(osint.logger, 'warning', lambda *a, **k: calls.append(a))
    env = NS(config=NS(osint_emit_warnings=False))
    osint.OSIntRelatedOutdated(None, env, {'osint_name': 'abc'})
    assert not calls
    env.config.osint_emit_warnings = True
    osint.OSIntRelatedOutdated(None, env, {'osint_name': 'abc'})
    assert len(calls) == 1
