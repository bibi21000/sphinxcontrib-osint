# -*- encoding: utf-8 -*-
"""Indexation et recherche de ``xapianlib`` avec une vraie base Xapian."""
from __future__ import annotations

import datetime

import pytest

from xapian_helpers import COUNTRY, HIGHLIGHT, RST, quest_index, xapian, xapianlib  # noqa: F401

COUNTRYLESS = '''
.. osint:event:: nulle
   :label: Sans pays
   :begin: 2020-01-01
'''


def test_index_counts(quest_index):
    idx = quest_index()
    report = '\n'.join(idx.messages)
    assert 'Index terminated: 6 entries added' in report
    assert 'errors (previous' not in report
    assert idx.indexer.doc_count() == 6
    # doublon signalé sans être fusionné
    assert 'Possible doublon phonétique' in report


@pytest.mark.parametrize('query, name', [
    ('paris', 'paris'),
    ('Reunion secrete', 'ev1'),          # accents repliés
    ('rencontres discrètes', 'ev1'),     # racines françaises
    ('globex', 'acme'),                  # autre nom
    ('initech', 'acme'),
    ('informateur', 'bob'),
])
def test_search_finds(quest_index, query, name):
    assert quest_index().names(query)[0] == name


@pytest.mark.parametrize('options, expected', [
    ({'cats': 'alpha'}, ['ev1']),
    ({'cats': ['beta']}, ['ev2']),
    ({'types': 'events', 'cats': 'alpha,beta'}, ['ev1', 'ev2']),
    ({'countries': 'fr', 'types': ['events']}, ['ev1', 'ev2']),
    ({'countries': ['de']}, []),
    ({'op': 'AND'}, ['ev1', 'ev2']),
])
def test_search_filters(quest_index, options, expected):
    assert sorted(quest_index().names('reunion rencontre', **options)) == expected


def test_sort_and_pagination(quest_index):
    idx = quest_index()
    assert idx.names('reunion', sort='oldest') == ['ev1', 'ev2']
    assert idx.names('reunion', sort='newest') == ['ev2', 'ev1']
    page = idx.indexer.search('reunion', sort='newest', offset=1, limit=1, load_json=True)
    assert (page['total'], page['results'][0]['name'], page['results'][0]['rank']) == (2, 'ev1', 2)
    # même requête : le pool vient du cache
    assert idx.names('reunion', sort='oldest') == ['ev1', 'ev2']


def test_pool_cache(quest_index):
    idx = quest_index()
    indexer = idx.indexer
    first = idx.names('reunion', sort='newest')
    assert len(indexer._pool_cache) == 1
    indexer.POOL_CACHE_TTL = -1          # expiré : recalculé
    assert idx.names('reunion', sort='newest') == first
    indexer.POOL_CACHE_SIZE = 1
    indexer.POOL_CACHE_TTL = 60
    idx.names('paris', sort='newest')
    assert len(indexer._pool_cache) == 1
    indexer.POOL_CACHE_SIZE = 0
    indexer._pool_cache.clear()
    idx.names('paris', sort='newest')
    assert not indexer._pool_cache


def test_fuzzy(quest_index):
    idx = quest_index()
    found = idx.indexer.search('reunion secrete', use_fuzzy=True, fuzzy_threshold=10,
        load_json=True)['results']
    assert found[0]['name'] == 'ev1' and found[0]['fuzzy_score'] > 0
    assert idx.names('reunion', use_fuzzy=True, fuzzy_threshold=101) == []


def test_phonetic_score_edges(quest_index):
    indexer = quest_index(index=False).indexer
    assert indexer._phonetic_score(set(), {'a'}) == 0
    assert indexer._phonetic_score({'ab'}, {'abc'}) == 0
    assert indexer._phonetic_score({'mohammed'}, {'de', 'muhammad'}) > 80


def test_spelling_correction(quest_index):
    result = quest_index().indexer.search('reunoin')
    assert result['corrected_query'] == 'reunion'


def test_result_fields(quest_index):
    idx = quest_index(texts={'s1': {'text': 'Le sous-marin reste à quai', 'author': 'zoe',
        'title': 'Titre page', 'excerpt': 'extrait', 'yt_title': 'Vidéo',
        'yt_text': 'Transcription'}})
    item = idx.indexer.search('sous-marin', load_json=True,
        highlighted=HIGHLIGHT)['results'][0]
    assert (item['name'], item['type'], item['country']) == ('acme', 'orgs', 'FR')
    assert item['filepath'] == 'index.html#org--acme'
    assert item['url'] == [('http://example.com/1', 'http://example.com/1')]
    for query in ('zoe', 'extrait', 'transcription', 'vidéo', 'titre page'):
        assert idx.names(query) == ['acme'], query


