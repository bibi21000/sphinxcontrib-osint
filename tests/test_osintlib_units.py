# -*- encoding: utf-8 -*-
"""Tests unitaires d'osintlib : utilitaires, filtres, recherche, exports."""
import csv
import json
from datetime import date
from types import SimpleNamespace as NS

import pytest

from sphinxcontrib import osint
from sphinxcontrib.osint import osintlib
from test_init_build import build


def test_reify_is_computed_once():
    calls = []

    class Foo:
        @osintlib.reify
        def value(self):
            calls.append(1)
            return 7

    foo = Foo()
    assert isinstance(Foo.value, osintlib.reify)
    assert (foo.value, foo.value, len(calls)) == (7, 7, 1)


@pytest.mark.parametrize('decorator', [osintlib.reify, osintlib.reify_classmethod])
def test_reify_propagates_errors(decorator):
    class Foo:
        @decorator
        def value(self):
            raise ValueError('boom')

    with pytest.raises(ValueError, match='boom'):
        Foo().value


@pytest.mark.parametrize('value, expected', [
    (None, None), ('', None), ('1.5', 1.5), ('abc', None), ('-1', None)])
def test_parse_seconds(value, expected):
    assert osintlib.parse_seconds(value) == expected


@pytest.mark.parametrize('value, expected', [
    (None, None), ('', None), (True, True), (' Yes ', True), ('0', False),
    ('maybe', None)])
def test_parse_bool(value, expected):
    assert osintlib.parse_bool(value) is expected


BASE = osintlib.OSIntBase


@pytest.mark.parametrize('method, value, expected', [
    ('split_cats', None, []),
    ('split_cats', ['a'], ['a']),
    ('split_countries', '', []),
    ('split_countries', 'FR,,BE', ['FR', 'BE']),
    ('split_countries', ['FR'], ['FR']),
    ('split_sources', 'a,b', ['source.a', 'source.b']),
    ('split_sources', ['a', 'source.b'], ['source.a', 'source.b']),
    ('split_idents', 'a,ident.b', ['ident.a', 'ident.b']),
])
def test_split(method, value, expected):
    assert getattr(BASE, method)(value) == expected


def test_parse_dates():
    quest = osint.OSIntQuest()
    assert quest.parse_dates('now', '2024-01-02') == (date.today(), date(2024, 1, 2))


def test_time_limit_expires():
    with pytest.raises(Exception, match='Timed out'):
        with BASE.time_limit(1):
            while True:
                pass


@pytest.fixture
def objs():
    return {
        'a': NS(cats=['x'], country='FR', orgs=['org.o'],
                begin=date(2020, 1, 1), end=date(2020, 2, 1)),
        'b': NS(cats=[], country='BE', orgs=[],
                begin=date(2022, 1, 1), end=date(2022, 2, 1)),
    }


@pytest.fixture
def quest():
    return osint.OSIntQuest()


def test_filter_cats(quest, objs):
    assert quest._filter_cats(['x'], objs, ['a', 'b']) == ['a']
    assert quest._filter_cats('x', objs, ['a', 'b'], null_ok=True) == ['a', 'b']
    assert quest._filter_cats(None, objs, ['a', 'b'], exclude_cats=['x']) == ['b']


def test_filter_orgs_countries_idents(quest, objs):
    assert quest._filter_orgs(['o'], objs, ['a', 'b']) == ['a']
    assert quest._filter_orgs(['o'], objs, ['a', 'b'], null_ok=True) == ['a', 'b']
    assert quest._filter_countries(['BE'], objs, ['a', 'b']) == ['b']
    assert quest._filter_idents(['b'], objs, ['a', 'b', 'b']) == ['b']


def test_filter_dates_without_bounds(quest, objs):
    assert quest._filter_dates(None, None, objs, ['a', 'b']) == ['a', 'b']


def test_filter_dates_respects_end(quest, objs):
    assert quest._filter_dates(
        date(2019, 1, 1), date(2021, 1, 1), objs, ['a', 'b']) == ['a']


def test_filter_dates_begin_only(quest, objs):
    assert quest._filter_dates(date(2021, 1, 1), None, objs, ['a', 'b']) == ['b']


def test_filter_dates_end_only(quest, objs):
    quest.date_begin_min = date(1900, 1, 1)
    assert quest._filter_dates(None, date(2021, 1, 1), objs, ['a', 'b']) == ['a']


