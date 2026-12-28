# -*- encoding: utf-8 -*-
"""Cas limites et replis de ``xapianlib`` : sources, erreurs, réparation,
statistiques et barre latérale Sphinx."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from types import SimpleNamespace

import pytest

from xapian_helpers import COUNTRY, RST, FakeEmbedder, quest_index, xapian, xapianlib  # noqa: F401

Indexer = xapianlib.XapianIndexer


def said_by(method, *args, **kwargs):
    said = []
    result = method(*args, progress_callback=said.append, **kwargs)
    return result, '\n'.join(said)


def boom(*args, **kwargs):
    raise RuntimeError('boum')


# -- fonctions de texte -------------------------------------------------------

@pytest.mark.parametrize('search, data, options, expected', [
    ('abc', 'xx abc yy', {}, 'xx abc yy'),
    ('ABC', 'xx abc yy', {'highlighted': '<%s>'}, 'xx <abc> yy'),
    ('abc', '0123456789abc0123456789', {'distance': 3}, '789abc'),
    ('aa zz', 'aa----------zz', {'distance': 2}, 'aa...--zz'),
    ('absent', 'rien', {}, ''),
])
def test_context_data(search, data, options, expected):
    assert xapianlib.context_data(search, data, **options) == expected


def test_context_url():
    assert xapianlib.context_url('ex', 'http://ex', highlighted='<%s>') == '<http://ex>'
    assert xapianlib.context_url('ex', 'http://ex') == 'http://ex'
    assert xapianlib.context_url('no', 'http://ex', highlighted='<%s>') == 'http://ex'


PAGE = ('<html><head><title> Ma page </title><style>p{color:red}</style></head>'
        '<body><script>var secret;</script><p>bonjour</p></body></html>')


def test_html_extractor():
    parser = xapianlib.HTMLTextExtractor()
    parser.feed(PAGE)
    assert parser.get_title() == 'Ma page'
    assert parser.get_text() == 'bonjour'


@pytest.mark.parametrize('language', [None, 'French'])
def test_index_directory(tmp_path, capsys, language):
    html = tmp_path / 'html'
    html.mkdir()
    (html / 'a.html').write_text(PAGE, encoding='utf-8')
    (html / 'b.html').write_text('<p>sans titre</p>', encoding='utf-8')
    (html / 'dossier.html').mkdir()          # illisible : signalé, pas bloquant
    path = str(tmp_path / 'db')
    Indexer(path, language=language).index_directory(html)
    out = capsys.readouterr().out
    assert 'Erreur lors de l\'indexation' in out and '2 fichiers indexés' in out
    assert xapian.Database(path).get_doccount() == 2


# -- textes et analyses des sources -------------------------------------------

def source_index(quest_index, **kwargs):
    return quest_index(RST + COUNTRY, **kwargs)


def test_text_fields_are_searchable(quest_index):
    idx = source_index(quest_index, texts={'s1': {
        'yt_title': 'zebre', 'yt_text': 'girafe', 'text': 'okapi',
        'author': 'tapir', 'title': 'lamantin', 'excerpt': 'pangolin'}})
    for word in ('zebre', 'girafe', 'okapi', 'tapir', 'lamantin', 'pangolin'):
        assert 'acme' in idx.names(word), word


def test_empty_text_fields_are_ignored(quest_index):
    idx = source_index(quest_index, texts={'s1': dict.fromkeys(
        ('yt_title', 'yt_text', 'text', 'author', 'title', 'excerpt'))})
    assert idx.names('acme')[0] == 'acme'


ANALYSE = {
    'ident': {'idents': [['ident.bob', 1], ['ident.inconnu', 1]]},
    'countries': {'countries': [['country.FR', 1], ['country.XX', 1]]},
    'cities': {'cities': [['city.paris', 1], ['city.atlantide', 1]]},
}


def test_analyse_adds_labels(quest_index):
    rst = RST.replace(':label: Bob Martin\n', ':label: Bob Martin\n   :altlabels: Roberto\n')
    idx = quest_index(rst + COUNTRY, analyses={'s1': ANALYSE})
    # s1 est la source d'ACME : les noms cités dans son analyse la retrouvent
    for word in ('Roberto', 'France', 'Paris'):
        assert 'acme' in idx.names(word, expand=False), word
    # les références inconnues ne font pas échouer l'indexation
    assert 'errors (previous' not in '\n'.join(idx.messages)


@pytest.mark.parametrize('folder', ['text', 'analyse'])
def test_cache_is_used_without_store(quest_index, folder):
    idx = source_index(quest_index, index=False)
    cache = idx.src / f'{folder}_cache'
    cache.mkdir()
    data = {'text': 'okapi'} if folder == 'text' else ANALYSE
    (cache / 's1.json').write_text(json.dumps(data), encoding='utf-8')
    idx.run()
    word = 'okapi' if folder == 'text' else 'Paris'
    assert 'acme' in idx.names(word, expand=False)


@pytest.mark.parametrize('sub', ['text_store', 'text_cache'])
def test_broken_text_file_is_counted(quest_index, sub):
    idx = source_index(quest_index, index=False)
    (idx.src / sub).mkdir(exist_ok=True)
    (idx.src / sub / 's1.json').write_text('{', encoding='utf-8')
    report = idx.run()
    assert '1 errors' in report
    assert idx.names('acme', types='orgs') == []
    assert idx.names('bob')[0] == 'bob'          # les autres sont indexés


@pytest.mark.parametrize('option', ['youtube', 'bsky', 'link', 'local'])
def test_source_addresses(quest_index, option):
    rst = RST.replace(':url: http://example.com/1', f':{option}: adresseunique')
    idx = quest_index(rst)
    result = idx.indexer.search('adresseunique', load_json=True, types='orgs')
    assert [r['name'] for r in result['results']] == ['acme']
    urls = [u for u, _ in result['results'][0]['url']]
    assert urls == ([] if option == 'local' else ['adresseunique'])


def test_signature_of_an_unknown_source(quest_index):
    idx = source_index(quest_index)
    assert idx.indexer._entity_source_signature(idx.quest, ['source.absente']) == ''


def test_altlabels_are_deduplicated():
    indexer = Indexer('unused')
    generator = xapian.TermGenerator()
    generator.set_document(xapian.Document())
    obj = SimpleNamespace(slabel='ACME', altlabels='acme| |Globex|GLOBEX')
    assert indexer._index_altlabels(generator, obj) == 'ACME|Globex'


# -- passes d'indexation ------------------------------------------------------

# Un ident homonyme d'une org la remplace : la source de l'org passe alors par
# la boucle des sources restantes.
HOMONYM = """
.. osint:ident:: acme
   :label: ACME personne
   :country: FR
