# -*- encoding: utf-8 -*-
"""Tests de la commande ``osint_youtube channel``, sans réseau."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from plugin_fixtures import FakeVideo
from sphinxcontrib.osint.scripts import youtube as script

URL = 'https://youtube.com/@chaine'
FIELDS = ['publish_date', 'title', 'thumbnail_url', 'views', 'keywords', 'key_moments']


@pytest.fixture
def project(tmp_path, monkeypatch, plugin_state, offline_youtube):
    """Projet factice : Makefile, fichiers de chaîne, app et quest simulées."""
    (tmp_path / 'Makefile').write_text('SOURCEDIR = .\nBUILDDIR = _build\n')
    for name in ('youtube_store', 'youtube_cache'):
        (tmp_path / name).mkdir()
    config = SimpleNamespace(osint_youtube_enabled=True,
        osint_youtube_store='youtube_store', osint_youtube_cache='youtube_cache')
    quest = SimpleNamespace(ytchannels={
        'ytchannel.chaine': SimpleNamespace(url=URL, limit=None)})
    monkeypatch.setattr(script, 'get_app', lambda **kwargs: SimpleNamespace(config=config))
    monkeypatch.setattr(script, 'load_quest', lambda builddir: quest)

    def path(store='youtube_cache'):
        return tmp_path / store / 'ytchannel__chaine.json'

    def write(videos, store='youtube_cache'):
        path(store).write_text(json.dumps({'videos': videos}), 'utf-8')

    def read(store='youtube_cache'):
        return json.loads(path(store).read_text('utf-8'))['videos']

    def run(*args):
        return CliRunner().invoke(script.channel, list(args),
            obj=SimpleNamespace(docdir=str(tmp_path)))

    return SimpleNamespace(config=config, quest=quest, youtube=offline_youtube,
        path=path, write=write, read=read, run=run)


def url(video_id):
    return f'https://youtube.com/watch?v={video_id}'


def empty_video():
    return {field: None for field in FIELDS}


def test_plugin_disabled(project):
    project.config.osint_youtube_enabled = False
    result = project.run('--fix')
    assert result.exit_code == 1 and 'not enabled' in result.output


def test_no_option_does_nothing(project):
    assert project.run().exit_code == 0
    assert project.youtube.calls == []


@pytest.mark.parametrize('args', [['--fix', 'chaine'], ['--fix']])
def test_fix_fills_missing_values(project, args):
    project.write({url('v1'): empty_video(), url('v2'): {'publish_date': '2020-01-01'}})
    result = project.run(*args)
    assert result.exit_code == 0, result.output
    data = project.read()
    assert data[url('v1')]['title'] == 'Titre v1'
    assert data[url('v2')]['views'] == 10
    assert data[url('v2')]['publish_date'] == '2020-01-01'


def test_fix_uses_store_first(project):
    project.write({url('v1'): empty_video()}, 'youtube_store')
    project.run('--fix', 'chaine')
    assert project.read('youtube_store')[url('v1')]['title'] == 'Titre v1'
    assert not project.path().exists()


@pytest.mark.parametrize('force, key_moments', [([], None), (['--force'], [])])
def test_fix_reports_errors(project, force, key_moments):
    project.youtube.channels[URL] = [FakeVideo('v1', broken=FIELDS)]
    project.write({url('v1'): empty_video()})
    result = project.run('--fix', 'chaine', *force)
    assert result.exit_code == 0
    assert 'Exception in title' in result.output
    assert project.read()[url('v1')]['key_moments'] == key_moments


def test_fix_saves_regularly(project, monkeypatch):
    project.write({url(f'v{i}'): empty_video() for i in range(40)})
    writes = []
    dumps = json.dumps
    monkeypatch.setattr(script, 'json', SimpleNamespace(load=json.load,
        dumps=lambda obj, **kw: writes.append(1) or dumps(obj, **kw)))
    project.run('--fix', 'chaine')
    assert len(writes) == 2
    assert all(video['title'] for video in project.read().values())


@pytest.mark.parametrize('limit, expected', [(None, 3), (2, 2)])
def test_reload_adds_missing_videos(project, limit, expected):
    project.quest.ytchannels['ytchannel.chaine'].limit = limit
    project.youtube.channels[URL] = [FakeVideo('v1'), FakeVideo('v2'), FakeVideo('v3')]
    project.write({url('v1'): {'title': 'gardé'}})
    result = project.run('--reload', 'chaine')
    assert result.exit_code == 0, result.output
    data = project.read()
    assert len(data) == expected
    assert data[url('v1')] == {'title': 'gardé'}
    assert data[url('v2')]['title'] == 'Titre v2'


def test_reload_reports_errors(project):
    project.youtube.channels[URL] = [
        FakeVideo('v1', broken=['views', 'title', 'key_moments', 'keywords'])]
    project.write({}, 'youtube_store')
    result = project.run('--reload', 'chaine')
    assert result.exit_code == 0
    assert result.output.count('Exception in chaine') == 4
    assert url('v1') in project.read('youtube_store')


# --- Non-régression -----------------------------------------------------------

def test_reload_interrupted_keeps_file_valid(project):
    videos = [FakeVideo(f'v{i}') for i in range(40)]
    videos.append(FakeVideo('x', broken=['watch_url']))  # coupure en cours de route
    project.youtube.channels[URL] = videos
    project.write({})
    project.run('--reload', 'chaine')
    assert len(project.read()) >= 30