@pytest.mark.xfail(strict=True, raises=KeyError,
                   reason='obj[:20] sur un dict dans le gestionnaire d’erreur')
def test_filter_cats_unknown_key(quest, objs):
    quest._filter_cats(['x'], objs, ['missing'])


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('lib')
    app, _ = build(tmp, 'html')
    return app.env.domains['osint'].quest


FILTERS = [
    {}, {'cats': ['alpha']}, {'orgs': ['acme']}, {'countries': ['FR']},
    {'cats': ['alpha'], 'orgs': ['org.acme'], 'countries': ['FR']},
]


@pytest.mark.parametrize('kind', ['graph', 'report', 'csv'])
@pytest.mark.parametrize('wanted, expected', [
    (['FR'], ['both', 'fr']),
    (['BE'], ['both']),
    ('FR,BE', ['both', 'fr']),
    (['DE'], []),
    (None, ['both', 'fr', 'none']),
])
def test_related_getters_filter_by_country(quest, kind, wanted, expected):
    add = getattr(quest, f'add_{kind}')
    add('fr', 'F', countries='FR')
    add('both', 'B', countries='BE,FR')
    add('none', 'N')
    result = getattr(quest, f'get_{kind}s')(countries=wanted)
    assert sorted(result) == [f'{kind}.{name}' for name in expected]


@pytest.mark.parametrize('filters', FILTERS)
@pytest.mark.parametrize('method', [
    'get_countries', 'get_cities', 'get_orgs', 'get_idents', 'get_events',
    'get_sources', 'get_relations', 'get_links', 'get_quotes', 'get_graphs',
    'get_reports', 'get_csvs',
])
def test_getters_return_known_keys(built, method, filters):
    import inspect
    func = getattr(built, method)
    kwargs = {k: v for k, v in filters.items()
              if k in inspect.signature(func).parameters}
    store = getattr(built, method[4:])
    assert set(func(**kwargs)) <= set(store)


@pytest.mark.parametrize('sort', ['relevance', 'oldest', 'newest'])
def test_search(built, sort):
    result = built.search(sort=sort)
    assert result['total'] >= len(result['results']) > 0
    assert result['sort'] == sort


def test_search_reads_text_cache(built, tmp_path, monkeypatch):
    monkeypatch.setattr(built.sphinx_env.config, 'osint_text_cache',
                        str(tmp_path), raising=False)
    monkeypatch.setattr(built.sphinx_env.config, 'osint_text_store',
                        str(tmp_path / 'store'), raising=False)
    (tmp_path / 'acme.json').write_text(json.dumps({'text': 'trouvé'}))
    result = built.search(cats='alpha', countries='FR', types='orgs', load_json=True)
    assert result['query'] == 'Types:orgs&Cats:alpha&Countries:FR'
    assert json.loads(result['results'][0]['data']) == [{'text': 'trouvé'}]
    assert result['results'][0]['url'] == ['https://example.org/acme']


def test_build_full_list_permutes_labels(quest):
    quest.add_ident('a', 'Jean Dupont', altlabels='JD | Jeannot D')
    names = quest.build_full_list()
    assert {'jean dupont', 'dupont jean', 'jd', 'd jeannot'} <= set(names)


@pytest.mark.xfail(strict=True, raises=ValueError,
                   reason='merge_quest plante : tout build parallèle échoue')
def test_merge_quest(quest):
    other = osint.OSIntQuest()
    other.add_org('o', 'O')
    quest.merge_quest('d', other)
    assert 'org.o' in quest.orgs


def test_clean_docname(quest):
    quest.add_org('o', 'O')
    quest.clean_docname(quest.orgs['org.o'].docname)
    assert not quest.orgs


@pytest.mark.parametrize('types', [None, 'events', 'idents'])
def test_graph_types(built, types, monkeypatch):
    graph = built.graphs['graph.g1']
    monkeypatch.setattr(graph, 'types', types)
    dot = graph.graph()
    assert dot.startswith('digraph graph_g1 {')
    assert dot.rstrip().endswith('}')


def test_report_export(built):
    result = built.reports['report.r1'].report()
    assert len(result) == 9


def test_csv_export(built):
    files = built.csvs['csv.c1'].export()
    assert len(files) == 9
    with open(files[-1], newline='') as handle:
        rows = list(csv.reader(handle))
    assert rows[0][:2] == ['name', 'label']
    assert len(rows) > 1
