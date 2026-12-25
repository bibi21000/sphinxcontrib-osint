"""
Tests de plugins/analyse.py et scripts/analyse.py : build Sphinx réel avec le
plugin activé, extensions du domaine / de la quest / du processeur, et
commandes osint_analyse. Les bibliothèques d'analyse sont simulées.
"""
from __future__ import annotations

import csv
import json
import os
import time
from io import StringIO
from types import SimpleNamespace

import analyse_fakes as fakes
import pytest
from click.testing import CliRunner
from sphinx.application import Sphinx
from sphinx.util.docutils import docutils_namespace, patch_docutils

from sphinxcontrib.osint import OSIntProcessor
from sphinxcontrib.osint.plugins import analyselib as lib
from sphinxcontrib.osint.plugins.analyse import Analyse
from sphinxcontrib.osint.scripts import analyse as script

ENGINES = ['mood', 'words', 'people', 'ident', 'countries', 'cities']

CONF = f"""
extensions = ['sphinx.ext.graphviz', 'sphinxcontrib.osint']
osint_default_cats = {{'alpha': {{'shape': 'hexagon', 'style': 'dashed'}}}}
osint_text_enabled = True
osint_text_host_delay = 0
osint_text_translate = None
osint_analyse_enabled = True
osint_analyse_engines = {ENGINES!r}
"""

INDEX = """
Titre
=====

.. osint:country:: FR
   :label: France

.. osint:city:: paris
   :label: Paris
   :country: FR

.. osint:org:: acme
   :label: ACME
   :cats: alpha

.. osint:ident:: alice
   :label: Alice
   :cats: alpha

.. osint:ident:: bob
   :label: Bob
   :cats: alpha

.. osint:source:: s1
   :label: Source un
   :url: https://example.org/s1
   :cats: alpha

.. osint:source:: s2
   :label: Source deux
   :url: https://example.org/s2
   :cats: alpha

.. osint:source:: s3
   :label: Source sans texte
   :url: https://example.org/s3
   :cats: alpha

.. osint:event:: ev1
   :label: Reunion
   :cats: alpha
   :sources: s1,s2
   :from: alice
   :from-label: participe

.. osint:analyse:: a1
   :caption: Mon analyse
   :description: Une description
   :link-json:
   :report-words:
   :report-ident:
   :report-countries:
   :report-cities:
   :report-people:

.. osint:csv:: c1
   :caption: Export
   :with-json: yes
"""

TEXT = ('Yesterday Alice and Bob joined ACME in Paris, France, for a long '
    'and very secret meeting about secret things. ') * 3


@pytest.fixture(autouse=True)
def engines():
    yield from fakes.isolate(Analyse)


def fake_engines(monkeypatch):
    fakes.install()
    lib.SpacyEngine._imp_spacy = SimpleNamespace(
        load=lambda name: fakes.fake_nlp(('Jane Roe', 'PERSON')))
    for cls in (lib.PeopleEngine, lib.IdentEngine, lib.CountriesEngine,
            lib.CitiesEngine):
        cls.nlp = fakes.fake_nlp(('Jane Roe', 'PERSON'))
    monkeypatch.setattr(lib.NltkEngine, 'init_nltk',
        classmethod(lambda cls, **kwargs: None))


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def build(root, rst=INDEX, conf=CONF, texts=None):
    src = root / 'src'
    src.mkdir(parents=True, exist_ok=True)
    (src / 'index.rst').write_text(rst, encoding='utf-8')
    (src / 'conf.py').write_text(conf, encoding='utf-8')
    for name, text in (texts or {'s1': TEXT, 's2': TEXT, 's3': ''}).items():
        write_json(src / 'text_store' / f'{name}.json', {'text': text, 'title': name})
    warnings = StringIO()
    # le plugin text lit ses fichiers depuis le répertoire courant
    cwd = os.getcwd()
    os.chdir(src)
    try:
        with patch_docutils(str(src)), docutils_namespace():
            app = Sphinx(src, src, root / 'out', root / 'doctrees', 'html',
                status=None, warning=warnings, freshenv=True)
            app.build()
    finally:
        os.chdir(cwd)
    return app, warnings.getvalue()


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('analyse')
    isolation = fakes.isolate()
    next(isolation)
    monkeypatch = pytest.MonkeyPatch()
    try:
        fake_engines(monkeypatch)
        app, warnings = build(tmp)
    finally:
        monkeypatch.undo()
        next(isolation, None)
    return SimpleNamespace(app=app, warnings=warnings, src=tmp / 'src', out=tmp / 'out',
        quest=app.env.domains['osint'].quest, domain=app.env.domains['osint'],
        html=(tmp / 'out' / 'index.html').read_text('utf-8'))


