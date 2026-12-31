# -*- encoding: utf-8 -*-
"""
Tests du plugin text : téléchargement, extraction, traduction, affichage.

Aucun accès réseau : navigateurs, traducteurs, YouTube et Bluesky sont simulés.
"""
from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import pytest
from docutils import nodes

from sphinxcontrib.osint.plugins import Plugin
from sphinxcontrib.osint.plugins.text import Text

HTML = ('<!DOCTYPE html><html><head><title>Page title</title></head><body><article><h1>Heading</h1><p>'
        + 'This is a long enough English paragraph for the extractor. ' * 20
        + '</p></article></body></html>')


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    """L'état partagé entre téléchargements vit sur les classes : on l'isole."""
    for name in ('_text_cache', '_text_store', '_youtube_cache'):
        monkeypatch.setattr(Text, name, None, raising=False)
    monkeypatch.setattr(Text, '_backend_failures', {})
    monkeypatch.setattr(Text, '_backend_paused_until', {})
    monkeypatch.setattr(Text, '_argos_checked', set())
    monkeypatch.setattr(Plugin, '_host_last_fetch', {})
    monkeypatch.setattr(Plugin, '_failed',
        {'playwright': set(), 'selenium': set(), 'trafilatura': set()})
    monkeypatch.setattr('time.sleep', lambda seconds: None)


def fake_translation(monkeypatch, func=None):
    """Remplace les services de traduction ; par défaut : majuscules."""
    calls = []

    def call(cls, backend, phrase, dest, dlang, sleep_seconds):
        calls.append((backend, phrase, dest, dlang))
        return func(backend, phrase) if func else phrase.upper()

    monkeypatch.setattr(Text, '_call_backend', classmethod(call))
    return calls


@pytest.fixture
def make_env(tmp_path):
    def factory(**kwargs):
        config = {name: default for name, default, _ in Text.config_values()}
        config.update(
            osint_text_enabled=True, osint_text_host_delay=0, osint_text_wait=0,
            osint_text_minsize=100, osint_text_translator=['fake'],
            osint_socks_proxy=None, osint_http_proxy=None, osint_pdf_enabled=False,
            osint_local_store=str(tmp_path / 'local'),
            osint_bsky_user='user', osint_bsky_apikey='key')
        config.update(kwargs)
        env = SimpleNamespace(srcdir=str(tmp_path), config=SimpleNamespace(**config))
        for name in ('local', 'text_cache', 'text_store'):
            (tmp_path / name).mkdir(exist_ok=True)
        Text._text_cache = 'text_cache'
        Text._text_store = 'text_store'
        return env
    return factory


def source(name='source.s1', **kwargs):
    values = dict(name=name, url=None, local=None, youtube=None, bsky=None,
        fetchmethod=None, fetchwait=None, fetchdelay=None, fetchheadless=None)
    values.update(kwargs)
    return SimpleNamespace(**values)


def read(tmp_path, name='s1', folder='text_cache'):
    return json.loads((tmp_path / folder / f'{name}.json').read_text())


# --- Découpage et réparation ---------------------------------------------

def test_split_text_limits():
    assert Text.split_text('') == []
    assert Text.split_text('short', size=10) == ['short']
    with pytest.raises(ValueError):
        Text.split_text('x', size=0)


@pytest.mark.parametrize('text, lang', [
    ('First sentence. Second sentence! Third one? ' * 5, None),
    ('x' * 100, None),
    ('word ' * 50, None),
    ('这是一个句子。这是另一个句子！' * 10, 'zh'),
])
def test_split_text_loses_nothing(text, lang):
    chunks = Text.split_text(text, size=30, src_lang=lang)
    assert ''.join(chunks) == text
    assert max(len(c) for c in chunks) <= 30


def test_repair():
    assert Text.repair('One\n\nTwo!\nADS here', ['ADS ']) == 'One.\nTwo!\nhere.'


# --- Services de traduction ------------------------------------------------

def test_backends():
    assert Text._backends(None)[0] == 'gtx'
    assert Text._backends('bing') == ['bing']
    assert Text._backends(('a', 'b')) == ['a', 'b']


def test_call_backend_gtx(monkeypatch):
    import requests
    sent = {}

    def post(url, data, headers, timeout):
        sent.update(data)
        return SimpleNamespace(raise_for_status=lambda: None,
            json=lambda: [[['Bon', 'Good'], ['jour', 'day'], None]])

    monkeypatch.setattr(requests, 'post', post)
    assert Text._call_backend('gtx', 'Good day', 'fr', 'en', 0) == 'Bonjour'
    assert sent['sl'] == 'en' and sent['tl'] == 'fr'


def test_call_backend_deep_translator(monkeypatch):
    class Google:
        def __init__(self, source, target):
            self.target = target

        def translate(self, phrase):
            return f'{self.target}:{phrase}'

    monkeypatch.setattr(Text, '_imp_deep_translator',
        SimpleNamespace(GoogleTranslator=Google), raising=False)
    assert Text._call_backend('deep:google', 'hi', 'fr', 'en', 0) == 'fr:hi'
    with pytest.raises(ValueError):
        Text._call_backend('deep:unknown', 'hi', 'fr', 'en', 0)


def test_call_backend_translators(monkeypatch):
    fake = SimpleNamespace(translate_text=lambda phrase, **kw: f"{kw['translator']}:{phrase}")
    # Sous-classe jetable : lire Text._imp_translators (ce que ferait
    # monkeypatch) importerait le vrai module, qui contacte Internet.
    class FakeText(Text):
        _imp_translators = fake

    assert FakeText._call_backend('bing', 'hi', 'fr', 'en', 0) == 'bing:hi'


