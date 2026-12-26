# -*- encoding: utf-8 -*-
"""Tests du plugin youtube, sans réseau (faux pytubefix et xapian)."""
from __future__ import annotations

import csv
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from docutils import nodes
from sphinx.util import texescape

from plugin_fixtures import FakeVideo
from sphinxcontrib.osint.plugins import youtube as youtube_mod
from sphinxcontrib.osint.plugins.youtube import OSIntYtChannel

URL = 'https://youtube.com/@chaine'

RST = f'''
YouTube
=======

.. osint:org:: acme
   :label: ACME
   :cats: alpha
   :country: FR

.. osint:ytchannel:: chaine
   :label: La chaine
   :description: Une chaine
   :orgs: acme
   :country: FR
   :url: {URL}
   :with-description: yes

.. osint:report:: r1
   :caption: Rapport

.. osint:csv:: c1
   :caption: Export
'''


@pytest.fixture
def fake(offline_youtube):
    offline_youtube.channels[URL] = [FakeVideo('v2'), FakeVideo('v1')]
    return offline_youtube


@pytest.fixture
def built(build_osint, fake):
    return build_osint(RST, plugins=['youtube'])


@pytest.fixture
def channel(built, fake):
    fake.calls.clear()
    return built.quest.ytchannels['ytchannel.chaine']


def cache_file(built, store='youtube_cache', name='chaine'):
    return built.src / store / f'ytchannel__{name}.json'


def videos(built):
    return json.loads(cache_file(built).read_text('utf-8'))['videos']


def video_ids(data):
    return [url.split('=')[1] for url in data]


# --- Build complet ------------------------------------------------------------

def test_build(built):
    html = built.read()
    assert video_ids(videos(built)) == ['v2', 'v1']
    assert 'Titre v1' in html and '<summary>Description</summary>' in html
    assert '<summary>Keywords</summary>' in html
    assert 'id="report-r1-youtube"' not in built.warnings
    assert 'report-r1-ytchannels' in html
    assert 'Error when calling process_youtube' not in built.warnings


def test_init_creates_folders(built):
    assert (built.src / 'youtube_store').is_dir()
    assert (built.src / 'youtube_cache').is_dir()


def test_missing_values_are_displayed_as_none(build_osint, fake):
    fake.channels[URL] = [FakeVideo('v1', broken=['title'], publish_date=None,
        keywords=None)]
    result = build_osint(RST, plugins=['youtube'])
    assert 'None : ' in result.read()


def test_broken_cache_is_reported(build_osint, fake, tmp_path):
    result = build_osint(RST, plugins=['youtube'], run=False)
    (result.src / 'youtube_cache').mkdir(exist_ok=True)
    cache_file(result).write_text('pas du json', encoding='utf-8')
    result.build()
    assert 'Error when calling process_youtube : key=None' in result.warnings


def csv_file(built, name='c1'):
    path, = built.src.parent.rglob(f'{name}_ytchannel.csv')
    return path


def test_csv(built):
    path = csv_file(built)
    rows = list(csv.reader(path.open()))
    assert rows[-1][:3] == ['ytchannel.chaine', 'La chaine', 'Une chaine']


def test_entries(built):
    domain = built.domain
    assert [e[1] for e in domain.get_entries_youtubes()] == ['chaine']
    assert domain.get_entries_youtubes(related=True) == []
    assert [e[1] for e in youtube_mod.IndexYtChannel(domain).get_datas()] == ['chaine']


def test_entry_error_is_reported(built, monkeypatch):
    monkeypatch.setattr(built.quest, 'get_ytchannels', lambda **kwargs: ['ytchannel.absente'])
    assert built.domain.get_entries_youtubes() == []


def test_xref_data(built):
    plugin = youtube_mod.Youtube()
    assert plugin.process_xref(built.app.env, 'ytchannel', 'ytchannel.chaine').label == 'La chaine'
    assert plugin.process_xref(built.app.env, 'org', 'org.acme') is None
    assert built.domain.resolve_xref_ytchannel(built.app.env, 'org', 'chaine') == []


def test_related_warning_and_event(build_osint, fake):
    result = build_osint(RST, plugins=['youtube'],
        conf={'osint_emit_related_warnings': True})
    assert 'YTCHANNEL entry found: chaine' in result.warnings
    assert 'ytchannel-defined' in result.app.events.events


def test_invalid_channel_warns(build_osint, fake):
    result = build_osint('T\n=\n\n.. osint:ytchannel:: x\n   :label: a "b"\n',
        plugins=['youtube'])
    assert "Can't add ytchannel x" in result.warnings


