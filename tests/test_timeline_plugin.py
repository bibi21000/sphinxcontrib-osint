# -*- encoding: utf-8 -*-
"""Tests du plugin timeline (cf. plugin_fixtures)."""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from docutils import nodes
from sphinx.util import texescape

from plugin_fixtures import jpeg_size
from sphinxcontrib.osint.plugins import timeline as timeline_mod

pytest.importorskip('matplotlib')


@pytest.fixture
def built(build_osint):
    return build_osint(plugins=['timeline'])


@pytest.fixture
def draw(built, tmp_path, plot_spy):
    """Crée une timeline dans la quest et la dessine."""
    out = tmp_path / 'graphs'
    out.mkdir()
    plot_spy.plots.clear()
    plot_spy.texts.clear()

    def _draw(name='t', **kwargs):
        built.quest.add_timeline(name, name, **kwargs)
        timeline = built.quest.timelines[f'timeline.{name}']
        return timeline, out / timeline.graph(str(out))
    return _draw


def labels(spy):
    return [a[2] for a, _ in spy.texts if len(a) > 2]


# --- Build complet ------------------------------------------------------------

def test_build(built):
    html = built.read()
    assert 'id="timeline--chrono"' in html
    assert 'Chronologie' in html and 'Les évènements' in html
    image, = built.images('timeline')
    jpeg_size(image)
    assert "Can't create timeline" not in built.warnings


def test_entries_and_xref(built):
    domain = built.domain
    assert [e[1] for e in domain.get_entries_timelines()] == ['chrono']
    assert domain.resolve_xref_timeline(built.app.env, 'timeline', 'chrono') == [
        ('index', 'timeline--chrono')]
    assert domain.resolve_xref_timeline(built.app.env, 'carto', 'chrono') == []
    node = domain.resolve_xref(built.app.env, 'index', built.app.builder, 'ref',
        'timeline.chrono', nodes.inline(), nodes.Text('x'))
    assert node['refid'] == 'timeline--chrono'


def test_process_xref_and_index(built):
    plugin = timeline_mod.Timeline()
    assert plugin.process_xref(built.app.env, 'timeline', 'timeline.chrono').label == 'chrono'
    assert plugin.process_xref(built.app.env, 'org', 'org.acme') is None
    assert [e[1] for e in timeline_mod.IndexTimeline(built.domain).get_datas()] == ['chrono']


def test_related_warnings(build_osint):
    result = build_osint(plugins=['timeline'], conf={'osint_emit_related_warnings': True})
    assert 'TIMELINE entry found: chrono' in result.warnings


@pytest.mark.parametrize('builder', ['text', 'latex'])
def test_other_builders(build_osint, builder):
    result = build_osint(plugins=['timeline'], builder=builder)
    assert "Error when calling process_timeline" not in result.warnings


def test_parallel_build(build_osint):
    docs = {f'd{i}.rst': f'D{i}\n==\n\n.. osint:timeline:: t{i}\n' for i in range(6)}
    rst = 'T\n=\n\n.. toctree::\n\n' + ''.join(f'   d{i}\n' for i in range(6))
    result = build_osint(rst, plugins=['timeline'], files=docs, parallel=3)
    assert {f'timeline.t{i}' for i in range(6)} <= set(result.quest.timelines)


def test_draw_error_warns(build_osint, monkeypatch):
    def fail(self, output_dir):
        raise OSError('disque plein')
    monkeypatch.setattr(timeline_mod.OSIntTimeline, 'graph', fail)
    result = build_osint(plugins=['timeline'])
    assert "Can't create timeline chrono" in result.warnings


def test_entry_error_is_reported(built, monkeypatch):
    monkeypatch.setattr(built.quest, 'get_timelines', lambda **kwargs: ['timeline.absente'])
    assert built.domain.get_entries_timelines() == []


# --- Directive ----------------------------------------------------------------

@pytest.mark.parametrize('options, expected', [
    ({}, True), ({'borders': 'yes', 'with-table': 'yes'}, True),
    ({'borders': 'no', 'with-table': 'no'}, False)])
def test_directive_options(options, expected):
    directive = SimpleNamespace(options=dict(options), arguments=['t'],
        env=SimpleNamespace(docname='doc'))
    node = timeline_mod.DirectiveTimeline.run(directive)[0]
    assert (node['osint_name'], node['docname']) == ('t', 'doc')
    assert node['borders'] is expected and node['with-table'] is expected


# --- Rendu --------------------------------------------------------------------

def test_events_are_plotted_in_date_order(draw, plot_spy):
    draw()
    assert plot_spy.plots[0][0][0] == [date(2024, 1, 1), date(2024, 3, 15)]
    assert labels(plot_spy) == ['Reunion', 'Signature']


def test_cats_filter_events(draw, plot_spy):
    draw(cats='beta')
    assert labels(plot_spy) == []


