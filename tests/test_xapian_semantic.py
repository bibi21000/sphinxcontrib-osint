# -*- encoding: utf-8 -*-
"""Recherche sémantique : ``semanticlib`` et sa partie dans ``xapianlib``.

L'embedder est factice et les serveurs Ollama / Lemonade sont simulés.
"""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from xapian_helpers import FakeEmbedder, np, quest_index, xapian, xapianlib  # noqa: F401

from sphinxcontrib.osint import semanticlib as sem  # noqa: E402

requests = pytest.importorskip('requests')


@pytest.fixture
def embedder():
    return FakeEmbedder()


@pytest.fixture
def idx(quest_index, embedder):
    return quest_index(embedder=embedder)


def search(idx, query, **kwargs):
    return idx.indexer.search(query, semantic=True, load_json=True, **kwargs)


# -- avec un index ------------------------------------------------------------

def test_vectors_are_built_once(idx, embedder):
    assert len(embedder.embedded) == 6
    del embedder.embedded[:]
    assert 'Embeddings: 0 documents updated' in idx.run()
    assert not embedder.embedded


def test_hybrid_search(idx):
    result = search(idx, 'réunion rencontre')
    assert result['semantic'] is True
    assert {r['name'] for r in result['results'][:2]} == {'ev1', 'ev2'}
    assert result['results'][0]['semantic_score'] > 0
    assert search(idx, 'réunion rencontre')['results'][0]['name'] == result['results'][0]['name']
    assert [r['name'] for r in search(idx, 'réunion', sort='newest')['results'][:2]] == ['ev2', 'ev1']
    assert [r['name'] for r in search(idx, 'réunion', cats='alpha', types='events')['results']] == ['ev1']


@pytest.mark.parametrize('query, options', [
    ('"réunion secrète"', {}), ('réunion', {'op': 'AND'}), ('', {})])
def test_strict_queries_stay_lexical(idx, query, options):
    assert search(idx, query, **options)['semantic'] is False


def test_failure_falls_back_to_lexical(idx, embedder):
    embedder.error = RuntimeError('tombé')
    result = search(idx, 'réunion')
    assert result['semantic'] is False and result['total'] == 2
    # coupe-circuit : pas de nouvel essai immédiat
    embedder.error = None
    with pytest.raises(RuntimeError, match='indisponible'):
        idx.indexer.semantic._embed_query('autre')


def test_status(idx, embedder):
    assert idx.indexer.semantic_status() == (True, '')
    idx.indexer.semantic._status_cache = (0.0, None)
    embedder.error = RuntimeError()
    assert 'injoignable' in idx.indexer.semantic_status()[1]


@pytest.mark.parametrize('kwargs, reason', [
    ({}, 'aucun embedder configuré'),
    ({'embedder': FakeEmbedder()}, 'pas encore de vecteurs')])
def test_status_without_vectors(quest_index, kwargs, reason):
    idx = quest_index(index=False)
    idx.run()
    other = xapianlib.XapianIndexer(idx.path, **kwargs)
    assert reason in other.semantic_status()[1]


def test_other_model(idx):
    other = FakeEmbedder()
    other.name = 'fake:autre'
    indexer = xapianlib.XapianIndexer(idx.path, language='French', app=idx.app, embedder=other)
    assert 'autre modèle' in indexer.semantic_status()[1]
    said = []
    assert indexer.embed(said.append) == 6
    assert "modèle d'embedding changé" in '\n'.join(said)


def test_embed_command_path(idx, embedder, quest_index):
    said = []
    assert idx.indexer.embed(said.append) == 0
    embedder.error = RuntimeError('tombé')
    assert idx.indexer.embed(said.append) is None
    assert 'unavailable' in said[-1]
    plain = xapianlib.XapianIndexer(idx.path)
    assert plain.embed(said.append) is None and 'No embedder' in said[-1]
    empty = xapianlib.XapianIndexer(idx.path + '.none', embedder=FakeEmbedder())
    assert empty.embed(said.append) is None and 'run `build` first' in said[-1]


def test_build_survives_embedding_failure(quest_index, embedder):
    embedder.error = RuntimeError('tombé')
    idx = quest_index(embedder=embedder)
    assert 'Index terminated: 6 entries added' in '\n'.join(idx.messages)
    assert idx.names('paris') == ['paris']
    assert 'lexicale se poursuit' in '\n'.join(idx.messages)


def set_vector(idx, blob, keep_hash=True):
    db = xapian.WritableDatabase(idx.path, xapian.DB_OPEN)
    doc = db.get_document(1)
    doc.add_value(sem.SLOT_EMBED, blob)
    if not keep_hash:
        doc.remove_value(sem.SLOT_EMBHASH)
    db.replace_document(1, doc)
    db.close()


