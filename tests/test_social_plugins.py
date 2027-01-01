# -*- encoding: utf-8 -*-
"""Plugins x, facebook, threads et telegram, sans réseau."""
import csv
import json
from types import SimpleNamespace as NS

import pytest

from sphinxcontrib.osint.plugins import socialapi, sociallib

PLATFORMS = ['x', 'facebook', 'threads', 'telegram']


def rst(p):
    return f'''
.. osint:{p}post:: {p}p1
   :label: Un message
   :url: https://example.org/{p}
   :source:

.. osint:{p}profile:: {p}acc
   :label: Compte
   :account: acme

.. osint:{p}story:: {p}s1
   :pager:

   Bonjour le monde #osint @acme

.. osint:{p}story:: {p}s2
   :parent: {p}s1
   :pager:

   La suite

Voir :osint:ref:`{p}post.{p}p1`.
'''


RST = 'Social\n======\n' + ''.join(rst(p) for p in PLATFORMS) + '''
.. osint:report:: r1
   :caption: Rapport

.. osint:csv:: c1
   :caption: Export
'''


@pytest.fixture
def built(build_osint, offline_bsky):
    return build_osint(RST, plugins=PLATFORMS)


def test_build(built):
    html = built.read()
    for p in PLATFORMS:
        assert list(getattr(built.quest, f'{p}posts')) == [f'{p}post.{p}p1']
        assert list(getattr(built.quest, f'{p}profiles')) == [f'{p}profile.{p}acc']
        assert len(getattr(built.quest, f'{p}stories')) == 2
        assert f'source.{p}p1' in built.quest.sources
        assert f'id="{p}post--{p}p1"' in html
        assert f'href="#{p}post--{p}p1"' in html
        assert f'report-r1-{p}' in html
        assert list(built.src.parent.rglob(f'c1_{p}.csv'))
        assert len(getattr(built.domain, f'get_entries_{p}s')()) == 4
    assert 'Error when calling' not in built.warnings
    assert "Can't add" not in built.warnings


@pytest.mark.parametrize('builder', ['latex', 'text'])
def test_other_builders(build_osint, offline_bsky, builder):
    assert build_osint(RST, plugins=PLATFORMS, builder=builder)


def test_csv_content(built):
    path = next(built.src.parent.rglob('c1_x.csv'))
    rows = list(csv.reader(open(path, encoding='utf-8')))
    assert [row[6] for row in rows[1:]] == ['post', 'profile', 'story', 'story']


class FakeClient:
    """Client d'API simulé."""

    max_length = 500

    def __init__(self, posts=(), fail_at=None):
        self.posts, self.sent, self.fail_at = list(posts), [], fail_at
        self.followers = 10

    def length(self, text):
        return len(text)

    def get_profile(self, account):
        return {'id': '1', 'handle': account, 'followers_count': self.followers,
            'follows_count': 2, 'posts_count': len(self.posts)}

    def iter_posts(self, account, include_replies=True, limit=None):
        for post in self.posts[:limit]:
            if post is None:
                raise socialapi.SocialRateLimit('slow down', 429)
            yield dict(post)

    def iter_followers(self, account, limit=None):
        return iter([{'did': 'f1', 'handle': 'f', 'created_at': None}])

    def iter_follows(self, account, limit=None):
        return None

    def publish(self, text, reply_to=None, **kwargs):
        if len(self.sent) == self.fail_at:
            raise socialapi.SocialAPIError('boom')
        self.sent.append((text, reply_to))
        return {'id': str(len(self.sent)), 'url': None}


def post(num, text='awful news'):
    return {'id': str(num), 'text': text, 'created_at': '2026-12-01T10:00:00+00:00', 'is_reply': False}