def test_snippet_escapes_page_content(quest_index):
    """Le contenu des pages aspirées ne doit pas injecter de HTML."""
    idx = quest_index(texts={'s1': {'text': 'mot <script>alert(1)</script>'}})
    context = idx.indexer.search('mot', load_json=True, highlighted=HIGHLIGHT,
        distance=200)['results'][0]['context']
    context = context.decode() if isinstance(context, bytes) else context
    assert '&lt;script&gt;' in context and '<script>' not in context
    assert '<span class="highlighted">mot</span>' in context


def test_cache_used_when_no_store(quest_index):
    idx = quest_index(index=False)
    for folder, data in (('text_cache', '{"text": "zeppelin"}'), ('analyse_cache', '{}')):
        (idx.src / folder).mkdir()
        (idx.src / folder / 's1.json').write_text(data, encoding='utf-8')
    idx.run()
    assert idx.names('zeppelin') == ['acme']


def test_analyse_names_are_searchable(quest_index):
    analyse = {
        'ident': {'idents': [['ident.bob', 1], ['ident.inconnu', 1]]},
        'countries': {'countries': [['country.FR', 1], ['country.XX', 1]]},
        'cities': {'cities': [['city.paris', 1], ['city.xx', 1]]},
    }
    idx = quest_index(RST + COUNTRY, analyses={'s1': analyse})
    for query in ('Bob Martin', 'France', 'Paris'):
        assert 'acme' in idx.names(query), query


def test_broken_text_file(quest_index):
    idx = quest_index(index=False)
    (idx.src / 'text_store').mkdir(exist_ok=True)
    (idx.src / 'text_store' / 's1.json').write_text('{cassé', encoding='utf-8')
    assert '1 errors' in idx.run()
    assert 'acme' not in idx.names('globex')


def test_second_run_is_incremental(quest_index):
    idx = quest_index()
    assert 'Index terminated: 0 entries added' in idx.run()


def test_change_is_reindexed(quest_index):
    idx = quest_index()
    idx.quest.events['event.ev1'].begin = datetime.date(2030, 1, 1)
    assert 'Events indexed (1, 1 unchanged' in idx.run()
    assert idx.names('reunion', sort='newest') == ['ev1', 'ev2']


def test_new_text_is_reindexed(quest_index):
    idx = quest_index()
    (idx.src / 'text_store' / 's1.json').write_text('{"text": "zeppelin"}', encoding='utf-8')
    idx.run()
    assert idx.names('zeppelin') == ['acme']


def test_removed_entry_is_purged(quest_index):
    idx = quest_index()
    del idx.quest.events['event.ev2']
    assert 'Purged 1 stale entries' in idx.run()
    assert idx.names('reunion') == ['ev1']


def test_old_schema_is_rebuilt(quest_index):
    idx = quest_index()
    db = xapian.WritableDatabase(idx.path, xapian.DB_OPEN)
    db.set_metadata('schema_version', '1')
    db.close()
    assert 'Index schema changed (1 -> 3)' in idx.run()


def test_automatic_compaction(quest_index):
    idx = quest_index()
    idx.indexer.COMPACT_EVERY = 2
    assert 'Index compacted' in idx.run()
    assert idx.indexer.doc_count() == 6


def test_compact(quest_index):
    idx = quest_index()
    said = []
    assert idx.indexer.compact(progress_callback=said.append) is True
    assert 'Index compacted' in said[-1]
    assert idx.names('paris') == ['paris']


def test_compact_without_index(tmp_path):
    said = []
    assert xapianlib.XapianIndexer(str(tmp_path / 'none')).compact(said.append) is False
    assert 'No index to compact' in said[0]


def test_stats_and_facets(quest_index, capsys):
    idx = quest_index()
    idx.indexer.get_stats()
    out = capsys.readouterr().out
    assert 'Number of documents: 6' in out and 'Embeddings: none stored' in out
    indexer = idx.indexer
    assert indexer.get_facet_terms(indexer.PREFIX_CATS)[:2] == ['alpha', 'beta']
    assert indexer.get_facet_terms(indexer.PREFIX_COUNTRY) == ['fr']


def test_doc_count_unreadable(tmp_path):
    assert xapianlib.XapianIndexer(str(tmp_path / 'none')).doc_count() is None


