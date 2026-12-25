# -*- encoding: utf-8 -*-
"""
Markdown helpers of the text plugin
-----------------------------------

Pure functions (no network, no sphinx) :

- translation of a markdown document following its structure ;
- conversion of SubRip subtitles to markdown ;
- wrapping of markdown lines for display.

"""
from __future__ import annotations

__author__ = 'bibi21000 aka Sébastien GALLET'
__email__ = 'bibi21000@gmail.com'

import re
import textwrap

FENCE = re.compile(r'^\s*(`{3,}|~{3,})')
QUOTE = re.compile(r'^(\s{0,3}(?:>\s?)+)(.*)$')
HEADING = re.compile(r'^(\s{0,3}#{1,6}\s+)(.*?)(\s+#+)?\s*$')
LIST_ITEM = re.compile(r'^(\s*(?:[-*+]|\d{1,9}[.)])\s+(?:\[[ xX]\]\s+)?)(.*)$')
TABLE_SEPARATOR = re.compile(r'^\s*\|?\s*:?-+:?\s*(\|\s*:?-*:?\s*)*$')
# Lines copied as they are : horizontal rules, setext underlines, link
# reference definitions, html comments and lines made of a single html tag
VERBATIM = re.compile(
    r'^\s*((?:[-*_]\s*){3,}|=+|-+|\[[^\]]+\]:\s*\S+.*|<!--.*-->|</?[A-Za-z][^>]*>)\s*$')
# A line ending a sentence : the next one is not joined to it
SENTENCE_END = re.compile(r'[.!?:…。！？：]["\'”»)*_]*$')

# Destination of a link : <url> or url with one level of parentheses, and a title
_DEST = r'\(\s*(?:<[^<>]*>|(?:[^()\s]|\([^()\s]*\))*)(?:\s+(?:"[^"]*"|\'[^\']*\'))?\s*\)'
INLINE = re.compile(
    r'(?P<code>(?P<tick>`+)(?:(?!(?P=tick)).)+?(?P=tick))'
    r'|(?P<link>(?P<opener>!?\[)(?P<label>(?:[^\[\]]|\[[^\[\]]*\])*)(?P<closer>\](?:' + _DEST + r'|\[[^\]]*\])))'
    r'|(?P<footnote>\[\^[^\]]+\])'
    r'|(?P<tag><(?:https?://|mailto:|/?[A-Za-z])[^<>]*>)'
    r'|(?P<url>https?://[^\s<>()\[\]]*[^\s<>()\[\].,;:!?\'"])'
    r'|(?P<email>[\w.+-]+@[\w-]+\.[\w.-]*\w)'
    r'|(?P<mark>\*\*|__(?!\w)|(?<!\w)__|~~)'
)
TOKEN = re.compile(r'⟦\s*(\d+)\s*⟧')


def has_letters(text):
    return any(c.isalpha() for c in text)


def protect(text):
    """Replace what must not be translated with tokens.

    :returns: (protected text, values of the tokens, pairs (opening, closing))
    """
    values, pairs = [], []
    marks = {}

    def token(value):
        values.append(value)
        return '⟦%d⟧' % (len(values) - 1)

    def walk(chunk):
        def replace(match):
            if match.group('link') is not None:
                label = match.group('label')
                if not has_letters(label):
                    # Nothing to translate (a timestamp, a number) : keep it whole
                    return token(match.group(0))
                opening = len(values)
                head = token(match.group('opener'))
                body = walk(label)
                pairs.append((opening, len(values)))
                return head + body + token(match.group('closer'))
            if match.group('mark') is not None:
                mark = match.group('mark')
                index = len(values)
                if mark in marks:
                    pairs.append((marks.pop(mark), index))
                else:
                    marks[mark] = index
                return token(mark)
            return token(match.group(0))
        return INLINE.sub(replace, chunk)

    return walk(text), values, pairs


def restore(translated, values, pairs):
    """Put the protected values back. None if a token was lost or altered."""
    found = [int(n) for n in TOKEN.findall(translated)]
    if sorted(found) != list(range(len(values))):
        return None
    if any(found.index(a) > found.index(b) for a, b in pairs):
        return None
    translated = TOKEN.sub(lambda m: '⟦%s⟧' % m.group(1), translated)
    # Translators like to add spaces inside '** bold **' or '[ label ]'
    for opening, closing in pairs:
        translated = re.sub(r'(⟦%d⟧)\s+' % opening, r'\1', translated)
        translated = re.sub(r'\s+(⟦%d⟧)' % closing, r'\1', translated)
    return TOKEN.sub(lambda m: values[int(m.group(1))], translated)


def _split_row(line):
    """Cells and separators of a table row ('|' in code or escaped is not one)"""
    return re.split(r'((?<!\\)\|(?=(?:[^`]*`[^`]*`)*[^`]*$))', line)


