"""``bs_detect`` : Bluesky et serveurs LLM simulés."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

pd = pytest.importorskip('pandas')
requests = pytest.importorskip('requests')

from sphinxcontrib.osint.scripts import bs_detect as script  # noqa: E402


class Reply:
    def __init__(self, data=None, status=200):
        self.data, self.status_code = data or {}, status

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


def post_item(text, reply=False, repost=False):
    item = {'post': {'uri': f'at://{text}', 'record': {'text': text, 'createdAt': 'x'}}}
    if reply:
        item['reply'] = {}
    if repost:
        item['reason'] = {'$type': 'app.bsky.feed.defs#reasonRepost'}
    return item


class Server:
    """Bluesky, Ollama et Lemonade réunis."""

    def __init__(self):
        self.pages = [{'feed': [post_item('un ' * 50), post_item('deux ' * 50)]}]
        self.models = ['qwen2.5:7b']
        self.down = False
        self.statuses = []
        self.posted = []
        self.content = '{"probability": 0.95}'

    def get(self, url, params=None, timeout=None):
        if self.down:
            raise requests.ConnectionError('coupé')
        if url == script.BSKY_PUBLIC_API:
            return Reply(self.pages[int(params.get('cursor', 0))])
        return Reply({'models': [{'name': n} for n in self.models],
                      'data': [{'id': n} for n in self.models]})

    def post(self, url, json, timeout):
        self.posted.append((url, dict(json)))
        if self.statuses:
            return Reply(status=self.statuses.pop(0))
        message = {'content': self.content}
        return Reply({'message': message, 'choices': [{'message': message}]})


@pytest.fixture
def server(monkeypatch, tmp_path):
    server = Server()
    monkeypatch.setattr(script, 'requests', SimpleNamespace(get=server.get,
        post=server.post, RequestException=requests.RequestException))
    monkeypatch.setattr(script, 'time', SimpleNamespace(sleep=lambda s: None))
    monkeypatch.delenv('OSINT_HOME', raising=False)
    monkeypatch.delenv('OLLAMA_HOST', raising=False)
    monkeypatch.chdir(tmp_path)
    return server


def run(*args, code=0):
    result = CliRunner().invoke(script.cli, list(args))
    assert result.exit_code == code, result.output + repr(result.exception)
    return result.output


# -- fonctions ----------------------------------------------------------------

@pytest.mark.parametrize('url, expected', [
    ('h:1', 'http://h:1/v1'), ('https://h/api/v1/', 'https://h/api/v1')])
def test_openai_base_url(url, expected):
    assert script._openai_base_url(url) == expected


@pytest.mark.parametrize('text', [
    '{"probability": 0.5}',
    '<think>{"probability": 1}</think> {"probability": 0.5}',
    '```json\n{"probability": 0.5}\n```',
    'probability = 0.5',
    '{cassé} probability: 0.5',
])
def test_extract_json(text):
    assert script._extract_json(text) == {'probability': 0.5}


@pytest.mark.parametrize('text', ['', None, '[1]', 'rien'])
def test_extract_json_fails(text):
    with pytest.raises(ValueError):
        script._extract_json(text)


@pytest.mark.parametrize('spec, expected', [
    ('lemonade:m@h:1', ('lemonade', 'h:1')), ('Ollama:m', ('ollama', None)),
    ('sans', (None, None)), (None, (None, None))])
def test_split_embedder(spec, expected):
    assert script._split_embedder(spec) == expected


@pytest.mark.parametrize('backend, conf, expected', [
    ('auto', {}, ('ollama', None)),
    ('auto', {'embedder': 'lemonade:m@h'}, ('lemonade', 'h')),
    ('auto', {'ollama_url': 'o'}, ('ollama', 'o')),
    ('auto', {'lemonade_url': 'l'}, ('lemonade', 'l')),
    ('ollama', {'embedder': 'lemonade:m@h', 'ollama_url': 'o'}, ('ollama', 'o')),
])
def test_resolve_backend(backend, conf, expected):
    assert script._resolve_backend(backend, conf) == expected


@pytest.mark.parametrize('value, expected', [(7, 1.0), (-1, 0.0), (0.3, 0.3)])
def test_score_is_clamped(value, expected):
    client = SimpleNamespace(chat_json=lambda *args: {'probability': value})
    assert script._score(client, 'm', 'q', 't') == expected


def test_score_gives_up(monkeypatch, capsys):
    waits = []
    monkeypatch.setattr(script, 'time', SimpleNamespace(sleep=waits.append))

    def fail(*args):
        raise ValueError('illisible')
    assert script._score(SimpleNamespace(chat_json=fail), 'm', 'q', 't') == 0.0
    assert waits == [1.5, 3.0, 4.5] and 'échec après 3' in capsys.readouterr().err


# -- configuration Sphinx -----------------------------------------------------

def test_conf_without_project(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv('OSINT_HOME', raising=False)
    assert script._load_osint_conf(None) == {}
    assert capsys.readouterr().err == ''
    assert script._load_osint_conf(str(tmp_path)) == {}
    assert 'introuvable' in capsys.readouterr().err


def test_conf_from_project(tmp_path, monkeypatch, capsys):
    from sphinxcontrib.osint import scripts
    (tmp_path / 'Makefile').write_text('SOURCEDIR = .\nBUILDDIR = build\n')
    config = SimpleNamespace(osint_ollama_url='serveur')
    monkeypatch.setattr(scripts, 'get_app', lambda **kwargs: SimpleNamespace(config=config))
    assert script._load_osint_conf(str(tmp_path)) == {
        'embedder': None, 'ollama_url': 'serveur', 'lemonade_url': None}

    def fail(**kwargs):
        raise RuntimeError('cassé')
    monkeypatch.setattr(scripts, 'get_app', fail)
    assert script._load_osint_conf(str(tmp_path)) == {}
    assert 'impossible (RuntimeError' in capsys.readouterr().err


# -- serveurs -----------------------------------------------------------------

def test_client_hosts(server):
    client, model = script._get_client('auto', 'h:1/', None, None)
    assert (client.host, model) == ('http://h:1', 'qwen2.5:7b')
    server.models = ['m']
    client, _ = script._get_client('lemonade', None, 'm', None)
    assert client.host == script.DEFAULT_LEMONADE_URL


@pytest.mark.parametrize('backend', ['ollama', 'lemonade'])
def test_server_down(server, backend, capsys):
    server.down = True
    with pytest.raises(SystemExit):
        script._get_client(backend, None, 'm', None)
    assert 'Impossible de joindre' in capsys.readouterr().err


def test_missing_ollama_model(server, capsys):
    server.models = []
    with pytest.raises(SystemExit):
        script._get_client('ollama', None, 'absent', None)
    assert 'ollama pull absent' in capsys.readouterr().err


def test_lemonade_models(server, capsys):
    server.models = ['autre']
    with pytest.raises(SystemExit):
        script._get_client('lemonade', None, None, None)
    assert '--model est obligatoire' in capsys.readouterr().err
    script._get_client('lemonade', None, 'absent', None)
    assert 'tentative quand même' in capsys.readouterr().err


def test_lemonade_without_json_schema(server):
    server.statuses = [400]
    client = script.LemonadeClient('h')
    assert client.chat_json('m', 's', 'u', {}) == {'probability': 0.95}
    assert ['response_format' in body for _, body in server.posted] == [True, False]
    client.chat_json('m', 's', 'u', {})
    assert 'response_format' not in server.posted[-1][1]


# -- commandes ----------------------------------------------------------------

def test_download(server):
    server.pages = [
        {'feed': [post_item('a'), post_item('r', reply=True), post_item('p', repost=True)],
         'cursor': '1'},
        {'feed': [post_item('b')], 'cursor': '2'},
        {'feed': []}]
    run('download', '--handle', 'x', '-o', 'p.csv')
    assert list(pd.read_csv('p.csv')['text']) == ['a', 'b']
    run('download', '--handle', 'x', '-o', 'p.csv', '--include-replies', '--include-reposts')
    assert list(pd.read_csv('p.csv')['text']) == ['a', 'r', 'p', 'b']
    run('download', '--handle', 'x', '-o', 'p.csv', '--max-posts', '1')
    assert list(pd.read_csv('p.csv')['text']) == ['a']


def test_download_nothing(server):
    server.pages = [{'feed': []}]
    assert 'Aucun post' in run('download', '--handle', 'x', code=1)


@pytest.mark.parametrize('options, expected', [([], 0), (['--keep-all'], 1)])
def test_autobio_threshold(server, options, expected):
    pd.DataFrame({'text': ['long ' * 40, 'court', None]}).to_csv('p.csv', index=False)
    server.content = '{"probability": 0.2}'
    output = run('autobio', '-i', 'p.csv', '-o', 'a.csv', *options)
    assert '1/3 posts conservés' in output
    assert len(pd.read_csv('a.csv')) == expected


def test_contradictions_are_limited_and_sorted(server):
    pd.DataFrame({'text': ['a', 'b', 'c', 'd']}).to_csv('a.csv', index=False)
    output = run('contradictions', '-i', 'a.csv', '-o', 'c.csv', '--max-posts', '3')
    assert 'limité à 3' in output and '3 paires' in output
    assert len(pd.read_csv('c.csv')) == 3


@pytest.mark.xfail(strict=True, reason="moins de deux posts : sort_values() sur un "
    "tableau sans colonnes lève KeyError")
def test_contradictions_with_one_post(server):
    pd.DataFrame({'text': ['seul']}).to_csv('a.csv', index=False)
    run('contradictions', '-i', 'a.csv')


@pytest.mark.parametrize('markdown', [True, False])
def test_pipeline(server, monkeypatch, tmp_path, markdown):
    pytest.importorskip('matplotlib')
    if not markdown:
        def missing(*args, **kwargs):
            raise ImportError('tabulate')
        monkeypatch.setattr(pd.DataFrame, 'to_markdown', missing)
    else:
        pytest.importorskip('tabulate')
    run('pipeline', '--handle', 'x', '--output-dir', 'r')
    out = tmp_path / 'r'
    assert (out / 'top_contradictions.md').read_text().startswith('# Top 20')
    assert sorted(p.name for p in (out / 'charts').iterdir()) == [
        'distribution_contradictions.png', 'top_contradictions.png']
    assert len(pd.read_csv(out / 'contradictions.csv')) == 1
