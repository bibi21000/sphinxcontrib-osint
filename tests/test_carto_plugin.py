# -*- encoding: utf-8 -*-
"""Tests du plugin carto, sans réseau (cf. plugin_fixtures)."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from docutils import nodes
from sphinx.util import texescape

from plugin_fixtures import jpeg_size
from sphinxcontrib.osint.plugins import carto as carto_mod
from sphinxcontrib.osint.plugins.carto import OSIntCarto

pytest.importorskip('cartopy')


@pytest.fixture
def built(build_osint, offline_carto):
    return build_osint(plugins=['carto'])


@pytest.fixture
def make_carto(built, tmp_path, offline_carto, plot_spy):
    """Crée une carto dans la quest et la dessine ; renvoie (carto, fichier)."""
    offline_carto.calls.clear()
    out = tmp_path / 'graphs'
    out.mkdir()

    def _make(name='c', draw=True, **kwargs):
        built.quest.add_carto(name, name, **kwargs)
        carto = built.quest.cartos[f'carto.{name}']
        if not draw:
            return carto, None
        return carto, out / carto.graph(str(out))
    return _make


def points(spy):
    """(longitude, latitude, couleur, taille) des marqueurs dessinés."""
    return [(a[0], a[1], k['color'], round(k['markersize'] ** 2, 2))
            for a, k in spy.plots if 'markersize' in k]


# --- Build complet ------------------------------------------------------------

def test_build(built):
    html = built.read()
    assert set(built.quest.cartos) == {'carto.monde', 'carto.personnes'}
    assert 'id="carto--monde"' in html
    assert 'Carte des pays' in html
    assert 'Répartition des personnes' in html
    assert len(built.images('carto')) == 2
    assert "Can't create carto" not in built.warnings


def test_geocache_is_written(built):
    cache = json.loads((built.src / 'carto_cache' / 'geolocator.json').read_text('utf-8'))
    assert cache['FR'] == {'longitude': 2.4, 'latitude': 46.6}
    assert set(cache) == {'FR', 'DE'}


def test_entries_and_xref(built):
    domain = built.domain
    assert [e[1] for e in domain.get_entries_cartos()] == ['monde', 'personnes']
    assert domain.resolve_xref_carto(built.app.env, 'carto', 'monde') == [('index', 'carto--monde')]
    assert domain.resolve_xref_carto(built.app.env, 'graph', 'monde') == []
    node = domain.resolve_xref(built.app.env, 'index', built.app.builder, 'ref',
        'carto.monde', nodes.inline(), nodes.Text('x'))
    assert node['refid'] == 'carto--monde'


def test_process_xref(built):
    plugin = carto_mod.Carto()
    assert plugin.process_xref(built.app.env, 'carto', 'carto.monde').label == 'monde'
    assert plugin.process_xref(built.app.env, 'org', 'org.acme') is None


def test_index(built):
    index = carto_mod.IndexCarto(built.domain)
    assert [e[1] for e in index.get_datas()] == ['monde', 'personnes']


def test_env_updated_lists_carto_docs(built):
    from sphinxcontrib.osint import OSIntEnvUpdated
    assert 'index' in OSIntEnvUpdated(built.app, built.app.env)


def test_events_and_related_warnings(build_osint, offline_carto):
    result = build_osint(plugins=['carto'], run=False,
        conf={'osint_emit_related_warnings': True})
    result.build()
    assert 'entry found: monde' in result.warnings


@pytest.mark.parametrize('builder', ['text', 'latex'])
def test_other_builders(build_osint, offline_carto, builder):
    result = build_osint(plugins=['carto'], builder=builder)
    assert "Error when calling process_carto" not in result.warnings


def test_parallel_build(build_osint, offline_carto):
    docs = {f'd{i}.rst': f'D{i}\n==\n\n.. osint:carto:: c{i}\n   :data-countries: FR\n'
            for i in range(6)}
    rst = 'T\n=\n\n.. toctree::\n\n' + ''.join(f'   d{i}\n' for i in range(6))
    result = build_osint(rst, plugins=['carto'], files=docs, parallel=3)
    assert {f'carto.c{i}' for i in range(6)} <= set(result.quest.cartos)


def test_carto_that_cannot_be_drawn_warns(build_osint, offline_carto):
    result = build_osint('T\n=\n\n.. osint:carto:: vide\n   :data-countries: ZZ\n',
        plugins=['carto'])
    assert "Can't create carto vide" in result.warnings
    assert result.images('carto') == []


def test_entry_error_is_reported(built, monkeypatch):
    monkeypatch.setattr(built.quest, 'get_cartos', lambda **kwargs: ['carto.absente'])
    assert built.domain.get_entries_cartos() == []


# --- Directive ----------------------------------------------------------------

def run_directive(options):
    directive = SimpleNamespace(options=options, arguments=['c'],
        env=SimpleNamespace(docname='doc'))
    return carto_mod.DirectiveCarto.run(directive)[0]


def test_directive_defaults():
    node = run_directive({})
    assert (node['osint_name'], node['docname']) == ('c', 'doc')
    assert node['borders'] is True and node['with_table'] is True


def test_directive_options_are_renamed():
    node = run_directive({'borders': 'no', 'with-table': 'no', 'data-object': 'idents',
        'data-coordinates': 'a:1:2', 'data-countries': 'FR', 'marker-min-size': 5,
        'marker-max-size': 50, 'marker-color': 'green'})
    assert node['borders'] is False and node['with_table'] is False
    assert (node['data_object'], node['data_coordinates'], node['data_countries']) == (
        'idents', 'a:1:2', 'FR')
    assert (node['marker_min_size'], node['marker_max_size'], node['marker_color']) == (
        5, 50, 'green')


# --- Données ------------------------------------------------------------------

@pytest.mark.parametrize('data, color, size', [
    ('fr', 'red', 10), ('FR:30', 'red', 10), ('FR:green', 'green', 10),
    ('FR:30:blue', 'blue', 10)])
def test_data_countries(make_carto, plot_spy, data, color, size):
    make_carto(data_countries=data)
    assert points(plot_spy) == [(2.4, 46.6, color, size)]


def test_marker_size_follows_values(make_carto, plot_spy):
    make_carto(data_countries='FR:100, DE:50, ES:0', marker_min_size=10, marker_max_size=110)
    assert [p[3] for p in points(plot_spy)] == [110, 60, 10]


@pytest.mark.parametrize('data, expected', [
    ('lyon:45.7:4.8', (4.8, 45.7, 'red', 10)),
    ('lyon:45.7:4.8:3', (4.8, 45.7, 'red', 10)),
    ('lyon:45.7:4.8:green', (4.8, 45.7, 'green', 10)),
    ('lyon:45.7:4.8:3:blue', (4.8, 45.7, 'blue', 10)),
    ('court:1, lyon:45.7:4.8', (4.8, 45.7, 'red', 10)),
    ('long:1:2:3:red:x, lyon:45.7:4.8', (4.8, 45.7, 'red', 10))])
def test_data_coordinates(make_carto, plot_spy, offline_carto, data, expected):
    make_carto(data_coordinates=data)
    assert points(plot_spy) == [expected]
    assert offline_carto.calls == []


def test_data_object_counts_by_country(make_carto, plot_spy):
    make_carto(data_object='idents', cats='alpha,beta', marker_min_size=10, marker_max_size=20)
    # FR : alice et bob ; DE : carol
    assert sorted((p[0], p[3]) for p in points(plot_spy)) == [(2.4, 20), (10.4, 10)]


def test_no_data_raises(built):
    with pytest.raises(RuntimeError, match="Can't find data"):
        OSIntCarto('x', 'x', quest=built.quest)


# --- Géocodage ----------------------------------------------------------------

def test_geocache_avoids_requests(make_carto, offline_carto):
    make_carto('a', data_countries='FR')
    assert offline_carto.calls == []  # déjà en cache après le build


def test_unknown_and_missing_countries_are_skipped(make_carto, offline_carto, plot_spy):
    offline_carto.places.pop('Kingdom of Spain')
    make_carto(data_countries='FR, ES, ZZ')
    assert offline_carto.calls == ['Kingdom of Spain']
    assert len(points(plot_spy)) == 1


def test_country_without_official_name(make_carto, offline_carto, plot_spy):
    # le Japon n'a pas d'official_name dans toutes les versions de pycountry
    offline_carto.places['Japan'] = (36.2, 138.2)
    make_carto(data_countries='JP')
    assert points(plot_spy)[0][:2] == (138.2, 36.2)


@pytest.mark.parametrize('names, found', [
    (['common_name'], 'Commun'), (['name'], 'Nom'), ([], 'Nom')])
def test_country_name_fallbacks(make_carto, offline_carto, monkeypatch, names, found):
    country = SimpleNamespace(name='Nom', **({'common_name': 'Commun'} if 'common_name' in names else {}))
    monkeypatch.setattr(OSIntCarto, '_imp_pycountry',
        SimpleNamespace(countries=SimpleNamespace(get=lambda alpha_2: country)))
    offline_carto.places[found] = (1.0, 2.0)
    make_carto(data_countries='XX')
    assert offline_carto.calls == [found]


def test_geocoder_error_is_logged(make_carto, offline_carto, plot_spy):
    offline_carto.places['Kingdom of Spain'] = TimeoutError('lent')
    make_carto(data_countries='ES, FR')
    assert len(points(plot_spy)) == 1


def test_no_coordinates_at_all(make_carto):
    with pytest.raises(ValueError, match='No coordinates'):
        make_carto(data_countries='ZZ')


# --- Rendu --------------------------------------------------------------------

def test_image_is_cached(make_carto, plot_spy):
    carto, path = make_carto(data_countries='FR')
    jpeg_size(path)
    drawn = len(plot_spy.plots)
    assert carto.graph(str(path.parent)) == path.name == carto.filepath
    assert len(plot_spy.plots) == drawn


def test_width_sets_image_size(make_carto):
    _, small = make_carto('a', data_countries='FR', width=300, height=150, dpi=100)
    _, large = make_carto('b', data_countries='FR', width=900, height=450, dpi=100)
    assert jpeg_size(small)[0] < jpeg_size(large)[0]


@pytest.mark.parametrize('region, extent', [
    ('europe', OSIntCarto.regions['europe']), ('africa', OSIntCarto.regions['africa'])])
def test_named_region(make_carto, plot_spy, region, extent):
    make_carto(data_countries='FR', region=region)
    assert plot_spy.extents[0][0][0] == extent


def test_bad_region(make_carto):
    with pytest.raises(ValueError):
        make_carto(data_countries='FR', region='1,2')


def test_custom_region(make_carto, plot_spy):
    _, path = make_carto(data_countries='FR', region='-10,20,35,60')
    assert len(plot_spy.extents) == 1
    jpeg_size(path)


@pytest.mark.parametrize('projection', ['PlateCarree', 'NorthPolarStereo', 'SouthPolarStereo'])
def test_projections(make_carto, projection):
    _, path = make_carto(data_countries='FR', projection=projection, width=300, height=300, dpi=100)
    jpeg_size(path)


# --- Filtres de la quest ------------------------------------------------------

def test_get_cartos_filters(built):
    quest = built.quest
    quest.add_carto('f', 'f', data_countries='FR', orgs='acme', cats='alpha')
    assert quest.get_cartos(orgs=['acme']) == ['carto.f']
    assert quest.get_cartos(orgs=['org.acme']) == ['carto.f']
    assert quest.get_cartos(cats='alpha') == ['carto.f']
    assert quest.get_cartos(cats=['beta']) == []


def test_cartos_store_is_created_lazily(built):
    built.quest._cartos = None
    assert built.quest.cartos == {}


# --- LaTeX --------------------------------------------------------------------

def test_html_visitors_use_admonition():
    translator = MagicMock()
    carto_mod.visit_carto_node(translator, 'node')
    carto_mod.depart_carto_node(translator, 'node')
    translator.visit_admonition.assert_called_once_with('node')
    translator.depart_admonition.assert_called_once_with('node')


@pytest.mark.parametrize('table', [None, SimpleNamespace(has_problematic=False)])
def test_latex_visitors(table):
    translator = SimpleNamespace(body=[], no_latex_floats=0, table=table,
        hypertarget_to=lambda node: '', config=SimpleNamespace(latex_engine='pdflatex'))
    texescape.init()  # fait par Sphinx dans un vrai build
    node = carto_mod.carto_node()
    node += nodes.title('', 'A_B')
    carto_mod.latex_visit_carto_node(translator, node)
    carto_mod.latex_depart_carto_node(translator, node)
    assert ''.join(translator.body) == '\n\\begin{osintcarto}{A\\_B:}\\end{osintcarto}\n'
    assert translator.no_latex_floats == 0 and len(node) == 0
    assert table is None or table.has_problematic


# --- Non-régression -----------------------------------------------------------

def test_get_cartos_by_country(built):
    built.quest.add_carto('f', 'f', data_countries='FR', countries='FR')
    assert built.quest.get_cartos(countries=['FR']) == ['carto.f']


def test_region_changes_image_name(make_carto):
    _, world = make_carto('a', data_countries='FR')
    _, europe = make_carto('b', data_countries='FR', region='europe')
    assert world.name != europe.name


def test_malformed_country(make_carto, plot_spy):
    make_carto(data_countries='FR:1:red:trop, DE')
    assert [p[:2] for p in points(plot_spy)] == [(10.4, 51.1)]


def test_geocache_from_other_directory(build_osint, offline_carto):
    result = build_osint(plugins=['carto'], chdir=False)
    assert (result.src / 'carto_cache' / 'geolocator.json').is_file()


def test_related_warning_names_carto(build_osint, offline_carto):
    result = build_osint(plugins=['carto'], conf={'osint_emit_related_warnings': True})
    assert 'CARTO entry found' in result.warnings


def test_removed_carto_is_forgotten(built):
    built.write('index.rst', 'T\n=\n')
    built.build(freshenv=False)
    assert built.quest.cartos == {}


def test_carto_on_clean_build(build_osint, offline_carto):
    result = build_osint(plugins=['carto'])
    assert len(result.images('carto')) == 2


def test_carto_without_data_warns(build_osint, offline_carto):
    result = build_osint('T\n=\n\n.. osint:carto:: nodata\n', plugins=['carto'])
    assert "Can't add carto nodata" in result.warnings


def test_get_cartos_by_other_country(built):
    built.quest.add_carto('f', 'f', data_countries='FR', countries='FR,DE')
    assert built.quest.get_cartos(countries=['DE']) == ['carto.f']
    assert built.quest.get_cartos(countries=['ES']) == []


def test_plugin_error_does_not_stop_build(build_osint, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError('boom')
    result = build_osint(plugins=['carto'], run=False)
    from sphinxcontrib.osint.plugins.carto import Carto
    original = Carto.extend_processor.__func__

    def extend(cls, processor):
        original(cls, processor)
        processor.process_carto = fail
    monkeypatch.setattr(Carto, 'extend_processor', classmethod(extend))
    result.build()
    assert 'Error when calling process_carto' in result.warnings
