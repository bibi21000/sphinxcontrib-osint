# -*- encoding: utf-8 -*-
"""Commande ``osint_index`` sur une vraie base Xapian."""
from __future__ import annotations

import pickle
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from xapian_helpers import FakeEmbedder, quest_index, xapian, xapianlib  # noqa: F401

pytest.importorskip('pycountry')

from sphinxcontrib.osint.scripts import index as script  # noqa: E402


@pytest.fixture
def project(quest_index, tmp_path, monkeypatch):
    """Makefile, quête enregistrée et configuration simulée."""
    built = quest_index(index=False)
    docdir = tmp_path / 'docdir'
    builddir = docdir / 'build'
    (builddir / 'doctrees').mkdir(parents=True)
    (docdir / 'Makefile').write_text(f'SOURCEDIR = {built.src}\nBUILDDIR = build\n')
    (builddir / 'doctrees' / 'osint_quest.pickle').write_bytes(pickle.dumps(built.quest))
    config = built.app.config
    config.osint_text_translate = 'fr'
    monkeypatch.setattr(script, 'get_app',
        lambda **kwargs: SimpleNamespace(config=config, srcdir=str(built.src)))

    def run(*args):
        command, *rest = args
        # pas script.cli : le groupe est commun à toutes les commandes osint_*,
        # qui ont des sous-commandes de même nom
        return CliRunner().invoke(getattr(script, command), rest,
            obj=SimpleNamespace(docdir=str(docdir)))

    def ok(*args):
        result = run(*args)
        assert result.exit_code == 0, result.output + repr(result.exception)
        return result.output

    return SimpleNamespace(run=run, ok=ok, config=config, path=builddir / 'xapian',
        embed=lambda: monkeypatch.setattr(config, 'osint_xapian_embedder',
            FakeEmbedder(), raising=False))


def test_build_and_search(project):
    assert 'Index terminated: 6 entries added' in project.ok('build')
    output = project.ok('search', 'réunion', '--sort', 'newest', '--fuzzy', '--threshold', '10')
    assert output.index('Réunion publique') < output.index('Réunion secrète')
    assert 'Fuzzy:' in output and 'Total:2' in output


def test_search_expands_altlabels(project):
    project.ok('build')
    assert "Extended 'globex' to: ACME, Globex" in project.ok('search', 'globex')
    assert 'Extended' not in project.ok('search', '--no-expand', 'globex')


def test_search_by_filters_only(project):
    project.ok('build')
    assert 'Réunion secrète' in project.ok('search', '--cats', 'alpha', '--types', 'events')


@pytest.mark.parametrize('command', ['build', 'stats', 'compact', 'embed', ('search', 'x')])
def test_text_plugin_required(project, command):
    project.config.osint_text_enabled = False
    command = command if isinstance(command, tuple) else (command,)
    result = project.run(*command)
    assert result.exit_code == 1 and 'not enabled' in result.output


def test_stats_compact(project):
    project.ok('build')
    assert 'Number of documents: 6' in project.ok('stats')
    assert 'Index compacted' in project.ok('compact')


def test_compact_without_index(project):
    assert project.run('compact').exit_code == 1


def test_check(project):
    assert project.run('check').exit_code == 1            # pas d'index
    project.ok('build')
    assert 'Index is healthy' in project.ok('check')
    shutil.rmtree(project.path)
    shutil.os.mkdir(project.path)
    assert project.run('check').exit_code == 1


def test_check_without_sphinx_configuration(project, monkeypatch):
    project.ok('build')

    def fail(**kwargs):
        raise RuntimeError('conf.py cassé')
    monkeypatch.setattr(script, 'get_app', fail)
    assert 'only structural checks' in project.ok('check')
    assert project.run('stats').exit_code != 0


def test_embed(project):
    project.ok('build')
    assert project.run('embed').exit_code == 1            # aucun embedder
    project.embed()
    assert 'need (re)embedding: run `embed`' in project.ok('check')
    assert project.run('check', '--strict').exit_code == 1
    assert '6 documents updated' in project.ok('embed')
    assert 'need' not in project.ok('check', '--probe', '--strict')


def test_probe_failure(project, monkeypatch):
    project.embed()
    project.ok('build')
    monkeypatch.setattr(xapianlib.XapianIndexer, 'probe_embedder', lambda self, dim: False)
    assert project.run('check', '--probe').exit_code == 1


@pytest.mark.parametrize('args', [
    ['--check', '--rebuild'], ['--drop-embeddings', '--no-embeddings'], ['--rebuild', '--embed']])
def test_repair_usage(project, args):
    assert project.run('repair', *args).exit_code == 2


def test_repair_missing_and_rebuild(project):
    assert 'run `build`' in project.run('repair').output
    project.ok('repair', '--rebuild', '--no-backup')
    assert 'Index is healthy' in project.ok('repair')


def test_repair_embeddings(project):
    project.ok('build')
    project.embed()
    assert 'need (re)embedding' in project.ok('repair')
    assert '6 documents updated' in project.ok('repair', '--embed')
    assert '6 documents updated' in project.ok('repair', '--drop-embeddings', '--embed')


def test_repair_embed_failure(project, monkeypatch):
    project.ok('build')
    project.embed()
    monkeypatch.setattr(xapianlib.XapianIndexer, 'embed', lambda self: None)
    assert project.run('repair', '--embed').exit_code == 1


def test_repair_unrecoverable(project):
    project.ok('build')
    for name in Path(project.path).iterdir():
        name.write_bytes(b'rien')
    assert project.run('repair').exit_code == 1


@pytest.mark.parametrize('build', [True, False])
def test_repair_lost_documents(project, monkeypatch, build):
    project.ok('build')
    monkeypatch.setattr(xapianlib.XapianIndexer, 'repair',
        lambda self, **kwargs: {'status': 'repaired', 'lost': 2, 'embed_todo': 0})
    output = project.ok('repair', *(['--build'] if build else []))
    assert ('Index terminated' in output) is build
    assert ('2 document(s) were lost' in output) is not build


# --- Défauts connus -----------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="language.name alors que language vaut None")
@pytest.mark.parametrize('command', [('build',), ('search', 'paris')])
def test_without_translate_language(project, command):
    project.ok('build')
    project.config.osint_text_translate = None
    project.ok(*command)


@pytest.mark.xfail(strict=True, reason="search() sans load_json : adresses lettre par lettre")
def test_search_shows_urls(project):
    project.ok('build')
    assert 'http://example.com/1' in project.ok('search', 'globex')
