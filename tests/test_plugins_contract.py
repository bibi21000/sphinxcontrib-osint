# -*- encoding: utf-8 -*-
"""Validation du contrat de tous les plugins déclarés (points d'entrée)."""
from __future__ import annotations

from importlib import metadata

import pytest

from sphinxcontrib.osint.plugins import (
    Plugin, PluginDirective, PluginSource, SphinxDirective, collect_plugins)

GROUP = 'sphinxcontrib.osint.plugin'
ENTRY_POINTS = sorted(metadata.entry_points(group=GROUP), key=lambda ep: ep.name)
#: catégorie -> classe de base attendue
CATEGORIES = {'directive': PluginDirective, 'source': PluginSource, 'flask': Plugin}


def test_plugins_are_declared():
    assert {'carto', 'timeline'} <= {ep.name for ep in ENTRY_POINTS}


def test_collect_plugins_sorts_by_category_and_order():
    plugins = collect_plugins()
    assert set(plugins) <= set(CATEGORIES)
    for items in plugins.values():
        assert [p.order for p in items] == sorted(p.order for p in items)
    names = [p.name for items in plugins.values() for p in items]
    assert sorted(names) == [ep.name for ep in ENTRY_POINTS]


@pytest.fixture(params=ENTRY_POINTS, ids=lambda ep: ep.name)
def plugin(request):
    cls = request.param.load()
    return request.param.name, cls


def test_class_contract(plugin):
    name, cls = plugin
    assert issubclass(cls, Plugin)
    assert cls.name == name
    assert isinstance(cls.order, int)
    assert issubclass(cls, CATEGORIES[cls.category])


def test_config_values(plugin):
    _, cls = plugin
    names = []
    for value in cls.config_values():
        assert len(value) == 3
        assert value[0].startswith('osint_')
        names.append(value[0])
    assert len(names) == len(set(names))
    for value in cls.needed_config_values():
        assert value[0].startswith('osint_')


def test_directive_contract(plugin):
    _, cls = plugin
    if cls.category != 'directive':
        pytest.skip('pas un plugin de type directive')
    directives = cls.Directives()
    for directive in directives:
        assert issubclass(directive, SphinxDirective)
        assert directive.name != 'generic'
    assert len({d.name for d in directives}) == len(directives)
    assert isinstance(cls.related(), list)
    assert isinstance(cls.Indexes(), list)


@pytest.mark.parametrize('name, store', [('carto', 'cartos'), ('timeline', 'timelines')])
def test_enabled_plugin_extends_osint(build_osint, offline_carto, name, store):
    import sphinxcontrib.osint as osint

    result = build_osint(plugins=[name])
    assert name in osint.OSIntDomain.directives
    assert hasattr(osint.OSIntProcessor, f'process_{name}')
    for method in (f'add_{name}', f'get_entries_{store}', f'resolve_xref_{name}',
                   f'process_doc_{name}'):
        assert callable(getattr(result.domain, method))
    assert callable(getattr(result.quest, f'get_{store}'))
    assert result.app.events.events.keys() >= {f'{name}-defined'}


def test_disabled_plugin_is_not_loaded(build_osint):
    import sphinxcontrib.osint as osint

    result = build_osint('T\n=\n')
    loaded = [p.name for items in osint.osint_plugins.values() for p in items]
    assert loaded == []
    assert 'carto-defined' not in result.app.events.events
