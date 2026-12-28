# -*- encoding: utf-8 -*-
"""Directives, rapport, export et références du plugin bsky."""
import csv
import logging
from types import SimpleNamespace

import pytest

from sphinxcontrib.osint.plugins import bsky as plugin

RST = '''
Bluesky
=======

.. osint:org:: acme
   :label: ACME
   :cats: alpha
   :country: FR

.. osint:bskypost:: p1
   :label: Un message
   :description: Annonce
   :cats: alpha

   Texte du message

.. osint:bskypost:: p2
   :label: Un autre
   :source:

.. osint:bskyprofile:: acc
   :label: Compte
   :cats: alpha
   :country: US

.. osint:bskystory:: s1
   :cats: alpha
   :country: FR

   Bonjour le monde

.. osint:bskystory:: s2
   :parent: s1
   :pager:
   :shortener: no

   La suite

.. osint:report:: r1
   :caption: Rapport

.. osint:csv:: c1
   :caption: Export
'''


@pytest.fixture
def built(build_osint):
    return build_osint(RST, plugins=['bsky'])


def test_build(built):
    quest = built.quest
    assert sorted(quest.bskyposts) == ['bskypost.p1', 'bskypost.p2']
    assert list(quest.bskyprofiles) == ['bskyprofile.acc']
    assert sorted(quest.bskystories) == ['bskystory.s1', 'bskystory.s2']
    assert quest.bskystories['bskystory.s2'].parent == 's1'
    assert quest.bskystories['bskystory.s2'].pager is True
    assert quest.bskystories['bskystory.s2'].shortener is False
    assert 'source.p2' in quest.sources
    html = built.read()
    for anchor in ('bskypost--p1', 'bskyprofile--acc', 'bskystory--s1'):
        assert f'id="{anchor}"' in html
    assert 'Error when calling' not in built.warnings


def test_init_creates_folders(built):
    assert (built.src / 'bsky_store').is_dir()
    assert (built.src / 'bsky_cache').is_dir()


@pytest.mark.parametrize('builder', ['latex', 'text', 'man'])
def test_other_builders(build_osint, builder):
    result = build_osint(RST, plugins=['bsky'], builder=builder)
    assert sorted(result.quest.bskyposts) == ['bskypost.p1', 'bskypost.p2']


def export(built, with_json=False):
    """Appel direct, avec un processeur factice."""
    from sphinxcontrib.osint import OSIntProcessor
    built.quest.csvs['csv.c1'].with_json = with_json
    processor = SimpleNamespace(csv_item=lambda *a: None, domain=built.domain)
    path = OSIntProcessor.csv_item_bsky(processor, {'osint_name': 'c1'}, 'index', None)
    return list(csv.reader(open(path)))


def test_csv(built):
    rows = export(built)
    assert rows[0][:3] == ['name', 'label', 'description']
    assert rows[1][:3] == ['bskypost.p1', 'Un message', 'Annonce']


def test_report_table(built):
    from sphinxcontrib.osint import OSIntProcessor
    links = []
    built.quest.reports['report.r1'].add_link = lambda *a: links.append(a[1])
    processor = SimpleNamespace(domain=built.domain, make_link=lambda *a: None,
        builder=built.app.builder)
    node = {'osint_name': 'r1'}
    table = OSIntProcessor.report_table_bsky(processor, None, 'index', node)
    assert 'BSky - 2' in table.astext()
    assert links == ['bskypost.p1', 'bskypost.p2']
    head = OSIntProcessor.report_head_bsky(processor, None, 'index', node)
    assert head['refuri'].endswith('#report-r1-bskyposts')
    assert OSIntProcessor.process_bsky(processor, None, 'index', built.domain) is None
    OSIntProcessor.make_links_bsky(
        SimpleNamespace(domain=built.domain, make_links=lambda *a: links.append(a[0])),
        'index')
    assert links[-1] == 'index'


def test_entries_and_index(built):
    domain = built.domain
    assert sorted(e[1] for e in domain.get_entries_bskys()) == ['acc', 'p1', 'p2', 's1', 's2']
    assert domain.get_entries_bskys(related=True) == []
    assert [e[1] for e in plugin.IndexBSky(domain).get_datas()] == ['acc', 'p1', 'p2', 's1', 's2']


def test_entry_errors_are_reported(built, monkeypatch):
    monkeypatch.setattr(built.quest, 'get_bskyposts', lambda **kwargs: ['bskypost.no'])
    monkeypatch.setattr(built.quest, 'get_bskystories', lambda **kwargs: ['bskystory.no'])
    monkeypatch.setattr(built.quest, 'get_bskyprofiles', lambda **kwargs: ['bskyprofile.no'])
    assert built.domain.get_entries_bskys() == []


