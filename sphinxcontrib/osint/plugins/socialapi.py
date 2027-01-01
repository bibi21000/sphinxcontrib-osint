# -*- encoding: utf-8 -*-
"""
The social networks API clients
-------------------------------

One client per network (X, Facebook pages, Threads, Telegram channels), all
with the same interface. Only ``requests`` is needed (plus
``requests-oauthlib`` to publish on X).

What a network doesn't offer is not emulated : ``iter_followers`` and
``iter_follows`` return ``None`` when the API has no such list.

Credentials are never put in error messages.
"""
from __future__ import annotations

__author__ = 'bibi21000 aka Sébastien GALLET'
__email__ = 'bibi21000@gmail.com'

import json
import mimetypes
import os
import re
import time
import unicodedata
from html.parser import HTMLParser

from . import reify_classmethod


class SocialAPIError(RuntimeError):
    """An error returned by a social network"""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class SocialRateLimit(SocialAPIError):
    """The network asks to slow down"""


class SocialClient:
    """Base client

    :param config: the ``osint_<platform>_*`` values, without the prefix.
    :param session: a ``requests.Session`` like object.
    """

    platform = None
    max_length = 500
    timeout = 30
    host_pattern = None
    post_pattern = None
    profile_pattern = None

    @reify_classmethod
    def _imp_requests(cls):
        """Lazy loader for import requests"""
        import importlib
        return importlib.import_module('requests')

    @reify_classmethod
    def _imp_requests_oauthlib(cls):
        """Lazy loader for import requests_oauthlib"""
        import importlib
        return importlib.import_module('requests_oauthlib')

    def __init__(self, config=None, session=None):
        self.config = config or {}
        self._session = session

    @property
    def session(self):
        if self._session is None:
            self._session = self._imp_requests.Session()
        return self._session

    def need(self, *keys):
        """The config values, or an error naming the missing ones"""
        missing = [f'osint_{self.platform}_{key}' for key in keys if not self.config.get(key)]
        if missing:
            raise SocialAPIError('Missing configuration : %s' % ', '.join(missing))
        values = [self.config[key] for key in keys]
        return values[0] if len(values) == 1 else values

    def request(self, method, url, raw=False, **kwargs):
        """An HTTP request. The url may hold a token : it's never reported."""
        kwargs.setdefault('timeout', self.timeout)
        try:
            response = self.session.request(method, url, **kwargs)
        except Exception as exc:
            raise SocialAPIError('%s : network error (%s)' % (self.platform, type(exc).__name__)) from None
        if response.status_code == 429:
            raise SocialRateLimit('%s : rate limit reached' % self.platform, 429)
        if response.status_code >= 400:
            raise SocialAPIError('%s : HTTP %s %s' % (self.platform, response.status_code,
                self.error_message(response)), response.status_code)
        if raw:
            return response.text
        if not getattr(response, 'content', True):
            return {}
        return response.json()

    @staticmethod
    def error_message(response):
        try:
            data = response.json()
        except ValueError:
            return ''
        error = data.get('error') if isinstance(data.get('error'), dict) else data
        return str(error.get('message') or error.get('detail') or error.get('description')
            or error.get('title') or '')

    @classmethod
    def parse_post_url(cls, url):
        """``(account, post_id)`` for a post url, else ``None``"""
        match = re.match(cls.post_pattern, url or '')
        return (match.group('account'), match.group('id')) if match else None

    @classmethod
    def normalize_account(cls, account):
        """An account given as a name, ``@name`` or profile url"""
        if account is None:
            return None
        account = account.strip()
        match = re.match(cls.profile_pattern, account)
        if match:
            account = match.group('account')
        return account.lstrip('@').lower()

    def post_url(self, account, post_id):
        raise NotImplementedError

    def length(self, text):
        return len(text)

    # -- read -----------------------------------------------------------------
    def get_profile(self, account):
        raise NotImplementedError

    def iter_posts(self, account, include_replies=True, limit=None):
        """Yield the posts of account, newest first"""
        raise NotImplementedError

    def get_post(self, url):
        raise NotImplementedError

    def iter_followers(self, account, limit=None):
        return None

    def iter_follows(self, account, limit=None):
        return None

    # -- write ----------------------------------------------------------------
    def publish(self, text, reply_to=None, images=None, video=None, link=None, html=None):
        """Publish a post.

        :param reply_to: ``{'id': ..., 'root': ...}`` of the parent.
        :param images: list of ``(path or url, alt)``.
        :param video: a path or url.
        :returns: ``{'id': ..., 'url': ...}``
        """
        raise NotImplementedError

    @staticmethod
    def read_file(path):
        mime = mimetypes.guess_type(path)[0] or 'application/octet-stream'
        with open(path, 'rb') as f:
            return os.path.basename(path), f.read(), mime


