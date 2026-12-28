# -*- encoding: utf-8 -*-
"""Commande ``osint_bsky``, sans réseau."""
import json
from types import SimpleNamespace as NS

import pytest
from click.testing import CliRunner

from bsky_fakes import account, feed, profile

DID = 'did:plc:bob'


@pytest.fixture
def project(tmp_path, monkeypatch, plugin_state, offline_bsky):
    """Projet factice : configuration, quête et dossiers."""
    from sphinxcontrib.osint.plugins.bsky import BSky
    from sphinxcontrib.osint.plugins.bskylib import OSIntBSkyStory
    from sphinxcontrib.osint.scripts import Common
    from sphinxcontrib.osint.scripts import bsky as script

    for name in ('bsky_store', 'bsky_cache'):
        (tmp_path / name).mkdir()
    values = {name: default for name, default, _ in BSky.config_values()}
    values.update(osint_bsky_enabled=True, osint_bsky_user='u', osint_bsky_apikey='k',
        osint_text_translate='fr')
    config = NS(**values)
    env = NS(srcdir=str(tmp_path), config=config, app=NS(outdir=str(tmp_path / 'build')))
    quest = NS(sphinx_env=env, bskystories={}, bskyprofiles={}, sources={}, orgs={},
        default_country=None)
    item = OSIntBSkyStory('s1', quest=quest, content=['Bonjour'], embed_url='source.a')
    quest.bskystories[item.name] = item
    monkeypatch.setattr(script, 'parser_makefile', lambda docdir: (str(tmp_path), 'build'))
    monkeypatch.setattr(script, 'get_app', lambda **kwargs: NS(config=config, env=env))
    monkeypatch.setattr(script, 'load_quest', lambda builddir: quest)

    def run(command, *args, code=0):
        result = CliRunner().invoke(getattr(script, command), list(args),
            obj=Common(str(tmp_path)))
        assert result.exit_code == code, result.output + repr(result.exception)
        return result.output

    return NS(run=run, config=config, quest=quest, story=item, script=script,
        network=offline_bsky, path=tmp_path)


def stored_account(project):
    path = project.path / 'bsky_cache' / 'profile_bob.json'
    return json.loads(path.read_text('utf-8'))


@pytest.mark.parametrize('command, args', [('did', ('bob',)), ('profile', ('bob',)),
    ('analyse_account', ('bob',)), ('story', ('s1',)), ('story_og', ('s1',)),
    ('story_stats', ('s1',))])
def test_plugin_disabled(project, command, args):
    project.config.osint_bsky_enabled = False
    assert 'not enabled' in project.run(command, *args, code=1)


@pytest.mark.parametrize('command', ['story', 'story_stats'])
def test_credentials_are_required(project, command):
    project.config.osint_bsky_apikey = None
    assert 'No user or apikey' in project.run(command, 's1', code=1)


def test_did(project):
    assert 'did:plc:bob.example' in project.run('did', 'bob.example')


def feeds(project):
    text = 'a great day with Alice #osint @carol.example, assez long pour l analyse'
    project.network.profiles[DID] = profile()
    project.network.pages['followers'] = [[account(f'f{n}') for n in range(5)]]
    project.network.pages['follows'] = [[account('c')]]
    project.network.pages['feed'] = [[feed('1', text), feed('2', 'awful zzfaux')]]


def test_profile_then_analyse(project):
    feeds(project)
    output = project.run('profile', 'bob', '--swearword', 'day')
    for expected in (f'Compte : {DID}', 'Posts analyses         : 2', '=== Humeur',
            '- day: 1', 'Toxicite', '#osint', '@carol.example', '[PERSON] Alice',
            'Par jour de la semaine', 'Followers : 2', 'Croissance suspecte',
            'mots les plus frequents'):
        assert expected in output
    assert stored_account(project)['account_analysis']['posts_analysed'] == 2

    # deux commandes, donc deux processus : rien de mémorisé
    project.network.forget_config()
    output = project.run('analyse_account', 'plc:bob', '--top-words', '3',
        '--toxicity-threshold', '0.95', '--no-network')
    report = json.loads(output)
    assert report['toxicity']['posts_flagged'] == 0 and report['network'] is None