def repair(idx, **kwargs):
    said = []
    result = idx.indexer.repair(progress_callback=said.append, **kwargs)
    return result, '\n'.join(said)


@pytest.mark.parametrize('blob, keep_hash, reason', [
    (b'abc', True, 'not a multiple'),
    (np.full(32, np.nan, np.float16).tobytes(), True, 'NaN'),
    (np.zeros(32, np.float16).tobytes(), True, 'not normalised'),
    (sem.pack_vectors(np.eye(13, 32)), True, 'max 12 chunks'),
    (sem.pack_vectors(np.eye(2, 32)), True, '2 vector(s) stored, 1 expected'),
    (sem.pack_vectors(np.eye(1, 32)), False, 'without embedding hash'),
])
def test_damaged_vectors(idx, blob, keep_hash, reason):
    set_vector(idx, blob, keep_hash)
    result, said = repair(idx, check_only=True)
    assert result['status'] == 'damaged' and reason in said
    result, said = repair(idx)
    assert result['status'] == 'repaired' and result['embed_todo'] == 1, said
    assert idx.indexer.embed(lambda line: None) == 1
    assert repair(idx)[0]['status'] == 'healthy'


def test_compact_prunes_vectors(idx):
    set_vector(idx, b'abc')
    said = []
    assert idx.indexer.compact(said.append) is True
    assert any('unusable vectors removed on 1' in line for line in said)
    del said[:]
    idx.indexer.compact(said.append)
    assert any('nothing to prune' in line for line in said)
    writer = xapian.WritableDatabase(idx.path, xapian.DB_OPEN)
    assert idx.indexer._prune_embeddings(said.append) is None
    writer.close()


def test_drop_all(idx):
    result, _ = repair(idx, drop_embeddings=True)
    assert result['status'] == 'repaired' and result['embed_todo'] == 6
    assert idx.indexer.semantic_status()[0] is False


def test_probe_and_stats(idx, embedder, capsys):
    said = []
    assert idx.indexer.probe_embedder(32, said.append)
    assert not idx.indexer.probe_embedder(64, said.append)
    embedder.error = RuntimeError('tombé')
    assert not idx.indexer.probe_embedder(0, said.append)
    assert xapianlib.XapianIndexer(idx.path).probe_embedder(32)
    idx.indexer.get_stats()
    out = capsys.readouterr().out
    assert '6 vectors on 6 documents' in out and 'configured embedder: fake:hash' in out
    embedder.name = 'fake:autre'
    idx.indexer.get_stats()
    assert 'another model' in capsys.readouterr().out
    xapianlib.XapianIndexer(idx.path).get_stats()
    assert 'configured embedder: none' in capsys.readouterr().out


def test_config_builds_embedder(tmp_path):
    config = SimpleNamespace(osint_xapian_embedder='ollama:bge-m3',
        osint_ollama_url='serveur:1', osint_xapian_embed_batch=4,
        osint_xapian_embed_workers=3, osint_ollama_keep_alive='1m')
    embedder = xapianlib.XapianIndexer(str(tmp_path), config=config).semantic.embedder
    assert (embedder.url, embedder.batch_size, embedder.workers, embedder.keep_alive) == \
        ('http://serveur:1', 4, 3, '1m')


# -- fonctions et embedders ---------------------------------------------------

def test_chunk_text():
    assert sem.chunk_text('  ') == []
    assert sem.chunk_text('a  b') == ['a b']
    chunks = sem.chunk_text('Une phrase. ' * 100, max_chars=100, overlap=10, max_chunks=3)
    assert len(chunks) == 3 and all(len(c) <= 100 for c in chunks)


def test_rrf():
    assert [i for i, _ in sem.rrf_fuse([[1, 2], [2, 3]])] == [2, 1, 3]


@pytest.mark.parametrize('spec, cls, name, url', [
    ('ollama:', sem.OllamaEmbedder, 'ollama:bge-m3', 'http://127.0.0.1:11434'),
    ('ollama:m@h:1/', sem.OllamaEmbedder, 'ollama:m', 'http://h:1'),
    ('lemonade:', sem.LemonadeEmbedder, 'lemonade:nomic-embed-text-v1-GGUF',
        'http://127.0.0.1:13305/v1'),
    ('lemonade:m@h:1/api/v1', sem.LemonadeEmbedder, 'lemonade:m', 'http://h:1/api/v1'),
])
def test_make_embedder(spec, cls, name, url):
    embedder = sem.make_embedder(spec)
    assert isinstance(embedder, cls) and (embedder.name, embedder.url) == (name, url)
    assert any(url in line for line in embedder.describe())


def test_unknown_embedder():
    with pytest.raises(ValueError):
        sem.make_embedder('autre:x')


class Reply:
    def __init__(self, data=None, status=200):
        self.data, self.status_code = data or {}, status

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)


