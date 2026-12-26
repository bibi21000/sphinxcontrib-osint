# -*- encoding: utf-8 -*-
"""Tests du client Open WebUI (``owebuilib``), sans réseau."""
import io
import threading

import pytest
import requests

from fake_openwebui import PUBLIC, Response, error
from sphinxcontrib.osint import owebuilib
from sphinxcontrib.osint.owebuilib import (
    AdaptiveConcurrency, DuplicateContentError, OwebuiAPI, OwebuiError, is_public)
from sphinxcontrib.osint.webuichat import WebuiChat

URL = 'http://owui.test'


@pytest.fixture
def server(fake_openwebui):
    return fake_openwebui


@pytest.fixture
def api(server):
    return OwebuiAPI('admin-key', URL + '/', transport_backoff=0)


@pytest.fixture
def bob(server):
    return OwebuiAPI('bob-key', URL)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(owebuilib.time, 'sleep', lambda s: None)


def upload(api, name, content, **kwargs):
    return api.upload_file(fileobj=io.BytesIO(content), filename=name, **kwargs)


# -- concurrence adaptative ---------------------------------------------

def test_concurrency_grows_and_backs_off():
    gate = AdaptiveConcurrency(min_workers=1, max_workers=4, grow_after=2, runtime_worker=10)
    for _ in range(8):
        gate.report_success(1)
    assert gate.limit == 4
    gate.report_success(15)          # lent : pas d'augmentation
    assert gate.limit == 4
    gate.report_success(25)          # très lent : division par deux
    assert gate.limit == 2
    gate.report_error()
    gate.report_error()
    assert gate.limit == 1


def test_concurrency_blocks_above_limit():
    gate = AdaptiveConcurrency()
    gate.acquire()
    entered = threading.Event()

    def second():
        gate.acquire()
        entered.set()
        gate.release()

    thread = threading.Thread(target=second)
    thread.start()
    assert not entered.wait(0.05)
    gate.release()
    thread.join(5)
    assert entered.is_set()


# -- bases --------------------------------------------------------------

def test_url_must_be_complete():
    with pytest.raises(ValueError, match='http'):
        OwebuiAPI('k', 'owui.test')


def test_is_public():
    assert is_public(PUBLIC)
    assert not is_public(None)
    assert not is_public([{'principal_id': 'u', 'permission': 'read'}])


def test_status_and_version(api):
    assert api.status() == (True, {'ollama': True, 'app': True})


def test_status_reports_failures(api, server):
    server.failures[('GET', '/ollama/')] = Response(200, {})
    server.failures[('GET', '/_app/version.json')] = Response(200, {})
    assert api.status() == (False, {})


def test_paginated(api, server):
    for i in range(5):
        server.add_knowledge(f'k{i}', files=0)
    assert len(api.api_know_list()) == 5


def test_paginated_old_api_and_errors(api, server):
    server.failures[('GET', '/api/v1/files/')] = Response(200, [{'id': 'a'}])
    assert api.api_list_files() == {'items': [{'id': 'a'}], 'total': 1}
    server.failures[('GET', '/api/v1/files/')] = error(500, 'boom')
    with pytest.raises(RuntimeError, match='boom'):
        api.api_list_files()


def test_know_list_bad_token(server):
    with pytest.raises(RuntimeError, match='Unexpected response'):
        OwebuiAPI('bad', URL).api_know_list()


# -- fichiers -----------------------------------------------------------

def test_upload_and_attach(api, server):
    kid = server.add_knowledge('k', files=0)
    status, ret = upload(api, 'a.txt', b'alpha', knowledgeid=kid)
    assert status is True
    assert ret['meta']['collection_name'] == kid
    assert ret['meta']['data'][api.HASH_CONTENT_KEY] == api.hash(b'alpha')
    assert api.cache_uploaded


def test_upload_from_disk_without_waiting(api, tmp_path):
    path = tmp_path / 'a.txt'
    path.write_bytes(b'alpha')
    status, ret = api.upload_file(filename=str(path))
    assert status is True and ret['filename'] == str(path)


def test_upload_gives_up(api, server):
    server.failures[('POST', '/api/v1/files/')] = requests.exceptions.ConnectionError('down')
    status, entry = upload(api, 'a.txt', b'alpha', retries=2)
    assert status is False
    assert api.cache_failed['a.txt'] is entry


