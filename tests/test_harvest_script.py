"""Commande ``osint_harvest`` : téléchargements, traduction, navigateurs et
Google simulés."""
from __future__ import annotations

import contextlib
import sys
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

pytest.importorskip('langdetect')
bs4 = pytest.importorskip('bs4')
requests = pytest.importorskip('requests')

from sphinxcontrib.osint.plugins.text import Text  # noqa: E402

# « import translators » interroge le réseau dès son chargement : il est
# remplacé le temps d'importer le script.
_translators = sys.modules.get('translators')
sys.modules['translators'] = SimpleNamespace()
try:
    from sphinxcontrib.osint.scripts import harvest as script  # noqa: E402
finally:
    if _translators is None:
        del sys.modules['translators']
    else:
        sys.modules['translators'] = _translators

FILLER = 'Un texte assez long pour ne pas ressembler à un mur anti-bot. ' * 5


def soup(html):
    return bs4.BeautifulSoup(html, 'lxml')


def page(title='Un titre', body=FILLER, head=''):
    return f'<html><head><title>{title}</title>{head}</head><body><p>{body}</p></body></html>'


CHALLENGE = page('Just a moment', 'checking your browser')


class Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    """État global du module restauré, horloge et traduction simulées."""
    clock = Clock()
    monkeypatch.setattr(script, 'time', clock)
    monkeypatch.setattr(script, '_ENV', None)
    monkeypatch.setattr(script, 'ENGINES', ['playwright', 'selenium', 'trafilatura'])
    monkeypatch.setattr(script, 'FETCH_OPTIONS', {})
    monkeypatch.setattr(script, 'FORCE_HEADLESS', None)
    monkeypatch.setattr(script, 'ts', SimpleNamespace(
        translate_text=lambda text, **kwargs: f'FR:{text}'))
    return clock


# -- utilitaires --------------------------------------------------------------

@pytest.mark.parametrize('function, value, expected', [
    (script.truncate_words, '', ''),
    (script.truncate_words, 'a b c d e f g h', 'a b c d e f'),
    (script.slugify, '', 'sans_titre'),
    (script.slugify, "L'été - à  « Paris » !", 'Lete_a_Paris'),
    (script.slugify, '!!!', 'sans_titre'),
    (script.clean_label, '', 'Sans titre'),
    (script.clean_label, ' Le "mot" ', 'Le «mot»'),
    (script.clean_url, '', ''),
    (script.clean_url, 'http://a/b?x=1#y', 'http://a/b'),
    (script.domain_of, 'https://WWW.Exemple.fr/a', 'exemple.fr'),
    (script.domain_of, 'pas une url', 'inconnu'),
    (script.domain_of, None, 'inconnu'),
    (script.rst_escape, None, ''),
    (script.rst_escape, ' a\n  b ', 'a b'),
    (script.normalize_url, '', None),
    (script.normalize_url, 'HTTP://A/B/?q=1', 'http://a/b'),
])
def test_text_helpers(function, value, expected):
    assert function(value) == expected


@pytest.mark.parametrize('html, expected', [
    (page(), False), (CHALLENGE, True), (page(body='court'), True)])
def test_bot_challenge(html, expected):
    assert script.looks_like_bot_challenge(soup(html)) is expected


@pytest.mark.parametrize('html, title, description', [
    ('<meta property="og:title" content=" OG "><meta property="og:description" content=" D ">',
     'OG', 'D'),
    ('<title> T </title><meta name="description" content="M">', 'T', 'M'),
    ('<h1>H</h1><p>Premier</p>', 'H', 'Premier'),
    ('<div></div>', '', ''),
])
def test_title_and_description(html, title, description):
    assert script.guess_title(soup(html)) == title
    assert script.guess_description(soup(html)) == description


def jsonld(data):
    return f'<script type="application/ld+json">{data}</script>'


@pytest.mark.parametrize('html, expected', [
    ('<meta property="article:published_time" content=" 2024-01-02 ">', '2024-01-02'),
    (jsonld('{"@graph": [{"dateModified": "2024-03-03"}, {"datePublished": "2024-02-02"}]}'),
     '2024-02-02'),
    (jsonld('[{"dateCreated": "2024-04-04"}]') + jsonld('{cassé'), '2024-04-04'),
    ('<time datetime="2024-05-05">hier</time>', '2024-05-05'),
    ('<time>5 mai 2024</time>', '5 mai 2024'),
    ('<p>Publié le 3 avril 2024.</p>', '3 avril 2024'),
    ('<p>rien</p>', ''),
])
def test_guess_date(html, expected):
    assert script.guess_date(soup(html)) == expected


