# -*- encoding: utf-8 -*-
"""Tests du plugin whois, sans réseau (faux module whois)."""
from __future__ import annotations

import csv
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from docutils import nodes
from sphinx.util import texescape

from sphinxcontrib.osint import OSIntProcessor
from sphinxcontrib.osint.plugins import whois as whois_mod

RST = '''
Whois
=====

.. osint:org:: acme
   :label: ACME
   :cats: alpha
   :country: FR

.. osint:whois:: example.com
   :label: Exemple
   :description: Un domaine
   :orgs: acme
   :country: FR

.. osint:report:: r1
   :caption: Rapport

.. osint:csv:: c1
   :caption: Export

Voir :osint:ref:`whois.example.com`
'''

# un seul domaine, sans rapport ni csv
MINI = 'T\n=\n\n.. osint:whois:: example.com\n'


@pytest.fixture
def built(build_osint):
    return build_osint(RST, plugins=['whois'])


@pytest.fixture
def item(built, offline_whois):
    offline_whois.calls.clear()
    return built.quest.whoiss['whois.example.com']


def cache_file(built, store='whois_cache'):
    return built.src / store / 'example.com.json'


def record(built):
    return json.loads(cache_file(built).read_text('utf-8'))['whois']


def csv_file(built):
    path, = built.src.parent.rglob('c1_whois.csv')
    return path


def csv_rows(built, with_json):
    """Rejoue l'export CSV et renvoie ses lignes."""
    built.quest.csvs['csv.c1'].with_json = with_json
    processor = SimpleNamespace(csv_item=MagicMock(), domain=built.domain)
    path = OSIntProcessor.csv_item_whois(processor, {'osint_name': 'c1'}, 'index', None)
    processor.csv_item.assert_called_once()
    with open(path) as handle:
        return list(csv.reader(handle))


# --- Build complet ------------------------------------------------------------

def test_build(built, offline_whois):
    html = built.read()
    for text in ('Domain : EXAMPLE.COM', 'Registrar : Bureau SA',
                 'Creation date : 2000-01-02', 'Expiration date : 2030-01-02',
                 'Updated date : 2024-05-06'):
        assert text in html
    assert 'report-r1-whoiss' in html
    assert 'href="#whois--example.com"' in html
    assert 'Error when calling' not in built.warnings
    assert record(built)['registrar'] == 'Bureau SA'
    assert [name.endswith('example.com') for name in offline_whois.calls] == [True]


def test_init_creates_folders(built):
    assert (built.src / 'whois_store').is_dir()
    assert (built.src / 'whois_cache').is_dir()


def test_csv_of_build(built):
    rows = list(csv.reader(csv_file(built).open()))
    assert rows[0][-1] == 'json'
    assert rows[1][:3] == ['whois.example.com', 'Exemple', 'Un domaine']
    assert 'Bureau SA' in rows[1][-1]


def test_empty_answer(build_osint, offline_whois):
    offline_whois.default = {}
    result = build_osint(MINI, plugins=['whois'])
    assert 'Domain : ' not in result.read()
    assert 'Error when calling' not in result.warnings


def test_entries_and_index(built):
    domain = built.domain
    assert [e[1] for e in domain.get_entries_whoiss()] == ['example.com']
    assert domain.get_entries_whoiss(related=True) == []
    assert [e[1] for e in whois_mod.IndexWhois(domain).get_datas()] == ['example.com']


def test_entry_error_is_reported(built, monkeypatch):
    monkeypatch.setattr(built.quest, 'get_whoiss', lambda **kwargs: ['whois.absent'])
    assert built.domain.get_entries_whoiss() == []


def test_xref(built):
    domain, env = built.domain, built.app.env
    assert domain.resolve_xref_whois(env, 'whois', 'example.com') == [
        ('index', 'whois--example.com')]
    assert domain.resolve_xref_whois(env, 'org', 'example.com') == []
    plugin = whois_mod.Whois()
    assert plugin.process_xref(env, 'whois', 'whois.example.com').label == 'Exemple'
    assert plugin.process_xref(env, 'org', 'org.acme') is None


def test_related_warning_and_event(build_osint):
    result = build_osint(RST, plugins=['whois'],
        conf={'osint_emit_related_warnings': True})
    assert 'WHOIS entry found: example.com' in result.warnings
    assert 'whois-defined' in result.app.events.events


@pytest.mark.parametrize('builder', ['text', 'latex'])
def test_other_builders(build_osint, builder):
    result = build_osint(RST, plugins=['whois'], builder=builder)
    assert 'Error when calling' not in result.warnings


def test_parallel_build(build_osint):
    docs = {f'd{i}.rst': f'D{i}\n==\n\n.. osint:whois:: d{i}.com\n' for i in range(6)}
    rst = 'T\n=\n\n.. toctree::\n\n' + ''.join(f'   d{i}\n' for i in range(6))
    result = build_osint(rst, plugins=['whois'], files=docs, parallel=3)
    assert {f'whois.d{i}.com' for i in range(6)} <= set(result.quest.whoiss)


# --- Objet et filtres ---------------------------------------------------------

def test_cats_come_from_first_org(item):
    assert item.cats == ['alpha']


def test_get_whoiss_filters(built):
    quest = built.quest
    for kwargs in ({}, {'orgs': ['acme']}, {'orgs': ['org.acme']}, {'cats': 'alpha'},
                   {'countries': ['FR']}):
        assert quest.get_whoiss(**kwargs) == ['whois.example.com'], kwargs
    for kwargs in ({'orgs': ['autre']}, {'cats': ['beta']}, {'countries': ['DE']}):
        assert quest.get_whoiss(**kwargs) == [], kwargs