# --- Build complet ----------------------------------------------------------

def test_build_succeeds(built):
    assert "Can't create analyse" not in built.warnings
    assert "Can't add analyse" not in built.warnings


@pytest.mark.parametrize('expected', [
    'analyse--a1', 'Mon analyse', 'Une description', 'Words :', 'Idents/Orgs :',
    'Countries :', 'Cities :', 'People :', 'wordcloud_', 'Download json'])
def test_analyse_is_rendered(built, expected):
    assert expected in built.html


def test_source_analyse_is_cached(built):
    data = read_json(built.src / 'analyse_cache' / 's1.json')
    assert set(data) == set(ENGINES)
    assert data['ident']['orgs'] == [['org.acme', 1]]
    assert data['countries']['countries'] == [['country.FR', 1]]
    assert data['people']['commons'] == [['Jane Roe', 1]]
    assert read_json(built.out / 'analyse_cache' / 's1.json') == data


def test_source_without_text_gives_empty_analyse(built):
    assert read_json(built.src / 'analyse_cache' / 's3.json') == {}


@pytest.mark.parametrize('name', ['city.paris', 'country.FR', 'ident.alice', 'org.acme'])
def test_cross_reports_list_sources(built, name):
    data = read_json(built.src / 'analyse_report' / f'{name}.json')
    assert sorted(data['sources']) == ['s1', 's2']
    assert read_json(built.out / 'analyse_report' / f'{name}.json')['sources']


def test_report_merges_sources(built):
    report = read_json(built.src / 'analyse_report' / 'a1.json')
    assert report['countries']['countries'] == [['country.FR', 2]]
    assert (built.out / 'analyse_report' / 'a1.json').is_file()


# --- Domaine ----------------------------------------------------------------

def test_domain_entries_and_xref(built):
    domain = built.domain
    assert [e[1] for e in domain.get_entries_analyses()] == ['a1']
    assert domain.resolve_xref_analyse(built.app.env, 'analyse', 'a1') == [
        ('index', 'analyse--a1')]
    assert domain.resolve_xref_analyse(built.app.env, 'graph', 'a1') == []


def test_domain_entries_skips_unknown(built, monkeypatch, caplog):
    monkeypatch.setattr(built.quest, 'get_analyses', lambda **kwargs: ['analyse.nope'])
    assert built.domain.get_entries_analyses() == []


def test_process_xref(built):
    env = built.app.env
    plugin = Analyse()
    assert plugin.process_xref(env, 'analyse', 'analyse.a1').label == 'a1'
    assert plugin.process_xref(env, 'graph', 'x') is None


def test_day_month(built, monkeypatch):
    domain, env = built.domain, built.app.env
    monkeypatch.setattr(domain, '_analyse_list_day_month', None)
    monkeypatch.setattr(env.config, 'osint_text_translate', None)
    assert 'monday' in domain.analyse_list_day_month(env)