def _count(value):
    """'12.3K' -> 12300"""
    if value is None or value == '':
        return None
    value = str(value).strip().replace(' ', '').replace('\xa0', '')
    factor = {'K': 1000, 'M': 1000000}.get(value[-1:].upper())
    if factor:
        value = value[:-1]
    try:
        return int(round(float(value.replace(',', '.')) * (factor or 1)))
    except ValueError:
        return None


class XClient(SocialClient):
    """X (Twitter) API v2. Reads are billed by X per returned resource."""

    platform = 'x'
    api = 'https://api.x.com/2'
    max_length = 280
    post_pattern = r'^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/(?P<account>\w+)/status/(?P<id>\d+)'
    profile_pattern = r'^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/(?P<account>\w+)/?(?:\?.*)?$'
    user_fields = 'created_at,description,public_metrics,name,username'
    tweet_fields = 'created_at,referenced_tweets,in_reply_to_user_id,conversation_id,author_id,lang,note_tweet'
    chunk_size = 4 * 1024 * 1024

    def length(self, text):
        """X weighted length : urls count 23, wide characters and emojis 2"""
        url_re = r'https?://\S+'
        total = 23 * len(re.findall(url_re, text))
        for char in unicodedata.normalize('NFC', re.sub(url_re, '', text)):
            code = ord(char)
            light = code <= 4351 or 8192 <= code <= 8205 or 8208 <= code <= 8223 or 8242 <= code <= 8247
            total += 1 if light else 2
        return total

    def post_url(self, account, post_id):
        return f'https://x.com/{account}/status/{post_id}'

    def _get(self, path, **params):
        token = self.need('bearer_token')
        return self.request('GET', f'{self.api}{path}', params=params,
            headers={'Authorization': f'Bearer {token}'})

    def _user(self, account):
        data = self._get(f'/users/by/username/{account}', **{'user.fields': self.user_fields})
        if 'data' not in data:
            raise SocialAPIError('x : unknown account %s' % account, 404)
        return data['data']

    def get_profile(self, account):
        user = self._user(account)
        metrics = user.get('public_metrics', {})
        return {
            'id': user['id'], 'handle': user.get('username'), 'display_name': user.get('name'),
            'description': user.get('description'), 'created_at': user.get('created_at'),
            'followers_count': metrics.get('followers_count'),
            'follows_count': metrics.get('following_count'),
            'posts_count': metrics.get('tweet_count'),
        }

    def _pages(self, path, params, limit, size, minimum):
        count = 0
        while limit is None or count < limit:
            params['max_results'] = size if limit is None else max(minimum, min(size, limit - count))
            page = self._get(path, **params)
            for item in page.get('data', []):
                yield item, page.get('includes', {})
                count += 1
                if limit is not None and count >= limit:
                    return
            token = page.get('meta', {}).get('next_token')
            if not token:
                return
            params['pagination_token'] = token

    @staticmethod
    def _text(tweet):
        return (tweet.get('note_tweet') or {}).get('text') or tweet.get('text', '')

    def _post(self, tweet, includes, account):
        referenced = {ref['type']: ref['id'] for ref in tweet.get('referenced_tweets', [])}
        parents = {t['id']: t for t in includes.get('tweets', [])}
        parent = parents.get(referenced.get('replied_to'), {})
        return {
            'id': tweet['id'], 'text': self._text(tweet), 'created_at': tweet.get('created_at'),
            'lang': tweet.get('lang'), 'url': self.post_url(account, tweet['id']),
            'is_reply': 'replied_to' in referenced,
            'reply_cid': referenced.get('replied_to'),
            'reply_did': tweet.get('in_reply_to_user_id'),
            'reply_text': self._text(parent) if parent else None,
            'reply_created_at': parent.get('created_at'),
        }

    def iter_posts(self, account, include_replies=True, limit=None):
        user_id = self._user(account)['id']
        params = {'tweet.fields': self.tweet_fields,
            'expansions': 'referenced_tweets.id'}
        if not include_replies:
            params['exclude'] = 'replies'
        for tweet, includes in self._pages(f'/users/{user_id}/tweets', params, limit, 100, 5):
            yield self._post(tweet, includes, account)

    def get_post(self, url):
        account, post_id = self.parse_post_url(url)
        data = self._get(f'/tweets/{post_id}', **{'tweet.fields': self.tweet_fields,
            'expansions': 'author_id', 'user.fields': 'name,username'})
        tweet = data.get('data')
        if tweet is None:
            raise SocialAPIError('x : unknown post %s' % post_id, 404)
        users = data.get('includes', {}).get('users') or [{}]
        return {'id': post_id, 'author': users[0].get('name') or account,
            'account': users[0].get('username') or account, 'text': self._text(tweet),
            'created_at': tweet.get('created_at'), 'lang': tweet.get('lang'), 'url': url}

    def _relations(self, account, kind, limit):
        user_id = self._user(account)['id']
        params = {'user.fields': 'created_at,name,username'}
        for user, _ in self._pages(f'/users/{user_id}/{kind}', params, limit, 1000, 1):
            yield {'did': user['id'], 'handle': user.get('username'),
                'display_name': user.get('name'), 'created_at': user.get('created_at')}

    def iter_followers(self, account, limit=None):
        return self._relations(account, 'followers', limit)

    def iter_follows(self, account, limit=None):
        return self._relations(account, 'following', limit)

    # -- write : OAuth 1.0a user context --------------------------------------
    def _auth(self):
        keys = self.need('api_key', 'api_secret', 'access_token', 'access_secret')
        return self._imp_requests_oauthlib.OAuth1(*keys)

    def _write(self, path, **kwargs):
        return self.request('POST', f'{self.api}{path}', auth=self._auth(), **kwargs)

    def _upload_image(self, path):
        media = self._write('/media/upload', data={'media_category': 'tweet_image'},
            files={'media': self.read_file(path)})
        return media['data']['id']

    def _upload_video(self, path):
        _, content, mime = self.read_file(path)
        media_id = self._write('/media/upload/initialize', json={'media_type': mime,
            'total_bytes': len(content), 'media_category': 'tweet_video'})['data']['id']
        for index, start in enumerate(range(0, len(content), self.chunk_size)):
            self._write(f'/media/upload/{media_id}/append', data={'segment_index': index},
                files={'media': content[start:start + self.chunk_size]})
        info = self._write(f'/media/upload/{media_id}/finalize').get('data', {}).get('processing_info')
        for _ in range(60):
            if not info or info.get('state') == 'succeeded':
                return media_id
            if info.get('state') == 'failed':
                break
            time.sleep(info.get('check_after_secs', 5))
            info = self.request('GET', f'{self.api}/media/upload', auth=self._auth(),
                params={'command': 'STATUS', 'media_id': media_id}).get('data', {}).get('processing_info')
        raise SocialAPIError('x : video processing failed or too long')

    def publish(self, text, reply_to=None, images=None, video=None, link=None, html=None):
        if link and link not in text:
            text = f'{text.rstrip()}\n{link}'
        body = {'text': text}
        if reply_to:
            body['reply'] = {'in_reply_to_tweet_id': reply_to['id']}
        if video:
            body['media'] = {'media_ids': [self._upload_video(video)]}
        elif images:
            body['media'] = {'media_ids': [self._upload_image(path) for path, _ in images[:4]]}
        data = self._write('/tweets', json=body)['data']
        return {'id': data['id'], 'url': f"https://x.com/i/status/{data['id']}"}