def fake_argos(monkeypatch, installed, available):
    """Faux argostranslate. installed/available : listes de paires (de, vers)."""
    done = []

    def languages():
        codes = {a for a, _ in installed}
        return [SimpleNamespace(code=c, translations_from=[
            SimpleNamespace(to_lang=SimpleNamespace(code=b)) for a, b in installed if a == c])
            for c in codes]

    packages = [SimpleNamespace(from_code=a, to_code=b, download=lambda a=a, b=b: (a, b))
        for a, b in available]
    package = SimpleNamespace(update_package_index=lambda: None,
        get_available_packages=lambda: packages, install_from_path=done.append)
    translate = SimpleNamespace(get_installed_languages=languages,
        translate=lambda phrase, src, tgt: f'{src}>{tgt}:{phrase}')
    root = SimpleNamespace(package=package, translate=translate)
    monkeypatch.setitem(sys.modules, 'argostranslate', root)
    monkeypatch.setitem(sys.modules, 'argostranslate.package', package)
    monkeypatch.setitem(sys.modules, 'argostranslate.translate', translate)
    return done


def test_argos_installed_model(monkeypatch):
    installed = fake_argos(monkeypatch, [('en', 'fr')], [])
    assert Text._call_backend('argos', 'hi', 'fr', 'en-US', 0) == 'en>fr:hi'
    assert installed == []


def test_argos_downloads_and_pivots_through_english(monkeypatch):
    installed = fake_argos(monkeypatch, [], [('de', 'en'), ('en', 'fr')])
    assert Text._argos_translate('hallo', 'fr', 'de') == 'de>fr:hallo'
    assert installed == [('de', 'en'), ('en', 'fr')]


def test_argos_without_model(monkeypatch):
    fake_argos(monkeypatch, [], [])
    with pytest.raises(ValueError):
        Text._argos_translate('hi', 'fr', 'en')


def test_translate_chunk_falls_back_and_disables(monkeypatch):
    def answer(backend, phrase):
        if backend == 'broken':
            raise OSError('down')
        return phrase.upper()

    calls = fake_translation(monkeypatch, answer)
    for _ in range(Text._backend_max_failures + 1):
        assert Text._translate_chunk('a', 'fr', 'en', ['broken', 'good'], 0, retries=0) == 'A'
    # désactivé après trois échecs : plus appelé la quatrième fois
    assert [c[0] for c in calls].count('broken') == Text._backend_max_failures


def test_translate_chunk_all_fail(monkeypatch):
    calls = fake_translation(monkeypatch, lambda backend, phrase: '')
    with pytest.raises(RuntimeError, match='Empty translation'):
        Text._translate_chunk('a', 'fr', 'en', ['x'], 0, retries=1)
    assert len(calls) == 2
    # tous désactivés : une nouvelle chance leur est donnée
    Text._backend_failures['x'] = Text._backend_max_failures
    with pytest.raises(RuntimeError):
        Text._translate_chunk('a', 'fr', 'en', ['x'], 0, retries=0)
    assert len(calls) == 3


def test_translate(monkeypatch):
    fake_translation(monkeypatch)
    assert Text.translate('hello') == (False, 'hello', None)
    assert Text.translate('bonjour', dest='fr', src_lang='fr') == (False, 'bonjour', 'fr')
    assert Text.translate('hello', dest='fr', src_lang='en') == (True, 'HELLO', 'en')
    text = 'This sentence is written in the English language.'
    assert Text.translate(text, dest='fr') == (True, text.upper(), 'en')


def test_translate_failure_keeps_the_text(monkeypatch):
    def fail(backend, phrase):
        raise OSError('down')

    fake_translation(monkeypatch, fail)
    assert Text.translate('hello', dest='fr', src_lang='en', retries=0) == (False, 'hello', 'en')
    monkeypatch.setattr(Text, 'split_text', classmethod(lambda cls, *a, **k: 1 / 0))
    assert Text.translate('hello', dest='fr', src_lang='en') == (False, 'hello', 'en')


def test_translate_markdown_shortcuts(monkeypatch):
    fake_translation(monkeypatch)
    assert Text.translate_markdown('# Hi') == (False, '# Hi', None)
    assert Text.translate_markdown('# Hi', dest='fr', src_lang='fr') == (False, '# Hi', 'fr')
    text = 'This sentence is written in the English language.'
    assert Text.translate_markdown(text, dest='fr')[2] == 'en'
    monkeypatch.setattr(Text, '_translate_chunk', classmethod(lambda cls, *a, **k: 1 / 0))
    assert Text.translate_markdown('# Hi', dest='fr', src_lang='en') == (False, '# Hi', 'en')


# --- Mise à jour des champs ------------------------------------------------

def test_update_keeps_original(make_env, monkeypatch):
    fake_translation(monkeypatch)
    env = make_env(osint_text_translate='fr', osint_text_original=True)
    result = {'title': 'A title', 'raw_text': 'raw'}
    assert Text.update_title(env, result, 'url', src_lang='en') == (True, 'en')
    assert result == {'title': 'A TITLE.', 'title_orig': 'A title', 'language': 'en',
        'raw_text': 'raw'}
    # repartir de l'original, puis forcer depuis la version courante
    Text.update_title(env, result, 'url', src_lang='en')
    assert result['title_orig'] == 'A title'
    Text.update_title(env, result, 'url', src_lang='en', force=True)
    assert result['title_orig'] == 'A TITLE.'


