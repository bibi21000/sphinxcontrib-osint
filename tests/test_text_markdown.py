# -*- encoding: utf-8 -*-
"""Tests de l'extraction Markdown du plugin text (sans réseau)."""
from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from sphinxcontrib.osint.plugins import markdownlib
from sphinxcontrib.osint.plugins.text import Text

DOC = """# Main title

Some **bold** and [a link](<https://ex.com/a_(b)>) with `x = 1` code.

## Section

- first item
- [x] second item with https://example.org/page.
  continued here

| Name | Age |
|---|---|
| Bob the builder | 12 |

```
def keep_me():
    return "not translated"
```

> A quoted sentence.

1. numbered ![a picture](img.png "Title")

[ref]: https://example.org/ref
"""


def upper(text):
    """Faux traducteur : met en majuscules, sans toucher aux jetons"""
    return text.upper()


def test_identity_is_lossless():
    out, done, total = markdownlib.translate_markdown(DOC, lambda t: t)
    assert done == total
    assert out == DOC


def test_structure_is_kept():
    out, done, total = markdownlib.translate_markdown(DOC, upper)
    assert done == total
    assert '# MAIN TITLE\n' in out
    assert 'SOME **BOLD** AND [A LINK](<https://ex.com/a_(b)>) WITH `x = 1` CODE.' in out
    assert '- [x] SECOND ITEM WITH https://example.org/page.\n' in out
    assert '| BOB THE BUILDER | 12 |' in out
    assert '|---|---|' in out
    assert 'def keep_me():\n    return "not translated"' in out
    assert '> A QUOTED SENTENCE.' in out
    assert '1. NUMBERED ![A PICTURE](img.png "Title")' in out
    assert '[ref]: https://example.org/ref' in out


def test_soft_wrapped_lines_are_translated_as_one_sentence():
    calls = []

    def spy(text):
        calls.append(text)
        return text

    out, _, _ = markdownlib.translate_markdown(
        'This sentence is\ncut in two lines.\nAnother one.\n', spy)
    assert calls == ['This sentence is cut in two lines.\n\nAnother one.']
    assert out == 'This sentence is cut in two lines.\nAnother one.\n'


def test_spaces_added_by_translator_are_removed():
    def spacing(text):
        return re.sub(r'(⟦\d+⟧)', r' \1 ', text)

    out, _, _ = markdownlib.translate_markdown('A **bold** word.', spacing)
    assert '**bold**' in out


def test_lost_tokens_fall_back_to_piecewise_translation():
    def destroy(text):
        return re.sub(r'⟦\d+⟧', '', text).upper()

    out, done, total = markdownlib.translate_markdown(
        'Read [the doc](https://e.com) and `run` it.', destroy)
    assert done == total
    assert out == 'READ [THE DOC](https://e.com) AND `run` IT.'


def test_lost_separators_fall_back_to_unit_translation():
    out, done, total = markdownlib.translate_markdown(
        'First one.\n\nSecond one.\n', lambda t: t.replace('\n\n', ' ').upper())
    assert out == 'FIRST ONE.\n\nSECOND ONE.\n'
    assert done == total == 2


def test_backend_failure_keeps_the_original():
    def fail(text):
        raise RuntimeError('down')

    out, done, total = markdownlib.translate_markdown(DOC, fail)
    assert done == 0 and total > 0
    assert 'Bob the builder' in out


def test_long_units_are_split():
    sizes = []

    def spy(text):
        sizes.append(len(text))
        return text

    text = 'word and word. ' * 100
    out, done, total = markdownlib.translate_markdown(
        text, spy, split=lambda v, s: Text.split_text(v, size=s), size=200)
    assert done == total
    assert max(sizes) <= 200
    assert out.split() == text.split()


SRT = """1
00:00:01,000 --> 00:00:03,000
hello  everybody

2
00:00:40,000 --> 00:00:42,000
and welcome.

3
00:00:45,000 --> 00:00:47,000
next part
"""