@pytest.mark.parametrize('builder', ['text', 'latex'])
def test_other_builders(build_osint, fake, builder):
    result = build_osint(RST, plugins=['youtube'], builder=builder)
    assert 'Error when calling process_youtube' not in result.warnings


# --- Directive ----------------------------------------------------------------

@pytest.mark.parametrize('value, expected', [('yes', True), ('no', False)])
def test_directive_flags(build_osint, fake, value, expected):
    flags = ['with-description', 'events-from-idents', 'events-from-countries',
        'events-from-cities', 'events-subtitles']
    rst = f'T\n=\n\n.. osint:ytchannel:: chaine\n   :url: {URL}\n' + ''.join(
        f'   :{flag}: {value}\n' for flag in flags)
    result = build_osint(rst, plugins=['youtube'])
    channel = result.quest.ytchannels['ytchannel.chaine']
    for flag in flags:
        assert getattr(channel, flag.replace('-', '_')) is expected
    assert channel.label == 'chaine'


# --- Objet et filtres ---------------------------------------------------------

def test_cats_come_from_first_org(channel):
    assert channel.cats == ['alpha']


def test_get_ytchannels_filters(built):
    quest = built.quest
    for kwargs in ({}, {'orgs': ['acme']}, {'orgs': ['org.acme']}, {'cats': 'alpha'},
                   {'countries': ['FR']}):
        assert quest.get_ytchannels(**kwargs) == ['ytchannel.chaine'], kwargs
    for kwargs in ({'orgs': ['autre']}, {'cats': ['beta']}, {'countries': ['DE']}):
        assert quest.get_ytchannels(**kwargs) == [], kwargs


def test_store_is_created_lazily(built):
    built.quest._ytchannels = None
    assert built.quest.ytchannels == {}


def test_filename_prefers_store(built, channel):
    relative, full, date = channel.filename()
    assert relative == os.path.join('youtube_cache', 'ytchannel__chaine.json')
    assert full == str(cache_file(built)) and date
    cache_file(built, 'youtube_store').write_text('{}', encoding='utf-8')
    assert channel.filename()[1] == str(cache_file(built, 'youtube_store'))
    cache_file(built).unlink()
    cache_file(built, 'youtube_store').unlink()
    assert channel.filename()[2] is None


# --- Récupération -------------------------------------------------------------

def test_existing_cache_is_not_fetched(channel, fake):
    channel.update()
    assert fake.calls == []


def expire(built, monkeypatch):
    monkeypatch.setattr(built.app.config, 'osint_youtube_ttl', 1)
    os.utime(cache_file(built), (0, 0))


def test_expired_cache_adds_new_videos(built, channel, fake, monkeypatch):
    fake.channels[URL] = [FakeVideo('v3'), FakeVideo('v2', title='changé'), FakeVideo('v0')]
    expire(built, monkeypatch)
    channel.update()
    data = videos(built)
    assert set(video_ids(data)) == {'v1', 'v2', 'v3'}  # arrêt à la première connue
    assert data['https://youtube.com/watch?v=v2']['title'] == 'Titre v2'


def test_changed_limit_reads_everything(built, channel, fake, monkeypatch):
    fake.channels[URL] = [FakeVideo('v3'), FakeVideo('v2'), FakeVideo('v0'), FakeVideo('v9')]
    channel.limit = 3
    expire(built, monkeypatch)
    channel.update()
    assert set(video_ids(videos(built))) == {'v0', 'v1', 'v2', 'v3'}


def test_long_channel_is_saved_regularly(built, channel, fake, monkeypatch):
    fake.channels[URL] = [FakeVideo(f'n{i}') for i in range(70)]
    cache_file(built).unlink()
    writes = []
    dumps = json.dumps
    monkeypatch.setattr(OSIntYtChannel, '_imp_json', SimpleNamespace(load=json.load,
        dumps=lambda obj, **kw: writes.append(len(obj['videos'])) or dumps(obj, **kw)))
    channel.update()
    assert writes == [32, 64, 70]
    assert len(videos(built)) == 70


def test_unreadable_fields_are_skipped(built, channel, fake):
    fake.channels[URL] = [FakeVideo('v1',
        broken=['title', 'views', 'key_moments', 'description'])]
    channel.with_description = True
    cache_file(built).unlink()
    channel.update()
    data, = videos(built).values()
    assert data['keywords'] == ['osint', 'v1']
    assert not {'title', 'views', 'key_moments', 'description'} & set(data)


def test_fetch_error_is_logged(built, channel, fake):
    fake.channels[URL] = OSError('hors ligne')
    cache_file(built).unlink()
    channel.update()
    assert not cache_file(built).exists()