def test_update_nothing_to_do(make_env, monkeypatch):
    calls = fake_translation(monkeypatch)
    env = make_env(osint_text_translate='en')
    assert Text.update_excerpt(env, {'excerpt': None}, 'url') == (False, None)
    text = 'This sentence is written in the English language.'
    assert Text.update_text(env, {'text': text}, 'url') == (False, 'en')
    env = make_env()
    result = {'text': text, 'raw_text': 'raw'}
    assert Text.update_text(env, result, 'url') == (False, 'en')
    assert result == {'text': text}
    assert calls == []


def test_update_translation_error(make_env, monkeypatch):
    env = make_env(osint_text_translate='fr')
    monkeypatch.setattr(Text, 'translate', classmethod(lambda cls, *a, **k: 1 / 0))
    result = {'title': 'A title'}
    assert Text.update_title(env, result, 'url', src_lang='en') == (False, 'en')
    assert result == {'title': 'A title'}


def test_update_title_without_letters(make_env, monkeypatch):
    calls = fake_translation(monkeypatch)
    result = {'title': '2026'}
    env = make_env(osint_text_translate='fr')
    assert Text.update_title(env, result, 'url') == (False, None)
    assert result == {'title': '2026'}
    assert calls == []


# --- Téléchargement d'une page -----------------------------------------------

@pytest.fixture
def engines(monkeypatch):
    """Moteurs de téléchargement simulés : html (ou exception) par moteur."""
    pages = {'playwright': HTML, 'selenium': HTML, 'trafilatura': HTML}
    used = []

    def fetch(engine):
        used.append(engine)
        if isinstance(pages[engine], Exception):
            raise pages[engine]
        return pages[engine]

    def browser(engine):
        def func(cls, env, url, wait=None, accept=None, pdff=None, osts=None, headless=None):
            html = fetch(engine)
            accept(html)
            return html
        return classmethod(func)

    monkeypatch.setattr(Text, 'playwright_fetch_html', browser('playwright'))
    monkeypatch.setattr(Text, 'selenium_fetch_html', browser('selenium'))
    monkeypatch.setattr(Text, 'traf_fetch_url',
        classmethod(lambda cls, env, url: fetch('trafilatura')))
    return SimpleNamespace(pages=pages, used=used)


def test_save_with_first_engine(make_env, engines, monkeypatch, tmp_path):
    fake_translation(monkeypatch)
    env = make_env(osint_text_translate='fr')
    assert Text.save(env, source(url='http://a.example/page')) is True
    assert engines.used == ['playwright']
    data = read(tmp_path)
    assert data['language'] == 'en'
    assert 'ENGLISH PARAGRAPH' in data['text']
    # déjà en cache : rien n'est retéléchargé
    assert Text.save(env, source(url='http://a.example/page')) is False
    assert engines.used == ['playwright']


def test_save_falls_back_to_next_engine(make_env, engines, tmp_path):
    engines.pages['playwright'] = OSError('no browser')
    engines.pages['selenium'] = '<html><body><p>Too short.</p></body></html>'
    env = make_env()
    Text.save(env, source(url='http://a.example/page'))
    assert engines.used == ['playwright', 'selenium', 'trafilatura']
    assert 'English paragraph' in read(tmp_path)['text']
    # les moteurs en échec sont oubliés pour ce site
    engines.used.clear()
    Text.save(env, source(name='source.s2', url='http://a.example/other'))
    assert engines.used == ['trafilatura']


def test_save_nothing_downloaded(make_env, engines, tmp_path):
    for engine in engines.pages:
        engines.pages[engine] = OSError('down')
    assert Text.save(make_env(), source(url='http://a.example/page')) is True
    assert read(tmp_path) == {'text': None}


def test_save_refresh(make_env, engines, tmp_path):
    env = make_env()
    store = tmp_path / 'text_store' / 's1.json'
    store.write_text('{"text": "old"}')
    osts = source(url='http://a.example/page')
    assert Text.save(env, osts) is False
    assert Text.save(env, osts, update=True, before=store.stat().st_mtime + 10) is True
    assert 'English paragraph' in read(tmp_path)['text']


@pytest.mark.parametrize('engine', ['playwright', 'selenium'])
def test_save_prints_pdf_with_the_page(make_env, monkeypatch, tmp_path, engine):
    printed = []

    def print_pdf(env, page, pdff):
        printed.append(pdff)
        open(pdff, 'w').close()

    pdf = SimpleNamespace(generation_browser=lambda env: True,
        cache_file=lambda env, name: f'{name}.pdf',
        store_file=lambda env, name: f'{name}.store.pdf',
        playwright_print_pdf=print_pdf, selenium_print_pdf=print_pdf,
        check_minsize=lambda env, name, url, pdff: True)
    page = SimpleNamespace(content=lambda: HTML, close=lambda: None,
        wait_for_timeout=lambda ms: None, page_source=HTML)
    monkeypatch.setattr(Text, '_imp_pdf', pdf, raising=False)
    monkeypatch.setattr(Text, 'playwright_fetch_url',
        classmethod(lambda cls, env, url, headless=None: page), raising=False)
    monkeypatch.setattr(Text, 'selenium_fetch_url',
        classmethod(lambda cls, env, url: page), raising=False)
    env = make_env(osint_pdf_enabled=True, osint_text_wait=1)
    Text.save(env, source(url='http://a.example/page', fetchmethod=engine))
    assert printed == [str(tmp_path / 's1.pdf')]


def test_print_pdf_error_is_not_fatal(make_env, monkeypatch):
    pdf = SimpleNamespace(playwright_print_pdf=lambda *a: 1 / 0)
    monkeypatch.setattr(Text, '_imp_pdf', pdf, raising=False)
    Text._print_pdf(make_env(), source(url='u'), 'playwright', None, 'f.pdf')


