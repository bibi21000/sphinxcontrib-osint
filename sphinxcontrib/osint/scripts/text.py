# -*- encoding: utf-8 -*-
"""
The text scripts
------------------------


"""
from __future__ import annotations
import os
import sys
import time
from datetime import date
import json
import click

from ..plugins.text import Text
from . import parser_makefile, cli, get_app, load_quest

__author__ = 'bibi21000 aka Sébastien GALLET'
__email__ = 'bibi21000@gmail.com'


@cli.command()
@click.option('--delete/--no-delete', default=True, help="Delete file in text_cache")
@click.option('--html/--no-html', default=False, help="File contains html data")
@click.option('--sleep-translate', default=0.25, type=int, help="Delay to sleep between translations")
@click.argument('textfile', default=None)
@click.pass_obj
def store(common, delete, html, sleep_translate, textfile):
    """Import text in store"""
    sourcedir, builddir = parser_makefile(common.docdir)
    app = get_app(sourcedir=sourcedir, builddir=builddir)

    if app.config.osint_text_enabled is False:
        print('Plugin text is not enabled')
        sys.exit(1)

    with open(textfile, 'r') as f:
        text = f.read()

    head = str(text[:30]).lower().replace(' ','').replace('\n','')
    if html is True and head.startswith("<!doctypehtml>") is False:
        click.echo('Seem not an HTML file : %s' % text[:30])
        sys.exit(2)

    if html is False and head.startswith("<!doctypehtml>") is True:
        click.echo('Seem an HTML file : %s' % text[:30])
        sys.exit(2)

    if html is False:

        result = {
          "title": None,
          "author": 'osint_import_text',
          "hostname": None,
          "date": None,
          "fingerprint": None,
          "id": None,
          "license": None,
          "comments": "",
          "text": text,
          "language": None,
          "image": None,
          "pagetype": None,
          "filedate": date.today().isoformat(),
          "source": None,
          "source-hostname": None,
          "excerpt": None,
          "categories": None,
          "tags": None,
        }
        if Text.markdown_enabled(app) and textfile.lower().endswith(('.md', '.markdown')):
            result['format'] = 'markdown'

    else:

        result = Text.traf_extract(text, markdown=Text.markdown_enabled(app))

    Text.update_text(app, result, textfile, sleep_translate=sleep_translate)
    Text.update_title(app, result, textfile, sleep_translate=sleep_translate)
    Text.update_excerpt(app, result, textfile, sleep_translate=sleep_translate)

    storef = os.path.join(sourcedir, app.config.osint_text_store, os.path.splitext(os.path.basename(textfile))[0] + '.json')
    with open(storef, 'w') as f:
        f.write(json.dumps(result, indent=2))

    if delete is True:
        cachef = os.path.join(sourcedir, app.config.osint_text_cache, os.path.splitext(os.path.basename(textfile))[0] + '.json')
        if os.path.isfile(cachef):
            os.remove(cachef)

@cli.command()
@click.argument('url', default=None)
@click.option('--before', default=604800, help="Number of seconds the file has not been modified")
@click.option('--sleep', default=5, type=int, help="Delay to sleep between refresh")
@click.option('--sleep-translate', default=1, type=int, help="Delay to sleep between translation")
@click.option('--timeout', default=600, type=int, help="Timeout for download and translate")
@click.pass_obj
def refresh(common, url, before, sleep, sleep_translate, timeout):
    """Refresh text from site url (ie wikipedia.org)"""
    from tqdm import tqdm

    sourcedir, builddir = parser_makefile(common.docdir)
    app = get_app(sourcedir=sourcedir, builddir=builddir)

    if app.config.osint_text_enabled is False:
        print('Plugin text is not enabled')
        sys.exit(1)

    if url is None or len(url) < 7:
        print('URL too short : %r' % url)
        sys.exit(2)

    data = load_quest(builddir)

    Text.init(app)
    keys = [k for k in data.sources if data.sources[k].url is not None and url in data.sources[k].url]
    pbar = tqdm(total=len(keys), desc="Sources")
    for src in data.sources:
        if src in keys:
            ret = Text.save(app, data.sources[src], update=True, before=time.time() - before, timeout=timeout, sleep_translate=sleep_translate)
            if ret is True:
                time.sleep(sleep)
            pbar.update(1)
    pbar.close()

