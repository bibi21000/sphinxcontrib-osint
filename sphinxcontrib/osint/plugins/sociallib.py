# -*- encoding: utf-8 -*-
"""
The social networks items (X, Facebook, Threads, Telegram)
----------------------------------------------------------

Posts, profiles and stories. Accounts analyses (mood, insults, toxicity,
words, AI, rhythm, network) and stories tools are inherited from the bsky
plugin.
"""
from __future__ import annotations

__author__ = 'bibi21000 aka Sébastien GALLET'
__email__ = 'bibi21000@gmail.com'

import os
import re
import time
import warnings
from html import escape

from sphinx.util import logging

from ..osintlib import OSIntItem, OSIntSource
from .. import OsintFutureRole, get_external_src_data, get_link_data
from .bskylib import OSIntBSkyProfile, OSIntBSkyStory
from .carto import OSIntCarto
from .socialapi import CLIENTS, SocialAPIError, SocialRateLimit, client_from_config
from .timeline import OSIntTimeline

log = logging.getLogger(__name__)


def _is_url(value):
    return value.startswith(('http://', 'https://'))


class OSIntSocialPost(OSIntItem):
    """A post of a social network"""

    platform = None
    default_style = 'solid'
    default_shape = 'circle'
    default_fillcolor = None
    default_color = None

    def __init__(self, name, label, orgs=None, url=None, **kwargs):
        super().__init__(name, label, **kwargs)
        self.orgs = self.split_orgs(orgs)
        self.url = url


class OSIntSocialProfile(OSIntBSkyProfile):
    """An account of a social network.

    Its data are kept in ``profile_<account>.json``, in the store or the cache
    of the platform.
    """

    platform = None

    def __init__(self, name, label, orgs=None, account=None, **kwargs):
        super().__init__(name, label, orgs=orgs, **kwargs)
        self.account = account

    @classmethod
    def get_config(cls, key, value=None):
        """The analyses inherited from bsky ask for ``osint_bsky_*`` values :
        give the ``osint_<platform>_*`` ones."""
        if value is not None:
            return value
        env = getattr(cls, 'env', None)
        if env is None:
            return None
        return getattr(env.config, key.replace('osint_bsky_', f'osint_{cls.platform}_', 1), None)

    @classmethod
    def normalize_did(cls, did):
        return CLIENTS[cls.platform].normalize_account(did)

    @classmethod
    def tracked_profiles(cls, quest):
        return getattr(quest, f'{cls.platform}profiles')

    @classmethod
    def account_of(cls, profile):
        return cls.normalize_did(profile.account or profile.name.removeprefix(f'{cls.prefix}.'))

    @classmethod
    def _path(cls, did, store, cache):
        store = cls.get_config('osint_bsky_store', store)
        cache = cls.get_config('osint_bsky_cache', cache)
        filename = 'profile_%s.json' % re.sub(r'[^\w.\-]', '_', cls.normalize_did(did))
        path = os.path.join(store, filename)
        cached = os.path.join(cache, filename)
        if not os.path.isfile(path):
            return cached
        if os.path.isfile(cached):
            log.error('Account %s has both cache and store files. Remove one of them' % did)
        return path

    @classmethod
    def load_json(cls, did=None, osint_bsky_store=None, osint_bsky_cache=None):
        path = cls._path(did, osint_bsky_store, osint_bsky_cache)
        data = {'profile': {}, 'feeds': {}, 'follows': {}, 'followers': {}, 'diff': {}}
        if os.path.isfile(path):
            with open(path, 'r', encoding='utf-8') as f:
                data.update(cls._imp_json.load(f))
        return path, data

    @classmethod
    def dump_json(cls, data, did=None, osint_bsky_store=None,
            osint_bsky_cache=None, filename=None):
        path = filename or cls._path(did, osint_bsky_store, osint_bsky_cache)
        # never leave a truncated file behind
        with open(path + '.tmp', 'w', encoding='utf-8') as f:
            cls._imp_json.dump(data, f, indent=2)
        os.replace(path + '.tmp', path)

    @classmethod
    def update(cls, did, client, store, cache, include_replies=True,
            max_posts=None, max_followers=None):
        """Collect the profile, the new posts and, if the network gives them,
        the followers and follows of an account.

        :param max_posts: posts to fetch at most (``None`` : all, ``0`` : none).
        :param max_followers: same for the followers and for the follows.
        :returns: the changes of this run.
        """
        account = cls.normalize_did(did)
        path, data = cls.load_json(did=account, osint_bsky_store=store, osint_bsky_cache=cache)
        data['diff'] = {key: value for key, value in data['diff'].items() if value}
        diff = {}
        data['diff'][str(time.time())] = diff

        profile = client.get_profile(account)
        old = data['profile']
        for key in ('handle', 'display_name', 'description',
                'followers_count', 'follows_count', 'posts_count'):
            if old.get(key) is not None and old[key] != profile.get(key):
                diff[key] = old[key]
        data['profile'] = dict(profile, account=account)

        # while the history is not complete, known posts don't stop the reading
        incomplete = set(data.get('incomplete', []))

        def collect(kind, items):
            """Add the items to data[kind], which come newest first"""
            if items is None:
                return
            known, new = set(data[kind]), 0
            try:
                for item in items:
                    key = item['id' if kind == 'feeds' else 'did']
                    if key in known:
                        if kind not in incomplete:
                            break
                        data[kind][key].update(item)
                    else:
                        data[kind][key] = item
                        new += 1
                incomplete.discard(kind)
            except SocialRateLimit as exc:
                log.warning("%s : %s not complete, run it again later" % (exc, kind))
                incomplete.add(kind)
            if new and kind == 'feeds':
                diff['new_posts'] = new
            elif new and known:
                diff[f'new_{kind}'] = new

        try:
            if max_posts != 0:
                collect('feeds', client.iter_posts(account,
                    include_replies=include_replies, limit=max_posts))
            if max_followers != 0:
                collect('followers', client.iter_followers(account, limit=max_followers))
                collect('follows', client.iter_follows(account, limit=max_followers))
        finally:
            data['incomplete'] = sorted(incomplete)
            cls.dump_json(data, filename=path)
        return diff