def test_update_error_in_directive(build_osint, fake, monkeypatch):
    def fail(self, timeout=0):
        raise OSError('boom')
    monkeypatch.setattr(OSIntYtChannel, 'update', fail)
    result = build_osint(RST, plugins=['youtube'])
    assert 'Exception updating ytchannel' in result.warnings


def test_csv_with_json(built, fake):
    processor = SimpleNamespace(csv_item=MagicMock(),
        domain=built.domain)
    ocsv = built.quest.csvs['csv.c1']
    ocsv.with_json = True
    from sphinxcontrib.osint import OSIntProcessor
    path = OSIntProcessor.csv_item_youtube(processor, {'osint_name': 'c1'}, 'index', None)
    rows = list(csv.reader(open(path)))
    assert rows[0][-1] == 'json'
    assert 'watch?v=v1' in rows[1][-1]
    processor.csv_item.assert_called_once()


def test_csv_with_unreadable_json(built, channel):
    from sphinxcontrib.osint import OSIntProcessor
    cache_file(built).unlink()
    built.quest.ytchannels['ytchannel.chaine'].url = None
    built.quest.csvs['csv.c1'].with_json = True
    processor = SimpleNamespace(csv_item=MagicMock(), domain=built.domain)
    path = OSIntProcessor.csv_item_youtube(processor, {'osint_name': 'c1'}, 'index', None)
    assert list(csv.reader(open(path)))[1][-1] == 'ERROR'


# --- Xapian -------------------------------------------------------------------

class FakeDocument:
    def __init__(self):
        self.values, self.terms, self.data = {}, set(), None

    def set_data(self, data):
        self.data = data

    def add_value(self, slot, value):
        assert isinstance(value, str), (slot, value)
        self.values[slot] = value

    def add_term(self, term):
        self.terms.add(term)

    add_boolean_term = add_term


@pytest.fixture
def index(built, monkeypatch):
    return make_index(built, monkeypatch)


def make_index(built, monkeypatch):
    """Indexe la quest dans une base en mémoire."""
    monkeypatch.setitem(sys.modules, 'xapian', SimpleNamespace(Document=FakeDocument))
    base = {}
    db = SimpleNamespace(replace_document=base.__setitem__)
    xapianobj = MagicMock()
    xapianobj.app.srcdir = str(built.src)
    xapianobj.sanitize = lambda text: text
    xapianobj._get_stored_hash = lambda db, key: (
        base[key].values['SLOT_HASH'] if key in base else None)
    for name in ('DATA', 'URL', 'TITLE', 'DESCRIPTION', 'TYPE', 'CATS', 'CONTENT',
                 'COUNTRY', 'NAME', 'HASH', 'BEGIN'):
        setattr(xapianobj, f'SLOT_{name}', f'SLOT_{name}')
    for name in ('TITLE', 'DESCRIPTION', 'TYPE', 'CATS', 'COUNTRY', 'CONTENT', 'NAME'):
        setattr(xapianobj, f'PREFIX_{name}', f'X{name}')
    messages = []

    def run():
        xapianobj.live_identifiers = set()
        return youtube_mod.Youtube().xapian(xapianobj, db, built.quest,
            messages.append, MagicMock(), [])
    return SimpleNamespace(run=run, base=base, messages=messages, obj=xapianobj)


def test_xapian_indexes_channel_and_videos(index):
    assert index.run() == 3
    doc = index.base['Pytchannel.chaine-https://youtube.com/watch?v=v1']
    assert doc.data == 'index.html#ytchannel--chaine--v1'
    assert doc.values['SLOT_TITLE'] == 'La chaine : Titre v1'
    assert doc.values['SLOT_BEGIN'] == '2024-01-02'
    assert {'XCATSalpha', 'XCOUNTRYfr', 'XTYPEytchannels'} <= doc.terms
    assert json.loads(doc.values['SLOT_DATA']) == {'keywords': ['osint', 'v1']}


def test_xapian_skips_unchanged(index):
    index.run()
    assert index.run() == 0
    assert len(index.obj.live_identifiers) == 3
    assert '0 indexed' not in index.messages[-1]
    assert '3 unchanged' in index.messages[-1]


def test_xapian_video_with_missing_values(built, index):
    cache_file(built).write_text(json.dumps({'videos': {'x': {'url': None}}}), 'utf-8')
    index.run()
    doc = index.base['Pytchannel.chaine-None']
    assert doc.values['SLOT_TITLE'] == 'La chaine : None'
    assert 'SLOT_BEGIN' not in doc.values and 'SLOT_DESCRIPTION' not in doc.values


