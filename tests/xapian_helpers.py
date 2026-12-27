# -*- encoding: utf-8 -*-
"""Aides pour les tests qui utilisent un **vrai** Xapian.

``pip`` ne fournit pas les liaisons : installer le paquet système
(``apt install python3-xapian``) et créer l'environnement avec
``--system-site-packages``. Sans elles, ces tests sont ignorés.
"""
from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

import pytest

xapian = pytest.importorskip('xapian')
pytest.importorskip('rapidfuzz')
np = pytest.importorskip('numpy')

from sphinxcontrib.osint import xapianlib  # noqa: E402

# Tous les objets ont un :country:, sans quoi ils ne sont pas indexés (cf. les
# défauts connus). Un pays n'accepte pas cette option : il est ajouté à part.
RST = '''
Index
=====

.. osint:city:: paris
   :label: Paris
   :country: FR

.. osint:source:: s1
   :label: Source une
   :url: http://example.com/1

.. osint:source:: s2
   :label: Source deux
   :link: http://example.com/2
   :country: FR

.. osint:org:: acme
   :label: ACME
   :altlabels: Globex|Compagnie Initech
   :cats: alpha
   :country: FR
   :sources: s1

.. osint:ident:: bob
   :label: Bob Martin
   :description: Un informateur
   :cats: beta
   :country: FR
   :sources: s2

.. osint:ident:: bobby
   :label: Bob Martins
   :country: FR

.. osint:event:: ev1
   :label: Réunion secrète
   :description: Une rencontre discrète
   :cats: alpha
   :country: FR
   :begin: 2024-01-01

.. osint:event:: ev2
   :label: Réunion publique
   :description: Une rencontre ouverte
   :cats: beta
   :country: FR
   :begin: 2025-06-01
'''

COUNTRY = '''
.. osint:country:: FR
   :label: France
'''

HIGHLIGHT = '<span class="highlighted">%s</span>'


class FakeEmbedder:
    """Vecteurs déterministes : un mot = une dimension (par empreinte)."""

    name = 'fake:hash'
    query_prefix = doc_prefix = ''
    DIM = 32

    def __init__(self):
        self.embedded = []
        self.error = None

    def describe(self):
        return ['Embedder de test']

    def check(self, timeout=5):
        if self.error:
            return False, ['injoignable']
        return True, ['joignable']

    def ping(self, timeout=2):
        return (False, 'coupé') if self.error else (True, '')

    def embed(self, texts, kind='doc'):
        if self.error:
            raise self.error
        self.embedded.extend(texts)
        out = np.zeros((len(texts), self.DIM), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in text.lower().split():
                out[row, hashlib.md5(word.encode()).digest()[0] % self.DIM] += 1
            out[row] /= np.linalg.norm(out[row]) or 1
        return out


@pytest.fixture
def quest_index(build_osint, tmp_path):
    """Fabrique : construit la quête puis l'indexe dans une vraie base."""
    def _make(rst=RST, texts=None, analyses=None, index=True, language='French', **kwargs):
        result = build_osint(rst, plugins=kwargs.pop('plugins', ()))
        for folder, files in (('text_store', texts), ('analyse_store', analyses)):
            (result.src / folder).mkdir(exist_ok=True)
            for name, data in (files or {}).items():
                (result.src / folder / f'{name}.json').write_text(
                    json.dumps(data), encoding='utf-8')
        config = SimpleNamespace(
            osint_text_enabled=True, osint_text_store='text_store',
            osint_text_cache='text_cache',
            osint_analyse_enabled=True, osint_analyse_store='analyse_store',
            osint_analyse_cache='analyse_cache')
        app = SimpleNamespace(config=config, srcdir=str(result.src))
        path = str(tmp_path / 'xapian')
        indexer = xapianlib.XapianIndexer(path, language=language, app=app, **kwargs)
        messages = []

        def run(quest=None):
            del messages[:]
            indexer.index_quest(quest or result.quest, progress_callback=messages.append)
            return '\n'.join(messages)

        if index:
            run()

        def names(query, **options):
            found = indexer.search(query, load_json=True, **options)
            return [item['name'] for item in found['results']]

        return SimpleNamespace(indexer=indexer, quest=result.quest, app=app,
            src=result.src, path=path, run=run, names=names, messages=messages)
    return _make