@pytest.mark.parametrize('url, expected', [
    ('', ''),
    ('http://a/2024/04/03/x', '2024-04-03'),
    ('http://a/x-20240403-y', '2024-04-03'),
    ('http://a/2024/04/x', '2024-04'),
    ('http://a/2024/02/30/x', '2024-02'),
    ('http://a/1800/01/01/2024/13/45', ''),
])
def test_date_from_url(url, expected):
    assert script.guess_date_from_url(url) == expected


@pytest.mark.parametrize('raw, expected', [
    ('', ''),
    ('2024-04-03T08:00:00+00:00', '2024-04-03'),
    ('3 avril 2024', '2024-04-03'),
    ('03/04/2024', '2024-04-03'),
    ('2024-13-45', '2024-13-45'),
    ('pas de date', 'pas de date'),
])
def test_normalize_date(raw, expected):
    assert script.normalize_date(raw) == expected


def test_detect_language():
    assert script.detect_language('ab') == ''
    assert script.detect_language('12345 67890') == ''
    assert script.detect_language('Ceci est une phrase écrite en français.') == 'fr'


def test_translation_tries_every_engine(monkeypatch, capsys):
    tried = []

    def translate(text, translator, **kwargs):
        tried.append(translator)
        if translator == 'bing':
            raise RuntimeError('bloqué')
        return ' bonjour ' if translator == 'alibaba' else ''
    monkeypatch.setattr(script, 'ts', SimpleNamespace(translate_text=translate))
    assert script.translate_to_fr('hello') == 'bonjour'
    assert tried == ['bing', 'google', 'alibaba']
    monkeypatch.setattr(script, 'TRANSLATE_ENGINES', ['bing'])
    assert script.translate_to_fr('hello') == 'hello'
    assert 'toutes les tentatives' in capsys.readouterr().err
    assert script.translate_to_fr('') == ''


# -- configuration et options des sites ---------------------------------------

def test_config_overlay():
    overlay = script.ConfigOverlay(SimpleNamespace(osint_text_store='base', autre=1),
                                   {'osint_text_cache': 'cli'})
    assert (overlay.osint_text_store, overlay.osint_text_cache, overlay.autre) == ('base', 'cli', 1)
    assert overlay.osint_http_proxy is None
    for name in ('inconnu', '__inconnu__'):
        with pytest.raises(AttributeError):
            getattr(overlay, name)
    assert script.ConfigOverlay().osint_text_store == 'text_store'


def test_env_is_created_once():
    assert script.get_env() is script.get_env()


def test_fetch_options(monkeypatch):
    script.FETCH_OPTIONS['exemple.fr'] = {'fetchmethod': 'selenium', 'fetchheadless': True}
    assert script.fetchmethod_for('http://a.exemple.fr/x') == 'selenium'
    assert script.fetchmethod_for('http://autre.fr') is None
    monkeypatch.setattr(script, 'FORCE_HEADLESS', False)
    assert script.fetch_options_for('http://exemple.fr')['fetchheadless'] is False


def test_load_quest_data(capsys):
    quest = SimpleNamespace(
        idents={'ident.journal': SimpleNamespace(fetchmethod='selenium', fetchdelay='3',
            fetchwait=None, fetchheadless='false'), 'ident.muet': SimpleNamespace()},
        events={
            1: SimpleNamespace(plugins_data={'url': 'http://journal.fr/a?x', 'from': 'journal'}),
            2: SimpleNamespace(plugins_data={'link': 'http://muet.fr/a', 'from': 'ident.muet'}),
            3: SimpleNamespace(plugins_data={}),
        },
        sources={1: SimpleNamespace(url='http://source.fr/b/'), 2: SimpleNamespace(url=None)})
    from_map, urls = script.load_quest_data(quest)
    assert from_map == {'journal.fr': 'journal', 'muet.fr': 'ident.muet'}
    assert urls == {'http://journal.fr/a', 'http://muet.fr/a', 'http://source.fr/b'}
    assert script.FETCH_OPTIONS == {'journal.fr': {'fetchmethod': 'selenium',
        'fetchdelay': 3.0, 'fetchwait': None, 'fetchheadless': False}}
    assert script.quest_source_urls(quest) == {'http://source.fr/b'}


