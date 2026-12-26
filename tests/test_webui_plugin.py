# -*- encoding: utf-8 -*-
"""Tests du plugin ``webui`` : envoi d'une quête et vérification."""
import json
import logging

import pytest

from fake_openwebui import PUBLIC, error
from sphinxcontrib.osint.owebuicheck import Finding, check_configuration, has_errors
from sphinxcontrib.osint.owebuilib import OwebuiAPI

RST = '''
Webui
=====

.. osint:source:: s1
   :label: Source une
   :url: http://example.com/1

.. osint:source:: s2
   :label: Source deux
   :url: http://example.com/2

.. osint:country:: fr
   :label: France
   :description: Un pays
   :source: s1

.. osint:city:: paris
   :label: Paris
   :cats: alpha
   :country: fr
   :source: s1

.. osint:org:: acme
   :label: ACME
   :altlabels: Acme Inc
   :cats: alpha
   :country: fr
   :source: s1,s2

.. osint:org:: bob
   :label: Bob SA
   :cats: alpha
   :country: fr
   :source: s2

.. osint:ident:: fr
   :label: Homonyme
   :cats: alpha
   :country: fr
   :source: s2

.. osint:ident:: bob
   :label: Bob
   :cats: alpha
   :country: fr
   :source: s2

.. osint:event:: ev1
   :label: Reunion
   :cats: alpha
   :country: fr
   :begin: 2024-01-01
   :source: s1
'''

URL = 'http://owui.test'


class Bar:
    """Imitation minimale de ``tqdm``."""
    bars = []

    def __init__(self, total, desc):
        self.total, self.desc, self.count, self.closed = total, desc, 0, False
        Bar.bars.append(self)

    def update(self, n):
        self.count += n

    def close(self):
        self.closed = True


@pytest.fixture
def quest(build_osint, fake_openwebui):
    kid = fake_openwebui.add_knowledge('doc', files=0)
    result = build_osint(RST, plugins=['webui'], conf={
        'osint_webui_url': URL,
        'osint_webui_token': 'admin-key',
        'osint_webui_knowledge': {'base': {'id': kid}},
    })
    # activés après le build : sinon le plugin text télécharge les sources
    for name in ('text', 'analyse'):
        result.app.config.__dict__.update({f'osint_{name}_enabled': True,
            f'osint_{name}_store': f'{name}_store', f'osint_{name}_cache': f'{name}_cache'})
    quest = result.quest
    quest.sphinx_env = result.app.env
    # Open WebUI refuse deux fichiers au contenu identique : sans texte, les
    # deux sources d'ACME produiraient le même
    text_json(result.app, 'text', 's2', json.dumps({'text': 'Seconde source'}))
    return quest, result.app, kid


def plugin(app, **attrs):
    from sphinxcontrib.osint.plugins.webui import WebUI
    wui = WebUI(app)
    for name, value in attrs.items():
        setattr(wui, name, value)
    return wui


def upload(wui, quest, **kwargs):
    messages = []
    count = wui.upload_quest(quest, 'base', progress_callback=messages.append,
        sleep=0, **kwargs)
    return count, ''.join(messages)


def names(server, kid):
    return sorted(f['filename'] for f in server.files_of(kid))


EXPECTED = sorted([
    'country.fr##s1', 'city.paris##s1', 'org.acme##s1', 'org.acme##s2',
    'ident.bob##s2', 'event.ev1##s1',
])


@pytest.mark.parametrize('incremental', [True, False])
@pytest.mark.parametrize('workers', [1, 4])
def test_upload_quest(quest, fake_openwebui, incremental, workers):
    quest, app, kid = quest
    app.config.osint_webui_min_workers = workers
    app.config.osint_webui_max_workers = workers
    Bar.bars = []
    count, messages = upload(plugin(app), quest, incremental=incremental,
        progress_bar=Bar, runtime_worker=100)
    # l'org « bob » est laissée à l'identité du même nom, et l'identité
    # « fr » est couverte par le pays
    assert count == 5
    assert names(fake_openwebui, kid) == EXPECTED
    assert 'Upload terminated' in messages
    assert all(bar.closed and bar.count == bar.total for bar in Bar.bars)


