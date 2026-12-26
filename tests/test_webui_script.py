# -*- encoding: utf-8 -*-
"""Tests de la commande ``osint_webui``, sans réseau ni build."""
import json
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from fake_openwebui import PUBLIC, error


@pytest.fixture
def cli(fake_openwebui, plugin_state, monkeypatch, tmp_path):
    from sphinxcontrib.osint.scripts import webui

    config = SimpleNamespace(
        osint_webui_enabled=True,
        osint_webui_url='http://owui.test',
        osint_webui_token='admin-key',
        osint_webui_knowledge={},
    )
    app = SimpleNamespace(config=config)
    monkeypatch.setattr(webui, 'parser_makefile', lambda docdir: ('source', 'build'))
    monkeypatch.setattr(webui, 'get_app', lambda **kwargs: app)
    monkeypatch.setattr(webui, 'load_quest',
        lambda builddir: SimpleNamespace(sphinx_env=SimpleNamespace(config=config)))
    common = SimpleNamespace(docdir=str(tmp_path), log_file=None, log_level='WARNING',
        configure_logging=lambda: None)

    def run(*args, input=None):
        return CliRunner().invoke(getattr(webui, args[0]), args[1:], obj=common, input=input)

    run.config = config
    run.server = fake_openwebui
    run.module = webui
    return run


def configure(cli, name='base', **kwargs):
    kid = cli.server.add_knowledge(name, **kwargs)
    cli.config.osint_webui_knowledge[name] = {'id': kid}
    return kid


def test_create_knowledge_then_check(cli):
    ret = cli('create_knowledge', '--name', 'osint')
    assert ret.exit_code == 0, ret.output
    assert 'Model osint created' in ret.output
    assert 'contains no file' in ret.output
    assert 'WITHOUT the documents' in ret.output
    kid = next(iter(cli.server.knowledge))
    cli.server.add_file('a', b'a', knowledge=kid)

    ret = cli('check', '--model', 'osint')
    assert ret.exit_code == 3 and '[ERROR]' in ret.output

    ret = cli('create_knowledge', '--name', 'osint', '--share-knowledge')
    assert 'now readable by every user' in ret.output
    assert 'Model osint unchanged' in ret.output
    assert cli.server.knowledge[kid]['access_grants'] == PUBLIC

    ret = cli('check', '--knowledge', 'osint')
    assert ret.exit_code == 0, ret.output
    assert '[ERROR]' not in ret.output


def test_create_knowledge_updates_the_prompt_only_when_given(cli):
    cli('create_knowledge', '--name', 'osint', '--description', 'd')
    cli.server.models['osint']['params']['system'] = 'à moi'
    cli('create_knowledge', '--name', 'osint')
    assert cli.server.models['osint']['params']['system'] == 'à moi'
    ret = cli('create_knowledge', '--name', 'osint', '--prompt', 'autre')
    assert 'system prompt updated' in ret.output
    assert cli.server.models['osint']['params']['system'] == 'autre'


def test_create_knowledge_errors(cli):
    ret = cli('create_knowledge')
    assert ret.exit_code == 2 and '--name is required' in ret.output
    ret = cli('create_knowledge', '--name', 'osint', '--base-model', 'llama')
    assert ret.exit_code == 3
    assert "Base model 'llama' is not available" in ret.output
    cli.server.failures[('GET', '/api/v1/knowledge/')] = cli.module.requests.ConnectionError('down')
    ret = cli('create_knowledge', '--name', 'osint')
    assert ret.exit_code == 3 and 'down' in ret.output


def test_check_all_configured_knowledge(cli):
    for name in ('one', 'two'):
        configure(cli, name, public=True)
        assert cli('create_knowledge', '--name', name).exit_code == 0
    ret = cli('check')
    assert ret.exit_code == 0, ret.output
    assert ret.output.count('== knowledge') == 2


def test_check_errors(cli):
    ret = cli('check')
    assert ret.exit_code == 2 and 'No osint_webui_knowledge' in ret.output
    configure(cli)
    cli.server.failures[('GET', '/api/models')] = error(500, 'boom')
    ret = cli('check')
    assert ret.exit_code == 3 and 'boom' in ret.output


COMMANDS = [
    ('upload', '--knowledge', 'base'),
    ('clean_knowledge', '--knowledge', 'base'),
    ('create_knowledge', '--name', 'x'),
    ('check',),
    ('clean',),
    ('clean_orphans',),
    ('stats',),
    ('dump',),
    ('add_function', '--knowledge', 'base'),
]


@pytest.mark.parametrize('command', COMMANDS, ids=lambda c: c[0])
def test_plugin_disabled(cli, command):
    cli.config.osint_webui_enabled = False
    ret = cli(*command)
    assert ret.exit_code == 1 and 'not enabled' in ret.output


@pytest.mark.parametrize('command', ['upload', 'clean_knowledge', 'add_function'])
def test_unknown_knowledge(cli, command):
    ret = cli(command, '--knowledge', 'nope')
    assert ret.exit_code == 2


def test_upload(cli, monkeypatch):
    configure(cli)
    seen = {}
    monkeypatch.setattr(cli.module.WebUI, 'upload_quest',
        lambda self, quest, knowledge, **kwargs: seen.update(kwargs, knowledge=knowledge))
    ret = cli('upload', '--knowledge', 'base', '--no-incremental', '--runtime-worker', '5')
    assert ret.exit_code == 0, ret.output
    assert seen['knowledge'] == 'base'
    assert seen['incremental'] is False and seen['runtime_worker'] == 5


@pytest.mark.parametrize('answer,left', [('Y\n', 0), ('n\n', 2)])
def test_clean_knowledge(cli, answer, left):
    kid = configure(cli, files=2)
    ret = cli('clean_knowledge', '--knowledge', 'base', input=answer)
    assert ret.exit_code == 0, ret.output
    assert len(cli.server.files_of(kid)) == left


@pytest.mark.parametrize('answer,left', [('Yes\n', 0), ('n\n', 1)])
def test_clean(cli, answer, left):
    cli.server.add_file('a', b'a')
    assert cli('clean', input=answer).exit_code == 0
    assert len(cli.server.files) == left


@pytest.mark.parametrize('args,answer,left', [
    (('--assume-yes',), None, 0), ((), 'Y\n', 0), ((), 'n\n', 1)])
def test_clean_orphans(cli, args, answer, left):
    cli.server.add_file('a', b'a')
    assert cli('clean_orphans', *args, input=answer).exit_code == 0
    assert len(cli.server.files) == left


def test_stats_and_dump(cli, tmp_path):
    configure(cli, files=2)
    ret = cli('stats')
    assert "'nbfiles': 2" in ret.output
    output = tmp_path / 'dump.json'
    assert cli('dump', '--knowledge', 'base', '--output', str(output)).exit_code == 0
    assert json.loads(output.read_text())['total'] == 2


def test_add_function_looks_up_the_knowledge_id(cli, monkeypatch):
    kid = configure(cli)
    seen = []
    monkeypatch.setattr(cli.module.WebUI, 'add_function_to_knowledge',
        lambda self, quest, knowledgeid: seen.append(knowledgeid))
    assert cli('add_function', '--knowledge', 'base', '--fname', 'f').exit_code == 0
    assert seen == [kid]
