# -*- encoding: utf-8 -*-
"""Tests de l'application Flask (``flask.py``, routes de discussion, serveur).

Le projet Sphinx et les gabarits sont réels ; l'index Xapian, Redis et
Open WebUI sont simulés. ``flask_babel`` et ``flask_caching`` sont requis.
"""
import importlib
import json
import pickle
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip('flask')
pytest.importorskip('flask_babel')
pytest.importorskip('flask_caching')

RST = '''
Flask
=====

.. osint:source:: s1
   :label: Source une
   :url: http://example.com/1

.. osint:source:: s2
   :label: Source deux
   :link: http://example.com/2

.. osint:country:: FR
   :label: France

.. osint:org:: acme
   :label: ACME
   :cats: alpha
   :country: FR
   :sources: s1

.. osint:ident:: bob
   :label: Bob
   :cats: beta
   :country: FR
   :sources: s2

.. osint:event:: ev1
   :label: Reunion
   :cats: alpha
   :country: FR
   :begin: 2024-01-01
   :sources: s1
'''


class FakeIndexer:
    """``XapianIndexer`` réduit à ce qu'utilise ``flask.py``."""

    PREFIX_CATS = 'XC'
    PREFIX_COUNTRY = 'XK'

    def __init__(self, directory=None, language=None, config=None):
        self.directory, self.language = directory, language
        self.searches = []
        self.semantic = (True, '')
        self.applied = True
        self.total = 1
        self.error = None
        self.reopened = 0

    def semantic_status(self):
        return self.semantic

    def doc_count(self):
        return 1234

    def get_facet_terms(self, prefix):
        if self.error:
            raise self.error
        return ['FR', 'ZZ'] if prefix == self.PREFIX_COUNTRY else ['alpha', 'beta']

    def _get_read_db(self):
        if self.error:
            raise self.error
        self.reopened += 1

    def search(self, query, **kwargs):
        self.searches.append(dict(kwargs, query=query))
        if self.error:
            raise self.error
        results = [{'filepath': 'index.html#a', 'title': 'Titre trouvé', 'description': 'Desc',
            'cats': 'alpha', 'country': 'FR', 'name': 'org.acme', 'context': 'ctx',
            'score': 90, 'begin': '', 'url': [('http://example.com/1', 'lien')]}]
        return {'results': results if self.total else [], 'total': self.total,
            'query': query, 'query_string': f'Query({query})',
            'semantic': kwargs['semantic'] and self.applied}


class FakeRedis:
    instances = []

    def __init__(self, **kwargs):
        self.kwargs, self.data = kwargs, {}
        FakeRedis.instances.append(self)

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, ex=None):
        self.data[key] = value

    def delete(self, key):
        self.data.pop(key, None)


def forget(monkeypatch, name):
    """Réimporte ``sphinxcontrib.osint.<name>`` à neuf, le temps du test."""
    import sphinxcontrib.osint as package
    parent = sys.modules.get(f'sphinxcontrib.osint.{name.rpartition(".")[0]}', package) \
        if '.' in name else package
    monkeypatch.delitem(sys.modules, f'sphinxcontrib.osint.{name}', raising=False)
    monkeypatch.delattr(parent, name.rpartition('.')[2], raising=False)


@pytest.fixture
def flask_module(monkeypatch, plugin_state):
    """``sphinxcontrib.osint.flask`` neuf : son état est global."""
    # ni xapian ni pycountry ne sont nécessaires
    monkeypatch.setitem(sys.modules, 'sphinxcontrib.osint.xapianlib',
        SimpleNamespace(XapianIndexer=FakeIndexer))
    monkeypatch.setitem(sys.modules, 'pycountry', SimpleNamespace(
        languages=SimpleNamespace(get=lambda alpha_2: SimpleNamespace(name='French'))))
    monkeypatch.delenv('OSINT_ADMIN_TOKEN', raising=False)
    monkeypatch.delenv('OSINT_DEBUG_SEARCH', raising=False)
    forget(monkeypatch, 'flask')
    forget(monkeypatch, 'run')
    forget(monkeypatch, 'scripts.app')
    return importlib.import_module('sphinxcontrib.osint.flask')


@pytest.fixture
def extra_conf():
    """Options ajoutées au conf.py du site, à surcharger par un test."""
    return ''