class GraphClient(SocialClient):
    """Common part of the Meta Graph APIs"""

    api = None

    def _call(self, method, path, params=None, **kwargs):
        params = dict(params or {})
        params['access_token'] = self.need('token')
        key = 'params' if method == 'GET' else 'data'
        return self.request(method, f'{self.api}{path}', **{key: params}, **kwargs)

    def _pages(self, path, params, limit):
        count = 0
        while limit is None or count < limit:
            page = self._call('GET', path, params)
            for item in page.get('data', []):
                yield item
                count += 1
                if limit is not None and count >= limit:
                    return
            paging = page.get('paging', {})
            after = paging.get('cursors', {}).get('after')
            if not after or not paging.get('next'):
                return
            params = dict(params, after=after)


class FacebookClient(GraphClient):
    """Facebook **Pages** only : Meta gives no API for personal profiles and groups.

    Reading a page you don't manage needs the Page Public Content Access feature.
    """

    platform = 'facebook'
    max_length = 63206
    post_pattern = (r'^https?://(?:www\.|m\.)?facebook\.com/(?P<account>[\w.\-]+)'
        r'/(?:posts|videos)/(?P<id>\w+)')
    profile_pattern = r'^https?://(?:www\.|m\.)?facebook\.com/(?P<account>[\w.\-]+)/?(?:\?.*)?$'

    @property
    def api(self):
        return 'https://graph.facebook.com/%s' % (self.config.get('api_version') or 'v26.0')

    def post_url(self, account, post_id):
        return f'https://www.facebook.com/{account}/posts/{post_id}'

    def get_profile(self, account):
        page = self._call('GET', f'/{account}',
            {'fields': 'id,name,username,about,description,followers_count,fan_count'})
        followers = page.get('followers_count')
        return {
            'id': page['id'], 'handle': page.get('username') or account,
            'display_name': page.get('name'),
            'description': page.get('description') or page.get('about'), 'created_at': None,
            'followers_count': followers if followers is not None else page.get('fan_count'),
            'follows_count': None, 'posts_count': None,
        }

    def _post(self, post):
        return {'id': post['id'], 'text': post.get('message', ''),
            'created_at': post.get('created_time'), 'url': post.get('permalink_url'),
            'is_reply': False}

    def iter_posts(self, account, include_replies=True, limit=None):
        params = {'fields': 'id,message,created_time,permalink_url', 'limit': 100}
        for post in self._pages(f'/{account}/posts', params, limit):
            yield self._post(post)

    def get_post(self, url):
        account, post_id = self.parse_post_url(url)
        page = self._call('GET', f'/{account}', {'fields': 'id,name'})
        post = self._call('GET', f"/{page['id']}_{post_id}",
            {'fields': 'id,message,created_time,permalink_url'})
        return dict(self._post(post), author=page.get('name'), account=account, url=url)

    def publish(self, text, reply_to=None, images=None, video=None, link=None, html=None):
        """A story child is a comment on the first post of the story"""
        if reply_to:
            if images or video:
                raise SocialAPIError('facebook : media are only possible on the first post of a story')
            if link and link not in text:
                text = f'{text.rstrip()}\n{link}'
            data = self._call('POST', f"/{reply_to['root']}/comments", {'message': text})
            return {'id': data['id'], 'url': None}
        page = self.need('page')
        if video:
            params = {'description': text}
            files = None
            if video.startswith(('http://', 'https://')):
                params['file_url'] = video
            else:
                files = {'source': self.read_file(video)}
            data = self._call('POST', f'/{page}/videos', params, files=files)
        elif images:
            params = {'message': text}
            for index, (path, alt) in enumerate(images):
                photo = {'published': 'false', 'alt_text_custom': alt or ''}
                files = None
                if path.startswith(('http://', 'https://')):
                    photo['url'] = path
                else:
                    files = {'source': self.read_file(path)}
                media = self._call('POST', f'/{page}/photos', photo, files=files)
                params[f'attached_media[{index}]'] = json.dumps({'media_fbid': media['id']})
            data = self._call('POST', f'/{page}/feed', params)
        else:
            params = {'message': text}
            if link:
                params['link'] = link
            data = self._call('POST', f'/{page}/feed', params)
        return {'id': data['id'], 'url': f"https://www.facebook.com/{data['id']}"}


