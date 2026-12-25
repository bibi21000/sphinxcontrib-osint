# -*- encoding: utf-8 -*-
"""Builds Sphinx réels sur tests/roots/osint_full (toutes les directives)."""
import pickle
import shutil
from io import StringIO
from pathlib import Path

import pytest
from sphinx.application import Sphinx
from sphinx.util.docutils import docutils_namespace, patch_docutils

ROOT = Path(__file__).parent / 'roots' / 'osint_full'


def build(tmp, builder, rst=None, conf=None):
    src = tmp / 'src'
    shutil.copytree(ROOT, src)
    if rst is not None:
        (src / 'index.rst').write_text(rst, encoding='utf-8')
    warnings = StringIO()
    with patch_docutils(str(src)), docutils_namespace():
        app = Sphinx(src, src, tmp / 'out', tmp / 'doctrees', builder,
                     status=None, warning=warnings, freshenv=True,
                     confoverrides=conf or {})
        app.build()
    return app, warnings.getvalue()


@pytest.fixture(scope='module')
def html(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('html')
    app, warnings = build(tmp, 'html')
    quest = app.env.domains['osint'].quest
    return app, quest, (tmp / 'out' / 'index.html').read_text('utf-8'), warnings, tmp


def test_html_build_has_no_error(html):
    assert 'ERROR' not in html[3]


@pytest.mark.parametrize('store, key', [
    ('countries', 'country.FR'),
    ('cities', 'city.paris'),
    ('orgs', 'org.acme'),
    ('idents', 'ident.alice'),
    ('idents', 'ident.republique'),   # :ident: sur country
    ('idents', 'ident.mairie'),       # :ident: sur city
    ('sources', 'source.FR'),         # :source: sur country
    ('sources', 'source.paris'),
    ('sources', 'source.acme'),
    ('sources', 'source.alice'),
    ('sources', 'source.ev1'),
    ('relations', 'relation.ident.alice__connait__ident.bob'),   # :to:
    ('relations', 'relation.ident.alice__aide__ident.carol'),    # :from:
    ('relations', 'relation.ident.bob__emploie__ident.carol'),
    ('events', 'event.ev1'),
    ('links', 'link.ident.alice__participe__event.ev1'),         # :from: sur event
    ('links', 'link.ident.bob__present__event.ev1'),
    ('reports', 'report.r1'),
    ('graphs', 'graph.g1'),
    ('sourcelists', 'sourcelist.sl1'),
    ('eventlists', 'eventlist.el1'),
    ('identlists', 'identlist.il1'),
    ('csvs', 'csv.c1'),
])
def test_directive_registers_object(html, store, key):
    assert key in getattr(html[1], store)


@pytest.mark.parametrize('anchor', [
    'report--r1', 'report-r1-orgs', 'report-r1-idents', 'report-r1-sources',
    'report-r1-countries', 'report-r1-cities',
])
def test_report_tables_are_rendered(html, anchor):
    assert f'id="{anchor}"' in html[2]


def test_external_roles_link_to_first_source(html):
    assert 'href="https://example.org/alice"' in html[2]
    assert '>Texte</a>' in html[2]


def test_csv_files_are_written(html):
    assert list((html[4] / 'out').rglob('*.csv'))


def test_quest_is_pickled(html):
    with open(Path(html[0].doctreedir) / 'osint_quest.pickle', 'rb') as handle:
        assert 'org.acme' in pickle.load(handle).orgs


@pytest.mark.parametrize('method, expected', [
    ('get_entries_countries', 'FR'),
    ('get_entries_cities', 'paris'),
    ('get_entries_orgs', 'acme'),
    ('get_entries_idents', 'alice'),
    ('get_entries_sources', 's1'),
    ('get_entries_relations', 'bob__emploie__carol'),
    ('get_entries_events', 'ev1'),
    ('get_entries_links', 'bob__present__ev1'),
    ('get_entries_quotes', 'ev1__dit__ev1'),
    ('get_entries_reports', 'r1'),
    ('get_entries_graphs', 'g1'),
    ('get_entries_csvs', 'c1'),
    ('get_entries_sourcelists', 'sl1'),
    ('get_entries_eventlists', 'el1'),
    ('get_entries_identlists', 'il1'),
])
def test_domain_entries(html, method, expected):
    domain = html[0].env.domains['osint']
    assert expected in [entry[1] for entry in getattr(domain, method)()]


def test_indices_generate(html):
    domain = html[0].env.domains['osint']
    for index in domain.indices:
        content, collapse = index(domain).generate()
        assert isinstance(content, list) and isinstance(collapse, bool)


@pytest.mark.parametrize('target', [
    'country.FR', 'city.paris', 'org.acme', 'ident.alice', 'source.s1',
    'event.ev1',
    'graph.g1', 'csv.c1', 'report.r1', 'sourcelist.sl1',
])
def test_resolve_xref(html, target):
    from docutils import nodes
    app = html[0]
    node = app.env.domains['osint'].resolve_xref(
        app.env, 'index', app.builder, 'ref', target, nodes.inline(),
        nodes.Text('x'))
    assert node is not None


@pytest.mark.parametrize('target', [
    'relation.ident.bob__emploie__ident.carol',
    'link.ident.bob__present__event.ev1',
    'quote.event.ev1__dit__event.ev1',
])
def test_resolve_xref_between_entities(html, target):
    test_resolve_xref(html, target)


def test_text_build(tmp_path):
    _, warnings = build(tmp_path, 'text')
    assert 'ERROR' not in warnings
    assert 'Alice' in (tmp_path / 'out' / 'index.txt').read_text('utf-8')


def test_latex_build_without_report(tmp_path):
    rst = (ROOT / 'index.rst').read_text('utf-8')
    rst = rst.replace('.. osint:report:: r1\n   :caption: Rapport\n\n', '')
    build(tmp_path, 'latex', rst=rst)
    assert list((tmp_path / 'out').glob('*.tex'))


def test_latex_build_with_report(tmp_path):
    build(tmp_path, 'latex')


def test_optional_warnings(tmp_path):
    _, warnings = build(tmp_path, 'html', conf={
        'osint_emit_warnings': True,
        'osint_emit_related_warnings': True,
    })
    for kind in ('REPORT', 'GRAPH', 'CSV', 'SOURCELIST', 'EVENTLIST', 'IDENTLIST'):
        assert f'{kind} entry found' in warnings
    assert 'Env updated for docs' in warnings


def test_missing_labels_are_reported(tmp_path):
    rst = """T
=

.. osint:org:: nolabel

.. osint:source:: nolabel2

.. osint:event:: nolabel3
"""
    # sans :label:, le build s'interrompt sur une KeyError
    with pytest.raises(Exception, match='label'):
        build(tmp_path, 'html', rst=rst)


def test_parallel_build(tmp_path):
    """Lecture parallèle : les objets de tous les documents sont fusionnés."""
    src = tmp_path / 'src'
    src.mkdir()
    (src / 'conf.py').write_text((ROOT / 'conf.py').read_text('utf-8'), encoding='utf-8')
    names = [f'd{i}' for i in range(12)]
    (src / 'index.rst').write_text(
        'Titre\n=====\n\n.. toctree::\n\n' + ''.join(f'   {n}\n' for n in names),
        encoding='utf-8')
    for name in names:
        (src / f'{name}.rst').write_text(
            f'{name}\n====\n\n.. osint:country:: C{name}\n   :label: Pays {name}\n\n'
            f'.. osint:ident:: {name}\n   :label: Nom {name}\n   :cats: alpha\n',
            encoding='utf-8')
    warnings = StringIO()
    with patch_docutils(str(src)), docutils_namespace():
        app = Sphinx(src, src, tmp_path / 'out', tmp_path / 'doctrees', 'html',
                     status=None, warning=warnings, freshenv=True, parallel=4)
        app.build()
    quest = app.env.domains['osint'].quest
    assert {f'ident.{n}' for n in names} <= set(quest.idents)
    assert {f'country.C{n}' for n in names} <= set(quest.countries)