@pytest.mark.parametrize('dest, expected', [('en', 'monday'), ('fr', 'fr:monday')])
def test_day_month_translated(built, monkeypatch, dest, expected):
    domain, env = built.domain, built.app.env
    monkeypatch.setattr(domain, '_analyse_list_day_month', None)
    monkeypatch.setattr(env.config, 'osint_text_translate', dest)
    # affectation directe : monkeypatch.setattr importerait d'abord le vrai
    # module translators, qui se connecte au réseau
    Analyse._imp_langdetect = SimpleNamespace(detect=lambda text: 'en')
    Analyse._imp_translators = SimpleNamespace(
        translate_text=lambda phrase, **kwargs: f'FR:{phrase}')
    assert expected in domain.analyse_list_day_month(env)
    assert domain.analyse_list_day_month(env) is domain._analyse_list_day_month


@pytest.mark.parametrize('name, files', [
    ('__all__', ['__all__', 'alpha']),
    ('__badwords__', ['__badwords__', 'alpha__badwords']),
    ('__badpeoples__', ['__badpeoples__', 'alpha__badpeoples']),
    ('__badcountries__', ['__badcountries__', 'alpha__badcountries']),
    ('custom', ['custom']),
])
def test_word_lists(built, monkeypatch, tmp_path, name, files):
    domain = built.domain
    monkeypatch.setattr(domain, '_analyse_list', str(tmp_path))
    monkeypatch.setattr(domain, '_analyse_lists', {})
    for ff in files:
        (tmp_path / f'{ff}.txt').write_text(f'{ff}-a, {ff}-b,,\n{ff}-a\n')
    expected = [f'{ff}-{x}' for ff in files for x in 'ab']
    assert domain.analyse_list_load(built.app.env, name=name, cats=['alpha']) == expected
    # second appel : servi par le cache
    for ff in files:
        (tmp_path / f'{ff}.txt').unlink()
    assert domain.analyse_list_load(built.app.env, name=name, cats=['alpha']) == expected


def test_word_lists_are_relative_to_srcdir(built, monkeypatch, tmp_path):
    domain = built.domain
    monkeypatch.setattr(domain, '_analyse_list', None)
    monkeypatch.setattr(domain, '_analyse_lists', {})
    monkeypatch.chdir(tmp_path)
    path = built.src / 'analyse_list' / 'probe.txt'
    path.write_text('word')
    try:
        assert domain.analyse_list_load(built.app.env, name='probe') == ['word']
    finally:
        path.unlink()


# --- Quest ------------------------------------------------------------------

@pytest.fixture
def quest(built, monkeypatch):
    analyses = {
        'analyse.x': SimpleNamespace(orgs=['org.acme'], cats=['alpha'], country='FR'),
        'analyse.y': SimpleNamespace(orgs=[], cats=['beta'], country='BE'),
    }
    monkeypatch.setattr(built.quest, '_analyses', analyses)
    return built.quest


@pytest.mark.parametrize('filters, expected', [
    ({}, ['x', 'y']), ({'orgs': ['acme']}, ['x']), ({'orgs': ['org.acme']}, ['x']),
    ({'cats': 'beta'}, ['y']), ({'countries': ['BE']}, ['y']),
    ({'orgs': ['acme'], 'cats': ['beta']}, []),
])
def test_get_analyses(quest, filters, expected):
    assert quest.get_analyses(**filters) == [f'analyse.{n}' for n in expected]


def test_default_analyse_cats(built, monkeypatch):
    quest = built.quest
    monkeypatch.setattr(quest, '_default_analyse_cats', None)
    assert quest.default_analyse_cats == quest.default_cats
    monkeypatch.setattr(quest, '_default_analyse_cats', None)
    monkeypatch.setattr(quest.sphinx_env.config, 'osint_analyse_cats', {'z': {}})
    assert quest.default_analyse_cats == {'z': {}}


def item(label, description=None):
    return SimpleNamespace(slabel=label, sdescription=description or label,
        name=f'name.{label}')