class ThreadsClient(GraphClient):
    """Threads API. Looking up other accounts needs the
    ``threads_profile_discovery`` permission (public accounts with 100+ followers).
    Media must be public urls.
    """

    platform = 'threads'
    api = 'https://graph.threads.net/v1.0'
    max_length = 500
    post_pattern = (r'^https?://(?:www\.)?threads\.(?:net|com)/@(?P<account>[\w.]+)'
        r'/post/(?P<id>[\w\-]+)')
    profile_pattern = r'^https?://(?:www\.)?threads\.(?:net|com)/@?(?P<account>[\w.]+)/?(?:\?.*)?$'
    post_fields = 'id,text,timestamp,permalink,username,shortcode'
    wait_step = 3

    def post_url(self, account, post_id):
        return f'https://www.threads.net/@{account}/post/{post_id}'

    def get_profile(self, account):
        user = self._call('GET', '/profile_lookup', {'username': account})
        return {
            'id': user.get('username') or account, 'handle': user.get('username') or account,
            'display_name': user.get('name'), 'description': user.get('biography'),
            'created_at': None, 'followers_count': user.get('follower_count'),
            'follows_count': None, 'posts_count': None,
        }

    def _post(self, post):
        return {'id': post['id'], 'text': post.get('text', ''), 'created_at': post.get('timestamp'),
            'url': post.get('permalink'), 'is_reply': False, 'shortcode': post.get('shortcode')}

    def iter_posts(self, account, include_replies=True, limit=None):
        params = {'username': account, 'fields': self.post_fields}
        for post in self._pages('/profile_posts', params, limit):
            yield self._post(post)

    def get_post(self, url):
        """The API has no lookup by url : search the recent posts of the account"""
        account, shortcode = self.parse_post_url(url)
        for post in self.iter_posts(account, limit=200):
            if post['shortcode'] == shortcode:
                return dict(post, author=account, account=account, url=url)
        raise SocialAPIError('threads : post %s not found in the recent posts' % shortcode, 404)

    def _container(self, params):
        container = self._call('POST', '/me/threads', params)['id']
        if params['media_type'] != 'TEXT':
            for _ in range(60):
                state = self._call('GET', f'/{container}', {'fields': 'status,error_message'})
                if state.get('status') == 'FINISHED':
                    break
                if state.get('status') in ('ERROR', 'EXPIRED'):
                    raise SocialAPIError('threads : %s' % state.get('error_message', 'media refused'))
                time.sleep(self.wait_step)
            else:
                raise SocialAPIError('threads : media processing too long')
        return container

    @staticmethod
    def _url(path):
        if not path.startswith(('http://', 'https://')):
            raise SocialAPIError('threads : media must be public http(s) urls, not %s'
                % os.path.basename(path))
        return path

    def publish(self, text, reply_to=None, images=None, video=None, link=None, html=None):
        params = {'text': text}
        if reply_to:
            params['reply_to_id'] = reply_to['id']
        if video:
            params.update(media_type='VIDEO', video_url=self._url(video))
        elif images and len(images) > 1:
            children = [self._container({'media_type': 'IMAGE', 'image_url': self._url(path),
                'is_carousel_item': 'true', 'alt_text': alt or ''}) for path, alt in images[:20]]
            params.update(media_type='CAROUSEL', children=','.join(children))
        elif images:
            params.update(media_type='IMAGE', image_url=self._url(images[0][0]),
                alt_text=images[0][1] or '')
        else:
            params['media_type'] = 'TEXT'
            if link:
                params['link_attachment'] = link
        container = self._container(params)
        data = self._call('POST', '/me/threads_publish', {'creation_id': container})
        return {'id': data['id'], 'url': None}