def test_browser_headers(make_env):
    headers = Text.traf_browser_headers(make_env())
    assert headers['sec-ch-ua-platform'] == '"Linux"'
    assert headers['Sec-Fetch-Site'] == 'cross-site'
    env = make_env(osint_text_user_agent='Bot/1.0', osint_text_referer='')
    headers = Text.traf_browser_headers(env)
    assert 'sec-ch-ua' not in headers and 'Referer' not in headers
    assert headers['Sec-Fetch-Site'] == 'none'


def test_traf_fetch_url(make_env, monkeypatch):
    downloads = SimpleNamespace(DEFAULT_HEADERS={'Referer': 'x'}, PROXY_URL=None)
    monkeypatch.setattr(Text, '_imp_trafilatura_downloads', downloads, raising=False)
    monkeypatch.setattr(Text, '_imp_trafilatura',
        SimpleNamespace(fetch_url=lambda url: f'page of {url}'), raising=False)
    env = make_env(osint_socks_proxy='socks5://proxy:1')
    assert Text.traf_fetch_url(env, 'u') == 'page of u'
    assert downloads.PROXY_URL == 'socks5://proxy:1'
    assert 'User-Agent' in downloads.DEFAULT_HEADERS


# --- PDF et fichiers locaux ------------------------------------------------

def make_pdf(path):
    import pymupdf
    doc = pymupdf.open()
    doc.new_page().insert_textbox((72, 72, 520, 700),
        'An English sentence inside a pdf file. ' * 10)
    doc.save(str(path))
    return path.read_bytes()


def fake_get(monkeypatch, content):
    import requests
    monkeypatch.setattr(requests, 'get', lambda url, **kw: SimpleNamespace(
        content=content, raise_for_status=lambda: None))


def test_fetch_pdf_url(make_env, monkeypatch, tmp_path):
    fake_get(monkeypatch, make_pdf(tmp_path / 'a.pdf'))
    env = make_env(osint_text_markdown=True, osint_http_proxy='http://proxy:1')
    copy = tmp_path / 'copy.pdf'
    result = Text.fetch_pdf_url(env, 'http://a.example/a.pdf', pdff=str(copy))
    assert result['source-hostname'] == 'a.example'
    assert 'English sentence' in result['text']
    assert copy.read_bytes().startswith(b'%PDF')
    fake_get(monkeypatch, b'<html>')
    assert Text.fetch_pdf_url(env, 'http://a.example/a.pdf') is None


def test_save_pdf_url(make_env, engines, monkeypatch, tmp_path):
    fake_get(monkeypatch, make_pdf(tmp_path / 'a.pdf'))
    Text.save(make_env(osint_text_markdown=True), source(url='http://a.example/a.pdf'))
    assert engines.used == []
    assert read(tmp_path)['format'] == 'markdown'


def test_save_pdf_url_falls_back_to_engines(make_env, engines, monkeypatch):
    fake_get(monkeypatch, None)  # content None : le téléchargement échoue
    Text.save(make_env(osint_text_markdown=True), source(url='http://a.example/a.pdf'))
    assert engines.used == ['playwright']


def test_pdf_extract_without_pymupdf4llm(make_env, monkeypatch, tmp_path):
    make_pdf(tmp_path / 'a.pdf')
    monkeypatch.setattr(Text, '_imp_pymupdf4llm',
        SimpleNamespace(to_markdown=lambda doc: 1 / 0), raising=False)
    result = Text.pdf_extract(make_env(osint_text_markdown=True), str(tmp_path / 'a.pdf'))
    assert 'English sentence' in result['text']
    assert 'format' not in result


def test_save_local(make_env, tmp_path):
    env = make_env()
    make_pdf(tmp_path / 'local' / 'a.pdf')
    Text.save_local(env, source(local='a.pdf'))
    assert 'English sentence' in read(tmp_path)['text']
    # déjà présent : pas d'écrasement
    Text.save_local(env, source(local='missing.pdf'))
    assert 'English sentence' in read(tmp_path)['text']


@pytest.mark.parametrize('name, markdown', [
    ('missing.pdf', False), ('a.docx', False), ('a.html', False)])
def test_save_local_without_text(make_env, tmp_path, name, markdown):
    Text.save_local(make_env(osint_text_markdown=markdown), source(local=name))
    assert read(tmp_path) == {'text': None}


def test_save_local_html_as_markdown(make_env, tmp_path):
    env = make_env(osint_text_markdown=True)
    (tmp_path / 'local' / 'a.html').write_text(HTML)
    Text.save_local(env, source(local='a.html'))
    assert read(tmp_path)['format'] == 'markdown'


# --- Bluesky ---------------------------------------------------------------

def fake_bsky(monkeypatch, thread):
    post = SimpleNamespace(get_thread=lambda url, user, apikey: url, follow_thread=thread)
    monkeypatch.setattr(Text, '_imp_bskylib',
        SimpleNamespace(OSIntBSkyPost=post), raising=False)


def test_save_bsky(make_env, monkeypatch, tmp_path):
    fake_bsky(monkeypatch, lambda data: dict(display_name='Bob', did='did:1',
        created_at='2026-01-01', langs=['en'], uri='at://1', tags=[],
        text='A short post written in English for the test.'))
    env = make_env()
    Text.save_bsky(env, source(bsky='https://bsky.app/post/1'))
    assert read(tmp_path)['author'] == 'Bob'
    Text.save_bsky(env, source(bsky='other'))
    assert read(tmp_path)['author'] == 'Bob'


def test_save_bsky_error(make_env, monkeypatch, tmp_path):
    fake_bsky(monkeypatch, lambda data: 1 / 0)
    Text.save_bsky(make_env(), source(bsky='https://bsky.app/post/1'))
    assert read(tmp_path) == {'text': None}