@pytest.mark.parametrize('domain, expected', [
    ('a.fr', 'A'), ('sub.a.fr', 'A'), ('b.fr', 'B'), ('z.fr', None), ('', None)])
def test_from_for_domain(domain, expected):
    assert script.find_from_for_domain(domain, {'a.fr': 'A', 'www2.b.fr': 'B'}) == expected


@pytest.mark.parametrize('options, engines, headless', [
    ({}, ['playwright', 'selenium', 'trafilatura'], {}),
    ({'no_browser_fallback': True}, ['trafilatura'], {}),
    ({'browser_engine': 'selenium'}, ['selenium', 'trafilatura'], {}),
    ({'headed': True, 'user_data_dir': '/u', 'profile': 'P', 'channel': 'chrome'},
     ['playwright', 'selenium', 'trafilatura'],
     {'osint_text_headless': False, 'osint_text_playwright_user_data_dir': '/u',
      'osint_text_playwright_profile': 'P', 'osint_text_playwright': 'chrome'}),
])
def test_init_harvest(monkeypatch, options, engines, headless, capsys):
    monkeypatch.setattr(script, 'parser_makefile', lambda docdir: ('src', 'build'))
    monkeypatch.setattr(script, 'get_app',
        lambda **kwargs: SimpleNamespace(config=SimpleNamespace(), srcdir='src'))
    monkeypatch.setattr(Text, 'browser_profile', lambda env, name, engine: ('/profil', None))
    assert script.init_harvest(SimpleNamespace(docdir='.'), **options) == ('src', 'build')
    assert script.ENGINES == engines
    for key, value in headless.items():
        assert getattr(script.get_env().config, key) == value
    assert 'Browser profile' in capsys.readouterr().err


# -- téléchargement -----------------------------------------------------------

@pytest.fixture
def engines(monkeypatch):
    """Moteurs simulés : nom -> html (ou exception)."""
    pages, log = {}, []

    def serve(engine):
        log.append(engine)
        result = pages.get(engine)
        if isinstance(result, BaseException):
            raise result
        return result

    def playwright(env, url, wait, accept, headless):
        accept(serve('playwright'))

    def selenium(env, url, wait, accept):
        accept(serve('selenium'))

    monkeypatch.setattr(Text, 'traf_fetch_url', lambda env, url: serve('trafilatura'))
    monkeypatch.setattr(Text, 'playwright_fetch_html', playwright)
    monkeypatch.setattr(Text, 'selenium_fetch_html', selenium)
    monkeypatch.setattr(Text, 'host_engines', lambda url, engines: engines)
    monkeypatch.setattr(Text, 'host_wait',
        lambda env, url, delay=None, notify=None: notify and notify(2))
    monkeypatch.setattr(Text, 'host_done', lambda url: None)
    monkeypatch.setattr(Text, 'host_failed', lambda url, engine: None)
    monkeypatch.setattr(Text, 'engine_failed', lambda url, engine: False)
    monkeypatch.setattr(Text, 'engine_time_limit',
        lambda engine, timeout: contextlib.nullcontext())
    return SimpleNamespace(pages=pages, log=log)


def test_fetch_falls_back_between_engines(engines):
    engines.pages.update(playwright=RuntimeError('absent'), selenium=CHALLENGE,
                         trafilatura=page('Bon'))
    assert script.fetch_soup('http://a').title.string == 'Bon'
    assert engines.log == ['playwright', 'selenium', 'trafilatura']


def test_fetch_keeps_the_challenge_page(engines):
    engines.pages.update(selenium=CHALLENGE)
    assert script.fetch_soup('http://a').title.string == 'Just a moment'


def test_fetch_nothing(engines):
    engines.pages.update(trafilatura=RuntimeError('coupé'))
    with pytest.raises(requests.exceptions.RequestException, match='coupé'):
        script.fetch_soup('http://a')