"""


def country_index(quest_index):
    rst = RST.replace(':label: Source une\n', """:label: Source une
   :description: Orpheline
   :cats: gamma
   :country: FR
""")
    idx = quest_index(rst + COUNTRY + HOMONYM, index=False)
    idx.quest.countries['country.FR'].description = 'Hexagone'
    idx.quest.cities['city.paris'].description = 'Capitale'
    idx.run()
    return idx


def test_country_and_city_descriptions(quest_index):
    idx = country_index(quest_index)
    assert idx.names('hexagone') == ['FR']
    assert idx.names('capitale') == ['paris']
    assert idx.names('orpheline') == ['s1']
    assert idx.names('hexagone', types='countrys', cats='country') == ['FR']


def test_unchanged_entries_are_skipped(quest_index):
    report = country_index(quest_index).run()
    for kind in ('Countries', 'Cities', 'Remaining sources'):
        assert f'{kind} indexed (0, 1 unchanged' in report
    assert 'Index terminated: 0 entries added' in report


def test_errors_keep_previous_versions(quest_index, monkeypatch):
    idx = country_index(quest_index)
    before = idx.indexer.doc_count()
    monkeypatch.setattr(idx.indexer, '_compute_entity_hash', lambda *args: 'change')
    monkeypatch.setattr(idx.indexer, '_index_sources', boom)
    report = idx.run()
    for kind in ('Countries', 'Cities', 'Idents', 'Events', 'Remaining sources'):
        line = next(x for x in report.splitlines() if x.startswith(f'✓ {kind} indexed'))
        assert line.startswith(f'✓ {kind} indexed (0,'), line
        assert not line.endswith(' 0 errors)'), line
    assert 'errors (previous versions kept' in report
    assert idx.indexer.doc_count() == before


def test_older_schema_is_rebuilt(quest_index):
    idx = source_index(quest_index)
    db = xapian.WritableDatabase(idx.path, xapian.DB_OPEN)
    db.set_metadata('schema_version', '1')
    db.close()
    assert 'Index schema changed (1 -> 4)' in idx.run()


def test_compaction_counter(quest_index):
    idx = source_index(quest_index)
    db = xapian.WritableDatabase(idx.path, xapian.DB_OPEN)
    db.set_metadata('runs_since_compact', 'illisible')
    db.close()
    idx.run()
    assert xapian.Database(idx.path).get_metadata('runs_since_compact') == b'1'
    idx.indexer.COMPACT_EVERY = 2
    assert 'Index compacted' in idx.run()
    assert xapian.Database(idx.path).get_metadata('runs_since_compact') == b'0'


@pytest.mark.parametrize('method', ['report', 'index_embeddings'])
def test_semantic_errors_do_not_stop_the_build(quest_index, monkeypatch, method):
    idx = quest_index(embedder=FakeEmbedder(), index=False)
    monkeypatch.setattr(idx.indexer.semantic, method, boom)
    assert 'Index terminated: 6 entries added' in idx.run()


def test_missing_semantic_dependency_is_reported(quest_index):
    idx = quest_index(index=False)
    idx.indexer._semantic_error = 'numpy absent'
    assert 'Recherche sémantique désactivée: numpy absent' in idx.run()
    assert idx.indexer.semantic_status() == (False, 'numpy absent')


def test_without_numpy(monkeypatch, tmp_path):
    """Le module reste utilisable si ``semanticlib`` ne s'importe pas."""
    monkeypatch.setitem(sys.modules, 'sphinxcontrib.osint.semanticlib', None)
    spec = importlib.util.spec_from_file_location(
        'sphinxcontrib.osint.xapianlib_nosem', xapianlib.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    indexer = module.XapianIndexer(str(tmp_path / 'db'), embedder='ollama:m')
    assert indexer.semantic is None and 'numpy' in indexer._semantic_error
    xapian.WritableDatabase(indexer.db_path, xapian.DB_CREATE_OR_OPEN).close()
    indexer.get_stats()


# -- recherche ----------------------------------------------------------------

def test_phonetic_score():
    indexer = Indexer('unused')
    assert indexer._phonetic_score(set(), {'abc'}) == 0
    assert indexer._phonetic_score({'ab'}, {'abc'}) == 0
    assert indexer._phonetic_score({'mohammed'}, {'de', 'muhammad'}) >= 85


@pytest.mark.parametrize('candidates, expected', [
    ([], 'french'),
    ([('en', 0.5)], 'french'),
    ([('en', 0.99)], 'english'),
    ([('zz', 0.99)], 'french'),
    (ValueError('boum'), 'french'),
    (None, 'french'),                                  # langdetect absent
])
def test_stemmer_for_query(monkeypatch, candidates, expected):
    pytest.importorskip('pycountry')

    def detect_langs(query):
        if isinstance(candidates, Exception):
            raise candidates
        return [SimpleNamespace(lang=lang, prob=prob) for lang, prob in candidates]
    fake = None if candidates is None else SimpleNamespace(detect_langs=detect_langs)
    monkeypatch.setitem(sys.modules, 'langdetect', fake)
    stem = Indexer('unused', language='French')._stemmer_for_query('une requête assez longue')
    assert str(stem) == str(xapian.Stem(expected))


def test_old_bindings_fallbacks(quest_index, monkeypatch):
    """Liaisons sans options de ``parse_query``, correction ni ``snippet``."""
    idx = quest_index()
    original = xapian.QueryParser.parse_query

    def parse_query(self, query, *flags):
        if flags:
            raise TypeError('pas de flags')
        return original(self, query)

    def missing(*args):
        raise AttributeError('absent')
    monkeypatch.setattr(xapian.QueryParser, 'parse_query', parse_query)
    monkeypatch.setattr(xapian.QueryParser, 'get_corrected_query_string', missing)
    monkeypatch.setattr(xapian.MSet, 'snippet', missing)
    result = idx.indexer.search('paris', highlighted='<%s>', load_json=True)
    assert result['results'][0]['name'] == 'paris'
    assert result['corrected_query'] == ''


def test_unreadable_index(tmp_path):
    assert Indexer(str(tmp_path / 'absent')).doc_count() is None


def test_status_error_and_logged_once(quest_index, monkeypatch, caplog):
    idx = quest_index(embedder=FakeEmbedder())
    monkeypatch.setattr(idx.indexer.semantic, 'status', boom)
    first = idx.indexer.semantic_status()
    assert first == (False, "état de l'index sémantique indéterminé")
    assert idx.indexer.semantic_status() == first


def test_failed_vector_search_is_not_cached(quest_index, monkeypatch):
    idx = quest_index(embedder=FakeEmbedder())
    monkeypatch.setattr(idx.indexer.semantic, 'search', boom)
    result = idx.indexer.search('réunion', semantic=True, load_json=True)
    assert result['semantic'] is False and result['total'] == 2
    assert not idx.indexer._pool_cache


def test_pool_cache_expiry_size_and_disable():
    indexer = Indexer('unused')
    indexer.POOL_CACHE_SIZE = 1
    indexer._pool_cache_put('a', [1])
    indexer._pool_cache_put('b', [2])
    assert indexer._pool_cache_get('a') is None
    assert indexer._pool_cache_get('b') == [2]
    indexer.POOL_CACHE_TTL = -1
    assert indexer._pool_cache_get('b') is None and not indexer._pool_cache
    indexer.POOL_CACHE_SIZE = 0
    indexer._pool_cache_put('c', [3])
    assert indexer._pool_cache_get('c') is None and not indexer._pool_cache


@pytest.mark.parametrize('value, expected', [
    ('["a", "", 3]', ['a']), ('"a"', ['a']), ('http://x', ['http://x']),
    ('{"a": 1}', []), ('', []),
])
def test_url_list(value, expected):
    assert Indexer._url_list(value) == expected


def test_unreadable_aliases(quest_index):
    idx = source_index(quest_index)
    db = xapian.WritableDatabase(idx.path, xapian.DB_OPEN)
    db.set_metadata(xapianlib.xapian_aliases.METADATA_KEY, 'pas du json')
    db.close()
    assert idx.indexer.search('paris', load_json=True)['expanded'] == []


def test_db_signature_tolerates_errors():
    class Database:
        get_metadata = get_uuid = staticmethod(boom)

        def get_doccount(self):
            return 1

        get_lastdocid = get_doccount
    assert Indexer('unused')._db_signature(Database()) == ('', 1, 1, '', '')


# -- statistiques -------------------------------------------------------------

def test_stats_without_vectors(quest_index, capsys):
    idx = quest_index()
    idx.indexer.get_stats()
    out = capsys.readouterr().out
    assert 'Number of documents: 6' in out and 'Embeddings: none stored' in out
    assert 'Builds since last compaction: 1' in out


def test_stats_unreadable_vectors(quest_index, monkeypatch, capsys):
    idx = quest_index()
    monkeypatch.setattr(xapianlib, 'embeddings_summary', boom)
    idx.indexer.get_stats()
    assert 'unreadable (RuntimeError: boum)' in capsys.readouterr().out


# -- embed, compactage et réparation -------------------------------------------

def test_embed_on_a_locked_index(quest_index):
    idx = quest_index(embedder=FakeEmbedder())
    writer = xapian.WritableDatabase(idx.path, xapian.DB_OPEN)
    try:
        result, said = said_by(idx.indexer.embed)
        assert result is None and 'another process' in said
    finally:
        writer.close()


def test_compact_without_index(tmp_path):
    result, said = said_by(Indexer(str(tmp_path / 'absent')).compact)
    assert result is False and 'No index to compact' in said


def test_compact_when_check_raises(quest_index, monkeypatch):
    idx = quest_index()
    monkeypatch.setattr(xapian.Database, 'check', boom)
    result, said = said_by(idx.indexer.compact)
    assert result is False and 'RuntimeError: boum' in said


def test_compact_locked_index_with_leftovers(quest_index):
    idx = quest_index(embedder=FakeEmbedder())
    writer = xapian.WritableDatabase(idx.path, xapian.DB_OPEN)
    try:
        result, said = said_by(idx.indexer.compact)
        assert result is False and 'another process' in said
    finally:
        writer.close()
    os.mkdir(idx.path + '.compact.tmp')
    os.mkdir(idx.path + '.pre-compact')
    assert idx.indexer.compact(lambda line: None) is True
    assert not os.path.exists(idx.path + '.pre-compact')


def test_compact_restores_the_original(quest_index, monkeypatch):
    idx = quest_index()
    rename = os.rename

    def fail(source, target):
        if str(source).endswith('.compact.tmp'):
            # l'original a déjà été déplacé vers .pre-compact
            assert not os.path.exists(idx.path)
            raise OSError('bascule impossible')
        rename(source, target)
    monkeypatch.setattr(os, 'rename', fail)
    assert idx.indexer.compact(lambda line: None) is False
    assert os.path.isdir(idx.path) and not os.path.exists(idx.path + '.compact.tmp')


def test_interrupted_compaction_check_only(quest_index):
    idx = quest_index()
    os.rename(idx.path, idx.path + '.compact.tmp')
    result, said = said_by(idx.indexer.repair, check_only=True)
    assert result['status'] == 'damaged' and 'compacted copy' in said


@pytest.mark.parametrize('table, stage', [
    ('allterms', 'terms'), ('synonym_keys', 'synonyms'),
    ('spellings', 'spelling dictionary')])
def test_scan_tables(table, stage):
    db = SimpleNamespace(allterms=lambda: [], synonym_keys=lambda: [],
                         spellings=lambda: [])
    setattr(db, table, boom)
    assert Indexer('unused')._scan_tables(db).startswith(f'{stage} table unreadable')


def test_report_problems():
    report = {'check_error': 'c', 'postlist_error': 'p', 'terms_error': 't',
              'count_mismatch': True, 'unreadable': [1, 2]}
    problems = Indexer._report_problems(report)
    assert len(problems) == 5 and '2 unreadable document(s)' in problems


def test_salvage_skips_unreadable_parts(quest_index, monkeypatch, tmp_path):
    idx = quest_index()
    read = Indexer._read_document

    def partial(db, docid):
        if docid == 2:
            raise xapian.DatabaseCorruptError('illisible')
        return read(db, docid)
    monkeypatch.setattr(idx.indexer, '_read_document', partial)
    monkeypatch.setattr(xapian.Database, 'synonym_keys', boom)
    monkeypatch.setattr(xapian.Database, 'spellings', boom)
    target = str(tmp_path / 'saved')
    saved, lost = idx.indexer._salvage(idx.path, target, [1, 2, 3], lambda line: None)
    assert (saved, lost) == (2, [2])
    assert xapian.Database(target).get_doccount() == 2


def test_failed_embedding_repair(quest_index, monkeypatch):
    idx = quest_index(embedder=FakeEmbedder())
    monkeypatch.setattr(xapianlib, 'fix_embeddings', boom)
    result, said = said_by(idx.indexer.repair, drop_embeddings=True)
    assert result['status'] == 'unrecoverable' and 'left untouched' in said
    assert idx.indexer.semantic_status()[0] is True


def test_failed_swap_restores_the_index(quest_index, monkeypatch):
    idx = quest_index()
    monkeypatch.setattr(idx.indexer, '_scan_tables', lambda db: 'table abîmée')
    rename = os.rename

    def fail(source, target):
        if str(source).endswith('.repair.tmp'):
            raise OSError('bascule impossible')
        rename(source, target)
    monkeypatch.setattr(os, 'rename', fail)
    with pytest.raises(OSError):
        idx.indexer.repair(progress_callback=lambda line: None)
    assert idx.names('paris') == ['paris']


# -- barre latérale Sphinx ----------------------------------------------------

def sphinx_app(tmp_path, **config):
    css = []
    values = dict(osint_xapian_sidebar_enabled=True, osint_jssearch_enabled=False,
                  html_static_path=['_static'], templates_path=['_templates'],
                  html_sidebars={})
    values.update(config)
    return SimpleNamespace(srcdir=str(tmp_path), config=SimpleNamespace(**values),
                           add_css_file=css.append, css=css)


@pytest.mark.parametrize('configured, used', [
    ([], '_static'), (['statique'], 'statique'), (['/ailleurs'], '_static')])
def test_sidebar_css(tmp_path, configured, used):
    app = sphinx_app(tmp_path, html_static_path=configured)
    xapianlib.add_sidebar_css(app)
    target = tmp_path / used / 'searchadv.css'
    assert target.is_file() and app.css == ['searchadv.css']
    target.write_text('perso', encoding='utf-8')       # jamais écrasé
    xapianlib.add_sidebar_css(app)
    assert target.read_text(encoding='utf-8') == 'perso'


@pytest.mark.parametrize('configured, used', [
    ([], '_templates'), (['modeles'], 'modeles'), (['/ailleurs'], '_templates')])
def test_sidebar_template(tmp_path, configured, used):
    app = sphinx_app(tmp_path, templates_path=configured)
    xapianlib.add_sidebar_html(app)
    assert (tmp_path / used / 'searchadvbox.html').is_file()
    assert app.config.html_sidebars['**'][-1] == 'searchadvbox.html'


@pytest.mark.parametrize('jssearch', [True, False])
def test_sidebar_keeps_or_removes_js_search(tmp_path, jssearch):
    app = sphinx_app(tmp_path, osint_jssearch_enabled=jssearch)
    xapianlib.add_sidebar_html(app)
    assert ('searchbox.html' in app.config.html_sidebars['**']) is jssearch


@pytest.mark.parametrize('sidebars', [
    {'index': ['a.html']}, {'**': ['b.html'], 'index': ['a.html']}])
def test_sidebar_keeps_user_entries(tmp_path, sidebars):
    app = sphinx_app(tmp_path, html_sidebars=dict(sidebars))
    xapianlib.add_sidebar_html(app)
    assert app.config.html_sidebars['index'] == ['a.html']
    assert app.config.html_sidebars['**'][-1] == 'searchadvbox.html'


def test_sidebar_disabled(tmp_path):
    app = sphinx_app(tmp_path, osint_xapian_sidebar_enabled=False)
    xapianlib.add_sidebar_html(app)
    assert app.config.html_sidebars == {}


def test_app_config_connects_both_hooks():
    hooks = []
    xapianlib.xapian_app_config(SimpleNamespace(connect=lambda *args: hooks.append(args)))
    assert hooks == [('builder-inited', xapianlib.add_sidebar_html),
                     ('builder-inited', xapianlib.add_sidebar_css)]


# -- sources orphelines -------------------------------------------------------

ORPHAN = """
.. osint:source:: libre
   :label: Source libre
   :url: http://example.com/orpheline
"""


def test_orphan_source_is_indexed_then_purged(quest_index):
    idx = quest_index(RST + ORPHAN)
    assert idx.names('libre') == ['libre']
    assert 'Index terminated: 0 entries added' in idx.run()
    del idx.quest.sources['source.libre']
    assert 'Purged 1 stale entries' in idx.run()
    assert idx.names('libre') == []
