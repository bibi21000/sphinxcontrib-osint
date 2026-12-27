# -*- encoding: utf-8 -*-
"""Page de recherche Flask et recherche mesh sur un vrai index Xapian."""
from __future__ import annotations

import importlib
import json
from types import SimpleNamespace

import pytest

from xapian_helpers import RST, xapianlib

for module in ('flask', 'flask_babel', 'flask_caching', 'pycountry'):
    pytest.importorskip(module)

from test_flask_app import forget, search  # noqa: E402
from sphinxcontrib.osint.mesh.registry import PeerRegistry  # noqa: E402

PAGE = {'text': 'Le sous-marin <script>alert(1)</script> reste à quai'}


@pytest.fixture
def site(build_osint, plugin_state, tmp_path, monkeypatch):
    """Comme ``test_flask_app.site``, avec le vrai ``XapianIndexer``."""
    # ``flask.py`` a un état global : on le réimporte, avec le vrai Xapian
    forget(monkeypatch, 'flask')
    monkeypatch.delenv('OSINT_ADMIN_TOKEN', raising=False)
    flask_module = importlib.import_module('sphinxcontrib.osint.flask')
    result = build_osint(RST, run=False)
    with open(result.src / 'conf.py', 'a', encoding='utf-8') as conf:
        conf.write("\nosint_flask_enabled = True\ntemplates_path = ['_templates']\n"
            "osint_text_translate = 'fr'\n")
    result.build()
    docdir = tmp_path / 'docdir'
    builddir = docdir / 'build'
    (builddir / 'html').mkdir(parents=True)
    (builddir / 'doctrees').mkdir()
    (docdir / 'Makefile').write_text(f'SOURCEDIR = {result.src}\nBUILDDIR = build\n')
    (builddir / 'doctrees' / 'osint_quest.pickle').write_bytes(
        (result.doctrees / 'osint_quest.pickle').read_bytes())
    (result.src / 'text_store').mkdir(exist_ok=True)
    (result.src / 'text_store' / 's1.json').write_text(json.dumps(PAGE), encoding='utf-8')
    config = SimpleNamespace(osint_text_enabled=True, osint_text_store='text_store',
        osint_text_cache='text_cache', osint_analyse_enabled=False)
    path = str(builddir / 'xapian')
    xapianlib.XapianIndexer(path, language='French',
        app=SimpleNamespace(config=config, srcdir=str(result.src))
        ).index_quest(result.quest, progress_callback=lambda line: None)
    monkeypatch.setenv('OSINT_HOME', str(docdir))
    init_app = flask_module.cache.init_app
    monkeypatch.setattr(flask_module.cache, 'init_app',
        lambda app, config: init_app(app, config={'CACHE_TYPE': 'SimpleCache'}))
    app = flask_module.create_flask_app()
    return SimpleNamespace(app=app, client=app.test_client(), xapian=path)


def test_search_page(site):
    page = search(site, 'q=sous-marin')
    assert 'ACME' in page and 'http://example.com/1' in page
    assert '<span class="highlighted">sous-marin</span>' in page
    assert '<script>alert' not in page


def test_expansion_is_shown_and_can_be_disabled(site):
    page = search(site, 'q=globex')
    assert 'Recherche étendue à' in page and 'Compagnie Initech' in page
    assert 'x=0' in page
    page = search(site, 'q=globex&x=0')
    assert 'Recherche étendue à' not in page
    assert '<input type="hidden" name="x" value="0"/>' in page


def mesh(site, lang):
    return PeerRegistry(self_id='a', self_url='', lang=lang, xapian_dir=site.xapian,
        translate_fn=lambda text, dest, src: (True, text))


# --- Défauts connus -----------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="snippet() renvoie des bytes")
def test_search_page_snippet_is_readable(site):
    page = search(site, 'q=quai')
    assert "b'" not in page.split('class="context">')[1].split('</p>')[0]


@pytest.mark.xfail(strict=True, reason="search() renvoie un dictionnaire, "
    "le mesh le parcourt comme une liste")
def test_mesh_local_search(site):
    assert mesh(site, 'fr')._xapian_local_search('globex')[0]['title'] == 'ACME'