class _ChannelParser(HTMLParser):
    """Parse the public web preview of a channel (https://t.me/s/<channel>)"""

    void = frozenset({'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link',
        'meta', 'source', 'track', 'wbr'})
    fields = {
        'tgme_widget_message_text': 'text',
        'js-message_reply_text': 'reply_text',
        'tgme_channel_info_header_title': 'title',
        'tgme_channel_info_description': 'description',
        'counter_value': 'counter_value',
        'counter_type': 'counter_type',
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.profile = {}
        self.posts = []
        self.post = None
        self.field = None
        self.depth = 0
        self.buffer = []
        self.counter = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get('class') or '').split()
        if tag == 'br':
            if self.field:
                self.buffer.append('\n')
            return
        if 'data-post' in attrs:
            self.post = {'id': attrs['data-post'].rsplit('/', 1)[-1], 'text': '',
                'created_at': None, 'is_reply': False, 'reply_cid': None, 'reply_text': None}
            self.posts.append(self.post)
        if self.post is not None and 'tgme_widget_message_reply' in classes:
            self.post['is_reply'] = True
            self.post['reply_cid'] = (attrs.get('href') or '').rsplit('/', 1)[-1] or None
        if tag == 'time' and self.post is not None and 'time' in classes and attrs.get('datetime'):
            self.post['created_at'] = attrs['datetime']
        if self.field:
            if tag not in self.void:
                self.depth += 1
            return
        # the quoted text of a reply also has the message text class
        if 'js-message_reply_text' in classes:
            self.field = 'reply_text'
        else:
            self.field = next((self.fields[c] for c in classes if c in self.fields), None)
        if self.field:
            self.depth = 1
            self.buffer = []

    def handle_endtag(self, tag):
        if not self.field or tag in self.void:
            return
        self.depth -= 1
        if self.depth:
            return
        value = ''.join(self.buffer).strip()
        if self.field in ('text', 'reply_text'):
            if self.post is not None:
                self.post[self.field] = value
        elif self.field == 'counter_value':
            self.counter = value
        elif self.field == 'counter_type':
            self.profile[value] = self.counter
        else:
            self.profile[self.field] = value
        self.field = None

    def handle_data(self, data):
        if self.field:
            self.buffer.append(data)