def test_upload_processing_failed(api, server):
    server.file_status = 'failed'
    status, ret = upload(api, 'a.txt', b'alpha', wait=True)
    assert status is False and ret == {'status': 'failed'}
    assert api.cache_failed


@pytest.mark.parametrize('step', ['wait', 'attach'])
def test_upload_step_errors(api, server, step, monkeypatch):
    kid = server.add_knowledge('k', files=0)
    target = 'api_wait_file' if step == 'wait' else 'api_know_add_file_retry'

    def fail(*args, **kwargs):
        raise RuntimeError('boom')

    monkeypatch.setattr(api, target, fail)
    status, entry = upload(api, 'a.txt', b'alpha', knowledgeid=kid)
    assert status is False and 'boom' in ''.join(entry['detail'])


def test_upload_duplicate_content_is_not_an_error(api, server):
    kid = server.add_knowledge('k', files=0)
    assert upload(api, 'a.txt', b'alpha', knowledgeid=kid)[0]
    assert upload(api, 'b.txt', b'alpha', knowledgeid=kid)[0]
    assert len(server.files_of(kid)) == 1
    assert not api.cache_failed


def test_wait_file_timeout_and_cut_stream(api, server):
    fid = server.add_file('a', b'a')
    with pytest.raises(TimeoutError):
        api.api_wait_file(fid, max_wait=-1)
    server.file_status = 'pending'
    with pytest.raises(Exception, match='unexpectedly'):
        api.api_wait_file(fid)
    assert api.api_status_file(fid) == {'status': 'pending'}


def test_add_file_errors(api, server):
    kid = server.add_knowledge('k', files=1)
    with pytest.raises(RuntimeError, match='HTTP 400'):
        api.api_know_add_file('nope', kid)
    with pytest.raises(DuplicateContentError):
        api.api_know_add_file(server.add_file('b', b'x'), kid)
    server.failures[('POST', f'/api/v1/knowledge/{kid}/file/add')] = Response(502, None, 'gateway')
    with pytest.raises(RuntimeError, match='gateway'):
        api.api_know_add_file('nope', kid)


def test_add_file_retries_network_errors(api, server):
    path = ('POST', '/api/v1/knowledge/k/file/add')
    server.failures[path] = requests.exceptions.ConnectionError('cut')
    with pytest.raises(requests.exceptions.ConnectionError):
        api.api_know_add_file_retry('f', 'k', retries=3)
    assert server.calls.count(path) == 3


@pytest.mark.parametrize('case', ['ok', 'duplicate', 'failed', 'wait', 'add'])
def test_add_file_to_knowledge(api, server, case):
    kid = server.add_knowledge('k', files=1)
    fid = server.add_file('b', b'x' if case == 'duplicate' else b'new')
    if case == 'failed':
        server.file_status = 'failed'
    elif case == 'wait':
        server.failures[('GET', f'/api/v1/files/{fid}/process/status?stream=true')] = OSError('cut')
    elif case == 'add':
        server.failures[('POST', f'/api/v1/knowledge/{kid}/file/add')] = error(500, 'boom')
    status, ret = api.add_file_to_knowledge(fid, kid)
    assert status is (case in ('ok', 'duplicate'))
    assert bool(api.cache_failed) is (case in ('wait', 'add'))


def test_small_file_routes(api, server):
    kid = server.add_knowledge('k', files=0)
    fid = server.add_file('a', b'a')
    api.api_know_batch_add_files([fid], kid)
    assert server.files[fid]['meta']['collection_name'] == kid
    api.api_know_update_file(fid, kid)
    assert api.api_get_file(fid)['filename'] == 'a'
    api.clean_all()
    assert not server.files


def test_remove_retries(api, server):
    path = ('POST', '/api/v1/knowledge/k/file/remove')
    server.failures[path] = requests.exceptions.ConnectionError('cut')
    with pytest.raises(requests.exceptions.ConnectionError):
        api.api_know_remove_file('f', 'k')
    assert server.calls.count(path) == 3