def test_profile_without_options(project):
    feeds(project)
    output = project.run('profile', 'bob', '--no-toxicity', '--no-network',
        '--no-rhythm', '--no-entities', '--top-words', '0')
    assert 'Toxicite' not in output and 'mots les plus frequents' not in output


def test_printers(project, capsys):
    script = project.script
    script._print_diff({'handle': 'x'})
    script._print_diff({})
    script._print_analyse(None)
    script._print_account_analysis(None)
    script._print_top_words([])
    script._print_analyse({'posts_analysed': 1,
        'ai_generated': {'posts_scored': 1, 'posts_too_short': 0,
            'label_counts': {'Fake': 1}},
        'spelling': {'total_errors': 0, 'posts_with_errors': 0},
        'response_time': {'posts_with_reply_timing': 1, 'average_seconds': 2}})
    out = capsys.readouterr().out
    for expected in ('handle: x', 'aucun changement', 'rien a analyser',
            'aucun mot', '- Fake: 1', '2.0s'):
        assert expected in out


@pytest.mark.parametrize('network, expected', [
    ({'common_network': [{'name': 'x', 'common_followers_count': 1,
        'common_follows_count': 2}]}, "- x : 1 followers"),
    ({'common_network': None, 'note': 'pas de quete'}, 'pas de quete'),
])
def test_print_network(project, capsys, network, expected):
    kind = {'mood': {'average_compound': 0, 'label': 'neutral'}, 'count': 0}
    project.script._print_account_analysis({'mood': kind['mood'],
        'by_kind': {'post': kind, 'reply': kind},
        'insults': {'posts_with_insults': 0, 'total_posts': 0, 'ratio': 0, 'words': {}},
        'network': dict(network, followers_count=1, follows_count=0, ratio=None)})
    assert expected in capsys.readouterr().out


def test_story_dry_run(project, monkeypatch):
    from sphinxcontrib.osint.plugins import bskylib
    monkeypatch.setattr(bskylib, 'get_external_src_data',
        lambda env, role: ('Article', 'http://article'))
    monkeypatch.setattr(project.story, 'get_og_data', lambda url, dryrun: (None, 'T', 'D'))
    tree = json.loads(project.run('story', 's1'))
    assert tree['text'].startswith('Bonjour') and not project.network.posted


def test_story_og(project, monkeypatch):
    import sys

    import sphinxcontrib.osint as package
    monkeypatch.setattr(package, 'get_external_src_data',
        lambda env, role: ('Article', 'http://article'))
    monkeypatch.setitem(sys.modules, 'httpx', NS(get=lambda url: NS(content=b'img')))
    path = project.story.json_file('http://article')
    with open(path, 'w') as f:
        json.dump({'title': 'a', 'description': 'b', 'img': None}, f)
    project.run('story_og', 's1', '--img', 'http://i', '--title', 'T', '--desc', 'D')
    with open(path) as f:
        assert json.load(f) == {'title': 'T', 'description': 'D', 'img': 'aW1n'}
    project.run('story_og', 's1')


def test_story_stats(project):
    assert json.loads(project.run('story_stats', 's1'))['name'] == 'bskystory.s1'


# -- Régressions --------------------------------------------------------------

def test_profile_without_translate_language(project):
    feeds(project)
    project.config.osint_text_translate = None
    project.run('profile', 'bob')


def test_folders_are_relative_to_sources(project, monkeypatch):
    feeds(project)
    (project.path / 'src' / 'bsky_cache').mkdir(parents=True)
    (project.path / 'src' / 'bsky_store').mkdir()
    monkeypatch.setattr(project.script, 'parser_makefile',
        lambda docdir: (str(project.path / 'src'), 'build'))
    project.run('profile', 'bob')
    assert (project.path / 'src' / 'bsky_cache' / 'profile_bob.json').exists()


def test_story_og_creates_data(project, monkeypatch):
    import sphinxcontrib.osint as package
    monkeypatch.setattr(package, 'get_external_src_data',
        lambda env, role: ('Article', 'http://article'))
    project.run('story_og', 's1', '--title', 'T')
