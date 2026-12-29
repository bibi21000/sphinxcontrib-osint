# -*- encoding: utf-8 -*-
"""
The index scripts
------------------------


"""
from __future__ import annotations

__author__ = 'bibi21000 aka Sébastien GALLET'
__email__ = 'bibi21000@gmail.com'

import os
import sys
import click
import pycountry

from ..xapianlib import XapianIndexer, context_data
from . import parser_makefile, cli, get_app, load_quest


def _run_build(common):
    """Corps de la commande `build` (aussi utilisé par `repair --build/--rebuild`)."""
    sourcedir, builddir = parser_makefile(common.docdir)
    app = get_app(sourcedir=sourcedir, builddir=builddir)

    if app.config.osint_text_enabled is False:
        print('Plugin text is not enabled')
        sys.exit(1)

    if app.config.osint_text_translate is None:
        language = None
    else:
        language = pycountry.languages.get(alpha_2=app.config.osint_text_translate)

    data = load_quest(builddir)

    indexer = XapianIndexer(os.path.join(builddir,'xapian'),
        language=language.name if language else None, app=app, config=app.config)
    # ~ indexer.index_directory(os.path.join(builddir,'html'))
    indexer.index_quest(data)


def _make_indexer(common, require_text=True):
    """Indexeur (avec l'embedder de conf.py) pour les commandes de maintenance.

    `require_text=False` (check/repair): si la configuration Sphinx ne se
    charge pas, ou si le plugin text est désactivé, on continue sans embedder
    plutôt que de s'interdire de réparer l'index. Retourne (indexer, builddir)."""
    sourcedir, builddir = parser_makefile(common.docdir)
    app = None
    try:
        app = get_app(sourcedir=sourcedir, builddir=builddir)
    except Exception as e:
        if require_text:
            raise
        print(f"Warning: Sphinx configuration not loaded ({type(e).__name__}: {e}): "
              "embedder unknown, only structural checks are possible")
    if app is not None and require_text and app.config.osint_text_enabled is False:
        print('Plugin text is not enabled')
        sys.exit(1)
    language = None
    if app is not None and app.config.osint_text_translate is not None:
        language = pycountry.languages.get(alpha_2=app.config.osint_text_translate)
    indexer = XapianIndexer(os.path.join(builddir, 'xapian'),
                            language=language.name if language else None,
                            app=app, config=app.config if app is not None else None)
    return indexer, builddir


@cli.command()
@click.pass_obj
def build(common):
    """Build index"""
    _run_build(common)

@cli.command()
@click.option('--fuzzy/--no-fuzzy', default=False, help="Use fuzzy search (in addition to native Xapian spelling correction/synonyms, already active by default)")
@click.option('--threshold', default=70, help="Similarity threshold for fuzzy search (0-100)")
@click.option('--sort', type=click.Choice(['relevance', 'oldest', 'newest']), default='relevance', help="Sort results by relevance (default), oldest, or newest")
@click.option('--limit', default=10, help="Results per page")
@click.option('--offset', default=0, help="Offset for results")
@click.option('--home', default='http://127.0.0.1:5000/', help="The home webapp to show links")
@click.option('--types', default=None, help="Types of data to search separated by commas")
@click.option('--cats', default=None, help="Cats of data to search separated by commas")
@click.option('--countries', default=None, help="Countries of data to search separated by commas")
@click.option('--expand/--no-expand', default=True,
              help="Extend a known name to all its alternative labels (default: yes)")