@pytest.mark.parametrize('workers', [1, 3])
def test_clean_knowledge(api, server, workers):
    kid = server.add_knowledge('k', files=5)
    ticks, totals = [], []
    ret = api.clean_knowledge(kid, delete_files=True, max_workers=workers,
        progress_cb=lambda: ticks.append(1), total_cb=totals.append)
    assert ret == {'items': [], 'total': 0}
    assert not server.files and len(ticks) == 5 and totals == [5]


@pytest.mark.parametrize('workers', [1, 3])
def test_clean_knowledge_reports_remaining(api, server, workers, monkeypatch):
    kid = server.add_knowledge('k', files=3)

    def fail(*args, **kwargs):
        raise RuntimeError('boom')

    monkeypatch.setattr(api, 'api_know_remove_file', fail)
    assert api.clean_knowledge(kid, max_workers=workers, progress_cb=lambda: None)['total'] == 3


def test_clean_orphans_only_own_files(api, server):
    kid = server.add_knowledge('k', files=1)
    orphan = server.add_file('orphan', b'o')
    other = server.add_file('bob', b'b', owner='u-bob')
    ticks, totals = [], []
    api.clean_orphans(progress_cb=lambda: ticks.append(1), total_cb=totals.append)
    assert orphan not in server.files and other in server.files
    assert server.files_of(kid) and totals == [1] and ticks == [1]


def test_clean_orphans_failure(api, server):
    fid = server.add_file('orphan', b'o')
    server.failures[('DELETE', f'/api/v1/files/{fid}')] = OSError('boom')
    assert api.clean_orphans()['total'] == 1


def test_whoami_fallback_uses_a_temporary_file(api, server):
    server.user_status = False
    assert api.api_whoami() == {'id': 'u-admin'}
    assert api.api_whoami() == {'id': 'u-admin'}      # mis en cache
    assert not server.files


def test_whoami_failure(api, server):
    server.failures[('GET', '/api/v1/users/user/status')] = Response(200, None, 'html')
    server.failures[('POST', '/api/v1/files/')] = error(401, 'no')
    with pytest.raises(RuntimeError, match='Cannot identify'):
        api.api_whoami()


def test_list_and_search_files(api, server):
    kid = server.add_knowledge('doc', files=3)
    assert api.list_files()['total'] == 3
    assert api.list_files(knowledgeid=kid)['total'] == 3
    assert api.search_files('doc')['total'] == 3
    assert api.search_files('doc', limit=2)['total'] == 2
    assert api.search_files('doc', knowledgeid='other')['total'] == 0
    assert api.search_files('absent')['total'] == 0
    server.failures[('GET', '/api/v1/files/search')] = error(500, 'boom')
    with pytest.raises(RuntimeError, match='boom'):
        api.search_files('doc')


# -- synchronisation ----------------------------------------------------

def test_sync(api, server):
    kid = server.add_knowledge('k', files=0)

    def sync(content, meta=None):
        return api.sync_file(fileobj=io.BytesIO(content), filename='a', metadata=meta,
            knowledgeid=kid, wait=True)

    api.sync_begin(knowledgeid=kid, cid='filename')
    first = sync(b'v1')
    assert first[0] and not first[2]
    api.sync_begin(knowledgeid=kid, cid='filename')
    assert sync(b'v1')[2] is True                     # inchangé
    api.sync_begin(knowledgeid=kid, cid='filename')
    status, ret, skipped = sync(b'v2')
    assert status and not skipped and ret['id'] != first[1]['id']
    api.sync_begin(knowledgeid=kid, cid='filename')
    assert not sync(b'v2', {'title': 't'})[2]
    assert len(server.files_of(kid)) == 1


@pytest.mark.parametrize('failure', [None, b'duplicate', b'error'])
def test_sync_reattaches_detached_file(api, server, failure):
    kid = server.add_knowledge('k', files=1 if failure == b'duplicate' else 0)
    content = b'x'
    fid = server.add_file('a', content, data={
        api.HASH_CONTENT_KEY: api.hash(content), api.HASH_META_KEY: api.hash_meta_data(None)})
    api.sync_begin(cid='filename')
    if failure == b'error':
        server.failures[('POST', f'/api/v1/knowledge/{kid}/file/add')] = error(500, 'boom')
    status, ret, skipped = api.sync_knowledge(fid, kid, fileobj=io.BytesIO(content),
        filename='a', wait=True)
    assert status and not skipped and ret['id'] == fid