@pytest.mark.parametrize('method, store, getter', [
    ('analyse_list_countries', 'countries', 'get_countries'),
    ('analyse_list_cities', 'cities', 'get_cities'),
    ('analyse_list_orgs', 'orgs', 'get_orgs'),
])
def test_analyse_lists_of_names(built, monkeypatch, method, store, getter):
    quest = built.quest
    monkeypatch.setattr(quest, f'_{method}', None)
    monkeypatch.setattr(quest, store, {'k': item('New York', 'Big Apple'),
        'long': item('a b c d e', 'f g h i j')})
    monkeypatch.setattr(quest, getter, lambda **kwargs: ['k', 'long'])
    ret = getattr(quest, method)()
    assert {'new york', 'big apple'} <= set(ret)
    if store != 'countries':
        assert 'york new' in ret
        assert not any(len(key.split()) == 5 for key in ret)
    assert getattr(quest, method)() is ret


def test_analyse_list_cities_alternatives(built, monkeypatch):
    quest = built.quest
    monkeypatch.setattr(quest, '_analyse_list_cities', None)
    monkeypatch.setattr(quest, 'cities', {'k': item('Gand', 'Ghent | Gent | a b c d')})
    monkeypatch.setattr(quest, 'get_cities', lambda **kwargs: ['k'])
    assert set(quest.analyse_list_cities()) == {'gand', 'ghent', 'gent'}


def test_load_json_analyse_source(built, monkeypatch, tmp_path):
    quest = built.quest
    monkeypatch.setattr(quest, '_analyse_json_cache', {})
    load = lambda name: quest.load_json_analyse_source(name, srcdir=str(tmp_path))
    assert load('none') == 'NONE'
    write_json(tmp_path / 'analyse_cache' / 'a.json', {'from': 'cache'})
    assert load('a') == {'from': 'cache'}
    write_json(tmp_path / 'analyse_store' / 'b.json', {'from': 'store'})
    write_json(tmp_path / 'analyse_cache' / 'b.json', {'from': 'cache'})
    assert load('b') == {'from': 'store'}
    (tmp_path / 'analyse_store' / 'b.json').write_text('changed')
    assert load('b') == {'from': 'store'}
    (tmp_path / 'analyse_cache' / 'bad.json').write_text('{')
    assert load('bad') == 'ERROR'


def test_ident_network(built, monkeypatch):
    quest = built.quest
    monkeypatch.setattr(quest, 'sources', {'source.s': None})
    monkeypatch.setattr(quest, 'idents', {
        'ident.b': SimpleNamespace(cats=['keep']),
        'ident.c': SimpleNamespace(cats=['skip']),
        'ident.d': SimpleNamespace(cats=[])})
    found = [[f'ident.{n}', 1] for n in ('a', 'b', 'c', 'd', 'unknown', 'gone')]
    monkeypatch.setattr(quest, 'load_json_analyse_source',
        lambda *args, **kwargs: {'ident': {'idents': found}})
    idents, sources = quest.ident_network('a', exclude_cats=['skip'],
        exclude_idents=['ident.gone'])
    assert set(idents) >= {'ident.b', 'ident.d'}
    assert not {'ident.a', 'ident.c', 'ident.unknown'} & set(idents)
    assert sources['ident.b'] == ['source.s']


def test_ident_network_excludes_idents(built, monkeypatch):
    quest = built.quest
    monkeypatch.setattr(quest, 'sources', {'source.s': None})
    monkeypatch.setattr(quest, 'idents', {'ident.b': SimpleNamespace(cats=[])})
    monkeypatch.setattr(quest, 'load_json_analyse_source',
        lambda *args, **kwargs: {'ident': {'idents': [['ident.a', 1], ['ident.b', 1]]}})
    assert quest.ident_network('a', exclude_idents=['ident.b'])[0] == []
    assert quest.ident_network('ident.a', exclude_idents=['b'])[0] == []


# --- Processeur ---------------------------------------------------------------