@pytest.fixture
def site(build_osint, flask_module, tmp_path, monkeypatch, extra_conf):
    """Un site construit, servi par ``create_flask_app``."""
    result = build_osint(RST, run=False)
    # comme en production : c'est cette option qui fait charger ``.flask``
    with open(result.src / 'conf.py', 'a', encoding='utf-8') as conf:
        conf.write("\nosint_flask_enabled = True\ntemplates_path = ['_templates']\n"
            "osint_text_translate = 'fr'\n" + extra_conf)
    result.build()
    docdir = tmp_path / 'docdir'
    builddir = docdir / 'build'
    (builddir / 'html').mkdir(parents=True)
    (builddir / 'doctrees').mkdir()
    (builddir / 'xapian').mkdir()
    (builddir / 'html' / 'index.html').write_text('<p>accueil</p>', encoding='utf-8')
    (builddir / 'html' / 'page.html').write_text('<p>page</p>', encoding='utf-8')
    (docdir / 'Makefile').write_text(f'SOURCEDIR = {result.src}\nBUILDDIR = build\n',
        encoding='utf-8')
    (builddir / 'doctrees' / 'osint_quest.pickle').write_bytes(
        (result.doctrees / 'osint_quest.pickle').read_bytes())
    monkeypatch.setenv('OSINT_HOME', str(docdir))

    cache_config = {}
    init_app = flask_module.cache.init_app

    def simple_cache(app, config):
        cache_config.update(config)
        init_app(app, config={'CACHE_TYPE': 'SimpleCache'})

    monkeypatch.setattr(flask_module.cache, 'init_app', simple_cache)
    app = flask_module.create_flask_app()
    return SimpleNamespace(module=flask_module, app=app, client=app.test_client(),
        indexer=flask_module.indexer, cache_config=cache_config, docdir=docdir)


def search(site, query='', status=200):
    response = site.client.get(f'/searchadv.html?{query}')
    assert response.status_code == status, response.get_data(as_text=True)[-500:]
    return response.get_data(as_text=True)


# -- aides --------------------------------------------------------------

def test_tags(flask_module):
    from sphinx.builders.html._assets import _CascadingStyleSheet, _JavaScript

    css = _CascadingStyleSheet('_static/a.css', rel='stylesheet')
    assert flask_module.css_tag(css) == \
        '<link rel="stylesheet" type="text/css" href="/_static/a.css" />'
    js_tag = flask_module.js_tag
    assert js_tag('a.js') == '<script src="/a.js"></script>'
    assert js_tag(_JavaScript('a.js')) == '<script src="/a.js"></script>'
    assert js_tag(_JavaScript('a.js', defer='x')) == '<script defer="x" src="/a.js"></script>'
    assert js_tag(_JavaScript('', body='1')) == '<script>1</script>'
    assert js_tag(_JavaScript('', body='1', type='t')) == '<script type="t">1</script>'
    assert 'MathJax' in js_tag(_JavaScript('MathJax.js?config=x'))


def test_highlight(flask_module):
    assert flask_module.highlight_filter('Un Chat (x)', '') == 'Un Chat (x)'
    assert flask_module.highlight_filter('Un Chat (x)', 'chat (') == \
        'Un <mark>Chat</mark> <mark>(</mark>x)'
    assert flask_module.hasdoc('x') and flask_module.allowed_file('x')


def test_cache_only_success(flask_module):
    keep = flask_module._cache_only_success
    assert keep('page') and keep(('page', 200)) and keep(('page',))
    assert not keep(('page', 500))


# -- création et fichiers -----------------------------------------------

def test_create_app(site):
    assert site.app.config['UPLOAD_HTML'].endswith('html')
    assert site.indexer.language == 'French'
    assert site.cache_config['CACHE_TYPE'] == 'RedisCache'
    assert site.cache_config['CACHE_KEY_PREFIX'] == 'osint_cache:'
    assert site.app.secret_key == 'change-me'


def test_create_app_without_index(site, caplog):
    (site.docdir / 'build' / 'xapian').rmdir()
    site.module.indexer = None
    site.module._writing_prepared = False
    site.module.create_flask_app()
    assert site.module.indexer is None
    assert 'Xapian index not found' in caplog.text


def test_init_xapian_translated(flask_module):
    app = SimpleNamespace(config=SimpleNamespace(osint_text_translate='fr'))
    flask_module.init_xapian('dir', app)
    assert flask_module.indexer.language == 'French'