@click.argument('query', required=False)
@click.pass_obj
def search(common, fuzzy, threshold, sort, offset, limit, home, types, cats, countries, expand, query):
    """Search"""
    sourcedir, builddir = parser_makefile(common.docdir)
    app = get_app(sourcedir=sourcedir, builddir=builddir)

    if app.config.osint_text_enabled is False:
        print('Plugin text is not enabled')
        sys.exit(1)

    if query is None and types is None and cats is None and countries is None:
        ctx = click.get_current_context()
        click.echo(ctx.get_help())
        sys.exit(1)

    # Chargée dans tous les cas: sert à la recherche par filtres seuls
    # (branche else ci-dessous) ET à résoudre les codes pays en libellés
    # pour l'affichage, quel que soit le chemin de recherche emprunté.
    data = load_quest(builddir)
    country_labels = {}
    for key, obj_country in data.countries.items():
        code = key.replace(obj_country.prefix + '.', '')
        country_labels[code] = obj_country.slabel

    if query is not None:
        if app.config.osint_text_translate is None:
            language = None
        else:
            language = pycountry.languages.get(alpha_2=app.config.osint_text_translate)

        indexer = XapianIndexer(os.path.join(builddir,'xapian'),
            language=language.name if language else None, config=app.config)

        results = indexer.search(query,
            use_fuzzy=fuzzy, fuzzy_threshold=threshold,
            limit=limit, offset=offset, sort=sort,
            cats=cats, types=types, countries=countries, expand=expand)
    else:
        results = data.search(cats=cats, countries=countries, types=types, limit=limit, offset=offset, sort=sort)

    print(f"\n=== Results for: '{results['query']}' ===")
    print(f"Found : Display:{len(results['results'])} / Total:{results['total']}\n")
    for item in results.get('expanded', []):
        print(f"Extended '{item['match']}' to: {', '.join(item['labels'])}")

    for result in results['results']:
        print(f"[{result['rank']}] {result['title']}")
        print(f"   Link: {home}{result['filepath']}")
        print(f"   URL : {result['url']}")
        print(f"   Score: {result['score']}%", end='')
        if 'fuzzy_score' in result:
            print(f" | Fuzzy: {result['fuzzy_score']:.1f} | Phonétique: {result.get('phonetic_score', 0):.1f} | Combiné: {result['combined_score']:.1f}", end='')
        print("")
        country_label = country_labels.get(result['country'], result['country']) if result.get('country') else result['country']
        print(f"   Type: {result['type']} | Cats: {result['cats']} | Country: {country_label}")
        print(f"   Data: ...{context_data(results['query'], result['data'])}...")
        print("")


@cli.command()
@click.pass_obj
def stats(common):
    """Get statistics on index (documents, size, embeddings)"""
    indexer, _ = _make_indexer(common)
    indexer.get_stats()


@cli.command()
@click.option('--embeddings/--no-embeddings', default=True,
              help="Also check the embedding vectors (default: yes).")
@click.option('--probe', is_flag=True,
              help="Also ask the embedding server for a test vector and compare its dimension "
                   "with the one stored in the index.")
@click.option('--strict', is_flag=True,
              help="Also fail when embeddings are missing or outdated (not damaged, just to compute: see `embed`).")
@click.pass_obj
def check(common, embeddings, probe, strict):
    """Check the index (read-only): Xapian structure, term tables, every document and the embeddings

    Changes nothing. Exit code 1 if the index is damaged (or, with --strict,
    if embeddings still have to be computed), so it can be used from cron.
    Use `repair` to fix what is reported.
    """
    indexer, _ = _make_indexer(common, require_text=False)
    result = indexer.repair(check_only=True, embeddings=embeddings)
    status = result['status']
    failed = status in ('unrecoverable', 'locked', 'damaged', 'missing')
    emb = result['embeddings']
    if embeddings and probe and status in ('healthy', 'damaged'):
        if not indexer.probe_embedder(emb['dim'] if emb else 0):
            failed = True
    if failed:
        if status == 'damaged':
            print("Index is damaged: run `repair`")
        sys.exit(1)
    if result['embed_todo']:
        print(f"{result['embed_todo']} document(s) need (re)embedding: run `embed`")
        if strict:
            sys.exit(1)


@cli.command()
@click.pass_obj
def embed(common):
    """Compute the missing or outdated embeddings (without reindexing)

    Incremental: only the documents whose text, embedding model or chunking
    changed (and those never embedded) are computed; `build` does the same
    at its end, but this command does not need the sources. Use it after
    `repair`, after changing osint_xapian_embedder, or when the embedding
    server was down during a build.
    """
    indexer, _ = _make_indexer(common)
    if indexer.embed() is None:
        sys.exit(1)


@cli.command()
@click.option('--embeddings/--no-embeddings', default=True,
              help="Remove unusable embedding vectors before compacting (default: yes).")