def test_incremental_upload_only_changes(quest, fake_openwebui):
    quest, app, kid = quest
    upload(plugin(app), quest)
    stale = fake_openwebui.add_file('stale', b's', knowledge=kid)
    before = set(fake_openwebui.files)
    _, messages = upload(plugin(app), quest)
    assert '1 obsolete file(s) removed' in messages
    assert set(fake_openwebui.files) == before - {stale}


def text_json(app, kind, name, content):
    store = app.srcdir / getattr(app.config, f'osint_{kind}_store')
    store.mkdir(exist_ok=True)
    (store / f'{name}.json').write_text(content, encoding='utf-8')


def test_sources_are_enriched(quest, fake_openwebui):
    quest, app, kid = quest
    text_json(app, 'text', 's1', json.dumps({'yt_title': 'T1', 'yt_text': 'T2',
        'title': 'Titre', 'excerpt': 'Extrait', 'text': 'Corps'}))
    text_json(app, 'analyse', 's1', json.dumps({
        'ident': {'idents': [['ident.bob', 1], ['ident.absent', 1]]},
        'countries': {'countries': [['country.fr', 1]]},
        'cities': {'cities': []},
    }))
    upload(plugin(app), quest)
    content = next(f for f in fake_openwebui.files.values()
        if f['filename'] == 'org.acme##s1')
    text = content['content'].decode()
    for expected in ('T1', 'T2', 'Titre', 'Extrait', 'Corps', 'Bob', 'France'):
        assert expected in text
    assert content['meta']['data']['title'] == 'Titre'
    assert content['meta']['data']['altlabels'] == 'Acme Inc'


def test_broken_json_skips_the_source(quest, fake_openwebui, caplog):
    quest, app, kid = quest
    text_json(app, 'text', 's1', '{')
    text_json(app, 'analyse', 's2', '{')
    upload(plugin(app), quest)
    assert names(fake_openwebui, kid) == ['ident.bob##s2', 'org.acme##s2']
    assert 'Exception loading text json' in caplog.text


@pytest.mark.parametrize('incremental', [True, False])
def test_dedup_sources(quest, fake_openwebui, incremental):
    quest, app, kid = quest
    text_json(app, 'text', 's1', json.dumps({'text': 'Corps partagé'}))
    text_json(app, 'text', 's2', json.dumps({'text': 'Autre corps'}))
    app.config.osint_webui_dedup_sources = True
    upload(plugin(app), quest, incremental=incremental)
    shared = [f for f in fake_openwebui.files.values() if f['filename'].startswith('source##')]
    assert sorted(f['filename'] for f in shared) == ['source##s1', 'source##s2']
    assert b'Referenced by: ACME' in next(
        f for f in shared if f['filename'] == 'source##s1')['content']
    links = [f for f in fake_openwebui.files.values() if f['filename'] == 'org.acme##s1']
    assert 'src_file_id' in links[0]['meta']['data']
    assert 'Corps'.encode() not in links[0]['content']


@pytest.mark.parametrize('failure', ['enrich', 'sync', 'status'])
def test_shared_source_failure(quest, fake_openwebui, failure, caplog, monkeypatch):
    quest, app, kid = quest
    app.config.osint_webui_dedup_sources = True
    wui = plugin(app)
    if failure == 'enrich':
        text_json(app, 'text', 's1', '{')
        text_json(app, 'text', 's2', '{')
    else:
        client = wui._get_owebui(quest)

        def fail(*args, **kwargs):
            if failure == 'sync':
                raise RuntimeError('boom')
            return False, 'refused', False

        monkeypatch.setattr(client, 'sync_file', fail)
    upload(wui, quest)
    assert 'source##s1' not in names(fake_openwebui, kid)
    assert any(r.levelno >= logging.ERROR for r in caplog.records)