# --- YouTube ---------------------------------------------------------------

SRT = '1\n00:00:01,000 --> 00:00:02,000\nhello there\n'


class Captions:
    def __init__(self, *codes):
        self.items = {c: SimpleNamespace(code=c,
            generate_txt_captions=lambda: 'hello there\nfriends',
            generate_srt_captions=lambda: SRT) for c in codes}

    def __len__(self):
        return len(self.items)

    def __contains__(self, code):
        return code in self.items

    def __getitem__(self, code):
        return self.items[code]

    def keys(self):
        return list(self.items.values())


@pytest.fixture
def youtube(monkeypatch, engines):
    """Fausse vidéo ; les attributs sont modifiables par les tests."""
    video = SimpleNamespace(title='My video', captions=Captions('a.en'),
        clients=[], downloads=[], stream_error=set())

    class Stream:
        def download(self, **kwargs):
            video.downloads.append(kwargs['filename'])

    class YouTube:
        def __init__(self, url, client, use_oauth=False):
            video.clients.append((client, use_oauth))
            self.title = video.title
            self.captions = video.captions
            if client in video.stream_error:
                self.streams = None
            else:
                self.streams = SimpleNamespace(get_highest_resolution=Stream)

    monkeypatch.setattr(Text, '_imp_pytubefix',
        SimpleNamespace(YouTube=YouTube), raising=False)
    return video


def test_save_youtube_translated(make_env, youtube, monkeypatch, tmp_path):
    fake_translation(monkeypatch)
    env = make_env(osint_text_translate='fr', osint_text_original=True)
    Text.save_youtube(env, source(youtube='https://youtu.be/x'))
    data = read(tmp_path)
    assert data['yt_title_orig'] == 'My video'
    assert data['yt_text_orig'] == 'hello there\nfriends'
    assert data['yt_text'] == 'HELLO THERE.\nFRIENDS.'
    # en cache : YouTube n'est plus interrogé
    Text.save_youtube(env, source(youtube='https://youtu.be/x'))
    assert len(youtube.clients) == 1


@pytest.mark.parametrize('dest', [None, 'fr'])
def test_save_youtube_captions_kept(make_env, youtube, monkeypatch, tmp_path, dest):
    fake_translation(monkeypatch)
    youtube.captions = Captions('a.en', 'a.fr')
    env = make_env(osint_text_translate=dest, osint_text_original=True)
    Text.save_youtube(env, source(youtube='https://youtu.be/x'))
    assert read(tmp_path)['yt_text'] == 'hello there\nfriends'


def test_save_youtube_without_captions(make_env, youtube, tmp_path):
    youtube.captions = Captions()
    Text.save_youtube(make_env(), source(youtube='https://youtu.be/x'))
    # nouvel essai authentifié, puis le texte de la page est conservé
    assert youtube.clients == [('WEB', False), ('WEB', True)]
    assert 'yt_text' not in read(tmp_path)
    assert 'English paragraph' in read(tmp_path)['text']


def test_save_youtube_markdown(make_env, youtube, engines, tmp_path):
    engines.pages['trafilatura'] = None  # la page ne donne rien : sans importance
    Text.save_youtube(make_env(osint_text_markdown=True), source(youtube='https://youtu.be/x'))
    data = read(tmp_path)
    assert data['text'] is None
    assert data['yt_text'].startswith('# My video')


def test_youtube_markdown_without_subtitles(make_env):
    result = {}
    yt = SimpleNamespace(captions=Captions(), title='t')
    Text.youtube_markdown(make_env(), result, 'url', yt)
    assert result == {}


def test_save_youtube_download(make_env, youtube):
    youtube.stream_error = {'WEB'}
    env = make_env(osint_text_youtube_download=True)
    Text.save_youtube(env, source(youtube='https://youtu.be/x'))
    assert [c for c, _ in youtube.clients] == ['WEB', 'WEB', 'ANDROID_VR']
    assert youtube.downloads == ['s1.mp4']
    youtube.stream_error = {'WEB', 'ANDROID_VR', 'TV', 'IOS'}
    Text.save_youtube(env, source(name='source.s2', youtube='https://youtu.be/y'))
    assert youtube.downloads == ['s1.mp4']


def test_save_youtube_title_error_keeps_subtitles(make_env, youtube, monkeypatch, tmp_path):
    fake_translation(monkeypatch)
    youtube.title = '2026'  # langdetect ne sait pas le détecter
    Text.save_youtube(make_env(osint_text_translate='fr'), source(youtube='https://youtu.be/x'))
    data = read(tmp_path)
    assert data['yt_title'] == '2026'
    assert 'yt_text' in data


# --- Cache, initialisation, aiguillage --------------------------------------

