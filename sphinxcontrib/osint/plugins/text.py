# -*- encoding: utf-8 -*-
"""
The text plugin
------------------


"""
from __future__ import annotations

__author__ = 'bibi21000 aka Sébastien GALLET'
__email__ = 'bibi21000@gmail.com'

import os
import time
import shutil
from urllib.parse import urlsplit
from string import punctuation
import re
import time
import textwrap
from docutils import nodes
from sphinx import addnodes
from sphinx.util import logging

from .. import CollapseNode
from ..interfaces import SeleniumInterface, PlaywrightInterface
from . import reify_classmethod, PluginSource
from . import markdownlib

log = logging.getLogger(__name__)


class Text(PluginSource, SeleniumInterface, PlaywrightInterface):
    name = 'text'
    order = 10
    _youtube_cache = None
    _text_cache = None
    _text_store = None
    _translator = {}

    @reify_classmethod
    def _imp_trafilatura_downloads(cls):
        """Lazy loader for import trafilatura.downloads"""
        import importlib
        return importlib.import_module('trafilatura.downloads')

    @reify_classmethod
    def _imp_trafilatura(cls):
        """Lazy loader for import trafilatura"""
        import importlib
        return importlib.import_module('trafilatura')

    @reify_classmethod
    def _imp_pdf(cls):
        """Lazy loader for the pdf plugin (the pdf is printed from the page downloaded here)"""
        import importlib
        return importlib.import_module('sphinxcontrib.osint.plugins.pdf').Pdf

    @reify_classmethod
    def _imp_pytubefix(cls):
        """Lazy loader for import pytubefix"""
        import importlib
        return importlib.import_module('pytubefix')

    @reify_classmethod
    def _imp_bskylib(cls):
        """Lazy loader for import bskylib"""
        import importlib
        return importlib.import_module('sphinxcontrib.osint.plugins').bskylib

    @reify_classmethod
    def _imp_pymupdf(cls):
        """Lazy loader for import pymupdf"""
        import importlib
        return importlib.import_module('pymupdf')

    @reify_classmethod
    def _imp_pymupdf4llm(cls):
        """Lazy loader for import pymupdf4llm"""
        import importlib
        return importlib.import_module('pymupdf4llm')

    @reify_classmethod
    def _imp_json(cls):
        """Lazy loader for import json"""
        import importlib
        return importlib.import_module('json')

    @classmethod
    def config_values(cls):
        return [
            ('osint_text_enabled', False, 'html'),
            ('osint_text_store', 'text_store', ''),
            ('osint_text_argos_dir', '.argos', ''),
            ('osint_text_cache', 'text_cache', ''),
            # str or list of backends tried in order. 'deep:google', 'deep:mymemory' use
            # deep_translator ; other names are passed to `translators` (bing, alibaba, ...)
            ('osint_text_translator', ['gtx', 'deep:google', 'bing', 'alibaba', 'argos'], ''),
            ('osint_text_translate', None, ''),
            ('osint_text_original', False, ''),
            ('osint_text_youtube_download', False, ''),
            ('osint_text_youtube_cache', 'youtube_videos_cache', ''),
            ('osint_text_youtube_timeout', 180, ''),
            ('osint_text_raw', False, ''),
            # Extract html, pdf and youtube subtitles as markdown, and translate
            # it following its structure. Only for the new downloads : remove the
            # json files of the cache to extract them again.
            ('osint_text_markdown', False, 'html'),
            ('osint_text_delete', [], ''),
            ('osint_text_selenium', 'chrome', ''),
            # Browser profile for selenium (chrome, opera : user data dir + optional
            # profile name, ie 'Default' or 'Profile 1' ; firefox : the profile directory)
            ('osint_text_selenium_user_data_dir', None, ''),
            ('osint_text_selenium_profile', None, ''),
            ('osint_text_playwright', 'chrome', ''),
            # Browser profile for playwright (chromium based browsers only)
            ('osint_text_playwright_user_data_dir', None, ''),
            ('osint_text_playwright_profile', None, ''),
            ('osint_text_minsize', 500, ''),
            # Playwright shows its window by default (less detected than a headless browser,
            # and a captcha can be solved by hand) : needs a display (use xvfb-run on a
            # server). True hides it. The pdf is printed with the devtools protocol
            # when the window is shown. Selenium always shows its window.
            # Overridden by the fetchheadless option of the ident of the site.
            ('osint_text_headless', False, ''),
            # User-Agent and Accept-Language of the trafilatura downloads (the
            # browsers send their own). None : a recent Chrome.
            ('osint_text_user_agent', None, ''),
            ('osint_text_accept_language', 'en-US,en;q=0.9', ''),
            # Referer sent with the first request ('' or None for none)
            ('osint_text_referer', 'https://www.google.com/', ''),
            # Wait for the page to settle, move the mouse and scroll like a reader
            ('osint_text_humanize', True, ''),
            # Seconds to wait after the page is loaded by a browser (playwright
            # or selenium) : lets the javascript (and the anti-bot checks) run.
            # Overridden by the fetchwait option of the ident of the site.
            ('osint_text_wait', 5, 'html'),
            # Playwright's chromium sandbox (without it, Chrome warns about --no-sandbox).
            # Not usable by root (containers) : disabled there whatever the value.
            ('osint_text_playwright_sandbox', True, ''),
            # Seconds before a page load by a browser (playwright, selenium) times out
            ('osint_text_page_timeout', 30, ''),
            # Seconds to wait between two successive downloads from the same
            # site (next engine, next source, pdf plugin...). 0 to disable.
            # Overridden by the fetchdelay option of the ident of the site.
            ('osint_text_host_delay', 30, ''),
            # Random variation of this delay, as a fraction (0.3 : from 21 to 39 s). 0 to disable.
            ('osint_text_host_jitter', 0.3, ''),
            # The browsers (playwright, selenium) are shared by all the downloads : the
            # session is kept. Restart them (same profile) every N downloads. 0 to never.
            ('osint_text_browser_restart', 50, ''),
            ('osint_text_fetch_verbose', True, ''),
        ]

    @reify_classmethod
    def _imp_translators(cls):
        """Lazy loader for import translators"""
        import importlib
        return importlib.import_module('translators')

    @reify_classmethod
    def _imp_deep_translator(cls):
        """Lazy loader for deep_translator (optional)"""
        import importlib
        return importlib.import_module('deep_translator')

    @reify_classmethod
    def _imp_langdetect(cls):
        """Lazy loader for import langdetect"""
        import importlib
        return importlib.import_module('langdetect')

    @classmethod
    def _print_pdf(cls, env, osts, engine, page, pdff):
        """Print the page already downloaded to pdff. A failure here must not
        make the text extraction fail."""
        Pdf = cls._imp_pdf
        try:
            if engine == 'playwright':
                Pdf.playwright_print_pdf(env, page, pdff)
            else:
                Pdf.selenium_print_pdf(env, page, pdff)
            if Pdf.check_minsize(env, osts.name, osts.url, pdff) and env.config.osint_text_fetch_verbose is True:
                log.warning("Pdf printed for %s with %s" % (osts.url, engine))
        except Exception:
            log.exception('Exception printing pdf of %s to %s with %s' % (osts.url, pdff, engine))

    @classmethod
    def selenium_fetch_html(cls, env, url, wait=None, accept=None, pdff=None, osts=None, headless=None):
        """Fetch url using selenium and return the html.

        :param accept: called with the html : returns True if it is a good one.
        :param pdff: if not None and the html is accepted, the page (already loaded)
            is printed to this file.
        """
        # The driver is shared (session kept between downloads) : no quit here
        driver = cls.selenium_fetch_url(env, url)
        if wait:
            time.sleep(wait)
        html = driver.page_source
        if accept is not None and accept(html) and pdff is not None:
            cls._print_pdf(env, osts, 'selenium', driver, pdff)
        return html

    @classmethod
    def playwright_fetch_html(cls, env, url, wait=None, accept=None, pdff=None, osts=None, headless=None):
        """Fetch url using playwright and return the html.

        :param accept: called with the html : returns True if it is a good one.
        :param pdff: if not None and the html is accepted, the page (already loaded)
            is printed to this file.
        :param headless: the fetchheadless of the ident (None : osint_text_headless).
        """
        page = cls.playwright_fetch_url(env, url, headless=headless)
        try:
            if wait:
                page.wait_for_timeout(wait*1000)
            html = page.content()
            if accept is not None and accept(html) and pdff is not None:
                cls._print_pdf(env, osts, 'playwright', page, pdff)
        finally:
            page.close()
        return html

    #: User-Agent of a real Chrome, used by trafilatura (osint_text_user_agent to change it)
    DEFAULT_USER_AGENT = (
        'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/140.0.0.0 Safari/537.36')

    @classmethod
    def traf_browser_headers(cls, env):
        """The headers of a Chrome loading a page after a click on a link
        (instead of the 'trafilatura/x.y' User-Agent, an easy to spot bot)"""
        ua = getattr(env.config, 'osint_text_user_agent', None) or cls.DEFAULT_USER_AGENT
        headers = {
            'User-Agent': ua,
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8',
            'Accept-Language': getattr(env.config, 'osint_text_accept_language', 'en-US,en;q=0.9'),
            'Upgrade-Insecure-Requests': '1',
            'Sec-Fetch-Dest': 'document',
            'Sec-Fetch-Mode': 'navigate',
            'Sec-Fetch-User': '?1',
        }
        match = re.search(r'Chrome/(\d+)', ua)
        if match is not None:
            headers['sec-ch-ua'] = f'"Chromium";v="{match.group(1)}", "Not=A?Brand";v="24", "Google Chrome";v="{match.group(1)}"'
            headers['sec-ch-ua-mobile'] = '?0'
            headers['sec-ch-ua-platform'] = '"Windows"' if 'Windows' in ua else ('"macOS"' if 'Macintosh' in ua else '"Linux"')
        referer = cls.referer(env)
        if referer is not None:
            headers['Referer'] = referer
            headers['Sec-Fetch-Site'] = 'cross-site'
        else:
            headers['Sec-Fetch-Site'] = 'none'
        return headers

    @classmethod
    def traf_fetch_url(cls, env, url):
        """Fetch url using trafilatura, with the headers of a browser"""
        default_headers = getattr(cls._imp_trafilatura_downloads, 'DEFAULT_HEADERS', None)
        if default_headers is not None:
            # trafilatura copies this dict for each request : only way to set more than the user agent
            default_headers.pop('Referer', None)
            default_headers.update(cls.traf_browser_headers(env))
        if env.config.osint_socks_proxy is not None:
            # socks5://USER:PASSWORD@PROXYHOST:PROXYPORT
            cls._imp_trafilatura_downloads.PROXY_URL = env.config.osint_socks_proxy
        return cls._imp_trafilatura.fetch_url(url)

    @classmethod
    def markdown_enabled(cls, env):
        return getattr(env.config, 'osint_text_markdown', False) is True

    @classmethod
    def traf_extract(cls, html_content, include_formatting=True,
            include_links=True, include_comments=True, with_metadata=True,
            markdown=False):
        """Extract text from content using trafilatura.

        :param markdown: the text is markdown (the metadata are unchanged).
        """
        result = cls._imp_json.loads(
            cls._imp_trafilatura.extract(
                html_content,
                include_formatting=include_formatting,
                output_format="json",
                include_links=include_links,
                include_comments=include_comments,
                with_metadata=with_metadata,
        ))
        if markdown is True:
            # Comments stay in their own field and metadata in theirs
            text = cls._imp_trafilatura.extract(
                html_content,
                include_formatting=True,
                output_format="markdown",
                include_links=include_links,
                include_tables=True,
                include_comments=False,
                with_metadata=False,
            )
            if text:
                result['text'] = text
                result['format'] = 'markdown'
        return result

    @classmethod
    def pdf_extract(cls, env, path):
        """Extract the text (markdown if enabled) and the metadata of a pdf file"""
        with cls._imp_pymupdf.open(path) as doc:
            text, markdown = None, False
            if cls.markdown_enabled(env):
                try:
                    text = cls._imp_pymupdf4llm.to_markdown(doc)
                    markdown = True
                except Exception:
                    log.exception("Can't convert %s to markdown (is pymupdf4llm installed ?) : plain text used" % path)
            if text is None:
                text = ''.join(page.get_text() for page in doc)
            metadata = doc.metadata or {}
        result = {
            "title": metadata.get('title', 'unknown'),
            "author": metadata.get('author', 'unknown'),
            "hostname": None,
            "date": metadata.get('modDate', 'unknown'),
            "fingerprint": None,
            "id": None,
            "license": None,
            "comments": None,
            "language": None,
            "image": None,
            "pagetype": None,
            "filedate": metadata.get('creationDate', 'unknown'),
            "source": None,
            "source-hostname": metadata.get('producer', 'unknown'),
            "excerpt": None,
            "categories": None,
            "tags": metadata.get('keywords', 'unknown'),
            "text": text,
        }
        if markdown:
            result['format'] = 'markdown'
        return result

    @classmethod
    def fetch_pdf_url(cls, env, url, pdff=None, timeout=90):
        """Download a pdf and extract it. None if url doesn't return a pdf.

        :param pdff: if not None, the downloaded pdf is also written to this file.
        """
        import requests
        import tempfile
        proxy = env.config.osint_socks_proxy or env.config.osint_http_proxy
        resp = requests.get(url, headers=cls.traf_browser_headers(env), timeout=timeout,
            proxies={'http': proxy, 'https': proxy} if proxy else None)
        resp.raise_for_status()
        if not resp.content.startswith(b'%PDF'):
            return None
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'source.pdf')
            with open(path, 'wb') as f:
                f.write(resp.content)
            result = cls.pdf_extract(env, path)
            if pdff is not None:
                shutil.move(path, pdff)
        result['source'] = url
        result['source-hostname'] = urlsplit(url).hostname
        result['hostname'] = urlsplit(url).hostname
        return result

    '''
    @classmethod
    def split_text(cls, text, size=4000):
        texts = text.split('\n')
        ret = []
        string = ''
        for t in texts:
            if len(t) > size:
                if string != '':
                    ret.append(string)
                    string = ''
                ts = t.split('.')
                for tss in ts:
                    if len(string + tss) < size:
                        string += tss + '.'
                    elif string != '':
                        ret.append(string)
                        string = ''
                    else:
                        if len(tss) > size:
                            words = tss.split(sep=' ')
                            wordstring = ''
                            for w in words:
                                if len(wordstring + w) < size:
                                    wordstring += ' ' + w
                                else:
                                    string = wordstring
                                    wordstring = w
                        else:
                            string += tss
            elif len(string + t) < size:
                string += t
            else:
                ret.append(string)
                string = t
        if string != '':
            ret.append(string)
        return ret
    '''
    @classmethod
    def split_text(cls, text, size=4000, src_lang=None):
        """Découpe `text` en morceaux de `size` caractères maximum.

        Le découpage se fait de préférence en fin de phrase, sinon sur un
        espace, et en dernier recours à `size` caractères pile.
        "".join(chunks) == text : rien n'est perdu ni modifié.
        """
        if size <= 0:
            raise ValueError("size doit être > 0")
        if not text:
            return []
        if len(text) <= size:
            return [text]

        # Fin de phrase : ponctuation CJK sans espace, sinon ponctuation latine
        # suivie d'un espace, ou retour à la ligne.
        if src_lang and src_lang.lower()[:2] in ("zh", "ja", "ko"):
            pattern = r"(?<=[。！？!?])|(?<=\n)"
        else:
            pattern = r"(?<=[.!?…])(?=\s)|(?<=\n)"
        sentences = [s for s in re.split(pattern, text) if s]

        chunks, current = [], ""
        for sentence in sentences:
            # Phrase plus longue que size : on la coupe sur les espaces
            while len(sentence) > size:
                if current:
                    chunks.append(current)
                    current = ""
                cut = sentence.rfind(" ", 0, size)
                cut = cut + 1 if cut > 0 else size
                chunks.append(sentence[:cut])
                sentence = sentence[cut:]

            if len(current) + len(sentence) > size:
                chunks.append(current)
                current = sentence
            else:
                current += sentence

        if current:
            chunks.append(current)
        return chunks

    @classmethod
    def repair(cls, text, badtext_list):
        texts = text.split('\n')
        ret = []
        for t in texts:
            # ~ print(t[-1], t)
            for badtext in badtext_list:
                if badtext in t:
                    t = t.replace(badtext, '')
            if len(t) == 0:
                continue
            if t[-1] not in punctuation:
                ret.append(t + '.')
            else:
                ret.append(t)
        return '\n'.join(ret)

    '''
    @classmethod
    def translate(cls, text, dest=None, url=None, sleep_seconds=0.25, translator='google', src_lang=None):
        if dest is None:
            return False, text, None
        if src_lang is None:
            dlang = cls._imp_langdetect.detect(text)
        else:
            dlang = src_lang
        if dlang == dest:
            return False, text, dlang
        try:
            # ~ if dlang not in cls._translator:
                # ~ cls._translator[dlang] = cls._imp_deep_translator.GoogleTranslator(source=dlang, target=dest)
            texts = cls.split_text(text, src_lang=src_lang)
            translated = []
            # ~ translated = cls._translator[dlang].translate_batch(texts)
            for phrase in texts:
                try:
                    trstd = cls._imp_translators.translate_text(phrase, translator=translator, to_language=dest, from_language=dlang, sleep_seconds=sleep_seconds)
                    translated.append(trstd)
                except Exception:
                    translated.append(phrase)
                    log.exception(f"Can't translate from {dlang} to {dest} for url {url} : {text[:20]} (len : {len(text)})")
            # ~ translated = [cls._imp_translators.translate_text(phrase, translator=translator, to_language=dest, from_language=dlang, sleep_seconds=sleep_seconds) for phrase in texts]
            return True, '\n'.join(translated), dlang
        except Exception:
        # ~ except cls._imp_deep_translator.exceptions.RequestError:
            log.exception(f"Can't translate from {dlang} to {dest} for url {url} : {text[:20]} (len : {len(text)})")
            return False, text, dlang
    '''

    # Backends that failed too often are skipped for the rest of the run
    _backend_failures = {}
    _backend_max_failures = 3
    # Rate limited services are only paused : {service: time.monotonic() of the end}
    _backend_paused_until = {}
    _rate_limit_pause = 600

    @classmethod
    def _service(cls, backend):
        """The remote service of a backend : the quota is shared between them"""
        if backend in ('gtx', 'deep:google', 'google'):
            return 'google'
        return backend

    @classmethod
    def _is_paused(cls, backend):
        return time.monotonic() < cls._backend_paused_until.get(cls._service(backend), 0)

    @classmethod
    def _is_rate_limit(cls, exc):
        """deep_translator raises TooManyRequests, requests an HTTPError 429"""
        if type(exc).__name__ == 'TooManyRequests':
            return True
        return getattr(getattr(exc, 'response', None), 'status_code', None) == 429

    @classmethod
    def _backends(cls, translator):
        if translator is None:
            translator = ['gtx', 'deep:google', 'bing', 'alibaba', 'argos']
        if isinstance(translator, str):
            translator = [translator]
        return list(translator)

    _argos_checked = set()

    @classmethod
    def _argos_translate(cls, phrase, dest, dlang):
        """Offline translation with argos-translate (pip install argostranslate).

        Language models are downloaded once on first use (needs network once).
        Pairs without a direct model are pivoted through english.
        """
        import argostranslate.package as apkg
        import argostranslate.translate as atr

        def code(c):
            return c.lower().split('-')[0] if c.lower() not in ('zh-tw',) else 'zt'

        src, tgt = code(dlang), code(dest)

        def ensure(a, b):
            if (a, b) in cls._argos_checked:
                return
            langs = {l.code: l for l in atr.get_installed_languages()}
            if a in langs and any(t.to_lang.code == b for t in langs[a].translations_from):
                cls._argos_checked.add((a, b))
                return
            apkg.update_package_index()
            for pkg in apkg.get_available_packages():
                if pkg.from_code == a and pkg.to_code == b:
                    apkg.install_from_path(pkg.download())
                    cls._argos_checked.add((a, b))
                    return
            raise ValueError(f"No argos model for {a} -> {b}")

        try:
            ensure(src, tgt)
            return atr.translate(phrase, src, tgt)
        except ValueError:
            if 'en' in (src, tgt):
                raise
            ensure(src, 'en')
            ensure('en', tgt)
            return atr.translate(phrase, src, tgt)

    @classmethod
    def _call_backend(cls, backend, phrase, dest, dlang, sleep_seconds):
        if backend == 'argos':
            return cls._argos_translate(phrase, dest, dlang)
        if backend == 'gtx':
            # Public Google endpoint : no consent page, no extra dependency
            import requests
            resp = requests.post(
                'https://translate.googleapis.com/translate_a/single',
                data={'client': 'gtx', 'sl': dlang, 'tl': dest, 'dt': 't', 'q': phrase},
                headers={'User-Agent': 'Mozilla/5.0'}, timeout=30)
            resp.raise_for_status()
            trstd = ''.join(seg[0] for seg in resp.json()[0] if seg and seg[0])
            time.sleep(sleep_seconds)
            return trstd
        if backend.startswith('deep:'):
            name = backend[5:]
            dt = cls._imp_deep_translator
            klass = {'google': 'GoogleTranslator', 'mymemory': 'MyMemoryTranslator',
                     'libre': 'LibreTranslator'}.get(name)
            if klass is None:
                raise ValueError(f"Unknown deep_translator backend {name}")
            trstd = getattr(dt, klass)(source=dlang, target=dest).translate(phrase)
            time.sleep(sleep_seconds)
            return trstd
        return cls._imp_translators.translate_text(
            phrase, translator=backend, to_language=dest,
            from_language=dlang, sleep_seconds=sleep_seconds)

    @classmethod
    def _translate_chunk(cls, phrase, dest, dlang, translator, sleep_seconds,
                         retries=1, retry_delay=1.0, url=None):
        """Translate one chunk, trying each backend in turn.

        Each backend gets `retries` extra attempts (exponential delay). A backend
        failing `_backend_max_failures` chunks in a row is disabled for the run, so
        a broken service (ie google consent page) does not slow down everything.
        A rate limited service is not retried : it is paused `_rate_limit_pause`
        seconds, then used again.
        Raises a RuntimeError if every backend fails or is paused.
        """
        last_exc = None
        errors = []
        backends = cls._backends(translator)
        available = [b for b in backends if not cls._is_paused(b)]
        active = [b for b in available
                  if cls._backend_failures.get(b, 0) < cls._backend_max_failures]
        if not active:  # everything disabled : give them all another chance
            cls._backend_failures.clear()
            active = available
        for backend in active:
            # paused by a previous backend of the same service
            if cls._is_paused(backend):
                continue
            for attempt in range(retries + 1):
                try:
                    trstd = cls._call_backend(backend, phrase, dest, dlang, sleep_seconds)
                    # Empty answer for a non empty text = silent failure
                    if not trstd and phrase.strip():
                        raise ValueError("Empty translation")
                    cls._backend_failures[backend] = 0
                    return trstd
                except Exception as exc:
                    last_exc = exc
                    if cls._is_rate_limit(exc):
                        service = cls._service(backend)
                        cls._backend_paused_until[service] = time.monotonic() + cls._rate_limit_pause
                        errors.append(f"{backend}: {type(exc).__name__}: {exc}")
                        log.warning(f"Translation with {backend} rate limited "
                                    f"({type(exc).__name__}: {exc}) for url {url} ; "
                                    f"{service} paused for {cls._rate_limit_pause} seconds")
                        break
                    if attempt == retries:
                        errors.append(f"{backend}: {type(exc).__name__}: {exc}")
                    if attempt < retries:
                        time.sleep(retry_delay * (2 ** attempt))
                        continue
                    cls._backend_failures[backend] = cls._backend_failures.get(backend, 0) + 1
                    log.warning(f"Translation with {backend} failed "
                                f"({type(exc).__name__}: {exc}) for url {url}"
                                f"{' ; disabled' if cls._backend_failures[backend] >= cls._backend_max_failures else ''}")
        if not errors:
            errors.append('all paused after a rate limit')
        raise RuntimeError('All translators failed -> ' + ' | '.join(errors)) from last_exc

    @classmethod
    def translate(cls, text, dest=None, url=None, sleep_seconds=1, translator=None,
                  src_lang=None, retries=1, retry_delay=2.0):
        if dest is None:
            return False, text, None
        if src_lang is None:
            dlang = cls._imp_langdetect.detect(text)
        else:
            dlang = src_lang
        if dlang == dest:
            return False, text, dlang
        try:
            texts = cls.split_text(text, src_lang=src_lang)
            translated = []
            failed = 0
            for phrase in texts:
                try:
                    translated.append(cls._translate_chunk(
                        phrase, dest, dlang, translator, sleep_seconds,
                        retries=retries, retry_delay=retry_delay, url=url))
                except Exception:
                    # Every backend failed : keep the original text
                    failed += 1
                    translated.append(phrase)
                    log.exception(f"Can't translate from {dlang} to {dest} for url {url} : "
                                  f"{phrase[:20]} (len : {len(phrase)}) with all translators")
            # Nothing translated at all : report it, so the text is not saved as done
            if texts and failed == len(texts):
                return False, text, dlang
            return True, '\n'.join(translated), dlang
        except Exception:
            log.exception(f"Can't translate from {dlang} to {dest} for url {url} : "
                          f"{text[:20]} (len : {len(text)})")
            return False, text, dlang

    # Verification of the translations (osint_text check)
    _check_piece_size = 250
    _check_min_line = 40
    _check_chunk_size = 4000
    # Never translated : markdown link syntax and urls
    _check_protected = re.compile(
        r'(\]\((?:[^()\s]|\([^()\s]*\))*\)'
        r'|\[(?=[^\]\n]*\]\()'
        r'|\[https?://[^\s\[\]]+\](?!\()'
        r'|https?://[^\s\[\]()<>"]+)')
    _check_min_letters = 12

    @classmethod
    def foreign_language(cls, text, dest, hint=None):
        """The language of `text` if it is clearly not `dest`, else None.

        langdetect is not reliable on short texts : in case of doubt the text
        is considered as translated. `hint` is the original language of the
        document, used to help with short texts.
        """
        def base(code):
            return code.lower().split('-')[0]

        text = cls._check_protected.sub(' ', text)
        letters = sum(c.isalpha() for c in text)
        if letters < cls._check_min_letters:
            return None
        cls._imp_langdetect.DetectorFactory.seed = 0
        try:
            probs = cls._imp_langdetect.detect_langs(text)
        except cls._imp_langdetect.LangDetectException:
            return None
        if sum(p.prob for p in probs if base(p.lang) == base(dest)) >= 0.2:
            return None
        lang = None
        if hint and base(hint) != base(dest):
            lang = next((p.lang for p in probs if base(p.lang) == base(hint)), None)
        if lang is None:
            if probs[0].prob < (0.9 if letters < 60 else 0.5):
                return None
            lang = probs[0].lang
        # langdetect returns zh-cn, the translators want zh-CN
        code, _, region = lang.partition('-')
        return f'{code}-{region.upper()}' if region else code

    @classmethod
    def check_translation(cls, env, result, url, dry_run=False, sleep_translate=1.25):
        """Check that text, title, excerpt, yt_title and yt_text are in
        osint_text_translate.

        The parts in another language are translated. `result` is never
        modified : a new dict is returned.

        :returns: (new result, list of the fields not translated)
        :raises RuntimeError: a translation failed : nothing must be saved
        """
        dest = env.config.osint_text_translate
        new = dict(result)
        fields = []
        errors = []
        hint = None
        source_lang = None
        foreign = total = 0

        def translate_piece(piece, lang):
            """Translate a text without link. Raise if it can't be done"""
            core = piece.strip()
            if not any(c.isalpha() for c in markdownlib.TOKEN.sub(' ', core)):
                return piece
            try:
                ret = cls._translate_chunk(core, dest, lang,
                    env.config.osint_text_translator, sleep_translate, url=url).strip()
                plain = markdownlib.TOKEN.sub(' ', core)
                letters = sum(c.isalpha() for c in plain)
                if letters >= 60 and ret == core:
                    raise RuntimeError('the translator returned the original text')
                if letters >= 200 and cls.foreign_language(
                        markdownlib.TOKEN.sub(' ', ret), dest) is not None:
                    raise RuntimeError(f'the answer is still not in {dest}')
            except Exception as exc:
                errors.append(str(exc))
                raise
            lead = piece[:len(piece) - len(piece.lstrip())]
            trail = piece[len(piece.rstrip()):]
            return lead + ret + trail

        def translate_run(run, lang):
            """Translate the text around the links, which are kept as they are"""
            parts = cls._check_protected.split(run)
            # Odd indexes are the protected parts
            return ''.join(part if i % 2 else translate_piece(part, lang)
                for i, part in enumerate(parts))

        def translate(value):
            """Translate the parts of `value` which are not in `dest`.

            The detection is done on small pieces (lines, then sentences) :
            a long text partially translated looks like a translated one.
            """
            nonlocal source_lang, foreign, total
            def letters(part):
                return sum(c.isalpha() for c in cls._check_protected.sub(' ', part))

            def detect(piece):
                # Markdown placeholders are not text
                return cls.foreign_language(
                    markdownlib.TOKEN.sub(' ', piece), dest, hint=hint)

            # A long line is checked alone. Only consecutive short lines
            # (ie subtitles) are grouped : they can't be detected one by one
            pieces, short = [], ''
            for line in value.splitlines(keepends=True):
                if letters(line) < cls._check_min_line:
                    short += line
                    # A finished sentence is not grouped with the next one
                    ended = short.rstrip().endswith(('.', '!', '?', '…', '»'))
                    if len(short) >= cls._check_piece_size or (ended and letters(short) >= 25):
                        pieces.append(short)
                        short = ''
                    continue
                if short:
                    pieces.append(short)
                    short = ''
                parts = cls.split_text(line, size=cls._check_piece_size)
                # The end of a line stays with its beginning
                if len(parts) > 1 and letters(parts[-1]) < cls._check_min_line:
                    parts[-2:] = [parts[-2] + parts[-1]]
                pieces.extend(parts)
            if short:
                pieces.append(short)
            langs = [detect(piece) for piece in pieces]
            # A short start of a foreign sentence ("We're partnering with")
            for i in range(len(pieces) - 2, -1, -1):
                part = pieces[i].rstrip()
                if (langs[i] is None and langs[i + 1] is not None
                        and 0 < letters(part) < cls._check_min_line
                        and part[-1] not in '.!?:…»'
                        and cls.foreign_language(part, dest, hint=langs[i + 1]) is not None):
                    langs[i] = langs[i + 1]
            runs = []  # [language or None, text]
            for piece, lang in zip(pieces, langs):
                if runs and runs[-1][0] == lang and \
                        len(runs[-1][1]) + len(piece) <= cls._check_chunk_size:
                    runs[-1][1] += piece
                else:
                    runs.append([lang, piece])
            ret = []
            for lang, run in runs:
                size = len(cls._check_protected.sub(' ', run))
                total += size
                if lang is not None:
                    foreign += size
                if lang is None:
                    ret.append(run)
                    continue
                source_lang = lang
                # dry run : only mark it as to be translated
                ret.append(run + ' ' if dry_run else translate_run(run, lang))
            return ''.join(ret)

        def paragraphs(value):
            # The markdown units are grouped : check them one by one
            return '\n\n'.join(translate(part) for part in value.split('\n\n'))

        # field, key of its original language
        for which, lang_key in (('text', 'language'), ('title', 'language'),
                ('excerpt', 'language'), ('yt_title', 'yt_language'),
                ('yt_text', 'yt_language')):
            value = result.get(which)
            if not isinstance(value, str) or not value.strip():
                continue
            source_lang = None
            foreign = total = 0
            hint = result.get(lang_key)
            if which in ('text', 'yt_text') and result.get('format') == 'markdown':
                txt, _, _ = markdownlib.translate_markdown(value, paragraphs,
                    split=lambda v, size: cls.split_text(v, size=size))
            else:
                txt = translate(value)
            if errors:
                raise RuntimeError(f'{which} : {errors[0]}')
            # translate_markdown reformats the text : keep it if nothing was foreign
            if source_lang is None or txt == value:
                continue
            fields.append(which)
            if dry_run:
                continue
            new[which] = txt
            if env.config.osint_text_original is True:
                new.setdefault(f'{which}_orig', value)
            # A foreign quotation doesn't change the language of the document
            if which in ('text', 'yt_text') and foreign > total / 2:
                new[lang_key] = source_lang
        return new, fields

    @classmethod
    def init(cls, env):
        """
        """
        if cls._youtube_cache is None:
            cls._youtube_cache = env.config.osint_text_youtube_cache
            os.makedirs(cls._youtube_cache, exist_ok=True)
        if cls._text_cache is None:
            cls._text_cache = env.config.osint_text_cache
            os.makedirs(cls._text_cache, exist_ok=True)
        if cls._text_store is None:
            cls._text_store = env.config.osint_text_store
            os.makedirs(cls._text_store, exist_ok=True)

    @classmethod
    def init_source(cls, env, osint_source):
        """
        """
        if env.config.osint_text_enabled and osint_source.url is not None:
            # posts of social networks are read with their api when possible
            if not cls.save_social(env, osint_source):
                cls.save(env, osint_source)
        elif env.config.osint_text_enabled and osint_source.local is not None:
            cls.save_local(env, osint_source)
        elif env.config.osint_text_enabled and osint_source.youtube is not None:
            cls.save_youtube(env, osint_source)
        elif env.config.osint_text_enabled and osint_source.bsky is not None:
            cls.save_bsky(env, osint_source)

    @classmethod
    def load(cls, env, fname):
        log.debug("osint_source load %s" % (fname))
        cachef = os.path.join(env.srcdir, cls.cache_file(env, fname.replace(f"{cls.category}.", "")))
        storef = os.path.join(env.srcdir, cls.store_file(env, fname.replace(f"{cls.category}.", "")))

        if os.path.isfile(cachef):
            localf = cachef
        elif os.path.isfile(storef):
            localf = storef
        else:
            return None

        localfull = os.path.join(env.srcdir, localf)
        with open(localfull, 'r') as f:
            result = cls._imp_json.loads(f.read())
        return result

    @classmethod
    def dump(cls, env, fname, data):
        log.debug("osint_source load %s" % (fname))
        cachef = os.path.join(env.srcdir, cls.cache_file(env, fname.replace(f"{cls.category}.", "")))
        storef = os.path.join(env.srcdir, cls.store_file(env, fname.replace(f"{cls.category}.", "")))

        if os.path.isfile(storef):
            localf = storef
        else:
            localf = cachef

        localfull = os.path.join(env.srcdir, localf)
        cls._dump(localfull, data)

    @classmethod
    def _dump(cls, fullname, data):
        with open(fullname, 'w') as f:
            f.write(cls._imp_json.dumps(data, indent=2))

    @classmethod
    def fetch_engines(cls, fetchmethod=None):
        """The engines to try, in order : playwright, selenium, trafilatura.

        The fetchmethod of the ident of the source (if not None) is tried first,
        the other ones follow as fallbacks."""
        return cls.prioritize_engines(['playwright', 'selenium', 'trafilatura'], fetchmethod)

    @classmethod
    def save(cls, env, osts, timeout=360, update=False, before=None, sleep_translate=1.25):
        """Download the page of a source only once.

        The html is fetched using playwright, then selenium, then trafilatura
        (the first giving enough text wins) and given to trafilatura to extract
        the text. If the pdf plugin is enabled with osint_pdf_generation = 'browser',
        the page loaded by the browser is also printed to a pdf file.
        """
        fname = osts.name.replace(f"{cls.category}.", "")
        url = osts.url
        log.debug("osint_source %s to %s" % (url, fname))
        cachef = os.path.join(env.srcdir, cls.cache_file(env, fname))
        storef = os.path.join(env.srcdir, cls.store_file(env, fname))

        textf = None
        if os.path.isfile(cachef):
            textf = cachef
        if os.path.isfile(storef):
            textf = storef

        do_before = False
        if before is not None and textf is not None:
            if os.path.isfile(textf) and os.path.getmtime(textf) < before:
                do_before = True

        need_text = not (textf is not None and (os.path.isfile(textf)) and (update is False or do_before is False))

        # The pdf is printed from the page we download : only if the pdf plugin wants it
        pdff = None
        if getattr(env.config, 'osint_pdf_enabled', False) is True and cls._imp_pdf.generation_browser(env):
            pdf_cachef = os.path.join(env.srcdir, cls._imp_pdf.cache_file(env, fname))
            pdf_storef = os.path.join(env.srcdir, cls._imp_pdf.store_file(env, fname))
            if not (os.path.isfile(pdf_cachef) or os.path.isfile(pdf_storef)):
                pdff = pdf_cachef
        if need_text is False and pdff is None:
            return False

        result = None
        fetch_ok = False
        try:
            parsed_url = urlsplit(url)
            hostname = parsed_url.hostname

            def accept(html):
                """Extract the text with trafilatura. True if there's enough of it"""
                nonlocal result, fetch_ok
                try:
                    extracted = cls.traf_extract(html, markdown=cls.markdown_enabled(env))
                except Exception:
                    return False
                if extracted is None:
                    return False
                if result is None or len(extracted.get('text') or '') > len(result.get('text') or ''):
                    result = extracted
                if len(extracted.get('text') or '') > env.config.osint_text_minsize:
                    fetch_ok = True
                return fetch_ok

            # The engines which already failed on this site are skipped : we go
            # directly to the one which worked for the previous pages
            # The fetchwait of the ident overrides osint_text_wait
            wait = osts.fetchwait if osts.fetchwait is not None else env.config.osint_text_wait
            engines = cls.host_engines(url, cls.fetch_engines(osts.fetchmethod))

            # A browser can't give the text of a pdf : download it
            if cls.markdown_enabled(env) and parsed_url.path.lower().endswith('.pdf'):
                cls.host_wait(env, url, delay=osts.fetchdelay)
                try:
                    with cls.time_limit(timeout):
                        result = cls.fetch_pdf_url(env, url, pdff=pdff)
                    if result is not None:
                        fetch_ok = len(result.get('text') or '') > env.config.osint_text_minsize
                        engines = []
                except Exception:
                    log.warning("Can't download the pdf %s" % url, exc_info=True)
                finally:
                    cls.host_done(url)

            for engine in engines:
                # Don't hammer the site : wait after the previous download
                cls.host_wait(env, url, delay=osts.fetchdelay)
                try:
                    with cls.engine_time_limit(engine, timeout):
                        if engine == 'trafilatura':
                            # No browser here : no pdf can be printed
                            accept(cls.traf_fetch_url(env, url))
                        elif engine == 'playwright':
                            cls.playwright_fetch_html(env, url, wait=wait,
                                accept=accept,
                                pdff=pdff, osts=osts, headless=osts.fetchheadless)
                        else:
                            cls.selenium_fetch_html(env, url, wait=wait,
                                accept=accept,
                                pdff=pdff, osts=osts)
                except Exception:
                    log.debug("Exception fetching %s with %s" % (url, engine), exc_info=True)
                finally:
                    cls.host_done(url)
                if fetch_ok is True:
                    if env.config.osint_text_fetch_verbose is True:
                        log.warning("Text fetched for %s with %s" % (url, engine))
                    break
                cls.host_failed(url, engine)

            if need_text is True:
                if result is None:
                    raise RuntimeError("Nothing downloaded from %s" % url)
                with cls.time_limit(timeout):
                    _, lang = cls.update_text(env, result, url, sleep_translate=sleep_translate)
                    cls.update_title(env, result, url, src_lang=lang, sleep_translate=sleep_translate)
                    cls.update_excerpt(env, result, url, src_lang=lang, sleep_translate=sleep_translate)
                    if update is False or result['text'] is not None:
                        cls._dump(cachef, result)

            if need_text and fetch_ok is False:
                log.error("Can't extract text %s to %s .json" %(url, fname))
            if pdff is not None and not os.path.isfile(pdff):
                log.error("Can't print pdf %s to %s .pdf : the text was not fetched with a browser" %(url, fname))

        except Exception:
            log.exception('Exception downloading %s to %s' %(url, cachef))
            if update is False and need_text is True:
                cls._dump(cachef, {'text':None})
        return True

    @classmethod
    def save_local(cls, env, osts, timeout=180):
        fname = osts.name
        url = osts.local
        log.debug("osint_source %s to %s" % (url, fname))
        cachef = os.path.join(env.srcdir, cls.cache_file(env, fname.replace(f"{cls.category}.", "")))
        storef = os.path.join(env.srcdir, cls.store_file(env, fname.replace(f"{cls.category}.", "")))

        if os.path.isfile(cachef) or os.path.isfile(storef):
            return
        filename, file_extension = os.path.splitext(url)
        file_extension = file_extension.lower()
        is_html = cls.markdown_enabled(env) and file_extension in ('.html', '.htm')
        if file_extension == '.pdf' or is_html:
            try:
                path = os.path.join(env.config.osint_local_store, url)
                if is_html:
                    with open(path, 'rb') as f:
                        result = cls.traf_extract(f.read(), markdown=True)
                else:
                    result = cls.pdf_extract(env, path)
                _, lang = cls.update_text(env, result, url)
                cls.update_title(env, result, url, src_lang=lang)
                cls.update_excerpt(env, result, url, src_lang=lang)
                cls._dump(cachef, result)

            except Exception:
                log.exception('Exception extracting text from %s to %s' %(url, cachef))
                cls._dump(cachef, {'text':None})

        else:
            cls._dump(cachef, {'text':None})

    @classmethod
    def save_bsky(cls, env, osts, timeout=180):
        fname = osts.name
        url = osts.bsky
        log.debug("osint_source %s to %s" % (url, fname))
        cachef = os.path.join(env.srcdir, cls.cache_file(env, fname.replace(f"{cls.category}.", "")))
        storef = os.path.join(env.srcdir, cls.store_file(env, fname.replace(f"{cls.category}.", "")))

        if os.path.isfile(cachef) or os.path.isfile(storef):
            return
        try:
            data = cls._imp_bskylib.OSIntBSkyPost.get_thread(
                url,
                user=env.config.osint_bsky_user,
                apikey=env.config.osint_bsky_apikey)
            ret = cls._imp_bskylib.OSIntBSkyPost.follow_thread(data)
            # ~ print(dir(post))
            # ~ print(data.post.author)
            # ~ print(data.post.record)
            # ~ user=None, apikey=None, url=None

            # ~ for page in doc:
              # ~ text += page.get_text()
            # ~ metadata = doc.metadata
            result = {
                "title": None,
                "author": ret['display_name'],
                "hostname": ret['did'],
                "date": ret['created_at'],
                "fingerprint": None,
                "id": None,
                "license": None,
                "comments": None,
                "language": ret['langs'][0],
                "image": None,
                "pagetype": None,
                "filedate": None,
                "source": url,
                "source-hostname": ret['uri'],
                "excerpt": None,
                "categories": None,
                "tags": ret['tags'],
                "text": ret['text'],
            }
            cls.update_text(env, result, url)
            cls._dump(cachef, result)

        except Exception:
            log.exception('Exception extracting text from %s to %s' %(url, cachef))
            cls._dump(cachef, {'text':None})

    @classmethod
    def save_social(cls, env, osts):
        """Save a post of an enabled social plugin.

        :returns: False if the url must be downloaded as a web page.
        """
        from . import socialapi
        url = osts.url
        platform = socialapi.match_post(url)
        if platform is None or not getattr(env.config, f'osint_{platform}_enabled', False):
            return False
        name = osts.name.replace(f"{cls.category}.", "")
        cachef = os.path.join(env.srcdir, cls.cache_file(env, name))
        storef = os.path.join(env.srcdir, cls.store_file(env, name))
        if os.path.isfile(cachef) or os.path.isfile(storef):
            return True
        try:
            post = socialapi.client_from_config(platform, env.config).get_post(url)
            result = dict.fromkeys(('title', 'fingerprint', 'id', 'license', 'comments',
                'image', 'pagetype', 'filedate', 'excerpt', 'categories', 'tags'))
            result.update({'author': post['author'], 'hostname': post['account'],
                'date': post['created_at'], 'language': post.get('lang'), 'source': url,
                'source-hostname': platform, 'text': post['text']})
            cls.update_text(env, result, url)
            cls._dump(cachef, result)
        except Exception:
            log.exception('Exception reading %s with the %s api' % (url, platform))
            return False
        return True

    @classmethod
    def save_youtube(cls, env, osts, timeout=180):
        fname = osts.name
        argos_data_dir = env.config.osint_text_argos_dir
        os.environ["ARGOS_PACKAGES_DIR"] = argos_data_dir
        url = osts.youtube
        log.debug("osint_source %s to %s" % (url, fname))
        cachef = os.path.join(env.srcdir, cls.cache_file(env, fname.replace(f"{cls.category}.", "")))
        storef = os.path.join(env.srcdir, cls.store_file(env, fname.replace(f"{cls.category}.", "")))

        if os.path.isfile(cachef) or os.path.isfile(storef):
            return
        try:
            result = {'text':None}
            with cls.time_limit(timeout):

                downloaded = cls.traf_fetch_url(env, url)

                if cls.markdown_enabled(env):
                    try:
                        result = cls.traf_extract(downloaded, markdown=True)
                    except Exception:
                        # The page is not needed to get the subtitles
                        log.warning("Can't extract the page %s" % url, exc_info=True)
                        result = {'text': None, 'title': None, 'excerpt': None}
                    result['format'] = 'markdown'
                else:
                    result = cls.traf_extract(downloaded)

                _, lang = cls.update_text(env, result, url)
                cls.update_title(env, result, url, src_lang=lang)
                cls.update_excerpt(env, result, url, src_lang=lang)
                cls._dump(cachef, result)

            yt = cls._imp_pytubefix.YouTube(url, 'WEB')
            if len(yt.captions) == 0:
                # No captions ... try with auth
                yt = cls._imp_pytubefix.YouTube(url, 'WEB', use_oauth=True)
            # ~ yt.bypass_age_gate()
            with cls.time_limit(timeout):

                dest = env.config.osint_text_translate
                text_original = env.config.osint_text_original
                if dest is not None:
                    if text_original is True:
                        result['yt_title_orig'] = yt.title
                    try:
                        didit, txt, lang = cls.translate(yt.title, dest=dest, translator=env.config.osint_text_translator)
                        if lang is not None:
                            result['yt_language'] = lang
                        result['yt_title'] = txt
                    except Exception:
                        log.exception('Error translating yt_title %s' % url)
                        result['yt_title'] = yt.title

                if cls.markdown_enabled(env):
                    cls.youtube_markdown(env, result, url, yt)
                else:
                    if dest is not None and 'a.%s'%dest in yt.captions:
                        acaption = 'a.%s'%dest
                    elif len(yt.captions) > 0:
                        acaption = list(yt.captions.keys())[0].code
                    else:
                        acaption = 'a.uk'
                    caption = yt.captions[acaption]
                    caption_txt = caption.generate_txt_captions()
                    if text_original is True:
                        result['yt_text_orig'] = caption_txt
                    if dest is None or 'a.%s'%dest == acaption:
                        result['yt_text'] = caption_txt
                    else:
                        try:
                            caption_txt = cls.repair(caption_txt, env.config.osint_text_delete)
                            didit, caption_txt, lang = cls.translate(caption_txt, dest=dest, translator=env.config.osint_text_translator)
                            if lang is not None:
                                result['yt_language'] = lang
                            result['yt_text'] = caption_txt
                        except Exception:
                            log.exception('Error translating yt_text %s' % url)

                cls._dump(cachef, result)

            # ~ if env.config.osint_text_youtube_download:
                # ~ ys = yt.streams.get_highest_resolution()
                # ~ if ys is None:
                    # ~ # repli : meilleur flux progressif disponible, sinon audio seul
                    # ~ ys = (yt.streams.filter(progressive=True, file_extension='mp4')
                                    # ~ .order_by('resolution').desc().first())
                # ~ if ys is None:
                    # ~ ys = yt.streams.get_audio_only()   # souvent suffisant pour une transcription
                # ~ if ys is None:
                    # ~ log.error("Aucun flux disponible pour %s", url)
                    # ~ return None

                # ~ ys.download(
                    # ~ output_path=env.config.osint_text_youtube_cache,
                    # ~ filename=fname.replace(f"{cls.category}.", '') + '.mp4',
                    # ~ timeout=env.config.osint_text_youtube_timeout,
                # ~ )
            if env.config.osint_text_youtube_download:
                ys = None
                # Try clients that don't require a PoToken for streaming, in order
                for client in ('WEB', 'ANDROID_VR', 'TV', 'IOS'):
                    try:
                        ytd = cls._imp_pytubefix.YouTube(url, client)
                        ys = (ytd.streams.get_highest_resolution()
                              or ytd.streams.filter(progressive=True, file_extension='mp4')
                                     .order_by('resolution').desc().first()
                              or ytd.streams.get_audio_only())
                        if ys is None:
                            continue
                        ys.download(
                            output_path=env.config.osint_text_youtube_cache,
                            filename=fname.replace(f"{cls.category}.", '') + '.mp4',
                            timeout=env.config.osint_text_youtube_timeout,
                        )
                        break
                    except Exception:
                        log.warning('Download with client %s failed for %s' % (client, url), exc_info=True)
                        ys = None
                if ys is None:
                    log.error("No downloadable stream for %s", url)
        except Exception:
            log.exception('Exception downloading %s to %s' %(url, cachef))
            cls._dump(cachef, result)

    @classmethod
    def select_caption(cls, captions, dest=None):
        """The best subtitles : written by a human before automatic ones, in the
        destination language if possible. None if there is no subtitle."""
        codes = [caption.code for caption in captions.keys()]
        if not codes:
            return None
        if dest is not None:
            for code in (dest, 'a.%s' % dest):
                if code in codes:
                    return code
        manual = [code for code in codes if not code.startswith('a.')]
        return (manual or codes)[0]

    @classmethod
    def youtube_markdown(cls, env, result, url, yt):
        """Set the subtitles of the video, as markdown, in result['yt_text']"""
        dest = env.config.osint_text_translate
        code = cls.select_caption(yt.captions, dest)
        if code is None:
            log.warning("No subtitles for %s" % url)
            return
        title = result.get('yt_title_orig')
        if title is None:
            title = yt.title
        text = markdownlib.srt_to_markdown(
            yt.captions[code].generate_srt_captions(), url=url, title=title)
        for badtext in env.config.osint_text_delete:
            text = text.replace(badtext, '')
        if env.config.osint_text_original is True:
            result['yt_text_orig'] = text
        src_lang = code[2:] if code.startswith('a.') else code
        if dest is not None and src_lang.split('-')[0] != dest.split('-')[0]:
            didit, text, lang = cls.translate_markdown(text, dest=dest, url=url,
                src_lang=src_lang, translator=env.config.osint_text_translator)
        else:
            lang = src_lang
        result['yt_language'] = lang
        result['yt_text'] = text

    @classmethod
    def translate_markdown(cls, text, dest=None, url=None, sleep_seconds=1, translator=None,
                  src_lang=None, retries=1, retry_delay=2.0):
        """Like translate, but following the structure of the markdown"""
        if dest is None:
            return False, text, None
        dlang = src_lang
        try:
            if dlang is None:
                dlang = cls._imp_langdetect.detect(markdownlib.plain_text(text))
            if dlang == dest:
                return False, text, dlang

            def chunk(phrase):
                return cls._translate_chunk(phrase, dest, dlang, translator,
                    sleep_seconds, retries=retries, retry_delay=retry_delay, url=url)

            def split(value, size):
                return cls.split_text(value, size=size, src_lang=dlang)

            translated, done, total = markdownlib.translate_markdown(text, chunk, split=split)
            if done < total:
                log.warning("%s of %s parts not translated from %s to %s for url %s" % (
                    total - done, total, dlang, dest, url))
            if done == 0:
                return False, text, dlang
            return True, translated, dlang
        except Exception:
            log.exception(f"Can't translate from {dlang} to {dest} for url {url}")
            return False, text, dlang

    @classmethod
    def update_text(cls, env, result, url, src_lang=None, force=False, sleep_translate=1.25):
        if env.config.osint_text_raw is False and 'raw_text' in result:
            del result['raw_text']
        return cls._update('text', env, result, url, src_lang=src_lang, force=force, sleep_translate=sleep_translate)

    @classmethod
    def update_excerpt(cls, env, result, url, src_lang=None, force=False, sleep_translate=1.25):
        return cls._update('excerpt', env, result, url, src_lang=src_lang, force=force, sleep_translate=sleep_translate)

    @classmethod
    def update_title(cls, env, result, url, src_lang=None, force=False, sleep_translate=1.25):
        return cls._update('title', env, result, url, src_lang=src_lang, force=force, sleep_translate=sleep_translate)

    @classmethod
    def _update(cls, which, env, result, url, src_lang=None, force=False, sleep_translate=1.25):
        didit = False
        if '%s_orig'%which in result and force is False:
            txtorig = result['%s_orig'%which]
        else:
            txtorig = result[which]
        if '%s'%which in result and force is False:
            txtjson = result['%s'%which]
        else:
            txtjson = result[which]
        dest = env.config.osint_text_translate
        markdown = which == 'text' and result.get('format') == 'markdown'
        if txtjson is None or txtjson == "":
            return False, None
        if src_lang is None:
            try:
                dlang = cls._imp_langdetect.detect(
                    markdownlib.plain_text(txtjson) if markdown else txtjson)
                if dlang == dest:
                    return False, dlang
            except Exception:
                # Rien à détecter (ex : '2026') : on garde le texte tel quel
                log.warning('Error getting lang %s : %s' % (which, url), exc_info=True)
                return False, None
        else:
            dlang = src_lang
        lang = dlang
        if txtorig is not None:
            if dest is not None:
                if env.config.osint_text_original is True:
                    if force is True or '%s_orig'%which not in result:
                        result['%s_orig'%which] = result[which]
                try:
                    if markdown:
                        # repair() removes blank lines and adds dots : it breaks markdown
                        txt = txtorig
                        for badtext in env.config.osint_text_delete:
                            txt = txt.replace(badtext, '')
                        translate = cls.translate_markdown
                    else:
                        txt = cls.repair(txtorig, env.config.osint_text_delete)
                        translate = cls.translate
                    # ~ print(txt)
                    didit, txt, lang = translate(txt, dest=dest, url=url, src_lang=dlang, sleep_seconds=sleep_translate,
                                                  translator=env.config.osint_text_translator)
                    if lang is not None:
                        result['language'] = lang
                    # ~ print(txt)
                    result[which] = txt
                    if txt == txtorig:
                        didit = False
                except Exception:
                    log.exception('Error translating %s : %s' % (which, url))
        return didit, lang

    @classmethod
    def process_source(cls, processor, doctree: nodes.document, docname: str, domain, node):
        if 'url' not in node.attributes and \
          'youtube' not in node.attributes and \
          'bsky' not in node.attributes and \
          'local' not in node.attributes:
            return None
        localf = cls.cache_file(processor.env, node["osint_name"])
        localfull = os.path.join(processor.env.srcdir, localf)
        if 'url' in node.attributes:
            url = node.attributes['url']
        elif 'youtube' in node.attributes:
            url = node.attributes['youtube']
        elif 'bsky' in node.attributes:
            url = node.attributes['bsky']
        elif 'local' in node.attributes:
            url = node.attributes['local']
        if os.path.isfile(localfull) is False:
            localf = cls.store_file(processor.env, node["osint_name"])
            localfull = os.path.join(processor.env.srcdir, localf)
            if os.path.isfile(localfull) is False:
                text = f"Can't find trafilatura json file for {url}.\n"
                text += f'Create it manually and put it in {processor.env.config.osint_text_store}/\n'
                return nodes.literal_block(text, text, source=localf)
        with open(localfull, 'r') as f:
            result = cls._imp_json.loads(f.read())

        if result['text'] is None and 'yt_text' not in result:
            text = f'Error getting text from {url}.\n'
            text += f'Create it manually, put it in {processor.env.config.osint_text_store}/{node["osint_name"]}.json and remove {processor.env.config.osint_text_cache}/{node["osint_name"]}.json\n'
            return nodes.literal_block(text, text, source=localf)
        prefix = ''
        for i in range(docname.count(os.path.sep) + 1):
            prefix += '..' + os.path.sep

        dirname = os.path.join(processor.builder.app.outdir, os.path.dirname(localf))
        os.makedirs(dirname, exist_ok=True)
        shutil.copyfile(localfull, os.path.join(processor.builder.app.outdir, localf))

        markdown = result.get('format') == 'markdown'

        def wrap(text):
            if markdown:
                return markdownlib.wrap_markdown(text, 120)
            ret = []
            for line in text.split('\n'):
                ret.extend(textwrap.wrap(line, 120, break_long_words=False))
            return '\n'.join(ret)

        def block(lines):
            retblock = nodes.literal_block(lines, lines, source=localf)
            if markdown:
                retblock['language'] = 'markdown'
            return retblock

        if 'yt_text' in result:
            lines = wrap(result['yt_text'])
            retnode = CollapseNode("Video text","Video text")
            if 'yt_title' in result and result['yt_title'] is not None:
                retnode += nodes.paragraph(f"Title : {result['yt_title']}",f"Title : {result['yt_title']}")
            retnode += block(lines)
        else:
            lines = wrap(result['text'])
            retnode = CollapseNode("Text","Text")
            if 'title' in result and result['title'] is not None:
                retnode += nodes.paragraph(f"Title : {result['title']}",f"Title : {result['title']}")
            if 'excerpt' in result and result['excerpt'] is not None:
                retnode += nodes.paragraph(f"Excerpt : {result['excerpt']}",f"Excerpt : {result['excerpt']}")
            retnode += block(lines)

        download_ref = addnodes.download_reference(
            '/'+localf,
            'Download json',
            refuri='/'+localf,
            classes=['download-link'],
        )
        paragraph = nodes.paragraph()
        paragraph.append(download_ref)
        retnode += paragraph
        return retnode

    @classmethod
    def cache_file(cls, env, source_name, orig=False):
        """
        """
        if orig is True:
            orig = '.orig'
        else:
            orig =''
        return os.path.join(cls._text_cache, f"{source_name.replace(f'{cls.category}.', '')}{orig}.json")

    @classmethod
    def store_file(cls, env, source_name, orig=False):
        """
        """
        if orig is True:
            orig = '.orig'
        else:
            orig =''
        return os.path.join(cls._text_store, f"{source_name.replace(f'{cls.category}.', '')}{orig}.json")

    @classmethod
    def extend_domain(cls, domain):

        global load_json_text_source
        def load_json_text_source(domain, source):
            """Load json for a text from a source"""
            result = "NONE"
            jfile = os.path.join(domain.env.srcdir, domain.env.config.osint_text_store, f"{source}.json")
            if os.path.isfile(jfile) is False:
                jfile = os.path.join(domain.env.srcdir, domain.env.config.osint_text_cache, f"{source}.json")
            if os.path.isfile(jfile) is True:
                try:
                    with open(jfile, 'r') as f:
                        result = f.read()
                except Exception:
                    log.exception("error in json reading %s"%jfile)
                    result = 'ERROR'
            return result
        domain.load_json_text_source = load_json_text_source