def processor(built, tmp_path, **csv_options):
    ocsv = SimpleNamespace(csv_store=str(tmp_path), orgs=None, cats=None,
        countries=None, **{'with_json': True, **csv_options})
    analyse = SimpleNamespace(name='analyse.x', label='X', description='d', content='c', cats=['k1', 'k2'],
        analyse=lambda: ('x.json', str(tmp_path / 'x.json')))
    quest = SimpleNamespace(analyses={'analyse.x': analyse}, csvs={'csv.c1': ocsv},
        get_analyses=lambda **kwargs: ['analyse.x'])
    items = []
    proc = SimpleNamespace(domain=SimpleNamespace(quest=quest),
        csv_item=lambda *args: items.append(args))
    proc.load_json_analyse = lambda name: OSIntProcessor.load_json_analyse(proc, name)
    return OSIntProcessor, proc, items


def test_load_json_analyse(built, tmp_path):
    _cls, proc, _ = processor(built, tmp_path)
    assert proc.load_json_analyse('analyse.x') == 'ERROR'
    (tmp_path / 'x.json').write_text('{"a": 1}')
    assert proc.load_json_analyse('analyse.x') == '{"a": 1}'


def test_csv_item_analyse(built, tmp_path):
    cls, proc, items = processor(built, tmp_path)
    (tmp_path / 'x.json').write_text('{}')
    path = cls.csv_item_analyse(proc, {'osint_name': 'c1'}, 'index', None)
    with open(path) as handle:
        rows = list(csv.reader(handle))
    assert rows == [['name', 'label', 'description', 'content', 'cats', 'json'],
        ['analyse.x', 'X', 'd', 'c', 'k1,k2', '{}']]
    assert items[0][2:] == ('Analyses', path)


def test_csv_header_without_json(built, tmp_path):
    cls, proc, _ = processor(built, tmp_path, with_json=False)
    path = cls.csv_item_analyse(proc, {'osint_name': 'c1'}, 'index', None)
    with open(path) as handle:
        assert next(csv.reader(handle))[:2] == ['name', 'label']


def test_source_with_link_is_skipped(built):
    node = SimpleNamespace(attributes={'link': 'x'})
    assert OSIntProcessor.process_source_analyse(None, None, None, 'index', None, node) == []


# --- Rebuilds ---------------------------------------------------------------

def test_store_wins_ttl_and_errors(tmp_path, monkeypatch):
    fake_engines(monkeypatch)
    src = tmp_path / 'src'
    manual = src / 'analyse_store' / 's1.json'
    write_json(manual, {'manual': True})
    old = src / 'analyse_cache' / 's2.json'
    write_json(old, {'stale': True})
    later = time.time() + 1000
    os.utime(old, (later, later))
    os.utime(manual, (later, later))
    conf = CONF + 'osint_analyse_ttl = 1\n'
    rst = INDEX.replace('   :report-words:\n', '   :engines: words\n   :report-words:\n')
    _app, _warnings = build(tmp_path, rst=rst, conf=conf)
    assert read_json(src / 'analyse_store' / 's1.json') == {'manual': True}
    assert read_json(old) == {'stale': True}


def test_failing_analyse_is_reported(tmp_path, monkeypatch):
    fake_engines(monkeypatch)

    def fail(self):
        raise RuntimeError('boom')

    monkeypatch.setattr(lib.OSIntAnalyse, 'analyse', fail)
    conf = CONF + 'osint_emit_related_warnings = True\n'
    _app, warnings = build(tmp_path, conf=conf)
    assert "Can't create analyse a1" in warnings
    assert 'ANALYSE entry found: a1' in warnings


def test_disabled_plugin_initialises_nothing(tmp_path):
    env = SimpleNamespace(srcdir=str(tmp_path),
        config=SimpleNamespace(osint_analyse_enabled=False))
    Analyse.init(env)
    assert not list(tmp_path.iterdir())


# --- Ligne de commande osint_analyse -----------------------------------------

