# -*- encoding: utf-8 -*-
"""Mesh sur une vraie base Xapian : recherche locale, mots-clés, deux pairs et
commande ``osint_mesh`` sur un projet construit."""
import pytest
from click.testing import CliRunner

pytest.importorskip('xapian')

from sphinxcontrib.osint.mesh.registry import PeerRegistry  # noqa: E402
from sphinxcontrib.osint.scripts import Common  # noqa: E402
from sphinxcontrib.osint.scripts import mesh as script  # noqa: E402

from xapian_helpers import RST, quest_index  # noqa: E402,F401  (fixture)


def registry(path, lang='en', **kwargs):
    kwargs.setdefault('self_id', 'me')
    return PeerRegistry(self_url='', lang=lang, xapian_dir=path,
        translate_fn=lambda text, dest, src: (True, text), **kwargs)


def test_local_search_returns_one_web_address(quest_index):
    site = quest_index()
    found = registry(site.path, lang='fr').local_search('globex')
    assert found
    assert {r['url'] for r in found} <= {'', 'http://example.com/1',
        'http://example.com/2'}
    assert any(r['url'] for r in found)
    assert all(isinstance(r['title'], str) and r['score'] > 0 for r in found)


def test_local_search_without_index(tmp_path):
    assert registry(None).local_search('a') == []
    assert registry(str(tmp_path / 'missing')).local_search('a') == []


def test_vocabulary_comes_from_the_index(quest_index):
    reg = registry(quest_index().path)
    words, _ = reg.local_keywords()
    entities, _ = reg.local_entities()
    assert words and 'ACME' in entities


def test_two_peers(quest_index, live_server_factory):
    site = quest_index()
    peer = live_server_factory(registry(site.path, self_id='far'))
    reg = registry(None)
    reg.add_peer('far', peer.url)
    assert reg.sync_all() == {'far': True}
    found = reg.mesh_search('globex', mode='fast')
    assert found and {r['peer_id'] for r in found} == {'far'}
    assert any(r['url'].startswith('http://example.com/') for r in found)


def test_keywords_command_on_a_built_project(quest_index, tmp_path, monkeypatch):
    site = quest_index()
    with open(site.src / 'conf.py', 'a', encoding='utf-8') as conf:
        conf.write("\nosint_mesh_enabled = True\nosint_mesh_peer_id = 'me'\n")
    build = tmp_path / 'docdir' / 'build'
    build.mkdir(parents=True)
    (build / 'xapian').symlink_to(site.path)
    (build.parent / 'Makefile').write_text(
        f'SOURCEDIR = {site.src}\nBUILDDIR = build\n', encoding='utf-8')
    result = CliRunner().invoke(script.mesh_keywords, obj=Common(str(build.parent)))
    assert result.exit_code == 0, result.output + repr(result.exception)
    assert 'ACME' in result.output