def test_style_options(draw, plot_spy):
    _, path = draw(color='#ff0000', marker='s', fontsize=7)
    kwargs = plot_spy.plots[0][1]
    assert (kwargs['color'], kwargs['marker']) == ('#ff0000', 's')
    assert plot_spy.texts[0][1]['fontsize'] == 7
    jpeg_size(path)


def test_image_is_cached(draw, plot_spy):
    timeline, path = draw()
    drawn = len(plot_spy.plots)
    assert timeline.graph(str(path.parent)) == path.name == timeline.filepath
    assert len(plot_spy.plots) == drawn


# --- Filtres de la quest ------------------------------------------------------

def test_get_timelines_filters(built):
    quest = built.quest
    quest.add_timeline('f', 'f', orgs='acme', cats='alpha')
    assert quest.get_timelines(orgs=['acme']) == ['timeline.f']
    assert quest.get_timelines(orgs=['org.acme']) == ['timeline.f']
    assert quest.get_timelines(cats='alpha') == ['timeline.f']
    assert quest.get_timelines(cats=['beta']) == []


def test_timelines_store_is_created_lazily(built):
    built.quest._timelines = None
    assert built.quest.timelines == {}


# --- HTML / LaTeX -------------------------------------------------------------

def test_html_visitors_use_admonition():
    translator = MagicMock()
    timeline_mod.visit_timeline_node(translator, 'node')
    timeline_mod.depart_timeline_node(translator, 'node')
    translator.visit_admonition.assert_called_once_with('node')
    translator.depart_admonition.assert_called_once_with('node')


@pytest.mark.parametrize('table', [None, SimpleNamespace(has_problematic=False)])
def test_latex_visitors(table):
    translator = SimpleNamespace(body=[], no_latex_floats=0, table=table,
        hypertarget_to=lambda node: '', config=SimpleNamespace(latex_engine='pdflatex'))
    texescape.init()  # fait par Sphinx dans un vrai build
    node = timeline_mod.timeline_node()
    node += nodes.title('', 'A_B')
    timeline_mod.latex_visit_timeline_node(translator, node)
    timeline_mod.latex_depart_timeline_node(translator, node)
    assert ''.join(translator.body) == '\n\\begin{osinttimeline}{A\\_B:}\\end{osinttimeline}\n'
    assert translator.no_latex_floats == 0 and len(node) == 0
    assert table is None or table.has_problematic


# --- Non-régression -----------------------------------------------------------

def test_get_timelines_by_country(built):
    built.quest.add_timeline('f', 'f', countries='FR')
    assert built.quest.get_timelines(countries=['FR']) == ['timeline.f']


def test_events_on_same_date(build_osint, tmp_path, plot_spy):
    rst = 'T\n=\n\n' + ''.join(
        f'.. osint:ident:: i{n}\n   :label: I{n}\n\n'
        f'.. osint:event:: e{n}\n   :label: E{n}\n   :begin: 2024-01-01\n'
        f'   :from: i{n}\n   :from-label: x\n\n' for n in (1, 2)
    ) + '.. osint:timeline:: t\n'
    build_osint(rst, plugins=['timeline'])
    assert sorted(labels(plot_spy)) == ['E1', 'E2']


def test_color_changes_image_name(draw):
    _, blue = draw('a')
    _, red = draw('b', color='#ff0000')
    assert blue.name != red.name


def test_removed_timeline_is_forgotten(built):
    built.write('index.rst', 'T\n=\n')
    built.build(freshenv=False)
    assert built.quest.timelines == {}


def test_add_error_message(built, caplog, monkeypatch):
    messages = []
    monkeypatch.setattr(timeline_mod.logger, 'warning',
        lambda msg, *args, **kwargs: messages.append((str(msg), args)))
    built.domain.add_timeline('a-b', 'x', {'osint_name': 'a-b', 'docname': 'index'}, {})
    msg, args = messages[0]
    assert msg.count('%s') == len(args)


def test_timeline_on_clean_build(build_osint):
    result = build_osint(plugins=['timeline'])
    assert len(result.images('timeline')) == 1


def test_timeline_that_cannot_be_added(build_osint):
    result = build_osint('T\n=\n\n.. osint:timeline:: a-b\n', plugins=['timeline'])
    assert "Can't add timeline a-b" in result.warnings
    assert result.quest.timelines == {}


def test_many_events_on_same_date_are_stacked(build_osint, plot_spy):
    rst = 'T\n=\n\n' + ''.join(
        f'.. osint:ident:: i{n}\n   :label: I{n}\n\n'
        f'.. osint:event:: e{n}\n   :label: E{n}\n   :begin: 2024-01-01\n'
        f'   :from: i{n}\n   :from-label: x\n\n' for n in range(5)
    ) + '.. osint:timeline:: t\n'
    build_osint(rst, plugins=['timeline'])
    assert labels(plot_spy) == ['E0', 'E1', 'E2', 'E3', 'E4']
    assert len({a[1] for a, _ in plot_spy.texts}) == 5
