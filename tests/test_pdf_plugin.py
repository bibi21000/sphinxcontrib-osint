"""Tests du plugin pdf : aucun navigateur ni réseau, tout est simulé."""
import base64
import os
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from sphinxcontrib.osint.plugins import Plugin
from sphinxcontrib.osint.plugins.pdf import Pdf

PDF = b'%PDF-1.4 ' + b'x' * 100
URL = 'http://a.example/page'


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    """L'état est porté par les classes : on l'isole d'un test à l'autre."""
    monkeypatch.setattr(Pdf, '_pdf_cache', None)
    monkeypatch.setattr(Pdf, '_pdf_store', None)
    monkeypatch.setattr(Plugin, '_host_last_fetch', {})
    monkeypatch.setattr(Plugin, '_failed',
        {'playwright': set(), 'selenium': set(), 'trafilatura': set()})
    monkeypatch.setattr('time.sleep', lambda seconds: None)


@pytest.fixture
def make_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def func(**config):
        values = {name: default for name, default, _ in Pdf.config_values()}
        values.update(osint_pdf_enabled=True, osint_pdf_minsize=10,
            osint_text_enabled=False, osint_text_wait=2, osint_text_host_delay=0,
            osint_text_host_jitter=0)
        values.update(config)
        return SimpleNamespace(srcdir=str(tmp_path), config=SimpleNamespace(**values))
    return func


@pytest.fixture
def engines(monkeypatch):
    """Remplace les deux navigateurs ; par moteur : contenu, ou exception."""
    pages = {'playwright': PDF, 'selenium': PDF}
    calls = []

    def fake(engine):
        def fetch(cls, env, url, storef, wait=None, headless=None):
            calls.append((engine, wait, headless))
            if isinstance(pages[engine], Exception):
                raise pages[engine]
            with open(os.path.join(env.srcdir, storef), 'wb') as f:
                f.write(pages[engine])
        return classmethod(fetch)

    for engine in pages:
        monkeypatch.setattr(Pdf, f'{engine}_fetch_pdf', fake(engine))
    return SimpleNamespace(pages=pages, calls=calls,
        used=lambda: [c[0] for c in calls])


def saved(tmp_path):
    return tmp_path / 'pdf_cache' / 's1.pdf'


# --- Configuration ------------------------------------------------------------

def test_default_method_is_playwright():
    values = {name: default for name, default, _ in Pdf.config_values()}
    assert values['osint_pdf_method'] == 'playwright'
    assert not hasattr(Pdf, 'pdfkit_fetch_pdf')


def test_generation_browser(make_env):
    assert Pdf.generation_browser(make_env()) is True
    assert Pdf.generation_browser(make_env(osint_pdf_generation='legacy')) is False
    with pytest.raises(ValueError, match='osint_pdf_generation'):
        Pdf.generation_browser(make_env(osint_pdf_generation='other'))


def test_cache_and_store_files(make_env, tmp_path):
    env = make_env()
    assert Pdf.cache_file(env, 'source.s1') == os.path.join('pdf_cache', 's1.pdf')
    assert Pdf.store_file(env, 's1') == os.path.join('pdf_store', 's1.pdf')
    assert (tmp_path / 'pdf_cache').is_dir() and (tmp_path / 'pdf_store').is_dir()


@pytest.mark.parametrize('folder, expected', [
    (None, 'pdf_cache'), ('pdf_cache', 'pdf_cache'), ('pdf_store', 'pdf_store')])
def test_url_links_the_local_file(make_env, tmp_path, folder, expected):
    directive = SimpleNamespace(env=make_env(), options={'url': URL})
    Pdf.cache_file(directive.env, 's1')
    Pdf.store_file(directive.env, 's1')
    if folder:
        (tmp_path / folder / 's1.pdf').write_bytes(PDF)
    assert Pdf.url(directive, 'source.s1') == f'{URL} (:download:`local </{expected}/s1.pdf>`)'


def test_url_without_url_or_disabled(make_env):
    assert Pdf.url(SimpleNamespace(env=make_env(), options={}), 's1') is None
    env = make_env(osint_pdf_enabled=False)
    assert Pdf.url(SimpleNamespace(env=env, options={'url': URL}), 's1') is None


# --- Fichier trop petit -------------------------------------------------------

@pytest.mark.parametrize('content, minsize, kept', [
    (None, 10, False), (b'ab', 10, False), (PDF, 10, True), (b'ab', 0, True)])
def test_check_minsize(make_env, tmp_path, content, minsize, kept):
    path = tmp_path / 'f.pdf'
    if content is not None:
        path.write_bytes(content)
    env = make_env(osint_pdf_minsize=minsize)
    assert Pdf.check_minsize(env, 'source.s1', URL, str(path)) is kept
    assert path.exists() is kept


# --- Impression avec les navigateurs ------------------------------------------