def test_xapiansearch():
    assert youtube_mod.Youtube().xapiansearch() == {'types': 'ytchannels'}


# --- HTML / LaTeX -------------------------------------------------------------

def test_html_visitors():
    translator = MagicMock()
    youtube_mod.visit_ytchannel_node(translator, 'node')
    youtube_mod.depart_ytchannel_node(translator, 'node')
    translator.visit_admonition.assert_called_once_with('node')
    translator.depart_admonition.assert_called_once_with('node')


@pytest.mark.parametrize('table', [None, SimpleNamespace(has_problematic=False)])
def test_latex_visitors(table):
    translator = SimpleNamespace(body=[], no_latex_floats=0, table=table,
        hypertarget_to=lambda node: '', config=SimpleNamespace(latex_engine='pdflatex'))
    texescape.init()
    node = youtube_mod.ytchannel_node()
    node += nodes.title('', 'A_B')
    youtube_mod.latex_visit_ytchannel_node(translator, node)
    youtube_mod.latex_depart_ytchannel_node(translator, node)
    assert ''.join(translator.body) == '\n\\begin{osintytchannel}{A\\_B:}\\end{osintytchannel}\n'
    assert translator.no_latex_floats == 0 and len(node) == 0


# --- Non-régression -----------------------------------------------------------

def test_resolve_xref(built):
    assert built.domain.resolve_xref_ytchannel(built.app.env, 'ytchannel', 'chaine') == [
        ('index', 'ytchannel--chaine')]


def test_update_from_other_directory(build_osint, fake, tmp_path):
    result = build_osint(RST, plugins=['youtube'], chdir=False)
    assert cache_file(result).is_file()


def test_link_json(build_osint, fake):
    result = build_osint(RST.replace('   :with-description: yes\n',
        '   :link-json: yes\n'), plugins=['youtube'])
    assert 'href="youtube_store/ytchannel__chaine.json"' in result.read()
    assert (result.out / 'youtube_store' / 'ytchannel__chaine.json').is_file()


def test_csv_header(build_osint, fake):
    result = build_osint(RST.replace('   :caption: Export\n',
        '   :caption: Export\n   :with-json: no\n'), plugins=['youtube'])
    assert next(csv.reader(csv_file(result).open()))[:2] == ['name', 'label']


def test_xapian_without_cache(built, index):
    cache_file(built).unlink()
    assert index.run() == 1


def test_rejected_channel(build_osint, fake):
    result = build_osint('T\n=\n\n.. osint:ytchannel:: x\n   :label: a "b"\n',
        plugins=['youtube'])
    assert 'Error when calling process_youtube' not in result.warnings


def test_ref_role(build_osint, fake):
    result = build_osint(RST + '\nVoir :osint:ref:`ytchannel.chaine`\n',
        plugins=['youtube'])
    assert 'href="#ytchannel--chaine"' in result.read()
    assert 'Error when calling' not in result.warnings


def test_text_build_with_description(build_osint, fake):
    result = build_osint(RST, plugins=['youtube'], builder='text')
    text = result.read('index.txt')
    assert 'Titre v1' in text and 'Description v1' in text
    assert '<details>' not in text


def test_link_json_no(build_osint, fake):
    result = build_osint(RST.replace('   :with-description: yes\n',
        '   :link-json: no\n'), plugins=['youtube'])
    assert 'Download json' not in result.read()


def test_link_json_from_sub_directory(build_osint, fake):
    result = build_osint('T\n=\n\n.. toctree::\n\n   sub/d\n', plugins=['youtube'],
        run=False)
    (result.src / 'sub').mkdir()
    result.write('sub/d.rst', f'D\n=\n\n.. osint:ytchannel:: chaine\n   :url: {URL}\n'
        '   :link-json: yes\n')
    result.build()
    assert 'href="../youtube_store/ytchannel__chaine.json"' in result.read('sub/d.html')


def test_unknown_reference_does_not_stop_build(build_osint, fake):
    result = build_osint(RST + '\nVoir :osint:ref:`ytchannel.absente`\n',
        plugins=['youtube'])
    assert 'La chaine' in result.read()
    assert 'ytchannel.absente' in result.warnings


def test_xapian_channel_without_country(build_osint, fake, monkeypatch):
    result = build_osint(f'T\n=\n\n.. osint:ytchannel:: chaine\n   :url: {URL}\n',
        plugins=['youtube'])
    index = make_index(result, monkeypatch)
    assert index.run() == 3


def test_removed_channel_is_forgotten(built):
    built.write('index.rst', 'T\n=\n')
    built.build(freshenv=False)
    assert built.quest.ytchannels == {}