@pytest.mark.parametrize('platform', PLATFORMS)
def test_update_and_analyse(built, tmp_path, platform):
    cls = getattr(sociallib, f'OSInt{platform.title()}Profile')
    dirs = str(tmp_path), str(tmp_path)
    client = FakeClient([post(2), post(1)])
    assert cls.update('@Acme', client, *dirs)['new_posts'] == 2
    client.posts.insert(0, post(3))
    client.followers = 12
    diff = cls.update('acme', client, *dirs)
    assert diff == {'followers_count': 10, 'posts_count': 2, 'new_posts': 1}
    cls.analyse(did='acme', osint_bsky_store=dirs[0], osint_bsky_cache=dirs[1])
    result = cls.analyse_account(did='acme', osint_bsky_store=dirs[0], osint_bsky_cache=dirs[1],
        quest=built.quest)
    assert result['posts_analysed'] == 3
    assert result['toxicity']['posts_flagged'] == 3
    assert result['network']['followers_count'] == 12
    assert (tmp_path / 'profile_acme.json').exists()


def test_rate_limit_is_resumed(offline_bsky, tmp_path):
    cls, dirs = sociallib.OSIntXProfile, (str(tmp_path), str(tmp_path))
    client = FakeClient([post(3), None])
    cls.update('acme', client, *dirs)
    assert cls.load_json('acme', *dirs)[1]['incomplete'] == ['feeds']
    client.posts = [post(3), post(2), post(1)]
    cls.update('acme', client, *dirs)
    data = cls.load_json('acme', *dirs)[1]
    assert sorted(data['feeds']) == ['1', '2', '3'] and data['incomplete'] == []


@pytest.mark.parametrize('platform', PLATFORMS)
def test_story_publish_and_resume(built, platform):
    story = getattr(built.quest, f'{platform}stories')[f'{platform}story.{platform}s1']
    env = built.app.env
    dry = story.publish(env=env, client=FakeClient())
    assert dry['text'].startswith('Bonjour le monde #osint @acme')
    assert dry['childs'][0]['text'].endswith('2/')
    client = FakeClient(fail_at=1)
    with pytest.raises(socialapi.SocialAPIError):
        story.publish(env=env, client=client, dryrun=False)
    client.fail_at = None
    tree = story.publish(env=env, client=client, dryrun=False)
    assert len(client.sent) == 2
    assert client.sent[1][1] == {'id': '1', 'root': '1'}
    assert tree['complete']


def test_nothing_sent_if_one_story_is_too_long(built):
    client = FakeClient()
    client.max_length = 10
    with pytest.raises(socialapi.SocialAPIError, match='Nothing published'):
        built.quest.xstories['xstory.xs1'].publish(env=built.app.env, client=client, dryrun=False)
    assert client.sent == []


# -- Clients ------------------------------------------------------------------

class Session:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        data = self.responses.pop(0)
        status, data = data if isinstance(data, tuple) else (200, data)
        return NS(status_code=status, text=data, content=True, json=lambda: data)


@pytest.mark.parametrize('url, platform', [
    ('https://x.com/acme/status/12', 'x'), ('https://t.me/acme/12', 'telegram'),
    ('https://www.threads.com/@acme/post/AbC-1', 'threads'),
    ('https://www.facebook.com/acme/posts/pfbid0', 'facebook'), ('https://example.org', None)])
def test_match_post(url, platform):
    assert socialapi.match_post(url) == platform


def test_accounts_are_normalized():
    assert socialapi.XClient.normalize_account('https://x.com/Acme') == 'acme'
    assert socialapi.ThreadsClient.normalize_account('@Acme.Fr') == 'acme.fr'


def test_x_length():
    client = socialapi.XClient()
    assert client.length('ab https://example.org/a/very/long/path') == 26
    assert client.length('日本') == 4


def test_x_posts_and_rate_limit():
    session = Session({'data': {'id': '7'}},
        {'data': [{'id': '2', 'text': 'b', 'referenced_tweets': [{'type': 'replied_to', 'id': '1'}]}],
         'meta': {'next_token': 'n'}}, (429, {}))
    posts = socialapi.XClient({'bearer_token': 't'}, session).iter_posts('acme')
    assert next(posts)['is_reply'] is True
    with pytest.raises(socialapi.SocialRateLimit):
        next(posts)