@pytest.fixture
def command(tmp_path, monkeypatch):
    for name in ('analyse_store', 'analyse_cache', 'analyse_report', 'text_store',
            'text_cache'):
        (tmp_path / name).mkdir()

    def func(name, *args, quest=None, docdir=None, **config):
        values = {'osint_analyse_enabled': True, 'osint_analyse_store': 'analyse_store',
            'osint_analyse_cache': 'analyse_cache', 'osint_analyse_report': 'analyse_report',
            'osint_text_store': 'text_store', 'osint_text_cache': 'text_cache',
            'osint_analyse_ttl': 1000}
        values.update(config)
        monkeypatch.setattr(script, 'parser_makefile',
            lambda docdir: (str(tmp_path), 'build'))
        monkeypatch.setattr(script, 'get_app',
            lambda **kwargs: SimpleNamespace(config=SimpleNamespace(**values)))
        monkeypatch.setattr(script, 'load_quest', lambda builddir: quest)
        return CliRunner().invoke(getattr(script, name), list(args),
            obj=SimpleNamespace(docdir=str(docdir or tmp_path)))
    return func


@pytest.mark.parametrize('name, args', [
    ('idents', ['a']), ('links', ['a']), ('analyse', ['a']), ('ident', ['a']),
    ('ident_network', ['a']), ('randomize', []), ('reports_clean', ['a'])])
def test_command_plugin_disabled(command, name, args):
    result = command(name, *args, osint_analyse_enabled=False)
    assert result.exit_code == 1
    assert 'not enabled' in result.output


@pytest.mark.parametrize('args', [['s1.json'], []])
def test_command_idents_and_links(command, tmp_path, args):
    data = {'people': {'commons': [['John Doe', 2]]},
        'ident': {'idents': [['ident.alice', 1]]}}
    write_json(tmp_path / 'analyse_store' / 's1.json', data)
    write_json(tmp_path / 'analyse_cache' / 's2.json', data)
    # click >= 8.3 : un argument avec default=None est facultatif
    result = command('idents', *args)
    if not args and result.exit_code == 2:
        pytest.skip('argument obligatoire avec cette version de click')
    assert result.exit_code == 0, result.output
    assert '.. osint:ident:: JohnDoe\n    :label: John Doe' in result.output
    result = command('links', *args)
    assert ':from: alice\n    :to: s1' in result.output
    assert (':to: s2' in result.output) is (not args)


def test_command_idents_from_cache(command, tmp_path):
    write_json(tmp_path / 'analyse_cache' / 's2.json',
        {'ident': {'idents': [['ident.bob', 1]]}})
    assert ':to: s2' in command('links', 's2').output


def test_command_analyse_with_real_quest(command, tmp_path, built):
    fakes.install()
    write_json(tmp_path / 'text_store' / 's1.json', {'text': TEXT})
    result = command('analyse', 's1', quest=built.quest)
    assert result.exit_code == 0, result.exception


@pytest.mark.parametrize('folder, args', [('text_store', ['s1']), ('text_cache', ['s1']),
    ('text_cache', [])])
def test_command_analyse(command, tmp_path, monkeypatch, folder, args):
    seen = []
    for cls in (lib.PeopleEngine, lib.IdentEngine, lib.CountriesEngine):
        monkeypatch.setattr(cls, 'analyse', classmethod(
            lambda cls, quest, text, **kwargs: seen.append((cls.name, text)) or cls.name))
    quest = SimpleNamespace(build_full_list=lambda objs: {})
    write_json(tmp_path / folder / 's1.json', {'text': 'hello'})
    result = command('analyse', *args, quest=quest)
    if not args and result.exit_code == 2:
        pytest.skip('argument obligatoire avec cette version de click')
    assert result.exit_code == 0, result.exception
    assert seen == [(n, 'hello') for n in ('people', 'ident', 'countries')]


