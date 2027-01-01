# -*- encoding: utf-8 -*-
"""
The social networks scripts (osint_x, osint_facebook, osint_threads, osint_telegram)
------------------------------------------------------------------------------------

"""
from __future__ import annotations

import json
import os
import sys

import click

from ..plugins import collect_plugins
from ..osintlib import OSIntQuest
from ..plugins.socialapi import SocialAPIError, client_from_config
from . import parser_makefile, cli, get_app, load_quest
from .bsky import _print_diff, _print_analyse, _print_account_analysis, _print_top_words

__author__ = 'bibi21000 aka Sébastien GALLET'
__email__ = 'bibi21000@gmail.com'

osint_plugins = collect_plugins()

if 'directive' in osint_plugins:
    for plg in osint_plugins['directive']:
        plg.extend_quest(OSIntQuest)


def _setup(common, platform):
    sourcedir, builddir = parser_makefile(common.docdir)
    app = get_app(sourcedir=sourcedir, builddir=builddir)
    if not getattr(app.config, f'osint_{platform}_enabled', False):
        print(f'Plugin {platform} is not enabled')
        sys.exit(1)
    return app, sourcedir, builddir


def _cls(platform, kind):
    from ..plugins import sociallib
    return getattr(sociallib, f'OSInt{platform.title()}{kind}')


def _dirs(app, sourcedir, platform):
    return [os.path.join(sourcedir, getattr(app.config, f'osint_{platform}_{key}'))
        for key in ('store', 'cache')]


def _analysis(app, platform, account, store, cache, quest, options):
    """The account analysis, with the config values and the command options"""
    def conf(key):
        return getattr(app.config, f'osint_{platform}_{key}')
    return _cls(platform, 'Profile').analyse_account(
        did=account, osint_bsky_store=store, osint_bsky_cache=cache,
        osint_bsky_swearwords=list(options['swearwords']) or conf('swearwords'),
        top_words=options['top_words'] or conf('top_words'),
        include_entities=options['entities'], include_rhythm=options['rhythm'],
        include_toxicity=options['toxicity'], include_network=options['network'],
        quest=quest if options['network'] else None,
        osint_bsky_toxicity_model=conf('toxicity_model'),
        osint_bsky_toxicity_threshold=conf('toxicity_threshold'),
        osint_bsky_suspicious_cluster_size=conf('suspicious_cluster_size'),
        osint_bsky_suspicious_cluster_ratio=conf('suspicious_cluster_ratio'))


def _analysis_options(func):
    for option in reversed([
            click.option('--top-words', default=None, type=int, help="Size of the rankings"),
            click.option('--swearword', 'swearwords', multiple=True, help="Extra swearword (repeatable)"),
            click.option('--entities/--no-entities', default=True, help="Named entities"),
            click.option('--rhythm/--no-rhythm', default=True, help="Posting rhythm"),
            click.option('--toxicity/--no-toxicity', default=True, help="Toxicity classifier (slow)"),
            click.option('--network/--no-network', default=True, help="Followers and follows")]):
        func = option(func)
    return func


def make_cli(platform):
    """The command group of a platform"""
    group = click.Group(platform, params=cli.params, callback=cli.callback,
        help=f'{platform} commands.')

    @group.command()
    @click.argument('account')
    @click.option('--replies/--no-replies', default=True, help="Keep the replies (X and Telegram)")
    @click.option('--max-posts', default=None, type=int, help="Posts to fetch at most")
    @click.option('--max-followers', default=None, type=int,
        help="Followers and follows to fetch at most (X only, billed by X)")
    @click.option('--ai/--no-ai', default=True, help="AI detection and spelling (slow)")
    @_analysis_options
    @click.pass_obj
    def profile(common, account, replies, max_posts, max_followers, ai, **options):
        """Import/update an account and analyse it"""
        app, sourcedir, builddir = _setup(common, platform)
        cls = _cls(platform, 'Profile')
        account = cls.normalize_did(account)
        store, cache = _dirs(app, sourcedir, platform)
        if max_posts is None:
            max_posts = getattr(app.config, f'osint_{platform}_max_posts')
        if max_followers is None:
            max_followers = getattr(app.config, f'osint_{platform}_max_followers', 0)
        try:
            diff = cls.update(account, client_from_config(platform, app.config), store, cache,
                include_replies=replies, max_posts=max_posts, max_followers=max_followers)
        except SocialAPIError as exc:
            print(exc)
            sys.exit(1)
        print(f"\nCompte : {account}")
        _print_diff(diff)
        if ai:
            _print_analyse(cls.analyse(did=account, osint_bsky_store=store, osint_bsky_cache=cache,
                osint_text_translate=app.config.osint_text_translate))
        analysis = _analysis(app, platform, account, store, cache, load_quest(builddir), options)
        _print_account_analysis(analysis)
        _print_top_words(analysis['top_words'])

    @group.command()
    @click.argument('account')
    @_analysis_options
    @click.pass_obj
    def analyse_account(common, account, **options):
        """Analyse the data already collected by 'profile' (json output)"""
        app, sourcedir, builddir = _setup(common, platform)
        cls = _cls(platform, 'Profile')
        store, cache = _dirs(app, sourcedir, platform)
        analysis = _analysis(app, platform, cls.normalize_did(account), store, cache,
            load_quest(builddir), options)
        print(json.dumps(analysis, indent=2, cls=cls.JSONEncoder))

    @group.command()
    @click.argument('story')
    @click.option('--dryrun/--no-dryrun', default=True, help="Test without publishing (default)")
    @click.pass_obj
    def story(common, story, dryrun):
        """Publish a story"""
        app, sourcedir, builddir = _setup(common, platform)
        stories = getattr(load_quest(builddir), f'{platform}stories')
        name = f'{platform}story.{story}'
        if name not in stories:
            print(f'Unknown story {story}')
            sys.exit(1)
        try:
            tree = stories[name].publish(env=app.env, dryrun=dryrun)
        except SocialAPIError as exc:
            print(exc)
            sys.exit(1)
        print(json.dumps(tree, indent=2, ensure_ascii=False))

    @group.command()
    @click.argument('story')
    @click.pass_obj
    def story_stats(common, story):
        """Shortener stats of a story"""
        app, sourcedir, builddir = _setup(common, platform)
        quest = load_quest(builddir)
        tree = getattr(quest, f'{platform}stories')[f'{platform}story.{story}'].short_stats()
        print(json.dumps(tree, indent=2))

    return group


x_cli = make_cli('x')
facebook_cli = make_cli('facebook')
threads_cli = make_cli('threads')
telegram_cli = make_cli('telegram')