def test_srt_to_markdown():
    md = markdownlib.srt_to_markdown(SRT, url='https://youtu.be/x?v=1', title='Video')
    assert md == (
        '# Video\n\n'
        '[00:00:01](https://youtu.be/x?v=1&t=1s) hello everybody and welcome.\n\n'
        '[00:00:45](https://youtu.be/x?v=1&t=45s) next part')
    # les horodatages ne partent pas au traducteur
    out, _, _ = markdownlib.translate_markdown(md, upper)
    assert '[00:00:45](https://youtu.be/x?v=1&t=45s) NEXT PART' in out


def test_wrap_keeps_blank_lines_and_tables():
    text = 'a ' * 100 + '\n\n| ' + 'b ' * 100 + '|'
    out = markdownlib.wrap_markdown(text, 80)
    assert '\n\n| b' in out
    assert out.endswith('|') and max(len(l) for l in out.split('\n')[:-1]) <= 80


def make_env(**kwargs):
    config = dict(osint_text_markdown=True, osint_text_translate='fr',
        osint_text_original=True, osint_text_delete=['SPAM'], osint_text_raw=False,
        osint_text_translator=['fake'])
    config.update(kwargs)
    return SimpleNamespace(config=SimpleNamespace(**config))


@pytest.fixture
def fake_backend(monkeypatch):
    monkeypatch.setattr(Text, '_backend_failures', {})
    monkeypatch.setattr(Text, '_call_backend', classmethod(
        lambda cls, backend, phrase, dest, dlang, sleep: phrase.upper()))


def test_update_text_markdown(fake_backend):
    result = {'text': '# A title\n\nSPAM and eggs\n\n- item', 'format': 'markdown'}
    didit, _ = Text.update_text(make_env(), result, 'url', src_lang='en')
    assert didit
    assert result['text'] == '# A TITLE\n\n AND EGGS\n\n- ITEM'
    assert result['text_orig'].startswith('# A title\n\nSPAM')


def test_traf_extract_markdown():
    html = ('<html><body><article><h1>Title</h1><p>' + 'A long paragraph. ' * 30
            + '</p><h2>Sub</h2><ul><li>one item</li></ul></article></body></html>')
    result = Text.traf_extract(html, markdown=True)
    assert result['format'] == 'markdown'
    assert '## Sub' in result['text']
    assert 'format' not in Text.traf_extract(html)


def test_pdf_extract(tmp_path):
    pymupdf = pytest.importorskip('pymupdf')
    pytest.importorskip('pymupdf4llm')
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 80), 'Big Heading', fontsize=22)
    page.insert_textbox((72, 110, 520, 400), 'Ordinary text of a paragraph. ' * 8, fontsize=11)
    path = str(tmp_path / 't.pdf')
    doc.save(path)
    result = Text.pdf_extract(make_env(), path)
    assert result['format'] == 'markdown'
    assert '# Big Heading' in result['text']
    assert 'format' not in Text.pdf_extract(make_env(osint_text_markdown=False), path)


class Captions:
    def __init__(self, *codes):
        self.items = {c: SimpleNamespace(code=c, generate_srt_captions=lambda: SRT) for c in codes}

    def keys(self):
        return list(self.items.values())

    def __getitem__(self, code):
        return self.items[code]


def test_select_caption():
    assert Text.select_caption(Captions('a.en', 'de'), 'fr') == 'de'
    assert Text.select_caption(Captions('a.fr', 'en'), 'fr') == 'a.fr'
    assert Text.select_caption(Captions('a.fr', 'fr'), 'fr') == 'fr'
    assert Text.select_caption(Captions('a.en'), None) == 'a.en'
    assert Text.select_caption(Captions(), 'fr') is None


def test_youtube_markdown(fake_backend):
    result = {}
    yt = SimpleNamespace(captions=Captions('a.en'), title='My video')
    Text.youtube_markdown(make_env(), result, 'https://youtu.be/x', yt)
    assert result['yt_language'] == 'en'
    assert result['yt_text'].startswith('# MY VIDEO\n\n[00:00:01](https://youtu.be/x?t=1s) HELLO')
    assert result['yt_text_orig'].startswith('# My video')