def test_sync_deletes_obsolete_files(api, server):
    kid = server.add_knowledge('k', files=2)
    server.add_file('elsewhere', b'e')
    api.sync_begin(cid='filename')
    api.sync_finish(knowledgeid=kid)
    api.sync_delete()
    assert [f['filename'] for f in server.files.values()] == ['elsewhere']


def test_hash_of_text_stream(api):
    assert api.hash_fileobj(io.StringIO('é'), chunk_size=1) == api.hash('é')


# -- connaissances et modèles -------------------------------------------

def test_create_knowledge_is_reused(api, server):
    first = api.create_knowledge('osint', 'd')
    assert api.create_knowledge('osint', 'd')['id'] == first['id']
    assert api.create_knowledge('osint', 'd', get_or_create=False)['id'] != first['id']


def test_create_knowledge_refused(api, server):
    server.failures[('POST', '/api/v1/knowledge/create')] = error(401, 'not allowed')
    with pytest.raises(OwebuiError, match='not allowed') as err:
        api.create_knowledge('osint', 'd')
    assert err.value.status == 401


def test_non_json_answer(api, server):
    server.failures[('GET', '/api/models')] = Response(200, None, '<html>')
    with pytest.raises(OwebuiError, match='no JSON'):
        api.api_available_models()


def test_missing_objects_are_none(api, server):
    assert api.api_know_get('nope') is None
    assert api.api_model_get('nope') is None
    # certaines versions répondent 401 pour un objet absent
    server.failures[('GET', '/api/v1/models/model')] = error(401, "could not find it")
    assert api.api_model_get('nope') is None
    server.failures[('GET', '/api/v1/models/model')] = error(401, '401 Unauthorized')
    with pytest.raises(OwebuiError):
        api.api_model_get('nope')


def test_resolve_base_model(api):
    assert api.resolve_base_model('mistral') == 'mistral:latest'
    assert api.resolve_base_model('mistral:latest') == 'mistral:latest'
    with pytest.raises(OwebuiError, match="Available: mistral:latest"):
        api.resolve_base_model('llama')


def test_share_knowledge_keeps_grants(api, server):
    kid = server.add_knowledge('k')
    other = {'principal_type': 'group', 'principal_id': 'g', 'permission': 'write'}
    server.knowledge[kid]['access_grants'] = [{'id': 'x', **other}]
    api.share_knowledge(kid)
    assert server.knowledge[kid]['access_grants'] == [other, *PUBLIC]
    calls = len(server.calls)
    api.share_knowledge(kid)                       # déjà publique
    assert len(server.calls) == calls + 1


def test_share_knowledge_errors(api, server):
    with pytest.raises(OwebuiError, match='does not exist'):
        api.share_knowledge('nope')
    server.may_share = False
    with pytest.raises(OwebuiError, match='not allowed'):
        api.share_knowledge(server.add_knowledge('k'))


def make(api, kid, name='osint', base='mistral', **kwargs):
    return api.create_model(name, 'desc', kid, 'prompt', base, **kwargs)


def ask(api, model='osint'):
    api.api_available_models()
    return api.chat(model, None, 'question')


def test_new_model_sees_its_knowledge(api, bob, server):
    kid = server.add_knowledge('doc', files=1, public=True)
    ret = make(api, kid)
    assert ret['_action'] == 'created'
    model = server.models['osint']
    assert model['base_model_id'] == 'mistral:latest'
    assert model['meta']['knowledge'] == [
        {'id': kid, 'name': 'doc', 'description': 'doc', 'type': 'collection'}]
    # utilisable sans autre appel à /api/models
    assert api.chat('osint', None, 'q') == (True, 'doc-0.txt')
    assert ask(bob) == (True, 'doc-0.txt')


def test_private_knowledge_is_invisible_to_others(api, bob, server):
    kid = server.add_knowledge('doc')
    make(api, kid)
    assert ask(bob) == (True, 'aucun document')
    api.share_knowledge(kid)
    assert ask(bob) == (True, 'doc-0.txt')


def test_private_model(api, server):
    make(api, server.add_knowledge('doc'), public=False, function_calling=None)
    model = server.models['osint']
    assert model['access_grants'] == []
    assert 'function_calling' not in model['params']