@click.pass_obj
def compact(common, embeddings):
    """Compact the Xapian index on disk (and prune unusable embeddings)

    Xapian ne récupère pas automatiquement l'espace libéré par les
    suppressions/mises à jour de documents (purge des entrées obsolètes,
    ré-indexations incrémentales...). `build` déclenche ça tout seul
    tous les N passages, mais cette commande permet de le lancer à la
    main à tout moment (par exemple juste après une grosse purge).

    The vectors live in the index, so they are compacted with it; before
    that the unusable ones (corrupt, inconsistent, without hash...) are
    removed. A damaged index is not compacted (run `repair` first) and the
    compacted copy is verified before it replaces the original.
    """
    indexer, _ = _make_indexer(common)
    ok = indexer.compact(embeddings=embeddings)
    if ok is False:
        sys.exit(1)


@cli.command()
@click.option('--check', 'check_only', is_flag=True,
              help="Only diagnose the index (read-only), change nothing. Exit code 1 if it is damaged.")
@click.option('--rebuild', is_flag=True,
              help="Discard the index and rebuild it from the sources (the only fix for an index that "
                   "cannot be opened; embeddings are recomputed).")
@click.option('--build', 'then_build', is_flag=True,
              help="After a repair that lost documents, run `build` to reindex them.")
@click.option('--embeddings/--no-embeddings', default=True,
              help="Also check and repair the embedding vectors (default: yes).")
@click.option('--drop-embeddings', is_flag=True,
              help="Remove ALL embedding vectors (e.g. the model dimension changed); "
                   "combine with --embed to recompute them.")
@click.option('--embed', 'then_embed', is_flag=True,
              help="After the repair, compute the missing embeddings (same as running `embed`).")
@click.option('--no-backup', is_flag=True,
              help="Delete the damaged index instead of keeping it as xapian.corrupt-<date>.")
@click.pass_obj
def repair(common, check_only, rebuild, then_build, embeddings, drop_embeddings, then_embed, no_backup):
    """Check and repair the Xapian index on disk, embeddings included

    Recovers from an interrupted `compact`, checks the structure, the term
    tables and reads every document. When the index is damaged but still
    opens, everything still readable (documents, embeddings, synonyms,
    spelling dictionary) is copied into a new index, which replaces the
    damaged one (kept as xapian.corrupt-<date> unless --no-backup). Documents
    that were lost are reindexed by the next `build` (or use --build). An
    index that cannot be opened at all needs --rebuild. Needs free disk
    space about the size of the index.

    Embedding vectors are checked in the same pass (size, NaN, norm, chunk
    count, hash, metadata). Unusable ones are removed; the documents
    concerned, and those never or badly embedded, are recomputed by `embed`
    (or use --embed).
    """
    if check_only and (rebuild or then_build or then_embed or drop_embeddings):
        raise click.UsageError("--check cannot be combined with --rebuild, --build, --embed or --drop-embeddings")
    if drop_embeddings and not embeddings:
        raise click.UsageError("--drop-embeddings cannot be combined with --no-embeddings")
    if rebuild and (drop_embeddings or then_embed):
        raise click.UsageError("--rebuild already recomputes the embeddings")
    indexer, _ = _make_indexer(common, require_text=False)

    if rebuild:
        indexer.discard(keep_backup=not no_backup)
        _run_build(common)
        return

    result = indexer.repair(check_only=check_only, keep_backup=not no_backup,
                            embeddings=embeddings, drop_embeddings=drop_embeddings)
    status = result['status']
    if status in ('unrecoverable', 'locked', 'damaged'):
        sys.exit(1)
    if status == 'missing':
        print("Nothing to repair: run `build` to create the index")
        sys.exit(1)
    if status == 'repaired' and result['lost']:
        if then_build:
            _run_build(common)   # `build` recalcule aussi les embeddings
            return
        print(f"{result['lost']} document(s) were lost: run `build` (or `repair --build`) to reindex them")
    if check_only or not result['embed_todo']:
        return
    if then_embed:
        if indexer.embed() is None:
            sys.exit(1)
    else:
        print(f"{result['embed_todo']} document(s) need (re)embedding: run `embed` (or `repair --embed`)")
