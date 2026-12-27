# -*- encoding: utf-8 -*-
"""Extension d'une requête aux ``altlabels``, sur une vraie base Xapian."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from xapian_helpers import HIGHLIGHT, quest_index, xapian, xapianlib  # noqa: F401

from sphinxcontrib.osint import xapian_aliases as aliases  # noqa: E402

RST = '''
Alias
=====

.. osint:ident:: deripaska
   :label: Oleg Deripaska
   :altlabels: Oleg Vladimirovitch Deripaska
   :country: RU

.. osint:ident:: kisliak
   :label: Sergueï Kisliak
   :altlabels: Sergueï Ivanovitch Kisliak|Sergey Ivanovich Kislyak
   :country: RU

.. osint:ident:: chepiga
   :label: Anatoly Chepiga
   :altlabels: Anatoly Vladimirovich Chepiga|Ruslan Boshirov|Andrei Boshirov
   :country: RU

.. osint:event:: washington
   :label: Rencontre à Washington
   :description: Sergey Ivanovich Kislyak reçoit des conseillers
   :country: US
   :begin: 2016-12-01

.. osint:event:: salisbury
   :label: Affaire de Salisbury
   :description: Ruslan Boshirov arrive en train
   :country: GB
   :begin: 2018-03-04

.. osint:event:: autre
   :label: Conférence
   :description: Sergey Lavrov et Ivanovich Petrov se rencontrent
   :country: RU
   :begin: 2019-01-01
'''


@pytest.fixture
def idx(quest_index):
    return quest_index(RST)


@pytest.mark.parametrize('query, expected', [
    ('Sergueï Kisliak', ['kisliak', 'washington']),
    ('serguei kisliak', ['kisliak', 'washington']),
    ('Sergey Ivanovich Kislyak', ['kisliak', 'washington']),
    ('Anatoly Chepiga', ['chepiga', 'salisbury']),
    ('Andrei Boshirov', ['chepiga', 'salisbury']),
    ('RUSLAN BOSHIROV,', ['chepiga', 'salisbury']),
    ('Oleg Vladimirovitch Deripaska', ['deripaska']),
])
def test_any_name_finds_all(idx, query, expected):
    assert sorted(idx.names(query)) == expected


def test_without_expansion(idx):
    assert idx.names('Sergueï Kisliak', op='AND', expand=False) == ['kisliak']


def test_names_are_searched_as_phrases(idx):
    # « Sergey Lavrov … Ivanovich Petrov » ne doit pas remonter
    assert 'autre' not in idx.names('Sergueï Kisliak')


def test_surname_alone_is_not_expanded(idx):
    result = idx.indexer.search('Kisliak', load_json=True)
    assert result['expanded'] == [] and [r['name'] for r in result['results']] == ['kisliak']


@pytest.mark.parametrize('op, expected', [
    ('AND', ['washington']),
    ('OR', ['autre', 'kisliak', 'washington']),
])
def test_rest_of_query(idx, op, expected):
    query = 'Sergueï Kisliak conseillers Petrov' if op == 'OR' else 'conseillers Sergueï Kisliak'
    assert sorted(idx.names(query, op=op)) == expected


def test_two_names(idx):
    result = idx.indexer.search('Anatoly Chepiga Sergueï Kisliak', load_json=True)
    assert [item['match'] for item in result['expanded']] == ['Anatoly Chepiga', 'Sergueï Kisliak']
    assert result['total'] == 4


def test_filters_and_sort(idx):
    assert idx.names('Sergueï Kisliak', types='events') == ['washington']
    assert idx.names('Anatoly Chepiga', countries='gb', sort='oldest') == ['salisbury']


def test_fuzzy_keeps_other_names(idx):
    names = idx.names('Anatoly Chepiga', use_fuzzy=True, fuzzy_threshold=60)
    assert sorted(names) == ['chepiga', 'salisbury']


def test_expansion_is_reported(idx):
    found = idx.indexer.search('Sergueï Kisliak', load_json=True, highlighted=HIGHLIGHT)
    assert found['query_string'].count(' OR ') == 2
    assert [item['labels'] for item in found['expanded']] == [[
        'Sergueï Kisliak', 'Sergueï Ivanovitch Kisliak', 'Sergey Ivanovich Kislyak']]


def test_source_text_is_reached(quest_index):
    rst = RST + '''
.. osint:source:: s1
   :label: Article
   :url: http://example.com/1
   :country: FR

.. osint:org:: journal
   :label: Journal
   :country: FR
   :sources: s1
'''
    idx = quest_index(rst, texts={'s1': {'text': 'Selon Andreï Boshirov, rien. Sergueï Kisliak aussi.',
        'author': 'Sergueï Ivanovitch Kisliak'}})
    assert 'journal' in idx.names('Anatoly Chepiga')
    assert 'journal' in idx.names('Sergey Ivanovich Kislyak')
    # l'autre nom est surligné dans l'extrait
    found = idx.indexer.search('Sergey Ivanovich Kislyak', load_json=True,
        highlighted=HIGHLIGHT, distance=200)['results']
    context = next(r['context'] for r in found if r['name'] == 'journal')
    text = context.decode().replace('</span>', '')
    text = text.replace('<span class="highlighted">', '[')
    assert '[Sergueï [Kisliak aussi' in text and '[Boshirov' not in text


def test_table_follows_the_quest(idx):
    del idx.quest.idents['ident.chepiga']
    idx.run()
    assert idx.names('Anatoly Chepiga') == []
    assert idx.names('Sergueï Kisliak')


def test_unreadable_table(idx):
    db = xapian.WritableDatabase(idx.path, xapian.DB_OPEN)
    db.set_metadata(aliases.METADATA_KEY, '{cassé')
    db.close()
    assert idx.names('Sergueï Kisliak', expand=True) == ['kisliak']


# -- fonctions ----------------------------------------------------------------

TABLE = aliases.load_table('[["Jean-Pierre Martin", "JPM"], ["JPM", "J. P. Morgan"], '
    '["New York", "NYC"], ["York", "Eboracum"]]')


@pytest.mark.parametrize('query, rest, found', [
    ('jean pierre martin', '', ['jean pierre martin']),
    ('Jean-Pierre Martin à New York', 'à', ['Jean-Pierre Martin', 'New York']),
    ('vieux York', 'vieux', ['York']),
    ('martin', 'martin', []),
    ('« JPM »', '« »', ['JPM']),
])
def test_split_query(query, rest, found):
    remainder, matches = aliases.split_query(query, TABLE)
    assert (remainder, [text for text, _ in matches]) == (rest, found)


@pytest.mark.parametrize('query', ['"JPM"', 'JPM AND York', 'york NOT JPM', 'a -JPM',
    '+JPM', 'title:JPM'])
def test_explicit_query_is_unchanged(query):
    assert aliases.split_query(query, TABLE) == (query, [])


def test_shared_name_merges_groups():
    assert aliases.split_query('JPM', TABLE)[1] == [
        ('JPM', ['Jean-Pierre Martin', 'JPM', 'J. P. Morgan'])]


def test_build_groups():
    def entry(label, altlabels):
        return SimpleNamespace(slabel=label, altlabels=altlabels)
    quest = SimpleNamespace(countries={'c': entry('France', 'République française')},
        cities={}, orgs={'o': entry('ACME', None)},
        idents={'i': entry('Bob', 'bob|  |!!|Robert')})
    assert aliases.build_groups(quest) == [['France', 'République française'], ['Bob', 'Robert']]


def test_variants():
    assert aliases.variants('JPM et moi', [('JPM', ['JPM', 'Morgan'])]) == \
        ['JPM et moi', 'Morgan et moi']