def test_static_pages(site):
    assert 'accueil' in site.client.get('/').get_data(as_text=True)
    assert 'page' in site.client.get('/page').get_data(as_text=True)
    assert 'page' in site.client.get('/page.html').get_data(as_text=True)
    assert site.client.get('/absent').status_code == 404
    assert site.client.get('/app/x').status_code == 404
    assert site.client.get('/../conf.py').status_code == 404


# -- rechargement -------------------------------------------------------

def test_reload_disabled_without_token(site):
    assert site.client.post('/admin/reload').status_code == 404


def test_reload(site):
    site.module.ADMIN_TOKEN = 'secret'
    post = site.client.post
    assert post('/admin/reload').status_code == 403
    assert post('/admin/reload?token=faux').status_code == 403
    ret = post('/admin/reload', headers={'X-Admin-Token': 'secret'})
    assert ret.get_json() == {'status': 'ok', 'cache_cleared': True, 'index_reopened': True}
    site.indexer.error = RuntimeError('corrompu')
    assert post('/admin/reload?token=secret').get_json()['index_reopened'] is False
    site.module.indexer = None
    assert post('/admin/reload?token=secret').get_json()['index_reopened'] is False


# -- page de recherche --------------------------------------------------

def test_empty_search_page(site):
    page = search(site)
    assert '1\u00a0234' in page and 'Orgs' in page and 'Ytchannels' in page
    assert '>France</option>' in page and '>ZZ</option>' in page
    assert 'value="SEM" checked' in page
    assert site.indexer.searches == []


def test_text_search(site):
    page = search(site, 'q=chat&t=orgs&c=FR&a=alpha&f=1&s=newest')
    assert 'Titre trouvé' in page and 'Query(chat)' in page and '+ sémantique' in page
    assert 'France - org.acme' in page
    call = site.indexer.searches[-1]
    assert call['semantic'] and call['op'] == 'OR' and call['use_fuzzy']
    assert call['types'] == ['orgs'] and call['countries'] == ['FR']
    assert call['cats'] == ['alpha'] and call['sort'] == 'newest'


def test_operator_and_unknown_sort(site):
    search(site, 'q=chat&o=AND&s=other')
    call = site.indexer.searches[-1]
    assert call['op'] == 'AND' and not call['semantic'] and call['sort'] == 'relevance'


def test_semantic_unavailable(site):
    site.indexer.semantic = (False, 'serveur éteint')
    page = search(site, 'q=chat&o=SEM')
    assert 'Recherche sémantique indisponible : serveur éteint' in page
    assert site.indexer.searches[-1]['op'] == 'OR'


def test_semantic_not_applied(site):
    site.indexer.applied = False
    assert 'pas pu être appliquée' in search(site, 'q=chat')
    assert 'pas pu être appliquée' not in search(site, 'q=%22chat%22')


def test_debug_log(site, monkeypatch, caplog):
    monkeypatch.setenv('OSINT_DEBUG_SEARCH', '1')
    search(site, 'q=chat')
    assert 'searchadv debug' in caplog.text


@pytest.mark.parametrize('page,links', [(1, ['Suivant']), (2, ['Précédent', 'Suivant']),
    (3, ['Précédent'])])
def test_pagination(site, page, links):
    site.indexer.total = 120
    html = search(site, f'q=chat&page={page}')
    assert site.indexer.searches[-1]['offset'] == (page - 1) * 50
    for link in ('Précédent', 'Suivant'):
        assert (f'>{link}</a>' in html) is (link in links)


def test_no_result(site):
    site.indexer.total = 0
    assert 'Aucun résultat trouvé' in search(site, 'q=chat')


def test_reset(site):
    search(site, 'q=chat&t=orgs&reset=1')
    assert site.indexer.searches == []


@pytest.mark.parametrize('query,expected', [
    ('t=orgs', 'ACME'), ('t=idents', 'Bob'), ('t=events&s=oldest', 'Reunion'),
    ('a=alpha', 'Reunion'), ('c=FR', 'ACME'),
])
def test_search_by_filters_only(site, query, expected):
    """Sans texte, la recherche porte sur la quête et non sur l'index."""
    assert expected in search(site, query)
    assert site.indexer.searches == []


def test_search_error(site):
    site.indexer.search = lambda *a, **k: 1 / 0
    assert 'Erreur de recherche: division by zero' in search(site, 'q=chat', status=500)
    # une erreur n'est pas mise en cache
    del site.indexer.search
    assert 'Titre trouvé' in search(site, 'q=chat')