@cli.command()
@click.option('--sources', default=None, help="Only translate these sources (separated by comma)")
@click.pass_obj
def translate(common, sources):
    """Fix translation"""
    from tqdm import tqdm

    sourcedir, builddir = parser_makefile(common.docdir)
    app = get_app(sourcedir=sourcedir, builddir=builddir)

    if app.config.osint_text_enabled is False:
        print('Plugin text is not enabled')
        sys.exit(1)

    if sources is None:
        value = click.prompt('This will updare all data !!!. Type Y[es] to continue ...')
        if value not in ['Y', 'Yes']:
            click.echo("Canceled by user")
            exit(0)

    data = load_quest(builddir)

    Text.init(app)

    if sources is not None:
        keys = ["source.%s"%k for k in sources.split(',')]
    else:
        keys = [k for k in data.sources]

    pbar = tqdm(total=len(keys), desc="Sources")

    ret = {
        'updated':0,
        'notupdated':0,
        'noresult':0,
    }
    for src in keys:
        # ~ print(data.sources[src].name)
        result = Text.load(app, data.sources[src].name)
        if result is None:
            ret['noresult'] += 1
            continue
        didit = False
        lang = None
        for key, update in (('text', Text.update_text),
                            ('title', Text.update_title),
                            ('excerpt', Text.update_excerpt)):
            if key in result:
                didit2, lang = update(app, result, src, src_lang=lang)
                didit = didit or didit2
        # ~ print(didit)
        if didit is True:
            Text.dump(app, data.sources[src].name, result)
            ret['updated'] += 1
        else:
            ret['notupdated'] += 1
        pbar.update(1)
    pbar.close()
    print()
    print(json.dumps(ret, indent=2))

@cli.command()
@click.option('--dry-run/--no-dry-run', default=False, help="Only report, don't translate nor write")
@click.option('--sources', default=None, help="Only check these sources (separated by comma)")
@click.option('--sleep-translate', default=1.0, type=float, help="Delay to sleep between translations")
@click.pass_obj
def check(common, dry_run, sources, sleep_translate):
    """Check and fix translations of all json files in text_cache and text_store"""
    from tqdm import tqdm

    sourcedir, builddir = parser_makefile(common.docdir)
    app = get_app(sourcedir=sourcedir, builddir=builddir)

    if app.config.osint_text_enabled is False:
        print('Plugin text is not enabled')
        sys.exit(1)

    if app.config.osint_text_translate is None:
        print('osint_text_translate is not set')
        sys.exit(2)

    os.environ["ARGOS_PACKAGES_DIR"] = app.config.osint_text_argos_dir

    wanted = None if sources is None else {f'{k.strip()}.json' for k in sources.split(',')}
    files = []
    for folder in (app.config.osint_text_cache, app.config.osint_text_store):
        path = os.path.join(sourcedir, folder)
        if not os.path.isdir(path):
            continue
        files += [os.path.join(path, f) for f in sorted(os.listdir(path))
            if f.endswith('.json') and not f.endswith('.orig.json')
            and (wanted is None or f in wanted)]

    ret = {'ok': 0, 'to_translate' if dry_run else 'updated': 0, 'errors': 0}
    messages = []
    for jsonf in tqdm(files, desc="Files"):
        try:
            with open(jsonf, 'r', encoding='utf-8') as f:
                result = json.load(f)
            new, fields = Text.check_translation(app, result, jsonf,
                dry_run=dry_run, sleep_translate=sleep_translate)
            if not fields:
                ret['ok'] += 1
                continue
            if not dry_run:
                # Atomic write : an interruption doesn't truncate the file
                tmpf = jsonf + '.tmp'
                with open(tmpf, 'w', encoding='utf-8') as f:
                    json.dump(new, f, indent=2)
                os.replace(tmpf, jsonf)
            ret['to_translate' if dry_run else 'updated'] += 1
            messages.append(f"{'TO TRANSLATE' if dry_run else 'UPDATED'} {jsonf} : {', '.join(fields)}")
        except Exception as exc:
            ret['errors'] += 1
            messages.append(f"ERROR (not modified) {jsonf} : {exc}")

    print()
    for message in messages:
        print(message)
    print(json.dumps(ret, indent=2))
    if ret['errors']:
        sys.exit(3)