class Server:
    """Ollama et Lemonade réunis."""

    def __init__(self, monkeypatch):
        self.failures = []
        self.batches = []
        self.models = ['bge-m3:latest']
        self.broken = set()
        server = self

        class Session:
            def mount(self, *args):
                pass

            def post(self, url, json, timeout):
                return server.post(url, json)
        monkeypatch.setattr(requests, 'Session', Session)
        monkeypatch.setattr(requests, 'get', self.get)
        monkeypatch.setattr(sem.time, 'sleep', lambda seconds: None)

    def get(self, url, timeout):
        path = url.rsplit('/', 1)[1]
        if path in self.broken:
            raise requests.ConnectionError(path)
        return Reply({'version': '1', 'models': [{'name': n} for n in self.models],
            'data': [{'id': n} for n in self.models]})

    def post(self, url, body):
        if self.failures:
            failure = self.failures.pop(0)
            if isinstance(failure, Exception):
                raise failure
            return Reply(status=failure)
        texts = body['input']
        self.batches.append(texts)
        vectors = [[float(len(t)), 1.0] for t in texts]
        if url.endswith('/api/embed'):
            return Reply({'embeddings': vectors})
        return Reply({'data': [{'index': i, 'embedding': v}
            for i, v in reversed(list(enumerate(vectors)))]})


@pytest.fixture
def server(monkeypatch):
    return Server(monkeypatch)


@pytest.mark.parametrize('spec, workers', [('ollama:bge-m3', 1), ('lemonade:bge-m3:latest', 3)])
def test_batches_keep_order(server, spec, workers):
    embedder = sem.make_embedder(spec, batch_size=2, workers=workers)
    texts = ['aa', 'a', 'aaaaa', 'aaa', 'aaaa']
    vectors = embedder.embed(texts)
    assert len(server.batches) == 3
    ratios = [round(float(v[0] / v[1])) for v in vectors]
    assert ratios == [len(t) for t in texts]
    assert embedder.embed([]).shape == (0, 0)
    assert embedder.embed_query('ab').shape == (2,)


def test_retries(server):
    embedder = sem.make_embedder('ollama:bge-m3')
    server.failures = [requests.ConnectionError(), 503]
    assert len(embedder.embed(['a'])) == 1
    server.failures = [requests.ConnectionError()] * 3   # lot coupé en deux
    assert len(embedder.embed(['a', 'b'])) == 2
    server.failures = [500] * 3
    with pytest.raises(requests.HTTPError):
        embedder.embed(['a'])
    server.failures = [404]
    with pytest.raises(requests.HTTPError):
        embedder.embed(['a'])
    assert not server.failures


@pytest.mark.parametrize('spec, route', [('ollama:bge-m3', 'tags'), ('lemonade:absent', 'models')])
def test_check_and_ping(server, spec, route):
    embedder = sem.make_embedder(spec)
    assert embedder.ping() == (True, '')
    ok, lines = embedder.check()
    assert ok, lines
    server.failures = [404]
    ok, lines = embedder.check()
    assert not ok and 'ÉCHOUÉ' in lines[-1]
    server.broken = {'version', 'models'}
    assert embedder.ping()[0] is False
    ok, lines = embedder.check()
    assert not ok and 'INJOIGNABLE' in lines[0]


def test_ollama_model_checks(server):
    server.models = ['autre']
    ok, lines = sem.make_embedder('ollama:bge-m3').check()
    assert not ok and 'ABSENT' in lines[-1]
    server.broken = {'tags'}
    ok, lines = sem.make_embedder('ollama:bge-m3').check()
    assert ok and 'indisponible' in lines[1]


@pytest.mark.parametrize('spec', ['ollama:m', 'lemonade:m'])
def test_wrong_vector_count(server, spec, monkeypatch):
    monkeypatch.setattr(server, 'post',
        lambda url, body: Reply({'embeddings': [], 'data': []}))
    with pytest.raises(ValueError, match='0 vecteurs'):
        sem.make_embedder(spec).embed(['a'])


@pytest.mark.parametrize('spec', ['ollama:m', 'lemonade:m'])
def test_ping_without_requests(monkeypatch, spec):
    monkeypatch.setitem(sys.modules, 'requests', None)
    assert 'requests' in sem.make_embedder(spec).ping()[1]


def test_sentence_transformers(monkeypatch):
    class Model:
        def __init__(self, name):
            self.name = name

        def encode(self, texts, batch_size, normalize_embeddings):
            return np.ones((len(texts), 4), np.float32)
    monkeypatch.setitem(sys.modules, 'sentence_transformers',
        SimpleNamespace(SentenceTransformer=Model))
    embedder = sem.make_embedder('st:', batch_size=8)
    assert embedder.name == 'st:intfloat/multilingual-e5-base'
    assert embedder.embed(['a'], kind='query').shape == (1, 4)
    assert any('e5-base' in line for line in embedder.describe())