def test_success_is_cached(site):
    search(site, 'q=chat')
    search(site, 'q=chat')
    assert len(site.indexer.searches) == 1


def test_unreadable_facets(site, caplog):
    site.indexer.error = RuntimeError('corrompu')
    search(site)
    assert 'Cannot read the categories facets' in caplog.text


@pytest.mark.parametrize('indexer,reason', [
    (None, 'index Xapian introuvable'),
    (SimpleNamespace(PREFIX_CATS='a', PREFIX_COUNTRY='b', get_facet_terms=lambda p: []),
        'recherche sémantique non installée'),
])
def test_degraded_indexer(site, indexer, reason):
    site.module.indexer = indexer
    page = search(site)
    assert reason in page and 'documents indexés' not in page


def test_parents_of_a_source(site):
    quest = site.app.config['QUEST']
    parents = site.module.get_parents_source
    with site.app.test_request_context():
        assert ('ACME', 'http://example.com/1') in parents('s1')
        assert parents('s2') == [('Bob', 'http://example.com/2')]
        assert parents('absent') == []
        source = quest.sources['source.s1']
        source.url, source.youtube = None, 'http://youtube.test/v'
        assert ('ACME', 'http://youtube.test/v') in parents('s1')
        source.youtube = None
        assert parents('s1') == []


# -- extension Sphinx ---------------------------------------------------

def sphinx_app(srcdir, **config):
    added = []
    values = dict(osint_xapian_sidebar_enabled=True, osint_jssearch_enabled=False,
        html_static_path=[], templates_path=[])
    values.update(config)
    return SimpleNamespace(srcdir=str(srcdir), config=SimpleNamespace(**values),
        add_css_file=added.append, added=added)


def test_css_is_installed_once(flask_module, tmp_path):
    app = sphinx_app(tmp_path, html_static_path=['static'])
    flask_module.add_quest_css(app)
    installed = tmp_path / 'static' / 'quest.css'
    assert installed.read_text() and app.added == ['quest.css']
    installed.write_text('perso')
    flask_module.add_quest_css(app)
    assert installed.read_text() == 'perso'


def test_absolute_paths_are_ignored(flask_module, tmp_path):
    app = sphinx_app(tmp_path, html_static_path=['/abs'], templates_path=['/abs'])
    flask_module.add_quest_css(app)
    flask_module.add_quest_html(app)
    assert (tmp_path / '_static' / 'quest.css').is_file()
    assert (tmp_path / '_templates' / 'questbox.html').is_file()


@pytest.mark.parametrize('jssearch', [True, False])
def test_sidebar(flask_module, tmp_path, jssearch):
    app = sphinx_app(tmp_path, templates_path=['tpl'], osint_jssearch_enabled=jssearch)
    flask_module.add_quest_html(app)
    sidebar = app.config.html_sidebars['**']
    assert sidebar[-1] == 'questbox.html'
    assert ('searchbox.html' in sidebar) is jssearch


def test_sidebar_disabled(flask_module, tmp_path):
    app = sphinx_app(tmp_path, osint_xapian_sidebar_enabled=False)
    flask_module.add_quest_html(app)
    assert not hasattr(app.config, 'html_sidebars')


def test_flask_app_config(flask_module):
    calls = []
    flask_module.flask_app_config(SimpleNamespace(
        add_config_value=lambda *a: calls.append(a[0]),
        connect=lambda event, func, **kwargs: calls.append(func.__name__)))
    assert calls == ['secret_key', 'declare_quest_paths', 'add_quest_css', 'add_quest_html']


# -- lancement ----------------------------------------------------------

def test_run_module(flask_module, monkeypatch):
    monkeypatch.setattr(flask_module, 'create_flask_app', lambda: 'app')
    assert importlib.import_module('sphinxcontrib.osint.run').app == 'app'


@pytest.mark.parametrize('secret', [None, 'choisi'])
def test_serve_command(site, monkeypatch, secret):
    from click.testing import CliRunner

    script = importlib.import_module('sphinxcontrib.osint.scripts.app')
    runs = []
    monkeypatch.setattr(script, 'app', SimpleNamespace(config={},
        run=lambda **kwargs: runs.append(kwargs)))
    monkeypatch.setattr(script, 'load_quest', lambda path: 'quest')
    monkeypatch.chdir(site.docdir)
    args = ['--directory', str(site.docdir / 'build'), '--listen', '0.0.0.0:9000', '--debug']
    if secret:
        args += ['--secret_key', secret]
    ret = CliRunner().invoke(script.serve, args,
        obj=SimpleNamespace(docdir=str(site.docdir)), catch_exceptions=False)
    assert ret.exit_code == 0, ret.output
    assert runs == [{'host': '0.0.0.0', 'port': 9000, 'debug': True, 'threaded': True}]
    assert script.app.secret_key == (secret or script.app.secret_key)
    assert len(script.app.secret_key) == len(secret or 'x' * 20)