@pytest.mark.parametrize('incremental', [True, False])
def test_unexpected_upload_errors_are_logged(quest, fake_openwebui, incremental,
        caplog, monkeypatch):
    quest, app, kid = quest
    wui = plugin(app)
    client = wui._get_owebui(quest)

    def fail(*args, **kwargs):
        raise RuntimeError('boom')

    monkeypatch.setattr(client, 'sync_file' if incremental else 'upload_file', fail)
    count, _ = upload(wui, quest, incremental=incremental)
    assert names(fake_openwebui, kid) == []
    assert 'Unexpected error syncing source' in caplog.text


@pytest.mark.parametrize('workers', [1, 4])
@pytest.mark.parametrize('failure', ['status', 'raise'])
def test_attach_errors_are_logged(quest, fake_openwebui, workers, failure, caplog, monkeypatch):
    quest, app, kid = quest
    app.config.osint_webui_max_workers = workers
    wui = plugin(app)
    client = wui._get_owebui(quest)

    def add(fileid, knowledgeid):
        # une exception n'est rattrapée qu'en envoi parallèle (plusieurs fichiers)
        filename = fake_openwebui.files[fileid]['filename']
        if failure == 'raise' and workers > 1 and filename.startswith('org.'):
            raise RuntimeError('boom')
        return False, 'refused'

    monkeypatch.setattr(client, 'add_file_to_knowledge', add)
    upload(wui, quest, incremental=False)
    assert 'knowledge' in caplog.text
    assert any(r.levelno >= logging.ERROR for r in caplog.records)


def test_failed_uploads_are_reported(quest, fake_openwebui, caplog, monkeypatch):
    from sphinxcontrib.osint import owebuilib
    monkeypatch.setattr(owebuilib.time, 'sleep', lambda s: None)
    quest, app, kid = quest
    fake_openwebui.file_status = 'failed'
    upload(plugin(app), quest)
    assert 'Errors during upload' in caplog.text


def test_maintenance_wrappers(quest, fake_openwebui):
    quest, app, kid = quest
    upload(plugin(app), quest)
    wui = plugin(app)
    assert wui.stats(quest, knowledge_id=kid) == {'nbfiles': 6}
    assert wui.dump(quest, knowledge='base')['total'] == 6
    assert wui.dump(quest)['total'] == 6
    fake_openwebui.add_file('orphan', b'o')
    Bar.bars = []
    wui.clean_orphans(quest, progress_bar=Bar)
    wui.clean_knowledge(quest, kid, progress_bar=Bar)
    assert [(b.count, b.closed) for b in Bar.bars] == [(1, True), (6, True)]
    wui.clean(quest)
    assert not fake_openwebui.files


def test_model_wrappers(quest, fake_openwebui):
    quest, app, kid = quest
    wui = plugin(app)
    know = wui.create_knowledge(quest, 'doc', 'd')
    assert know['id'] == kid
    model = wui.create_model(quest, 'm', 'd', kid, 'p', 'mistral', 4000)
    assert model['_action'] == 'created'
    assert wui.add_function_to_knowledge(quest, kid)['total'] == 1
    wui.share_knowledge(quest, kid)
    assert fake_openwebui.knowledge[kid]['access_grants'] == PUBLIC
    # nom de la configuration, nom sur le serveur, id
    for knowledge in ('base', 'doc', kid):
        findings = wui.check_configuration(quest, knowledge=knowledge)
        assert any('is readable by every user' in f.message for f in findings), knowledge


# -- vérification de la configuration -----------------------------------

@pytest.fixture
def setup(fake_openwebui):
    """Une connaissance publique avec un fichier et un modèle correct."""
    server = fake_openwebui
    api = OwebuiAPI('admin-key', URL)
    kid = server.add_knowledge('doc', public=True)
    api.create_model('osint', 'd', kid, 'p', 'mistral')
    return server, api, kid


def check(api, level=None, **kwargs):
    findings = check_configuration(api, **kwargs)
    return ' | '.join(f.message for f in findings if level in (None, f.level))