def test_selenium_print_pdf(make_env, monkeypatch, tmp_path):
    class PrintOptions:
        A4 = {'width': 21.0, 'height': 29.7}
    monkeypatch.setattr(Pdf, '_imp_selenium_webdriver_common_print_page_options',
        SimpleNamespace(PrintOptions=PrintOptions), raising=False)
    driver = MagicMock()
    driver.print_page.return_value = base64.b64encode(PDF).decode()
    env = make_env(osint_pdf_margins=[1, 2, 3, 4], osint_pdf_orientation='landscape')
    Pdf.selenium_print_pdf(env, driver, str(tmp_path / 'f.pdf'))
    assert (tmp_path / 'f.pdf').read_bytes() == PDF
    options = driver.print_page.call_args.kwargs['print_options']
    assert (options.page_width, options.page_height) == (21.0, 29.7)
    assert options.orientation == 'landscape'
    assert [options.margin_top, options.margin_bottom,
        options.margin_left, options.margin_right] == [1, 2, 3, 4]


def test_playwright_print_pdf(make_env):
    page = MagicMock()
    Pdf.playwright_print_pdf(make_env(), page, 'f.pdf')
    kwargs = page.pdf.call_args.kwargs
    assert kwargs['path'] == 'f.pdf' and kwargs['format'] == 'A4'
    assert kwargs['landscape'] is False
    assert kwargs['margin']['top'] == '0.5cm'


def test_playwright_print_pdf_visible_browser(make_env, tmp_path):
    page = MagicMock()
    page.pdf.side_effect = Exception('Printing needs headless mode')
    cdp = page.context.new_cdp_session.return_value
    cdp.send.return_value = {'data': base64.b64encode(PDF).decode()}
    env = make_env(osint_pdf_dimension='Letter', osint_pdf_margins=[2.54] * 4)
    Pdf.playwright_print_pdf(env, page, str(tmp_path / 'f.pdf'))
    assert (tmp_path / 'f.pdf').read_bytes() == PDF
    params = cdp.send.call_args.args[1]
    assert (params['paperWidth'], params['paperHeight']) == (8.5, 11)
    assert params['marginTop'] == pytest.approx(1.0)
    cdp.detach.assert_called_once()


def test_playwright_print_pdf_other_error(make_env):
    page = MagicMock()
    page.pdf.side_effect = Exception('Target closed')
    with pytest.raises(Exception, match='Target closed'):
        Pdf.playwright_print_pdf(make_env(), page, 'f.pdf')


def test_cdp_session_closed_on_error(make_env):
    page = MagicMock()
    cdp = page.context.new_cdp_session.return_value
    cdp.send.side_effect = RuntimeError('boom')
    with pytest.raises(RuntimeError):
        Pdf.playwright_cdp_print_pdf(make_env(), page, 'f.pdf')
    cdp.detach.assert_called_once()


def test_selenium_fetch_pdf(make_env, monkeypatch):
    printed, slept = [], []
    monkeypatch.setattr('time.sleep', slept.append)
    monkeypatch.setattr(Pdf, 'selenium_fetch_url',
        classmethod(lambda cls, env, url, prefix='text': 'driver'))
    monkeypatch.setattr(Pdf, 'selenium_print_pdf',
        classmethod(lambda cls, env, driver, storef: printed.append((driver, storef))))
    Pdf.selenium_fetch_pdf(make_env(), URL, 'f.pdf', wait=3)
    Pdf.selenium_fetch_pdf(make_env(), URL, 'g.pdf')
    assert printed == [('driver', 'f.pdf'), ('driver', 'g.pdf')]
    assert slept == [3]


def test_playwright_fetch_pdf(make_env, monkeypatch):
    page = MagicMock()
    monkeypatch.setattr(Pdf, 'playwright_fetch_url',
        classmethod(lambda cls, env, url, prefix='text', headless=None: page))
    Pdf.playwright_fetch_pdf(make_env(), URL, 'f.pdf', wait=2)
    page.wait_for_timeout.assert_called_once_with(2000)
    page.pdf.assert_called_once()
    page.close.assert_called_once()


def test_playwright_fetch_pdf_closes_page_on_error(make_env, monkeypatch):
    page = MagicMock()
    page.pdf.side_effect = Exception('Target closed')
    monkeypatch.setattr(Pdf, 'playwright_fetch_url',
        classmethod(lambda cls, env, url, prefix='text', headless=None: page))
    with pytest.raises(Exception):
        Pdf.playwright_fetch_pdf(make_env(), URL, 'f.pdf')
    page.close.assert_called_once()


# --- Aiguillage ---------------------------------------------------------------