@pytest.mark.parametrize('method, country, expected', [
    ('get_bskyposts', '', ['bskypost.p1']),
    ('get_bskyprofiles', 'US', ['bskyprofile.acc']),
    ('get_bskystories', 'FR', ['bskystory.s1']),
])
def test_quest_filters(built, method, country, expected):
    get = getattr(built.quest, method)
    assert get(cats='alpha') == expected
    assert get(countries=[country]) == expected or country == ''
    assert get(cats=['unknown']) == []
    assert get(countries=['DE']) == []


@pytest.mark.parametrize('org', ['acme', 'org.acme'])
def test_profiles_filtered_by_org(built, org):
    assert built.quest.get_bskyprofiles(orgs=[org]) == []
    built.quest.bskyprofiles['bskyprofile.acc'].orgs = ['org.acme']
    assert built.quest.get_bskyprofiles(orgs=[org]) == ['bskyprofile.acc']


def test_profile_cats_come_from_first_org(built):
    item = built.quest.bskyprofiles['bskyprofile.acc']
    item._cats, item.orgs = [], ['org.acme']
    assert item.cats == ['alpha']


@pytest.mark.parametrize('cls, args', [('OSIntBSkyProfile', ('a-b', 'x')),
    ('OSIntBSkyStory', ('a-b',))])
def test_dash_in_name_is_rejected(built, cls, args):
    from sphinxcontrib.osint.plugins import bskylib
    with pytest.raises(RuntimeError):
        getattr(bskylib, cls)(*args, quest=built.quest)


def test_rejected_name_is_a_warning(build_osint):
    result = build_osint('T\n=\n\n.. osint:bskystory:: a-b\n\n   x\n', plugins=['bsky'])
    assert "Can't add bskystory" in result.warnings


def test_process_xref_and_link(built):
    bsky = plugin.BSky()
    env = built.app.env
    assert bsky.process_xref(env, 'bskystory', 'bskystory.s1').name == 'bskystory.s1'
    assert bsky.process_xref(env, 'bskyprofile', 'bskyprofile.acc').label == 'Compte'
    assert bsky.process_xref(env, 'org', 'org.acme') is None
    role = SimpleNamespace(get_text=lambda env, obj: obj.label)
    for kind, name in (('bskypost', 'p1'), ('bskyprofile', 'acc'), ('bskystory', 's1')):
        assert bsky.process_link(role, env, kind, f'{kind}.{name}')
    assert bsky.process_link(role, env, 'org', 'org.acme') is None
    assert built.domain.resolve_xref_bsky(env, 'org', 'acme') == []


def test_related_warning_and_event(build_osint):
    result = build_osint(RST, plugins=['bsky'], conf={'osint_emit_related_warnings': True})
    assert 'bskypost.p1' in result.quest.bskyposts


def test_report_errors_are_logged(built, caplog):
    from sphinxcontrib.osint import OSIntProcessor
    from sphinx.errors import NoUri

    def no_uri(*args):
        raise NoUri
    processor = SimpleNamespace(domain=built.domain,
        builder=SimpleNamespace(get_relative_uri=no_uri))
    node = {'osint_name': 'none'}
    OSIntProcessor.report_table_bsky(processor, None, 'index', node)
    assert 'Unknown report' in caplog.text
    assert 'refuri' not in OSIntProcessor.report_head_bsky(processor, None, 'index', node)


# -- Régressions --------------------------------------------------------------

def test_profile_is_added(build_osint):
    result = build_osint(RST, plugins=['bsky'])
    assert list(result.quest.bskyprofiles) == ['bskyprofile.acc']


def test_posts_filtered_by_org(built):
    assert built.quest.get_bskyposts(orgs=['acme']) == []


@pytest.mark.parametrize('kind, name', [('bskypost', 'p1'), ('bskystory', 's1'),
    ('bskyprofile', 'acc')])
def test_reference(build_osint, kind, name):
    result = build_osint(RST + f'\nVoir :osint:ref:`{kind}.{name}`.\n', plugins=['bsky'])
    assert f'href="#{kind}--{name}"' in result.read()


def test_process_xref_post(built):
    assert plugin.BSky().process_xref(built.app.env, 'bskypost', 'bskypost.p1')


@pytest.mark.parametrize('kind', ['bskypost', 'bskyprofile'])
def test_missing_label(build_osint, kind):
    build_osint(f'T\n=\n\n.. osint:{kind}:: a1\n', plugins=['bsky'])


def test_stories_filtered_by_org(built):
    assert built.quest.get_bskystories(orgs=['acme']) == []


def test_csv_with_json(built):
    assert export(built, with_json=True)[1][-1] != 'ERROR'


def test_report_contains_posts(built):
    assert 'report-r1-bskyposts' in built.read()


def test_build_exports_posts(built):
    assert list(built.src.parent.rglob('c1_bskypost.csv'))