class TelegramClient(SocialClient):
    """Public Telegram channels.

    Reading uses the public web preview (no account) : groups, private channels
    and channels with the preview disabled can't be read. Publishing uses a bot
    which must be an administrator of the channel.
    """

    platform = 'telegram'
    max_length = 4096
    caption_length = 1024
    post_pattern = r'^https?://(?:t\.me|telegram\.me)/(?:s/)?(?P<account>\w+)/(?P<id>\d+)'
    profile_pattern = r'^https?://(?:t\.me|telegram\.me)/(?:s/)?(?P<account>\w+)/?(?:\?.*)?$'
    web = 'https://t.me'
    api = 'https://api.telegram.org'

    def post_url(self, account, post_id):
        return f'{self.web}/{account}/{post_id}'

    def _page(self, account, before=None):
        params = {'before': before} if before else {}
        html = self.request('GET', f'{self.web}/s/{account}', raw=True, params=params)
        parser = _ChannelParser()
        parser.feed(html)
        parser.close()
        return parser

    def get_profile(self, account):
        page = self._page(account)
        info = page.profile
        if 'title' not in info:
            raise SocialAPIError('telegram : %s is not a public channel with a web preview' % account, 404)
        followers = _count(info.get('subscribers', info.get('subscriber')))
        return {
            'id': account, 'handle': account, 'display_name': info.get('title'),
            'description': info.get('description'), 'created_at': None,
            'followers_count': followers, 'follows_count': None, 'posts_count': None,
        }

    def iter_posts(self, account, include_replies=True, limit=None):
        before, count = None, 0
        while limit is None or count < limit:
            page = self._page(account, before=before)
            posts = [p for p in page.posts if p['id'].isdigit()]
            if not posts:
                return
            for post in sorted(posts, key=lambda p: int(p['id']), reverse=True):
                if post['is_reply'] and not include_replies:
                    continue
                yield dict(post, url=self.post_url(account, post['id']))
                count += 1
                if limit is not None and count >= limit:
                    return
            oldest = min(int(p['id']) for p in posts)
            if oldest <= 1 or (before is not None and oldest >= before):
                return
            before = oldest

    def get_post(self, url):
        account, post_id = self.parse_post_url(url)
        page = self._page(account, before=int(post_id) + 1)
        for post in page.posts:
            if post['id'] == post_id:
                return dict(post, author=page.profile.get('title') or account,
                    account=account, url=url)
        raise SocialAPIError('telegram : post %s not found' % post_id, 404)

    def _bot(self, method, **kwargs):
        token = self.need('bot_token')
        data = self.request('POST', f'{self.api}/bot{token}/{method}', **kwargs)
        return data['result']

    def publish(self, text, reply_to=None, images=None, video=None, link=None, html=None):
        chat = '@' + self.need('channel').lstrip('@')
        body = html or text
        params = {'chat_id': chat, 'parse_mode': 'HTML'} if html else {'chat_id': chat}
        if reply_to:
            params['reply_parameters'] = json.dumps({'message_id': int(reply_to['id'])})
        if (images or video) and len(text) > self.caption_length:
            raise SocialAPIError('telegram : a caption is limited to %s characters' % self.caption_length)
        if video or (images and len(images) == 1):
            method, field, path = (('sendVideo', 'video', video) if video
                else ('sendPhoto', 'photo', images[0][0]))
            params['caption'] = body
            files = None
            if path.startswith(('http://', 'https://')):
                params[field] = path
            else:
                files = {field: self.read_file(path)}
            data = self._bot(method, data=params, files=files)
        elif images:
            media, files = [], {}
            for index, (path, _) in enumerate(images[:10]):
                item = {'type': 'photo', 'media': path}
                if not path.startswith(('http://', 'https://')):
                    item['media'] = f'attach://file{index}'
                    files[f'file{index}'] = self.read_file(path)
                if index == 0:
                    item['caption'] = body
                    if html:
                        item['parse_mode'] = 'HTML'
                media.append(item)
            params.pop('parse_mode', None)
            params['media'] = json.dumps(media)
            data = self._bot('sendMediaGroup', data=params, files=files or None)[0]
        else:
            params['text'] = body
            data = self._bot('sendMessage', data=params)
        post_id = str(data['message_id'])
        return {'id': post_id, 'url': self.post_url(chat.lstrip('@'), post_id)}


CLIENTS = {cls.platform: cls for cls in (XClient, FacebookClient, ThreadsClient, TelegramClient)}

#: configuration keys of each network : name -> default value
CONFIG = {
    'x': {'bearer_token': None, 'api_key': None, 'api_secret': None,
        'access_token': None, 'access_secret': None,
        # X bills every returned post and user : keep it low
        'max_posts': 100, 'max_followers': 0},
    'facebook': {'token': None, 'page': None, 'api_version': 'v26.0', 'max_posts': 200},
    'threads': {'token': None, 'max_posts': 200},
    'telegram': {'bot_token': None, 'channel': None, 'max_posts': 200},
}


def match_post(url):
    """The platform of a post url, or ``None``"""
    for platform, client in CLIENTS.items():
        if client.parse_post_url(url) is not None:
            return platform
    return None


def client_from_config(platform, config, session=None):
    """A client configured with the ``osint_<platform>_*`` values of a sphinx config"""
    values = {key: getattr(config, f'osint_{platform}_{key}', default)
        for key, default in CONFIG[platform].items()}
    return CLIENTS[platform](values, session=session)