def test_init_creates_folders(make_env, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    env = make_env()
    Text._text_cache = Text._text_store = None
    Text.init(env)
    assert (tmp_path / 'youtube_videos_cache').is_dir()
    assert Text.cache_file(env, 'source.s1') == 'text_cache/s1.json'
    assert Text.cache_file(env, 's1', orig=True) == 'text_cache/s1.orig.json'
    assert Text.store_file(env, 's1', orig=True) == 'text_store/s1.orig.json'


@pytest.mark.parametrize('kind, method', [('url', 'save'), ('local', 'save_local'),
    ('youtube', 'save_youtube'), ('bsky', 'save_bsky')])
def test_init_source(make_env, monkeypatch, kind, method):
    called = []
    monkeypatch.setattr(Text, method, classmethod(lambda cls, env, osts: called.append(osts)))
    Text.init_source(make_env(), source(**{kind: 'x'}))
    assert len(called) == 1
    Text.init_source(make_env(osint_text_enabled=False), source(**{kind: 'x'}))
    assert len(called) == 1


def test_load_and_dump(make_env, tmp_path):
    env = make_env()
    assert Text.load(env, 'source.s1') is None
    Text.dump(env, 'source.s1', {'text': 'cache'})
    assert Text.load(env, 'source.s1') == {'text': 'cache'}
    (tmp_path / 'text_store' / 's1.json').write_text('{"text": "store"}')
    assert Text.load(env, 'source.s1') == {'text': 'cache'}
    Text.dump(env, 'source.s1', {'text': 'new'})
    assert read(tmp_path, folder='text_store') == {'text': 'new'}
    (tmp_path / 'text_cache' / 's1.json').unlink()
    assert Text.load(env, 'source.s1') == {'text': 'new'}


def test_load_json_text_source(make_env, tmp_path):
    env = make_env()
    domain = SimpleNamespace(env=env)
    Text.extend_domain(domain)
    assert domain.load_json_text_source(domain, 's1') == 'NONE'
    (tmp_path / 'text_cache' / 's1.json').write_text('cache')
    assert domain.load_json_text_source(domain, 's1') == 'cache'
    (tmp_path / 'text_store' / 's1.json').write_text('store')
    assert domain.load_json_text_source(domain, 's1') == 'store'


# --- Affichage ---------------------------------------------------------------

@pytest.fixture
def render(make_env, tmp_path):
    def func(data, folder='text_cache', **attributes):
        env = make_env()
        if data is not None:
            (tmp_path / folder / 's1.json').write_text(json.dumps(data))
        processor = SimpleNamespace(env=env,
            builder=SimpleNamespace(app=SimpleNamespace(outdir=str(tmp_path / 'out'))))
        node = nodes.Element(osint_name='s1', **attributes)
        return Text.process_source(processor, None, 'index', None, node)
    return func


def test_process_source_without_location(render):
    assert render(None) is None


@pytest.mark.parametrize('kind', ['url', 'youtube', 'bsky', 'local'])
def test_process_source_messages(render, kind):
    assert "Can't find" in render(None, **{kind: 'x'}).astext()
    assert 'Error getting text' in render({'text': None}, **{kind: 'x'}).astext()


def test_process_source_text(render, tmp_path):
    data = {'text': 'word ' * 60, 'title': 'The title', 'excerpt': 'The excerpt'}
    node = render(data, folder='text_store', url='u')
    block = next(node.findall(nodes.literal_block))
    assert max(len(line) for line in block.astext().split('\n')) <= 120
    assert 'language' not in block
    assert 'The title' in node.astext() and 'The excerpt' in node.astext()
    assert (tmp_path / 'out' / 'text_store' / 's1.json').is_file()


def test_process_source_video_markdown(render):
    data = {'text': None, 'yt_text': '# A\n\nB', 'yt_title': 'Video', 'format': 'markdown'}
    node = render(data, youtube='u')
    block = next(node.findall(nodes.literal_block))
    assert block.astext() == '# A\n\nB'
    assert block['language'] == 'markdown'
    assert 'Title : Video' in node.astext()


# --- Ligne de commande osint_text --------------------------------------------

@pytest.fixture
def command(make_env, monkeypatch, tmp_path):
    from click.testing import CliRunner
    from sphinxcontrib.osint.scripts import text as script

    def func(name, *args, quest=None, input=None, **config):
        env = make_env(**config)
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(script, 'parser_makefile', lambda docdir: (str(tmp_path), 'build'))
        monkeypatch.setattr(script, 'get_app', lambda **kwargs: env)
        monkeypatch.setattr(script, 'load_quest',
            lambda builddir: SimpleNamespace(sources=quest or {}))
        return CliRunner().invoke(getattr(script, name), list(args),
            obj=SimpleNamespace(docdir='.'), input=input)
    return func


@pytest.mark.parametrize('name, args', [('store', ['x']), ('refresh', ['http://a.example']),
    ('translate', [])])
def test_command_plugin_disabled(command, name, args):
    result = command(name, *args, osint_text_enabled=False)
    assert result.exit_code == 1
    assert 'not enabled' in result.output


def test_command_store_text(command, tmp_path):
    (tmp_path / 'note.md').write_text('# A title written in English\n\nSome more words here.')
    (tmp_path / 'text_cache').mkdir(exist_ok=True)
    (tmp_path / 'text_cache' / 'note.json').write_text('{}')
    result = command('store', 'note.md', osint_text_markdown=True)
    assert result.exit_code == 0, result.output
    assert read(tmp_path, 'note', 'text_store')['format'] == 'markdown'
    assert not (tmp_path / 'text_cache' / 'note.json').exists()


def test_command_store_html(command, tmp_path):
    (tmp_path / 'page.html').write_text(HTML)
    assert command('store', 'page.html').exit_code == 2
    assert command('store', '--html', 'page.html').exit_code == 0
    assert 'English paragraph' in read(tmp_path, 'page', 'text_store')['text']
    (tmp_path / 'note.txt').write_text('not html')
    assert command('store', '--html', 'note.txt').exit_code == 2


def test_command_refresh(command, monkeypatch):
    saved = []
    monkeypatch.setattr(Text, 'save', classmethod(
        lambda cls, env, osts, **kwargs: saved.append(osts.url) or True))
    monkeypatch.setattr(Text, 'init', classmethod(lambda cls, env: None))
    quest = {'source.a': source(url='http://a.example/1'),
        'source.b': source(url='http://b.example/1'), 'source.c': source()}
    result = command('refresh', 'a.example', quest=quest)
    assert result.exit_code == 0, result.output
    assert saved == ['http://a.example/1']
    assert command('refresh', 'a').exit_code == 2


def test_command_translate(command, monkeypatch, tmp_path):
    fake_translation(monkeypatch)
    monkeypatch.setattr(Text, 'init', classmethod(lambda cls, env: None))
    quest = {'source.s1': source(), 'source.s2': source(name='source.s2')}
    (tmp_path / 'text_cache').mkdir(exist_ok=True)
    (tmp_path / 'text_cache' / 's1.json').write_text(json.dumps({
        'text': 'This sentence is written in the English language.',
        'title': 'An English title', 'excerpt': 'A short excerpt'}))
    result = command('translate', quest=quest, input='Y\n', osint_text_translate='fr')
    assert result.exit_code == 0, result.output
    assert '"updated": 1' in result.output and '"noresult": 1' in result.output
    assert read(tmp_path)['title'] == 'AN ENGLISH TITLE.'
    # une seconde passe, sur une source désignée
    result = command('translate', '--sources', 's1', quest=quest)
    assert '"notupdated": 1' in result.output


def test_command_translate_canceled(command):
    result = command('translate', input='n\n')
    assert 'Canceled' in result.output


def test_command_translate_without_text(command, monkeypatch, tmp_path):
    fake_translation(monkeypatch)
    quest = {'source.s1': SimpleNamespace(name='source.s1')}
    (tmp_path / 'text_cache').mkdir(exist_ok=True)
    (tmp_path / 'text_cache' / 's1.json').write_text(json.dumps(
        {'title': 'An English title written for this test'}))
    result = command('translate', '--sources', 's1', quest=quest,
        osint_text_translate='fr')
    assert result.exit_code == 0, result.output
    assert '"updated": 1' in result.output
    assert read(tmp_path)['title'] == 'AN ENGLISH TITLE WRITTEN FOR THIS TEST.'


ENGLISH = ('The government said on Tuesday that the new law would be applied '
    'to all companies working in the country. ') * 4
FRENCH = ('Le gouvernement a déclaré mardi que la nouvelle loi serait appliquée '
    'à toutes les entreprises qui travaillent dans le pays. ') * 4


def write_json(tmp_path, folder, name, data):
    (tmp_path / folder).mkdir(exist_ok=True)
    path = tmp_path / folder / f'{name}.json'
    path.write_text(json.dumps(data))
    return path


def test_command_check(command, monkeypatch, tmp_path):
    calls = fake_translation(monkeypatch, lambda backend, phrase: FRENCH.strip())
    good = write_json(tmp_path, 'text_cache', 'good', {'text': FRENCH})
    bad = write_json(tmp_path, 'text_store', 'bad', {'text': ENGLISH, 'title': None})
    before = good.read_text()

    result = command('check', '--dry-run', osint_text_translate='fr')
    assert result.exit_code == 0, result.output
    assert '"to_translate": 1' in result.output and not calls
    assert json.loads(bad.read_text())['text'] == ENGLISH

    result = command('check', osint_text_translate='fr', osint_text_original=True)
    assert result.exit_code == 0, result.output
    assert '"updated": 1' in result.output and '"ok": 1' in result.output
    data = json.loads(bad.read_text())
    assert data['text'].strip() == FRENCH.strip()
    assert data['text_orig'] == ENGLISH and data['language'] == 'en'
    assert good.read_text() == before


@pytest.mark.parametrize('markdown', [False, True])
def test_command_check_error_keeps_json(command, monkeypatch, tmp_path, markdown):
    def translator(backend, phrase):
        if 'weather' in phrase:
            raise ValueError('broken')
        return FRENCH.strip()

    fake_translation(monkeypatch, translator)
    data = {'text': ENGLISH,
        'excerpt': 'The weather will be very cold this week in the north of the country.'}
    if markdown:
        data['format'] = 'markdown'
    path = write_json(tmp_path, 'text_cache', 's1', data)
    before = path.read_text()
    result = command('check', osint_text_translate='fr')
    assert result.exit_code == 3, result.output
    assert 'not modified' in result.output
    assert path.read_text() == before


def test_command_check_partial_translation(command, monkeypatch, tmp_path):
    calls = fake_translation(monkeypatch, lambda backend, phrase: FRENCH.strip())
    path = write_json(tmp_path, 'text_cache', 's1', {'text': FRENCH * 3 + ENGLISH * 3})
    result = command('check', osint_text_translate='fr')
    assert result.exit_code == 0, result.output
    assert calls and 'government said' not in json.loads(path.read_text())['text']


@pytest.mark.parametrize('markdown', [False, True])
def test_command_check_youtube(command, monkeypatch, tmp_path, markdown):
    fake_translation(monkeypatch, lambda backend, phrase: FRENCH.strip())
    # subtitles : short lines without punctuation
    captions = 'the government said on tuesday\nthat the new law would be\napplied to all companies\n' * 4
    data = {'text': None, 'yt_title': ENGLISH[:100], 'yt_text': captions,
        'yt_language': 'en'}
    if markdown:
        data['format'] = 'markdown'
    path = write_json(tmp_path, 'text_cache', 's1', data)
    result = command('check', osint_text_translate='fr', osint_text_original=True)
    assert result.exit_code == 0, result.output
    new = json.loads(path.read_text())
    assert 'government' not in new['yt_title'] + new['yt_text']
    assert new['yt_text_orig'] == captions and new['yt_title_orig'] == ENGLISH[:100]
    assert new['text'] is None


def test_command_check_links_and_language(command, monkeypatch, tmp_path):
    calls = fake_translation(monkeypatch, lambda backend, phrase: 'Traduction en français.'
        if 'half' in phrase else phrase)
    tweet = (' In the first half of 2026, Cloudflare detected a surge in attacks across '
        'its network. [https://t.co/pdLpMccZcR](https://t.co/pdLpMccZcR)\n')
    links = ('Abonnez-vous à notre canal [WhatsApp](https://whatsapp.com/channel/'
        '0029VaH5gKg6xCSG9nQQhQ1Z).')
    path = write_json(tmp_path, 'text_cache', 's1',
        {'text': FRENCH + '\n' + tweet + FRENCH + '\n' + links, 'language': 'fr'})
    result = command('check', osint_text_translate='fr')
    assert result.exit_code == 0, result.output
    data = json.loads(path.read_text())
    assert data['language'] == 'fr'
    assert '[https://t.co/pdLpMccZcR](https://t.co/pdLpMccZcR)' in data['text']
    assert links in data['text']
    assert calls and not any('http' in str(call) for call in calls)


def test_command_check_embedded_tweets(command, monkeypatch, tmp_path):
    calls = fake_translation(monkeypatch, lambda backend, phrase: 'Traduction en français.')
    intro = ('Comme le révèle OpenAI dans un rapport rédigé en partenariat avec les équipes '
        'de Hugging Face, il s’agit d’un\n« incident de sécurité sans précédent ».\n')
    outro = ('L’entreprise de Sam Altman a aussi décidé d’intégrer Hugging Face à son '
        'programme d’accès de confiance. La plateforme, incontournable pour les chercheurs '
        'en IA, fait désormais partie du cercle restreint de partenaires. Enfin, la start-up '
        'a colmaté la faille initiale qui a permis aux IA de s’évader, et qui se trouvait '
        'dans un logiciel tiers.\n')
    english = [
        'We’re partnering with',
        'to investigate an unprecedented security incident.Cyber-capable OpenAI models '
            'compromised Hugging Face production during a benchmark evaluation.',
        'Sharing preliminary findings to help defenders understand emerging risks:…',
        'we had a significant security incident during evaluation of our models. we are '
            'sharing what we have learned so far. thanks to',
        'for the partnership on this.',
    ]
    text = (intro + english[0] + '\n[@huggingface]' + english[1] + '\n' + english[2]
        + '\n— OpenAI (@OpenAI)\n[July 21, 2026]\n' + intro + outro + english[3]
        + '\n[@huggingface]' + english[4] + '[https://t.co/2o2VfR6PIa]— Sam Altman (@sama)\n'
        + '[July 21, 2026]\n' + intro)
    path = write_json(tmp_path, 'text_cache', 's1', {'text': text, 'language': 'fr'})
    result = command('check', osint_text_translate='fr')
    assert result.exit_code == 0, result.output
    data = json.loads(path.read_text())
    for part in english:
        assert part not in data['text']
    assert data['text'].count(intro) == 3 and outro in data['text']
    assert '[https://t.co/2o2VfR6PIa]' in data['text']
    assert data['language'] == 'fr' and calls


class TooManyRequests(Exception):
    """Même nom de classe que l'exception de deep_translator"""


def http_error(status):
    import requests
    return requests.HTTPError(str(status), response=SimpleNamespace(status_code=status))


@pytest.fixture
def clock(monkeypatch):
    import time
    now = [1000.0]
    monkeypatch.setattr(time, 'monotonic', lambda: now[0])
    return now


def limited(*backends, error=None):
    def answer(backend, phrase):
        if backend in backends:
            raise error or TooManyRequests('slow down')
        return phrase.upper()
    return answer


def names(calls):
    return [c[0] for c in calls]


def test_is_rate_limit():
    from deep_translator import exceptions
    assert Text._is_rate_limit(exceptions.TooManyRequests())
    assert Text._is_rate_limit(http_error(429))
    assert not Text._is_rate_limit(http_error(500))
    assert not Text._is_rate_limit(ValueError())


@pytest.mark.parametrize('error', [TooManyRequests('x'), http_error(429)])
def test_rate_limit_pauses_google_without_retry(monkeypatch, clock, error):
    calls = fake_translation(monkeypatch, limited('gtx', 'deep:google', error=error))
    chain = ['gtx', 'deep:google', 'argos']
    assert Text._translate_chunk('a', 'fr', 'en', chain, 0, retries=3) == 'A'
    # un seul essai, et deep:google partage le quota de gtx
    assert names(calls) == ['gtx', 'argos']
    assert Text._backend_failures.get('gtx', 0) == 0


def test_rate_limited_backend_is_used_again_after_pause(monkeypatch, clock):
    fake_translation(monkeypatch, limited('deep:google'))
    chain = ['deep:google', 'argos']
    Text._translate_chunk('a', 'fr', 'en', chain, 0)
    calls = fake_translation(monkeypatch)
    clock[0] += Text._rate_limit_pause - 1
    Text._translate_chunk('a', 'fr', 'en', chain, 0)
    clock[0] += 2
    Text._translate_chunk('a', 'fr', 'en', chain, 0)
    assert names(calls) == ['argos', 'deep:google']


def test_all_backends_paused(monkeypatch, clock):
    calls = fake_translation(monkeypatch, limited('gtx'))
    for _ in range(2):
        with pytest.raises(RuntimeError):
            Text._translate_chunk('a', 'fr', 'en', ['gtx'], 0)
    assert len(calls) == 1


def test_paused_backend_is_not_revived_when_others_are_disabled(monkeypatch, clock):
    calls = fake_translation(monkeypatch)
    Text._backend_paused_until['google'] = clock[0] + 10
    Text._backend_failures['argos'] = Text._backend_max_failures
    Text._translate_chunk('a', 'fr', 'en', ['gtx', 'argos'], 0)
    assert names(calls) == ['argos']