# -- régressions --------------------------------------------------------

INJECTION = '%22%3E%3Cscript%3Ealert(1)%3C/script%3E'


def test_query_is_escaped(site):
    assert '<script>alert(1)</script>' not in search(site, f'q={INJECTION}')


def test_error_is_escaped(site):
    def fail(query, **kwargs):
        raise ValueError(query)

    site.indexer.search = fail
    page = search(site, f'q={INJECTION}', status=500)
    assert '<script>alert(1)</script>' not in page


def test_init_xapian_without_translation(flask_module):
    app = SimpleNamespace(config=SimpleNamespace(osint_text_translate=None))
    flask_module.init_xapian('dir', app)
    assert flask_module.indexer.language is None


def test_build_without_templates_path(build_osint, flask_module):
    result = build_osint('T\n=\n', run=False)
    with open(result.src / 'conf.py', 'a', encoding='utf-8') as conf:
        conf.write('\nosint_flask_enabled = True\n')
    result.build()


def test_search_keeps_requested_types(site):
    types = ['orgs', 'sources']
    site.app.config['QUEST'].search(types=types)
    assert types == ['orgs', 'sources']


def test_invalid_page_number(site):
    assert site.client.get('/searchadv.html?q=chat&page=abc').status_code != 500


def test_indexed_content_is_escaped(site):
    """Le contenu indexé vient de pages aspirées."""
    evil = '<img src=x onerror=alert(1)>'
    site.indexer.search = lambda query, **kwargs: {'total': 1, 'query': query,
        'query_string': query, 'semantic': False, 'results': [{
            'filepath': 'a"><b>', 'title': evil, 'description': evil, 'name': evil,
            'cats': evil, 'country': evil, 'begin': evil, 'score': 1,
            'context': evil + ' &lt;déjà&gt; <span class="highlighted">chat</span>',
            'url': [('javascript:alert(1)', evil), ('http://x/?a=1&b="', 'lien')]}]}
    page = search(site, 'q=chat')
    assert '<img' not in page and '<b>' not in page and 'javascript:' not in page
    assert '<span class="highlighted">chat</span>' in page
    assert '&lt;déjà&gt;' in page and 'href="http://x/?a=1&amp;b=&quot;"' in page


def test_search_on_the_quest_is_escaped(site):
    quest = site.app.config['QUEST']
    quest.orgs['org.acme'].label = '<script>alert(2)</script>'
    assert '<script>alert(2)</script>' not in search(site, 't=orgs')


@pytest.mark.parametrize('url,expected', [
    ('JavaScript:x', '#'), (' java\tscript:x', '#'), ('data:text/html,x', '#'),
    ('page.html#a', 'page.html#a'), ('https://x', 'https://x'), (None, ''),
])
def test_safe_href(flask_module, url, expected):
    assert flask_module.safe_href(url) == expected


@pytest.mark.parametrize('page', ['0', '-3', 'abc'])
def test_page_is_at_least_one(site, page):
    search(site, f'q=chat&page={page}')
    assert site.indexer.searches[-1]['offset'] == 0


def test_installed_files_are_used_without_declared_paths(build_osint, flask_module):
    result = build_osint('T\n=\n', run=False)
    with open(result.src / 'conf.py', 'a', encoding='utf-8') as conf:
        conf.write('\nosint_flask_enabled = True\n')
    result.build()
    assert 'questbox' in result.read()
    assert (result.out / '_static' / 'quest.css').is_file()


def test_declared_paths_are_kept(flask_module):
    config = SimpleNamespace(html_static_path=['/abs'], templates_path=['tpl'])
    flask_module.declare_quest_paths(None, config)
    assert config.html_static_path == ['/abs', '_static']
    assert config.templates_path == ['tpl']


def test_links_of_a_filtered_search(site):
    page = search(site, 't=orgs')
    assert 'href="http://example.com/1" target="_blank">http://example.com/1</a>' in page