def parse(text):
    """Split a markdown document in parts : strings are copied as they are,
    lists [text, in_table] are the segments to translate."""
    lines = text.replace('\r\n', '\n').split('\n')
    parts = []
    fence = None
    paragraph = None  # the segment which can receive a continuation line
    paragraph_quote = 0
    in_list = False
    blank = True
    i = 0

    def segment(content, in_table=False):
        if has_letters(content):
            seg = [content, in_table]
            parts.append(seg)
            return seg
        parts.append(content)
        return None

    if lines and lines[0].strip() == '---':
        # Front matter
        for end in range(1, len(lines)):
            if lines[end].strip() == '---':
                parts.append('\n'.join(lines[:end + 1]) + '\n')
                i = end + 1
                break

    while i < len(lines):
        line = lines[i]
        eol = '\n' if i < len(lines) - 1 else ''
        quote = QUOTE.match(line)
        prefix, body = (quote.group(1), quote.group(2)) if quote else ('', line)
        depth = prefix.count('>')
        i += 1

        if fence is not None:
            parts.append(line + eol)
            closing = FENCE.match(body)
            if closing and closing.group(1).startswith(fence) and body.strip() == closing.group(1):
                fence = None
            continue
        opening = FENCE.match(body)
        if opening:
            fence = opening.group(1)
            parts.append(line + eol)
            paragraph, blank = None, False
            continue
        if not body.strip():
            parts.append(line + eol)
            paragraph, blank = None, True
            continue
        if blank and not in_list and re.match(r'^( {4}|\t)', body):
            # Indented code block
            parts.append(line + eol)
            continue
        blank = False
        if VERBATIM.match(body) or (TABLE_SEPARATOR.match(body) and '|' in body):
            parts.append(line + eol)
            paragraph = None
            continue

        following = lines[i] if i < len(lines) else ''
        if body.lstrip().startswith('|') or \
                ('|' in body and '|' in following and TABLE_SEPARATOR.match(following)):
            parts.append(prefix)
            for n, cell in enumerate(_split_row(body)):
                content = cell.strip()
                if n % 2 or not content:
                    parts.append(cell)
                    continue
                parts.append(cell[:len(cell) - len(cell.lstrip())])
                segment(content, in_table=True)
                parts.append(cell[len(cell.rstrip()):])
            parts.append(eol)
            paragraph, in_list = None, False
            continue

        heading = HEADING.match(body)
        if heading:
            parts.append(prefix + heading.group(1))
            segment(heading.group(2))
            parts.append((heading.group(3) or '') + eol)
            paragraph, in_list = None, False
            continue

        hard_break = re.search(r'( {2,}|\\)$', body)
        tail = hard_break.group(0) if hard_break else ''
        item = LIST_ITEM.match(body)
        content = body[:len(body) - len(tail)].strip()

        if item is None and paragraph is not None and depth == paragraph_quote \
                and not SENTENCE_END.search(paragraph[0]):
            # Soft wrapped line (pdf, mail) : same sentence, translate it whole
            glue = '' if re.search(r'[\u3040-\u30ff\u3400-\u9fff]$', paragraph[0]) else ' '
            paragraph[0] += glue + content
            # The end of line of the previous one moves after this one
            parts.pop()
            parts.append(tail + eol)
        else:
            if item:
                parts.append(prefix + item.group(1))
                content = item.group(2)[:len(item.group(2)) - len(tail)].strip()
                in_list = True
            else:
                indent = body[:len(body) - len(body.lstrip())]
                parts.append(prefix + indent)
                in_list = in_list and bool(indent)
            paragraph = segment(content)
            paragraph_quote = depth
            parts.append(tail + eol)
        if tail:
            paragraph = None

    return parts