def test_index_directory(tmp_path, capsys):
    pages = tmp_path / 'html'
    pages.mkdir()
    (pages / 'a.html').write_text('<html><head><title>Titre zeppelin</title>'
        '<style>s</style><script>secret()</script></head><body>contenu</body></html>',
        encoding='utf-8')
    (pages / 'dossier.html').mkdir()       # illisible : signalé, pas bloquant
    indexer = xapianlib.XapianIndexer(str(tmp_path / 'db'))
    indexer.index_directory(str(pages))
    assert '1 fichiers indexés' in capsys.readouterr().out
    db = xapian.Database(str(tmp_path / 'db'))
    terms = {item.term.decode() for item in db.allterms()}
    assert 'zeppelin' in terms and 'secret' not in terms


def test_context_helpers():
    text = 'un deux trois quatre'
    assert xapianlib.context_data('trois', text, distance=6, highlighted='[%s]') == ' deux [trois] '
    assert xapianlib.context_data('un deux', text, distance=100) == text + '...' + text
    assert xapianlib.context_data('absent', text) == ''
    assert xapianlib.context_url('a', 'abc', highlighted='[%s]') == '[abc]'
    assert xapianlib.context_url('z', 'abc', highlighted='[%s]') == 'abc'


def test_stemmer_for_long_query(quest_index, monkeypatch):
    """La langue d'une requête longue et sûre remplace celle du site."""
    import sys
    from types import SimpleNamespace
    indexer = quest_index(index=False).indexer
    query = 'the meetings were being organised'

    def detect(language, probability):
        monkeypatch.setitem(sys.modules, 'langdetect', SimpleNamespace(
            detect_langs=lambda text: [SimpleNamespace(lang=language, prob=probability)]))
        monkeypatch.setitem(sys.modules, 'pycountry', SimpleNamespace(languages=SimpleNamespace(
            get=lambda alpha_2: {'en': SimpleNamespace(name='English'),
                'xx': SimpleNamespace(name='Inconnue')}.get(alpha_2))))
        return str(indexer._stemmer_for_query(query))

    assert 'english' in detect('en', 0.99)
    for language, probability in (('en', 0.5), ('zz', 0.99), ('xx', 0.99)):
        assert 'french' in detect(language, probability)
    monkeypatch.setitem(sys.modules, 'langdetect', None)
    assert 'french' in str(indexer._stemmer_for_query(query))


def test_youtube_channel(quest_index):
    """Vérifie avec une vraie base l'indexation des chaînes."""
    rst = RST + '''
.. osint:ytchannel:: chaine
   :label: Ma chaîne
   :url: https://youtube.com/@chaine
   :country: FR
'''
    idx = quest_index(rst, plugins=['youtube'], index=False)
    idx.app.config.osint_youtube_store = 'youtube_store'
    idx.app.config.osint_youtube_cache = 'youtube_cache'
    idx.run()
    assert idx.names('chaîne') == ['chaine']
    assert 'Index terminated: 0 entries added' in idx.run()


# --- Défauts connus -----------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="la directive country n'accepte pas "
    ":country: et add_value() reçoit None : aucun pays n'est indexé")
def test_country_is_indexed(quest_index):
    assert quest_index(RST + COUNTRY).names('France') == ['FR']


@pytest.mark.parametrize('field', ['author', 'title', 'excerpt'])
@pytest.mark.xfail(strict=True, reason="auteur, titre et résumé sont indexés "
    "sans sanitize(), contrairement aux requêtes")
def test_accented_metadata(quest_index, field):
    idx = quest_index(texts={'s1': {field: 'Résumé'}})
    assert idx.names('Résumé') == ['acme']


@pytest.mark.xfail(strict=True, reason="add_value() reçoit None : l'objet "
    "sans :country: n'est jamais indexé")
def test_object_without_country(quest_index):
    idx = quest_index(RST + COUNTRYLESS)
    assert idx.names('Sans pays') == ['nulle']


@pytest.mark.xfail(strict=True, reason="snippet() renvoie des bytes : la page "
    "affiche b'...' et des séquences \\xc3\\xa9")
def test_context_is_text(quest_index):
    idx = quest_index(texts={'s1': {'text': 'réunion à quai'}})
    item = idx.indexer.search('quai', load_json=True, highlighted=HIGHLIGHT)['results'][0]
    assert isinstance(item['context'], str)


@pytest.mark.xfail(strict=True, reason="sans load_json, la liste d'adresses est "
    "parcourue caractère par caractère")
def test_urls_without_load_json(quest_index):
    item = quest_index().indexer.search('globex')['results'][0]
    assert item['url'] == [('http://example.com/1', 'http://example.com/1')]