class OSIntSocialStory(OSIntBSkyStory):
    """A story to publish : a post, and its children as replies"""

    platform = None

    def stories(self):
        return getattr(self.quest, f'{self.platform}stories')

    def _story_file(self, filename):
        env = self.quest.sphinx_env
        filename = f'{filename}.json'
        store = os.path.join(env.srcdir, getattr(env.config, f'osint_{self.platform}_store'), filename)
        cache = os.path.join(env.srcdir, getattr(env.config, f'osint_{self.platform}_cache'), filename)
        return store if os.path.isfile(store) else cache

    def _media(self, ref, env):
        """``(path or url, alt)`` of an image or video reference"""
        ref = ref.strip()
        if _is_url(ref):
            return ref, ''
        if ref.startswith(f'{OSIntSource.prefix}.'):
            source = self.quest.sources[ref]
            return (os.path.join(env.srcdir, env.config.osint_local_store, source.local),
                source.sdescription)
        for cls, items in ((OSIntTimeline, 'timelines'), (OSIntCarto, 'cartos')):
            if ref.startswith(f'{cls.prefix}.'):
                item = getattr(self.quest, items)[ref]
                return os.path.join(env.app.outdir, 'html', '_images', item.filepath), item.sdescription
        raise ValueError("Unknown media reference %r for story %s (url, %s., %s. or %s.)"
            % (ref, self.name, OSIntSource.prefix, OSIntTimeline.prefix, OSIntCarto.prefix))

    def compose(self, env, client, pager=None, dryrun=True):
        """The message of the story, ready to be published"""
        plain, html = [], []

        def add(text, markup=None):
            if plain and not plain[-1].endswith('\n') and not text.startswith((',', '.')):
                plain.append(' ')
                html.append(' ')
            plain.append(text)
            html.append(markup if markup is not None else escape(text, quote=False))

        def add_link(display, url):
            if not url:
                add(display)
                return
            url = self.short_url(url, dryrun=dryrun)
            text = url if not display or display == url else f'{display} {url}'
            add(text, f'<a href="{escape(url)}">{escape(display or url, quote=False)}</a>')

        for line in self._imp_storyparser.StoryParser().parse(self.content):
            start = len(plain)
            for group in line:
                if group.kind == 'TEXT':
                    if group.value:
                        add(group.value)
                elif group.kind in ('EXTSRC', 'EXTURL', 'LINK'):
                    rolename = {'EXTSRC': 'OsintExternalSourceRole',
                        'EXTURL': 'OsintExternalUrlRole', 'LINK': None}[group.kind]
                    role = OsintFutureRole(env, group.value, group.value, rolename)
                    getter = get_link_data if group.kind == 'LINK' else get_external_src_data
                    add_link(*getter(env, role))
                elif group.kind == 'TAG':
                    add('#' + group.value)
                elif group.kind == 'MENTION':
                    add('@' + group.value)
            if len(plain) > start:
                plain.append('\n')
                html.append('\n')
        if pager:
            plain.append(f'{pager}/')
            html.append(f'{pager}/')

        link = None
        if self.embed_url:
            url = self.embed_url
            if not _is_url(url):
                url = get_external_src_data(env, OsintFutureRole(env, url, url, None))[1]
            link = self.short_url(url, dryrun=dryrun)
            if link not in ''.join(plain):
                plain.append(f'\n{link}')
                html.append(f'\n{escape(link, quote=False)}')

        return {
            'text': ''.join(plain).strip(),
            'html': ''.join(html).strip(),
            'link': link,
            'images': [self._media(ref, env) for ref in self.embed_image.split(',')]
                if self.embed_image else None,
            'video': self._media(self.embed_video, env)[0] if self.embed_video else None,
        }

    def check(self, client, message, is_reply):
        """The reasons why the network would refuse the message"""
        errors = []
        length = client.length(message['text'])
        medias = [path for path, _ in message['images'] or []]
        if message['video']:
            medias.append(message['video'])
        if not message['text'] and not medias:
            errors.append('empty message')
        if length > client.max_length:
            errors.append('too long : %s characters (max %s)' % (length, client.max_length))
        if self.platform == 'telegram' and medias and len(message['text']) > client.caption_length:
            errors.append('caption too long (max %s)' % client.caption_length)
        if self.platform == 'facebook' and is_reply and medias:
            errors.append('media are only possible on the first post of a story')
        for path in medias:
            if self.platform == 'threads' and not _is_url(path):
                errors.append('threads media must be public urls : %s' % os.path.basename(path))
            elif not _is_url(path) and not os.path.isfile(path):
                errors.append('missing file : %s' % path)
        return errors

    def publish(self, env=None, tree=True, pager=None, client=None, dryrun=True):
        """Publish the story and its children.

        All the messages are checked before the first one is sent. An
        interrupted publication is resumed by the next one.
        """
        if pager is None:
            pager = self.pager
        story = self.get_tree(pager=pager) if tree else {'name': self.name, 'childs': [], 'pager': None}
        if client is None:
            client = client_from_config(self.platform, env.config)

        path = self.json_publish()
        previous = {}
        if os.path.isfile(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    previous = self._imp_json.load(f)
            except ValueError:
                log.warning("Unreadable publication file %s" % path)
        done = {}

        def collect(node):
            if node.get('id'):
                done[node['name']] = {key: node.get(key) for key in ('id', 'url', 'root')}
            for child in node.get('childs', []):
                collect(child)

        if previous.get('complete') is False and not dryrun:
            collect(previous)
            log.warning("Resuming the publication of %s : %s stories already posted (see %s)"
                % (self.name, len(done), path))

        def walk(node, parent=None):
            yield node, parent
            for child in node['childs']:
                yield from walk(child, node)

        nodes, errors = [], []
        for node, parent in walk(story):
            item = self.stories()[node['name']]
            message = item.compose(env, client, pager=node.get('pager'), dryrun=True)
            problems = item.check(client, message, parent is not None)
            errors += ['%s : %s' % (node['name'], problem) for problem in problems]
            nodes.append((node, parent, item, message, problems))

        def save(complete):
            story['complete'] = complete
            with open(path, 'w', encoding='utf-8') as f:
                self._imp_json.dump(story, f, indent=2)

        if dryrun:
            for node, _, item, message, problems in nodes:
                node.update(text=message['text'], length=client.length(message['text']),
                    images=message['images'], video=message['video'], errors=problems)
                for problem in problems:
                    warnings.warn('Story %s : %s' % (node['name'], problem))
                try:
                    node['spelling'] = self.check_spelling(message['text'])
                except Exception:
                    log.warning("Spelling not checked for %s" % node['name'], exc_info=True)
            # a dry run must not erase the trace of the sent messages
            if not previous.get('id'):
                save(complete=True)
            return story

        if errors:
            raise SocialAPIError('Nothing published : %s' % ' ; '.join(errors))
        for node, parent, item, message, _ in nodes:
            if node['name'] in done:
                node.update(done[node['name']])
                continue
            if item.shortener:
                message = item.compose(env, client, pager=node.get('pager'), dryrun=False)
            reply_to = {'id': parent['id'], 'root': parent['root']} if parent else None
            sent = client.publish(message['text'], reply_to=reply_to, images=message['images'],
                video=message['video'], link=message['link'],
                html=message['html'] if self.platform == 'telegram' else None)
            node.update(id=sent['id'], url=sent['url'],
                root=parent['root'] if parent else sent['id'])
            # saved after each message, to be able to resume
            save(complete=False)
        save(complete=True)
        return story


class OSIntXPost(OSIntSocialPost):
    platform = 'x'
    prefix = 'xpost'


class OSIntXProfile(OSIntSocialProfile):
    platform = 'x'
    prefix = 'xprofile'


class OSIntXStory(OSIntSocialStory):
    platform = 'x'
    prefix = 'xstory'


class OSIntFacebookPost(OSIntSocialPost):
    platform = 'facebook'
    prefix = 'facebookpost'


class OSIntFacebookProfile(OSIntSocialProfile):
    platform = 'facebook'
    prefix = 'facebookprofile'


class OSIntFacebookStory(OSIntSocialStory):
    platform = 'facebook'
    prefix = 'facebookstory'


class OSIntThreadsPost(OSIntSocialPost):
    platform = 'threads'
    prefix = 'threadspost'


class OSIntThreadsProfile(OSIntSocialProfile):
    platform = 'threads'
    prefix = 'threadsprofile'


class OSIntThreadsStory(OSIntSocialStory):
    platform = 'threads'
    prefix = 'threadsstory'


class OSIntTelegramPost(OSIntSocialPost):
    platform = 'telegram'
    prefix = 'telegrampost'


class OSIntTelegramProfile(OSIntSocialProfile):
    platform = 'telegram'
    prefix = 'telegramprofile'


class OSIntTelegramStory(OSIntSocialStory):
    platform = 'telegram'
    prefix = 'telegramstory'