@pytest.mark.parametrize('platform', ['facebook', 'threads'])
def test_meta_pagination(platform):
    session = Session({'data': [{'id': '2'}], 'paging': {'cursors': {'after': 'a'}, 'next': 'u'}},
        {'data': [{'id': '1'}]})
    client = socialapi.CLIENTS[platform]({'token': 't'}, session)
    assert [p['id'] for p in client.iter_posts('acme')] == ['2', '1']


def test_errors_hide_the_token():
    def broken(*args, **kwargs):
        raise OSError('https://api.telegram.org/botSECRET/sendMessage')
    client = socialapi.TelegramClient({'bot_token': 'SECRET', 'channel': 'acme'},
        NS(request=broken))
    with pytest.raises(socialapi.SocialAPIError) as exc:
        client.publish('x')
    assert 'SECRET' not in str(exc.value) and exc.value.__cause__ is None


def test_missing_credentials():
    with pytest.raises(socialapi.SocialAPIError, match='osint_threads_token'):
        socialapi.ThreadsClient().get_profile('acme')


PAGE = '''<div class="tgme_channel_info_header_title"><span>Acme</span></div>
<div class="tgme_channel_info_counter"><span class="counter_value">1.2K</span>
<span class="counter_type">subscribers</span></div>
<div class="tgme_channel_info_description">Desc</div>
<div class="tgme_widget_message" data-post="acme/1"><div class="tgme_widget_message_text">un<br/>deux <b>trois</b></div>
<a class="tgme_widget_message_date"><time datetime="2026-12-01T10:00:00+00:00" class="time">10</time></a></div>
<div class="tgme_widget_message" data-post="acme/2"><a class="tgme_widget_message_reply" href="https://t.me/acme/1">
<div class="tgme_widget_message_text js-message_reply_text">un</div></a>
<div class="tgme_widget_message_text js-message_text">réponse</div></div>'''


def test_telegram_web():
    client = socialapi.TelegramClient(session=Session(PAGE, PAGE))
    assert client.get_profile('acme')['followers_count'] == 1200
    reply, first = client.iter_posts('acme')
    assert (reply['text'], reply['reply_cid'], reply['reply_text']) == ('réponse', '1', 'un')
    assert first['text'] == 'un\ndeux trois' and first['created_at']


def test_text_plugin_reads_posts_with_api(tmp_path, monkeypatch):
    from sphinxcontrib.osint.plugins.text import Text
    saved = []
    monkeypatch.setattr(socialapi, 'client_from_config', lambda p, c: NS(get_post=lambda url: {
        'author': 'Acme', 'account': 'acme', 'created_at': None, 'text': 'hello'}))
    monkeypatch.setattr(Text, 'cache_file', classmethod(lambda cls, env, n: f'{n}.json'))
    monkeypatch.setattr(Text, 'store_file', classmethod(lambda cls, env, n: f'store_{n}.json'))
    monkeypatch.setattr(Text, 'update_text', classmethod(lambda cls, *a: None))
    monkeypatch.setattr(Text, '_dump', classmethod(lambda cls, path, data: saved.append(data)))
    env = NS(srcdir=str(tmp_path), config=NS(osint_telegram_enabled=True))
    assert Text.save_social(env, NS(name='source.a', url='https://t.me/acme/1')) is True
    assert saved[0]['text'] == 'hello'
    assert Text.save_social(env, NS(name='source.b', url='https://example.org')) is False


def test_scripts(built, monkeypatch):
    from click.testing import CliRunner
    from sphinxcontrib.osint.scripts import social
    monkeypatch.setattr(social, '_setup', lambda common, p: (built.app, str(built.src), 'b'))
    monkeypatch.setattr(social, 'load_quest', lambda builddir: built.quest)
    client = FakeClient([post(1)])
    monkeypatch.setattr(social, 'client_from_config', lambda p, c: client)
    runner = CliRunner()
    for platform in PLATFORMS:
        group = getattr(social, f'{platform}_cli')
        for args in (['profile', 'acme'], ['analyse-account', 'acme'],
                ['story', f'{platform}s1']):
            result = runner.invoke(group, args)
            assert result.exit_code == 0, (platform, args, result.output, result.exception)