def search_quest(links=(), relations=()):
    linked = lambda: ['source.s1']
    return SimpleNamespace(
        sources={'source.s1': None, 'source.s2': None},
        load_json_analyse_source=lambda name, **kwargs: (
            {'ident': {'idents': [['ident.alice', 1]]}} if name == 's1' else 'NONE'),
        events={'event.ev1': SimpleNamespace(linked_sources=linked)},
        idents={'ident.alice': None, 'ident.bob': SimpleNamespace(linked_sources=linked)},
        links={i: SimpleNamespace(lfrom=a, lto=b) for i, (a, b) in enumerate(links)},
        relations={i: SimpleNamespace(rfrom=a, rto=b) for i, (a, b) in enumerate(relations)})


def test_command_ident_lists_events(command):
    result = command('ident', 'alice', quest=search_quest())
    assert result.exit_code == 0, result.exception
    assert 'event.ev1' in result.output


def test_command_ident_missing(command):
    result = command('ident', '--missing', 'ident.alice', quest=search_quest())
    assert ':from: alice\n    :to: ev1' in result.output
    assert ':from: alice\n    :to: bob' in result.output


@pytest.mark.parametrize('relation', [('ident.alice', 'ident.bob'),
    ('ident.bob', 'ident.alice')])
def test_command_ident_nothing_missing(command, relation):
    quest = search_quest(links=[('ident.alice', 'event.ev1')], relations=[relation])
    result = command('ident', '--missing', 'alice', quest=quest)
    assert result.exit_code == 0
    assert 'osint:' not in result.output


def test_command_ident_lists_linked_idents(command):
    assert 'ident.bob' in command('ident', 'alice', quest=search_quest()).output


def network_quest(graph):
    def ident_network(ident, exclude_cats, exclude_idents, **kwargs):
        found = [i for i in graph.get(ident, []) if i not in exclude_idents]
        return found, {i: [f'source.{ident}'] for i in found}
    return SimpleNamespace(ident_network=ident_network)


def test_command_ident_network(command):
    result = command('ident_network', '--exclude-cats', 'x,y', '--exclude-idents', 'z',
        'a', quest=network_quest({'a': ['b', 'z'], 'b': ['c']}))
    assert result.exit_code == 0, result.exception
    assert "Counter({'b': 1})" in result.output
    assert "Counter({'c': 1})" in result.output


def test_command_ident_network_dead_end(command):
    result = command('ident_network', 'a', quest=network_quest({'a': ['b']}))
    assert result.exit_code == 0, result.exception


def test_command_randomize(command, tmp_path):
    files = [tmp_path / 'analyse_store' / 'a.json', tmp_path / 'analyse_cache' / 'b.json']
    for path in files:
        path.write_text('{}')
    start = time.time()
    assert command('randomize').exit_code == 0
    for path in files:
        assert start - 1001 <= path.stat().st_mtime <= time.time()


def test_command_reports_clean(command, tmp_path):
    folder = tmp_path / 'analyse_report'
    write_json(folder / 'a.json', {'sources': ['s1', 's2', 's3']})
    write_json(folder / 'b.json', {'other': 1})
    write_json(folder / 'c.json', {'sources': ['s3']})
    (folder / 'bad.json').write_text('{')
    result = command('reports_clean', 's1,s2')
    assert result.exit_code == 0, result.exception
    assert read_json(folder / 'a.json') == {'sources': ['s3']}
    assert "Can't read" in result.output
    assert result.output.count('Need save') == 1


def test_commands_use_sourcedir_not_docdir(command, tmp_path):
    """docs/Makefile avec SOURCEDIR = source : docdir et sourcedir diffèrent."""
    docdir = tmp_path / 'elsewhere'
    docdir.mkdir()
    stat = tmp_path / 'analyse_store' / 'a.json'
    stat.write_text('{}')
    os.utime(stat, (1, 1))
    report = tmp_path / 'analyse_report' / 'r.json'
    write_json(report, {'sources': ['s1', 's2']})
    result = command('randomize', docdir=docdir)
    assert result.exit_code == 0, result.exception
    assert stat.stat().st_mtime > 1
    result = command('reports_clean', 's1', docdir=docdir)
    assert result.exit_code == 0, result.exception
    assert read_json(report) == {'sources': ['s2']}