def test_store_is_created_lazily(built):
    built.quest._whoiss = None
    assert built.quest.whoiss == {}


# --- Interrogation et cache ---------------------------------------------------

def test_cache_avoids_requests(item, built, offline_whois):
    relative, full = item.analyse()
    assert offline_whois.calls == []
    assert full == str(cache_file(built)) and relative.endswith('example.com.json')


def test_store_is_used_without_cache(item, built, offline_whois):
    cache_file(built).unlink()
    cache_file(built, 'whois_store').write_text('{"whois": {}}', encoding='utf-8')
    assert item.analyse()[1] == str(cache_file(built, 'whois_store'))
    assert offline_whois.calls == [] and not cache_file(built).exists()


def test_query_error_is_not_cached(item, built, offline_whois):
    offline_whois.default = OSError('hors ligne')
    cache_file(built).unlink()
    item.analyse()
    assert not cache_file(built).exists()


def test_cached_failure_is_retried(item, built, offline_whois):
    cache_file(built).write_text('{"whois": null}', encoding='utf-8')
    item.analyse()
    assert record(built)['registrar'] == 'Bureau SA'


def test_unreadable_cache_is_kept(item, built, offline_whois):
    cache_file(built).write_text('pas du json', encoding='utf-8')
    item.analyse()
    assert offline_whois.calls == []


# --- CSV ----------------------------------------------------------------------

def test_csv_with_json(built):
    rows = csv_rows(built, True)
    assert rows[1][4:6] == ['alpha', 'FR'] and 'Bureau SA' in rows[1][-1]


def test_csv_with_unreadable_json(built, monkeypatch):
    def fail(self, timeout=30):
        raise OSError('boom')
    monkeypatch.setattr(whois_mod.OSIntWhois, 'analyse', fail)
    assert csv_rows(built, True)[1][-1] == 'ERROR'


def test_csv_without_json_has_no_json_column(built):
    assert len(csv_rows(built, False)[1]) == 6


def test_analyse_error_is_logged(build_osint, monkeypatch):
    def fail(self, timeout=30):
        raise OSError('boom')
    monkeypatch.setattr(whois_mod.OSIntWhois, 'analyse', fail)
    result = build_osint(MINI, plugins=['whois'])
    assert 'Error when calling process_whois' in result.warnings


# --- HTML / LaTeX -------------------------------------------------------------

def test_html_visitors():
    translator = MagicMock()
    whois_mod.visit_whois_node(translator, 'node')
    whois_mod.depart_whois_node(translator, 'node')
    translator.visit_admonition.assert_called_once_with('node')
    translator.depart_admonition.assert_called_once_with('node')


@pytest.mark.parametrize('table', [None, SimpleNamespace(has_problematic=False)])
def test_latex_visitors(table):
    translator = SimpleNamespace(body=[], no_latex_floats=0, table=table,
        hypertarget_to=lambda node: '', config=SimpleNamespace(latex_engine='pdflatex'))
    texescape.init()
    node = whois_mod.whois_node()
    node += nodes.title('', 'A_B')
    whois_mod.latex_visit_whois_node(translator, node)
    whois_mod.latex_depart_whois_node(translator, node)
    assert ''.join(translator.body) == '\n\\begin{osintwhois}{A\\_B:}\\end{osintwhois}\n'
    assert translator.no_latex_floats == 0 and len(node) == 0


# --- Non-régression -----------------------------------------------------------

def test_failed_query_does_not_break_page(build_osint, offline_whois):
    offline_whois.default = OSError('hors ligne')
    result = build_osint(MINI, plugins=['whois'])
    assert 'Error when calling process_whois' not in result.warnings


def test_record_without_updated_date(build_osint, offline_whois):
    del offline_whois.default['updated_date']
    result = build_osint(MINI, plugins=['whois'])
    assert 'Error when calling process_whois' not in result.warnings


def test_cache_from_other_directory(build_osint):
    result = build_osint(MINI, plugins=['whois'], chdir=False)
    assert cache_file(result).is_file()


def test_link_json(build_osint):
    result = build_osint(MINI + '   :link-json: yes\n', plugins=['whois'])
    assert 'href="whois_store/example.com.json"' in result.read()
    assert (result.out / 'whois_store' / 'example.com.json').is_file()


def test_link_json_no(build_osint):
    result = build_osint(MINI + '   :link-json: no\n', plugins=['whois'])
    assert 'Download json' not in result.read()


def test_csv_header_without_json(built):
    assert csv_rows(built, False)[0][:2] == ['name', 'label']


def test_rejected_domain(build_osint):
    result = build_osint(MINI + '   :label: a "b"\n', plugins=['whois'])
    assert 'Error when calling process_whois' not in result.warnings


def test_rejected_domain_message(build_osint):
    result = build_osint(MINI + '   :label: a "b"\n', plugins=['whois'])
    assert "Can't add whois" in result.warnings


def test_removed_domain_is_forgotten(built):
    built.write('index.rst', 'T\n=\n')
    built.build(freshenv=False)
    assert built.quest.whoiss == {}


def test_link_json_without_data(build_osint, offline_whois):
    offline_whois.default = OSError('hors ligne')
    result = build_osint(MINI + '   :link-json: yes\n', plugins=['whois'])
    assert 'Download json' not in result.read()
    assert 'Error when calling' not in result.warnings