def test_init_source(make_env, monkeypatch):
    called = []
    monkeypatch.setattr(Pdf, 'save',
        classmethod(lambda cls, env, name, url, **kw: called.append((name, url, kw))))
    source = SimpleNamespace(name='source.s1', url=URL, fetchmethod='selenium',
        fetchdelay=1, fetchwait=2, fetchheadless=True)
    Pdf.init_source(make_env(), source)
    assert called == [('source.s1', URL, {'fetchmethod': 'selenium',
        'fetchdelay': 1, 'fetchwait': 2, 'fetchheadless': True})]
    # plugin désactivé, pas d'url, ou impression faite par le plugin text
    Pdf.init_source(make_env(osint_pdf_enabled=False), source)
    Pdf.init_source(make_env(), SimpleNamespace(url=None))
    Pdf.init_source(make_env(osint_text_enabled=True), source)
    assert len(called) == 1
    Pdf.init_source(make_env(osint_text_enabled=True, osint_pdf_generation='legacy'), source)
    assert len(called) == 2


# --- Téléchargement -----------------------------------------------------------

def test_save_with_playwright_first(make_env, engines, tmp_path):
    Pdf.save(make_env(), 'source.s1', URL)
    assert saved(tmp_path).read_bytes() == PDF
    assert engines.calls == [('playwright', 2, None)]


@pytest.mark.parametrize('folder', ['pdf_cache', 'pdf_store'])
def test_save_skips_existing_file(make_env, engines, tmp_path, folder):
    (tmp_path / folder).mkdir()
    (tmp_path / folder / 's1.pdf').write_bytes(PDF)
    Pdf.save(make_env(), 'source.s1', URL)
    assert engines.calls == []


@pytest.mark.parametrize('failure', [RuntimeError('boom'), b'ab'])
def test_save_falls_back_to_selenium(make_env, engines, tmp_path, failure):
    engines.pages['playwright'] = failure
    env = make_env()
    Pdf.save(env, 'source.s1', URL)
    assert engines.used() == ['playwright', 'selenium']
    assert saved(tmp_path).read_bytes() == PDF
    # l'échec est retenu : la source suivante du même site évite playwright
    Pdf.save(env, 'source.s2', URL)
    assert engines.used() == ['playwright', 'selenium', 'selenium']


def test_save_ident_options(make_env, engines):
    Pdf.save(make_env(), 'source.s1', URL, fetchmethod='selenium',
        fetchwait=7, fetchheadless=False)
    assert engines.calls == [('selenium', 7, False)]


def test_save_all_engines_fail(make_env, engines, tmp_path):
    engines.pages.update(playwright=b'ab', selenium=b'ab')
    Pdf.save(make_env(), 'source.s1', URL)
    assert not saved(tmp_path).exists()


@pytest.mark.parametrize('method', ['playwright', 'selenium'])
def test_save_legacy(make_env, engines, method):
    env = make_env(osint_pdf_generation='legacy', osint_pdf_method=method)
    Pdf.save(env, 'source.s1', URL)
    assert engines.calls == [(method, None, None)]


def test_save_legacy_pdfkit_falls_back(make_env, engines, tmp_path, monkeypatch):
    warnings = []
    monkeypatch.setattr('sphinxcontrib.osint.plugins.pdf.log.warning',
        lambda msg, *args, **kw: warnings.append(msg))
    env = make_env(osint_pdf_generation='legacy', osint_pdf_method='pdfkit')
    Pdf.save(env, 'source.s1', URL)
    assert engines.used() == ['playwright']
    assert saved(tmp_path).exists()
    assert 'pdfkit' in warnings[0]


def test_save_legacy_ident_method_first(make_env, engines):
    engines.pages['selenium'] = RuntimeError('boom')
    env = make_env(osint_pdf_generation='legacy')
    Pdf.save(env, 'source.s1', URL, fetchmethod='selenium')
    assert engines.used() == ['selenium', 'playwright']


@pytest.mark.parametrize('config', [
    {'osint_pdf_generation': 'legacy', 'osint_pdf_method': 'other'},
    {'osint_pdf_generation': 'other'}])
def test_save_bad_configuration_does_not_raise(make_env, engines, tmp_path, config):
    Pdf.save(make_env(**config), 'source.s1', URL)
    assert engines.calls == []
    assert not saved(tmp_path).exists()


def test_folders_created_under_source_dir(make_env, engines, tmp_path, monkeypatch):
    # sphinx-build est souvent lancé ailleurs que dans le dossier source
    env = make_env()
    env.srcdir = str(tmp_path / 'docs')
    other = tmp_path / 'elsewhere'
    other.mkdir()
    monkeypatch.chdir(other)
    Pdf.save(env, 'source.s1', URL)
    Pdf.store_file(env, 's1')
    assert (tmp_path / 'docs' / 'pdf_cache' / 's1.pdf').read_bytes() == PDF
    assert (tmp_path / 'docs' / 'pdf_store').is_dir()
    assert list(other.iterdir()) == []