def test_correct_configuration(setup):
    server, api, kid = setup
    for target in ({'knowledge': kid}, {'model': 'osint'}, {'knowledge': 'doc', 'model': 'osint'}):
        findings = check_configuration(api, **target)
        assert [f for f in findings if f.level != 'ok'] == [], target
    assert str(Finding('ok', 'm')) == '[OK] m'
    assert not has_errors(findings)


def model(server):
    return server.models['osint']


PROBLEMS = {
    'base model': (lambda s, k: model(s).update(base_model_id='mistral'),
        'error', 'Did you mean mistral:latest?'),
    'native': (lambda s, k: model(s)['params'].pop('function_calling'),
        'error', 'unset (native)'),
    'disabled': (lambda s, k: model(s).update(is_active=False),
        'error', 'Model is disabled'),
    'file context': (lambda s, k: model(s)['meta'].update(capabilities={'file_context': False}),
        'error', 'File Context'),
    'nothing attached': (lambda s, k: model(s)['meta'].update(knowledge=[]),
        'error', 'No knowledge is attached'),
    'private knowledge': (lambda s, k: s.knowledge[k].update(access_grants=[]),
        'error', 'WITHOUT the documents'),
    'no name': (lambda s, k: model(s)['meta']['knowledge'][0].pop('name'),
        'warning', 'has no name'),
    'private base': (lambda s, k: s.base_grants.clear(),
        'warning', 'is not public'),
    'empty': (lambda s, k: s.files.clear(), 'error', 'contains no file'),
}


@pytest.mark.parametrize('case', PROBLEMS)
def test_problem_is_reported(setup, case):
    server, api, kid = setup
    breaks, level, message = PROBLEMS[case]
    breaks(server, kid)
    assert message in check(api, level, knowledge=kid, model='osint')


def test_private_base_record_cannot_be_read(setup):
    server, api, kid = setup
    original = api.api_model_get

    def get(modelid):
        if modelid == 'mistral:latest':
            from sphinxcontrib.osint.owebuilib import OwebuiError
            raise OwebuiError('401')
        return original(modelid)

    api.api_model_get = get
    assert 'is not public' in check(api, 'warning', model='osint')


def test_partial_access(setup):
    server, api, kid = setup
    group = {'principal_type': 'group', 'principal_id': 'g', 'permission': 'read'}
    model(server)['access_grants'] = [group]
    server.knowledge[kid]['access_grants'] = []
    assert 'group g' in check(api, 'warning', model='osint')
    server.knowledge[kid]['access_grants'] = [group]
    assert 'Everyone allowed' in check(api, 'ok', model='osint')


def test_read_only_user(setup):
    server, _, kid = setup
    bob = OwebuiAPI('bob-key', URL)
    assert 'parameters are hidden' in check(bob, 'warning', model='osint')


def test_grants_not_visible(setup):
    server, api, kid = setup
    del server.knowledge[kid]['access_grants']
    assert 'not visible' in check(api, 'warning', model='osint')


def test_attached_knowledge_without_argument(setup):
    server, api, kid = setup
    items = model(server)['meta']['knowledge']
    items.append({'id': 'note', 'type': 'file'})
    items.append({'id': 'gone', 'type': 'collection', 'name': 'x'})
    assert 'gone does not exist' in check(api, 'error', model='osint')
    server.failures[('GET', '/api/v1/knowledge/gone')] = error(500, 'boom')
    assert 'boom' in check(api, 'error', model='osint')


def test_wrong_targets(setup):
    server, api, kid = setup
    other = server.add_knowledge('other')
    assert 'is not attached to this model' in check(api, 'error', knowledge=other, model='osint')
    assert 'No model uses this knowledge' in check(api, 'error', knowledge=other)
    assert "Model 'nope' does not exist" in check(api, 'error', model='nope')
    assert "'nope' does not exist" in check(api, 'error', knowledge='nope')
    server.add_knowledge('other')
    assert '2 knowledge bases are named' in check(api, 'warning', knowledge='other')
    server.failures[('GET', f'/api/v1/knowledge/{kid}')] = error(401, '401 Unauthorized')
    assert '401' in check(api, 'error', knowledge=kid)
    with pytest.raises(ValueError):
        check_configuration(api)