def test_create_model_errors(api, server):
    with pytest.raises(OwebuiError, match='does not exist'):
        make(api, 'nope')
    kid = server.add_knowledge('doc')
    with pytest.raises(OwebuiError, match='not available'):
        make(api, kid, base='llama')
    server.failures[('POST', '/api/v1/models/create')] = error(401, 'denied')
    with pytest.raises(OwebuiError, match='denied'):
        make(api, kid)
    assert not server.models


def test_existing_model_is_repaired_and_keeps_settings(api, server):
    """Un modèle créé par l'ancienne version : base sans « :latest »,
    connaissance sans nom, plus des réglages faits à la main."""
    kid = server.add_knowledge('doc')
    note = {'id': 'note', 'type': 'file'}
    server.models['osint'] = {
        'id': 'osint', 'name': 'Mon modèle', 'user_id': 'u-admin', 'base_model_id': 'mistral',
        'is_active': True, 'access_grants': list(PUBLIC),
        'params': {'system': 'à moi', 'temperature': 0.1},
        'meta': {'tags': ['x'], 'capabilities': {'file_context': False, 'vision': True},
            'knowledge': [note, {'id': kid, 'type': 'collection'}]},
    }
    ret = make(api, kid)
    assert ret['_action'] == 'updated'
    assert len(ret['_changes']) == 4
    model = server.models['osint']
    assert model['base_model_id'] == 'mistral:latest'
    assert model['name'] == 'Mon modèle'
    assert model['params'] == {'system': 'à moi', 'temperature': 0.1,
        'function_calling': 'legacy'}
    assert model['meta']['tags'] == ['x']
    assert model['meta']['capabilities'] == {'file_context': True, 'vision': True}
    assert [k['id'] for k in model['meta']['knowledge']] == ['note', kid]
    assert model['access_grants'] == PUBLIC
    assert ask(api) == (True, 'doc-0.txt')

    assert make(api, kid)['_action'] == 'unchanged'


def test_existing_model_new_prompt_and_replaced_knowledge(api, server):
    old = server.add_knowledge('doc')
    other = server.add_knowledge('other')
    make(api, old)
    server.models['osint']['meta']['knowledge'].append(
        {'id': other, 'name': 'other', 'type': 'collection'})
    del server.knowledge[old]
    new = server.add_knowledge('doc')
    ret = api.create_model('osint', 'desc', new, 'nouveau', 'mistral', update_prompt=True)
    assert "knowledge 'doc' attached" in ret['_changes']
    assert 'system prompt updated' in ret['_changes']
    assert [k['id'] for k in server.models['osint']['meta']['knowledge']] == [other, new]


def test_existing_model_of_someone_else(api, bob, server):
    kid = server.add_knowledge('doc', public=True)
    make(api, kid)
    with pytest.raises(OwebuiError, match='may not modify'):
        make(bob, kid)


def test_models_using_a_knowledge(api, server):
    kid = server.add_knowledge('doc')
    make(api, kid, name='a')
    make(api, server.add_knowledge('other'), name='b')
    server.models['c'] = {'id': 'c', 'user_id': 'u-admin', 'meta': None}
    assert api.api_models()['total'] == 3
    assert [m['id'] for m in api.api_models(kid)['items']] == ['a']


# -- agents de discussion -----------------------------------------------

def test_chat_agents(server):
    kid = server.add_knowledge('doc')
    chat = WebuiChat(URL, 'admin-key', knowledge={'k': {'id': kid}},
        prompts={'medor': {'prompt': 'p'}}, default_model='mistral:latest')
    assert chat.ask('medor', 'k', 'q', history=[{'role': 'user', 'content': 'h'}]) == (True, 'doc-0.txt')
    assert chat.ask('medor', None, 'q') == (True, 'aucun document')
    with pytest.raises(KeyError, match='agent'):
        chat.ask('nope', 'k', 'q')
    with pytest.raises(KeyError, match='knowledge'):
        chat.ask('medor', 'nope', 'q')
    server.failures[('POST', '/api/chat/completions')] = error(400, 'bad')
    assert chat.ask('medor', 'k', 'q') == (False, {'detail': 'bad'})


def test_chat_agent_needs_a_model():
    with pytest.raises(ValueError, match='no model'):
        WebuiChat(URL, 'k', prompts={'medor': {'prompt': 'p'}})