def test_fetch_interrupted(engines, capsys):
    engines.pages.update(playwright=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        script.fetch_soup('http://a')
    assert '^C pendant le téléchargement' in capsys.readouterr().err


# -- références ---------------------------------------------------------------

WIKI = '''<ol class="references">
<li id="cite_note-1"><span class="reference-text">Un <a href="#x">n</a>
 <a class="external" href="http://a.fr/1?utm=1">lien</a></span></li>
<li id="cite_note-2"><span class="reference-text">Sans lien</span></li>
<li id="cite_note-3"><a href="http://a.fr/1">doublon</a></li>
<li id="cite_note-4"><a href="https://b.fr/2">autre</a></li>
</ol>'''


@pytest.mark.parametrize('html', [WIKI, WIKI.replace('<ol class="references">', '<ul>')
                                            .replace('</ol>', '</ul>')])
def test_wikipedia_references(monkeypatch, html):
    monkeypatch.setattr(script, 'fetch_soup', lambda url: soup(html))
    refs = script.extract_wikipedia_references('http://wiki')
    assert [r['url'] for r in refs] == ['http://a.fr/1', 'https://b.fr/2']
    assert len(script.extract_wikipedia_references('http://wiki', max_refs=1)) == 1


def test_file_references(tmp_path, capsys):
    path = tmp_path / 'urls'
    path.write_text('# c\n\nhttp://a.fr/1?x\nftp://b\nhttp://A.fr/1/\nhttp://c.fr\n')
    refs = script.extract_file_references(str(path))
    assert [(r['id'], r['url']) for r in refs] == [('file-3', 'http://a.fr/1'), ('file-6', 'http://c.fr')]
    assert len(script.extract_file_references(str(path), max_refs=1)) == 1
    err = capsys.readouterr().err
    assert 'pas une URL' in err and 'doublon' in err
    path.write_text('  # commentaire\n\n un terme \n')
    assert script.read_terms_file(str(path)) == ['un terme']


def reference(url='http://a.fr/2024/01/02/x', cite='Citation'):
    return {'id': 'r', 'url': url, 'cite_text': cite}


def test_analyze_french_page():
    html = page('Guerre en Ukraine : la situation', 'Le point sur les combats de la journée. ' * 8)
    info = script.analyze_reference(reference(), fetcher=lambda url: soup(html))
    assert (info['status'], info['lang'], info['date']) == ('ok', 'fr', '2024-01-02')
    assert info['title_fr'] == info['title']


def test_analyze_foreign_page():
    html = page('The war in Ukraine', 'The latest news about the fighting today. ' * 8)
    info = script.analyze_reference(reference(), fetcher=lambda url: soup(html))
    assert info['lang'] == 'en' and info['title_fr'] == 'FR:The war in Ukraine'


@pytest.mark.parametrize('failure, status', [
    (None, 'anti-bot'),
    (requests.exceptions.RequestException('coupé'), 'erreur: coupé'),
    (ValueError('boum'), 'erreur inattendue: boum'),
])
def test_analyze_failures(failure, status):
    def fetch(url):
        if failure:
            raise failure
        return soup(CHALLENGE)
    info = script.analyze_reference(reference(), fetcher=fetch)
    assert status in info['status'] and info['title'] == 'Citation'


def info(**kwargs):
    values = {'domain': 'a.fr', 'title': 'Un "titre"', 'title_fr': '', 'description': 'Desc',
              'description_fr': '', 'url': 'http://a.fr/x', 'date': '2024-01-02'}
    values.update(kwargs)
    return values


def test_render_block():
    block = script.render_osint_block('r', info(), {'a.fr': 'journal'})
    assert block.startswith('.. osint:event:: journal_Un_titre\n')
    for line in (':label: Un «titre»', ':description: Desc', ':from: journal',
                 ':url: http://a.fr/x', ':begin: 2024-01-02'):
        assert f'    {line}\n' in block
    plain = script.render_osint_block('r', info(description=''))
    assert ':from: a.fr' in plain and ':description:' not in plain


def test_reorder_and_sort():
    refs = [{'url': f'http://{d}/{i}'} for i, d in enumerate('aaaabc')]
    ordered = script.reorder_avoid_consecutive_domains(refs)
    assert sorted(r['url'] for r in ordered) == sorted(r['url'] for r in refs)
    assert [script.domain_of(r['url']) for r in ordered][:4] == ['a', 'b', 'a', 'c']
    entries = [('b', '2024', '1'), ('A', '', '2'), ('c', '2025', '3')]
    assert script.render_entries(entries) == '2\n1\n3'
    assert script.render_entries(entries, 'date') == '3\n1\n2'


def test_process_references(tmp_path, isolated, capsys):
    out = tmp_path / 'out.rst'
    refs = [dict(reference('http://a.fr/1'), rank=1), reference('http://a.fr/1/'),
            reference('http://known.fr'), reference('http://b.fr/2')]

    def fetch(url):
        if 'b.fr' in url:
            raise ValueError('boum')
        return soup(page())
    text = script.process_references(refs, {}, {'http://known.fr'}, 1.5, fetcher=fetch,
                                     output=str(out), save_every=1)
    assert text.count('.. osint:event::') == 2 and out.read_text() == text
    assert isolated.sleeps == [1.5, 1.5] and not (tmp_path / 'out.rst.tmp').exists()
    err = capsys.readouterr().err
    assert '#1 ' in err and 'already present' in err and 'en double' in err


# -- commandes wikipedia et file ----------------------------------------------

@pytest.fixture
def commands(monkeypatch):
    calls = {}
    monkeypatch.setattr(script, 'init_harvest',
        lambda common, **kwargs: calls.update(init=kwargs) or ('s', 'b'))
    monkeypatch.setattr(script, 'load_quest', lambda builddir: SimpleNamespace(
        sources={1: SimpleNamespace(url='http://known.fr')}))
    monkeypatch.setattr(script, 'fetch_soup', lambda url: soup(WIKI if 'wiki' in url else page()))
    return calls


def invoke(command, *args, code=0):
    result = CliRunner().invoke(command, list(args), obj=SimpleNamespace(docdir='.'))
    assert result.exit_code == code, result.output + repr(result.exception)
    return result.output


def test_wikipedia_command(commands, tmp_path):
    assert invoke(script.wikipedia, 'http://wiki').count('.. osint:event::') == 2
    out = tmp_path / 'o.rst'
    invoke(script.wikipedia, 'http://wiki', '-o', str(out), '--headed')
    assert out.read_text().count('.. osint:event::') == 2 and commands['init']['headed'] is True


def test_wikipedia_unreachable(commands, monkeypatch):
    def fail(url):
        raise requests.exceptions.RequestException('coupé')
    monkeypatch.setattr(script, 'fetch_soup', fail)
    assert 'Unable to retrieve' in invoke(script.wikipedia, 'http://wiki', code=1)


def test_file_command(commands, tmp_path):
    path, out = tmp_path / 'urls', tmp_path / 'o.rst'
    path.write_text('http://a.fr/1\n')
    assert '.. osint:event::' in invoke(script.file_cmd, str(path))
    invoke(script.file_cmd, str(path), '-o', str(out))
    assert '.. osint:event::' in out.read_text()


@pytest.mark.xfail(strict=True, reason="--delay est déclaré type=int : la valeur "
    "par défaut 0.5 devient 0, aucune pause entre deux téléchargements")
def test_default_delay(commands, tmp_path, isolated):
    path = tmp_path / 'urls'
    path.write_text('http://a.fr/1\n')
    invoke(script.file_cmd, str(path))
    assert isolated.sleeps == [0.5]


# -- navigateur ---------------------------------------------------------------

class Page:
    def __init__(self, html=page()):
        self.html, self.url, self.calls, self.errors = html, 'http://a.fr', [], []
        self.frames = []
        self.missing = False

    def goto(self, url, **kwargs):
        self.url = url
        self.calls.append(('goto', url, kwargs.get('referer')))

    def content(self):
        if self.errors:
            raise self.errors.pop(0)
        return self.html

    def set_default_timeout(self, timeout):
        pass

    def wait_for_load_state(self, *args, **kwargs):
        raise TimeoutError

    def wait_for_timeout(self, ms):
        self.calls.append(('wait', ms))

    def wait_for_selector(self, css, **kwargs):
        if self.missing:
            raise TimeoutError

    def close(self):
        raise RuntimeError('déjà fermée')


class Driver:
    def __init__(self):
        self.page_source, self.current_url = page(), 'http://a.fr'
        self.switch_to = SimpleNamespace(default_content=lambda: None, frame=self.enter)
        self.buttons, self.frames = [], []

    def enter(self, frame):
        if frame == 'cassée':
            raise RuntimeError

    def set_page_load_timeout(self, seconds):
        self.timeout = seconds

    def get(self, url):
        self.current_url = url

    def find_elements(self, by, value):
        return self.frames if value == 'iframe' else self.buttons


@pytest.fixture
def browser(monkeypatch):
    tab, driver = Page(), Driver()
    monkeypatch.setattr(Text, 'playwright_context',
        lambda env, name, **kwargs: ('k', SimpleNamespace(new_page=lambda: tab)))
    monkeypatch.setattr(Text, '_playwright_modes', {'k': True}, raising=False)
    monkeypatch.setattr(Text, 'selenium_driver', lambda env, name, **kwargs: driver)
    monkeypatch.setattr(Text, 'playwright_goto', lambda env, p, url, **kwargs: p.goto(url))
    monkeypatch.setattr(Text, 'selenium_goto', lambda env, d, url: d.get(url))
    return SimpleNamespace(page=tab, driver=driver)


def session(engine='playwright'):
    return script.BrowserSession(script.get_env(), engine)


def test_playwright_session(browser):
    with session() as s:
        assert s.headless is True
        s.goto('http://x')
        assert s.current_url() == 'http://x'
        s.settle(10)
        assert s.wait_for('a') is True
        browser.page.missing = True
        assert s.wait_for('a') is False
        browser.page.errors = [RuntimeError('page is navigating')]
        assert s.html() == browser.page.html
        browser.page.errors = [RuntimeError('autre')]
        with pytest.raises(RuntimeError, match='autre'):
            s.html()
        browser.page.errors = [RuntimeError('navigating')] * 15
        assert s.html() == browser.page.html
    assert s._page is None


def test_selenium_session(browser, isolated):
    pytest.importorskip('selenium')
    with session('selenium') as s:
        assert s.headless is False and browser.driver.timeout == 20
        s.goto('http://x')
        assert (s.current_url(), s.html()) == ('http://x', browser.driver.page_source)
        s.settle(500)
        assert isolated.sleeps == [0.5]
        browser.driver.buttons = [SimpleNamespace(is_displayed=lambda: True, click=lambda: None)]
        assert s.wait_for('a', 100) in (True, False)
        browser.driver.frames = ['cassée', 'ok']
        assert s.click_any(['OK']) is True
        browser.driver.buttons = []
        assert s.click_any(['OK']) is False


def test_missing_browser(monkeypatch):
    def fail(*args, **kwargs):
        raise ImportError('playwright')
    monkeypatch.setattr(Text, 'playwright_context', fail)
    with pytest.raises(RuntimeError, match='not installed'):
        session().start()


def test_click_in_frames(browser):
    clicked = []

    def locator(count):
        return SimpleNamespace(count=lambda: count,
            first=SimpleNamespace(click=lambda timeout: clicked.append(1)))

    def broken(*args, **kwargs):
        raise RuntimeError
    with session() as s:
        browser.page.frames = [SimpleNamespace(get_by_role=lambda *a, **k: locator(0),
                                               locator=lambda *a, **k: locator(1))]
        assert s.click_any(['OK']) is True and clicked
        browser.page.frames = [SimpleNamespace(get_by_role=broken)]
        assert s.click_any(['OK']) is False


@pytest.mark.parametrize('engine', ['playwright', 'selenium'])
def test_resolve_redirect(browser, engine):
    with session(engine) as s:
        final, html = s.resolve_redirect('https://www.google.com/goto?u=1', referer='r')
        assert final.startswith('https://www.google.com')
        final, _ = s.resolve_redirect('http://a.fr/x')
        assert final == 'http://a.fr/x' and s._html_cache
        s.drop_cached('http://a.fr/x')
        assert 'http://a.fr/x' not in s._html_cache


@pytest.mark.parametrize('engine', ['playwright', 'selenium'])
def test_session_fetch_soup(browser, engines, engine):
    with session(engine) as s:
        s.navigate('http://a.fr')
        script.ENGINES[:] = [engine, 'trafilatura']
        assert s.fetch_soup('http://a.fr/1').title.string == 'Un titre'
        s._html_cache['http://a.fr/c'] = page('Cache')
        assert s.fetch_soup('http://a.fr/c').title.string == 'Cache'


def test_session_fetch_soup_fallbacks(browser, engines):
    engines.pages['trafilatura'] = page('Secours')
    with session() as s:
        s._html_cache['http://a.fr/c'] = CHALLENGE
        browser.page.html = CHALLENGE
        assert s.fetch_soup('http://a.fr/c').title.string == 'Secours'
        script.FETCH_OPTIONS['a.fr'] = {'fetchmethod': 'trafilatura'}
        assert s.fetch_soup('http://a.fr/d').title.string == 'Secours'
        script.FETCH_OPTIONS.clear()
        engines.pages.clear()
        assert s.fetch_soup('http://a.fr/e').title.string == 'Just a moment'


# -- Google -------------------------------------------------------------------

def test_query_and_url():
    assert script.normalize_site('https://www.a.fr/monde/') == 'a.fr/monde'
    assert script.build_google_query('a.fr', ' x y ') == 'site:a.fr "x y"'
    assert script.build_google_query('a.fr', 'x', exact=False) == 'site:a.fr x'
    url = script.google_search_url('q', start=10, sort='date')
    assert 'start=10' in url and 'tbs=sbd' in url


def link(href, title='Titre', cite=''):
    cite = f'<cite>{cite}</cite>' if cite else ''
    return f'<a href="{href}"><h3>{title}</h3>{cite}</a>'


def test_parse_results():
    html = ''.join([
        link('https://a.fr/1?x'), link('https://a.fr/1'), link('https://autre.fr/2'),
        link('/url?q=https://a.fr/3'), link('/url?sa=1', cite='https://a.fr › x'),
        link('/goto?url=abc', cite='https://a.fr'), link('/goto?url=video'),
        link('/goto?url=ext', cite='https://autre.fr'), link('#ancre'),
        '<a href="https://a.fr/sans-titre">x</a>'])
    results = script.parse_google_results(html, 'a.fr')
    assert [r['url'] for r in results if r['url']] == ['https://a.fr/1', 'https://a.fr/3']
    assert [r['redirect'].split('.com')[1] for r in results if r['redirect']] == [
        '/url?sa=1', '/goto?url=abc']


def test_parse_results_fallback():
    html = ('<a href="https://a.fr/1">Un titre suffisamment long</a>'
            '<a href="https://a.fr/2">court</a>')
    assert [r['url'] for r in script.parse_google_results(html, 'a.fr')] == ['https://a.fr/1']


@pytest.mark.parametrize('url, html, captcha, consent', [
    ('http://g/sorry/', '', True, False),
    ('http://g', 'Unusual Traffic', True, False),
    ('http://consent.google.com', '', False, True),
    ('http://g', '<iframe src="https://consent.google.com/x">', False, True),
    ('http://g', "Avant d'accéder à Google", False, True),
])
def test_google_pages(url, html, captcha, consent):
    assert script._is_google_captcha(url, html) is captcha
    assert script._is_google_consent(url, html) is consent


class Session:
    """Navigateur simulé : suite d'états (url, html) de la page Google."""

    def __init__(self, *states, headless=False, clicks=0):
        self.states, self.headless, self.clicks = list(states), headless, clicks

    def goto(self, url):
        pass

    def current_url(self):
        return self.states[0][0]

    def html(self):
        return self.states[0][1]

    def click_any(self, labels):
        self.clicks -= 1
        return self.clicks >= 0

    def settle(self, ms):
        script.time.sleep(ms / 1000)
        if len(self.states) > 1:
            self.states.pop(0)

    def wait_for(self, css, timeout):
        return True


RESULTS = ('http://google', link('https://a.fr/1'))
CAPTCHA = ('http://google/sorry/', 'captcha')
CONSENT = ('http://consent.google.com', '')
OVERLAY = ('http://google', 'before you continue to Google')


def fetch(session, **kwargs):
    return script.google_fetch_results(session, 'u', 'a.fr', captcha_wait=10, **kwargs)


@pytest.mark.parametrize('states, clicks', [
    ([RESULTS], 0), ([CAPTCHA, RESULTS], 0), ([CONSENT, RESULTS], 0),
    ([CONSENT, RESULTS], 1), ([OVERLAY, RESULTS], 0)])
def test_google_results_after_obstacles(states, clicks):
    assert [r['url'] for r in fetch(Session(*states, clicks=clicks))] == ['https://a.fr/1']


@pytest.mark.parametrize('session_, message', [
    (Session(CAPTCHA, headless=True), 'headless'),
    (Session(CAPTCHA), 'not passed in time'),
    (Session(CONSENT, clicks=1000), 'consent not passed'),
])
def test_google_blocked(session_, message):
    with pytest.raises(script.GoogleBlocked, match=message):
        fetch(session_)


def test_google_no_result(tmp_path, capsys):
    dump = tmp_path / 'g.html'
    assert fetch(Session(('http://google', '<title>vide</title>')), dump_html=str(dump)) == []
    assert dump.read_text() == '<title>vide</title>' and 'no result parsed' in capsys.readouterr().err
    assert fetch(Session(OVERLAY, headless=True)) == []
    assert '--dump-html' in capsys.readouterr().err


@pytest.fixture
def google(monkeypatch):
    """Pages de résultats (liste par page) et destinations des redirections."""
    state = SimpleNamespace(pages=[], targets={}, dropped=[])

    def results(session, url, site, **kwargs):
        item = state.pages.pop(0) if state.pages else []
        if isinstance(item, BaseException):
            raise item
        return [dict(r) for r in item]

    def resolve(url, referer=None):
        target = state.targets[url]
        target = target.pop(0) if isinstance(target, list) else target
        if isinstance(target, Exception):
            raise target
        return target, ''
    monkeypatch.setattr(script, 'google_fetch_results', results)
    state.session = SimpleNamespace(resolve_redirect=resolve, drop_cached=state.dropped.append)

    def search(**kwargs):
        return script.google_search_references(state.session, 'a.fr', kwargs.pop('terms', ['t']),
                                               **kwargs)
    state.search = search
    return state


def direct(url):
    return {'url': url, 'redirect': None, 'title': 'T'}


def opaque(token):
    return {'url': None, 'redirect': token, 'title': 'T'}


def test_search_filters_and_follows(google, capsys):
    google.targets.update({
        'ok': 'https://a.fr/r', 'ext': 'https://youtube.com/v',
        'retry': [RuntimeError('réseau'), 'https://google.com/goto', 'https://a.fr/s'],
        'dead': RuntimeError()})
    google.pages = [[direct('https://a.fr/1'), direct('https://a.fr/1/'), direct('https://a.fr/src'),
                     direct('https://a.fr/ev'), opaque('ok'), opaque('ok'), opaque('ext'),
                     opaque('retry'), opaque('dead')]]
    refs = google.search(known_sources={'https://a.fr/src'}, known_urls={'https://a.fr/ev'},
                         retries=2)
    assert [r['url'] for r in refs] == ['https://a.fr/1', 'https://a.fr/r', 'https://a.fr/s']
    assert [r['rank'] for r in refs] == [1, 5, 8]
    assert google.dropped == ['https://a.fr/src', 'https://a.fr/ev', 'https://youtube.com/v']
    err = capsys.readouterr().err
    for message in ('duplicate', 'quest.sources', 'other site', 'link not resolved',
                    '2 result(s) already', '--start-rank 10'):
        assert message in err


def test_search_limits_and_resume(google):
    google.pages = [[direct(f'https://a.fr/{i}') for i in range(1, 11)],
                    [direct('https://a.fr/x')]]
    refs = google.search(start_rank=11, max_refs=1, terms=['t', 'u'])
    assert [r['rank'] for r in refs] == [11]
    google.pages = [[direct('https://a.fr/a'), direct('https://a.fr/b')]]
    assert [r['rank'] for r in google.search(start_rank=2)] == [2]


@pytest.mark.parametrize('failure, message', [
    (script.GoogleBlocked('bloqué'), 'bloqué'), (KeyboardInterrupt(), 'Interrupted')])
def test_search_stops_cleanly(google, capsys, failure, message):
    google.pages = [[direct('https://a.fr/1')], failure]
    assert len(google.search()) == 1
    assert message in capsys.readouterr().err


@pytest.fixture
def google_command(commands, monkeypatch):
    class Fake:
        def __init__(self, env, engine):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def fetch_soup(self, url):
            return soup(page())

    calls = {}

    def search(session, site, terms, **kwargs):
        calls.update(terms=terms, **kwargs)
        return [dict(reference('https://a.fr/1'), rank=1)]
    monkeypatch.setattr(script, 'BrowserSession', Fake)
    monkeypatch.setattr(script, 'google_search_references', search)
    return calls


def test_google_command(google_command, tmp_path):
    terms, out = tmp_path / 't', tmp_path / 'o'
    terms.write_text('deux\n')
    assert '.. osint:event::' in invoke(script.google_cmd, 'a.fr', 'un')
    invoke(script.google_cmd, 'a.fr', 'un', '--terms-file', str(terms), '--urls-only',
           '-o', str(out), '--sort', 'date')
    assert google_command['terms'] == ['un', 'deux'] and google_command['sort'] == 'date'
    assert out.read_text() == '1\thttps://a.fr/1\tCitation'


def test_google_command_errors(google_command, monkeypatch):
    assert 'No search term' in invoke(script.google_cmd, 'a.fr', code=2)

    def fail(env, engine):
        raise RuntimeError('playwright absent')
    monkeypatch.setattr(script, 'BrowserSession', fail)
    assert 'playwright absent' in invoke(script.google_cmd, 'a.fr', 'x', code=1)