def translate_markdown(text, translate, split=None, size=4000):
    """Translate a markdown document, following its structure.

    Code blocks, inline code, urls, html and markup are not sent to the
    translator. Headings, paragraphs, list items and table cells are translated
    as whole units, grouped to limit the number of requests.

    :param translate: translate(str) -> str, raising an exception on failure.
    :param split: split(str, size) -> list of str, for the too long units.
    :returns: (translated document, number of units translated, number of units)
    """
    parts = parse(text)
    segments = [p for p in parts if isinstance(p, list)]
    done = {}

    def chunks_of(value):
        if len(value) <= size or split is None:
            return [value]
        return split(value, size)

    def one_by_one(value):
        return ' '.join(translate(chunk).strip() for chunk in chunks_of(value))

    def pieces(source, values):
        """Fallback : tokens were lost, translate the text between them"""
        ret = []
        for n, piece in enumerate(TOKEN.split(source)):
            if n % 2:
                ret.append(values[int(piece)])
            elif has_letters(piece):
                lead = piece[:len(piece) - len(piece.lstrip())]
                trail = piece[len(piece.rstrip()):]
                ret.append(lead + one_by_one(piece.strip()) + trail)
            else:
                ret.append(piece)
        return ''.join(ret)

    def finish(seg, protected, values, pairs, translated):
        try:
            result = None
            if translated is not None:
                result = restore(translated, values, pairs)
            if result is None:
                if values:
                    result = pieces(protected, values)
                else:
                    result = one_by_one(protected)
            result = re.sub(r'\s*\n\s*', ' ', result).strip()
            if seg[1]:
                result = re.sub(r'(?<!\\)\|(?=(?:[^`]*`[^`]*`)*[^`]*$)', r'\\|', result)
            done[id(seg)] = result
        except Exception:
            # Keep the original text of this unit
            pass

    def flush(batch):
        if not batch:
            return
        if len(batch) == 1:
            seg, protected, values, pairs = batch[0]
            try:
                translated = one_by_one(protected)
            except Exception:
                return
            finish(seg, protected, values, pairs, translated)
            return
        try:
            answer = translate('\n\n'.join(b[1] for b in batch))
        except Exception:
            # Every backend failed : don't hammer them with each unit
            return
        answers = [a for a in re.split(r'\n\s*\n', answer.strip()) if a.strip()]
        if len(answers) != len(batch):
            answers = [None] * len(batch)
        for (seg, protected, values, pairs), translated in zip(batch, answers):
            finish(seg, protected, values, pairs, translated)

    batch, length = [], 0
    for seg in segments:
        protected, values, pairs = protect(seg[0])
        if not has_letters(TOKEN.sub('', protected)):
            done[id(seg)] = seg[0]
            continue
        if batch and length + len(protected) + 2 > size:
            flush(batch)
            batch, length = [], 0
        batch.append((seg, protected, values, pairs))
        length += len(protected) + 2
    flush(batch)

    out = ''.join(done.get(id(p), p[0]) if isinstance(p, list) else p for p in parts)
    return out, len(done), len(segments)


def plain_text(text):
    """The words of a markdown document, for language detection"""
    segments = [p[0] for p in parse(text) if isinstance(p, list)]
    return '\n'.join(TOKEN.sub(' ', protect(s)[0]) for s in segments)


def wrap_markdown(text, width=120):
    """Wrap the long lines for display, keeping blank lines, indentation,
    code blocks and tables"""
    ret = []
    fence = False
    for line in text.split('\n'):
        if FENCE.match(line):
            fence = not fence
        elif not fence and len(line) > width and not line.lstrip().startswith('|') \
                and not line.startswith(('    ', '\t')):
            marker = QUOTE.match(line)
            item = LIST_ITEM.match(line)
            indent = marker.group(1) if marker else ' ' * len(item.group(1)) if item else ''
            ret.extend(textwrap.wrap(line, width, subsequent_indent=indent,
                                     break_long_words=False, break_on_hyphens=False))
            continue
        ret.append(line)
    return '\n'.join(ret)


SRT_TIME = re.compile(r'^(\d+):(\d{2}):(\d{2})[,.]\d+\s*-->')


def parse_srt(srt):
    """List of (start in seconds, text) of a SubRip subtitle"""
    cues = []
    for block in re.split(r'\n\s*\n', srt.replace('\r\n', '\n')):
        lines = block.strip().split('\n')
        for n, line in enumerate(lines):
            match = SRT_TIME.match(line.strip())
            if match:
                hours, minutes, seconds = (int(g) for g in match.groups())
                content = ' '.join(' '.join(lines[n + 1:]).split())
                if content:
                    cues.append((hours * 3600 + minutes * 60 + seconds, content))
                break
    return cues


def srt_to_markdown(srt, url=None, title=None, period=60):
    """Convert subtitles to markdown paragraphs, each one starting with a
    timestamp (a link to the video at this time when url is given).

    A paragraph ends at the first end of sentence after half of `period`
    seconds, or after `period` seconds (automatic subtitles have no punctuation).
    """
    paragraphs = []
    start, words = None, []
    for time_, content in parse_srt(srt):
        if start is not None:
            elapsed = time_ - start
            if elapsed >= period or (elapsed >= period / 2 and SENTENCE_END.search(words[-1])):
                paragraphs.append((start, ' '.join(words)))
                start, words = None, []
        if start is None:
            start = time_
        words.append(content)
    if words:
        paragraphs.append((start, ' '.join(words)))

    ret = ['# %s' % title] if title else []
    for start, content in paragraphs:
        stamp = '%02d:%02d:%02d' % (start // 3600, start % 3600 // 60, start % 60)
        if url:
            link = '%s%st=%ds' % (url, '&' if '?' in url else '?', start)
            stamp = '[%s](%s)' % (stamp, link)
        ret.append('%s %s' % (stamp, content))
    return '\n\n'.join(ret)
