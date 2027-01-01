# -*- encoding: utf-8 -*-
"""Bibliothèques du plugin bsky simulées : atproto, nltk, transformers...

``FakeBluesky`` tient les données du réseau (profils, fils, abonnés) et garde
ce qui a été publié.
"""
from types import SimpleNamespace as NS


class Page(NS):
    """Page de résultats : ``cursor`` peut être remis à None par l'appelant."""


def profile(handle='bob.example', **values):
    data = dict(did=f'did:plc:{handle}', handle=handle, display_name='Bob',
        description='Bio', created_at='2024-01-01T00:00:00Z',
        indexed_at='2024-01-02T00:00:00Z', followers_count=2, follows_count=1,
        posts_count=2)
    data.update(values)
    return NS(**data)


def account(name, created_at='2024-01-01T10:00:00Z'):
    return NS(did=f'did:plc:{name}', handle=f'{name}.example', display_name=name,
        created_at=created_at, indexed_at=created_at)


def feed(cid, text, created_at='2024-03-04T12:00:00Z', reply=None):
    record = NS(created_at=created_at, text=text)
    return NS(post=NS(cid=cid, record=record), reply=reply)


def reply_to(name, text='parent', root='full'):
    """Contexte de réponse : ``root`` vaut 'full', 'no_author', 'no_cid' ou 'blocked'."""
    record = NS(created_at='2024-03-04T11:00:00Z', text=text)
    parent = NS(author=NS(did=f'did:plc:{name}'), cid='parent', record=record)
    if root == 'parent_without_cid':
        return NS(parent=NS(author=parent.author), root=NS())
    author = NS(did='did:plc:root')
    roots = {'full': NS(author=author, cid='root', record=record),
        'no_author': NS(cid='root'), 'no_cid': NS(author=author), 'blocked': NS()}
    return NS(parent=parent, root=roots[root])


class TextBuilder:

    def __init__(self):
        self.parts = []

    def text(self, value):
        self.parts.append(('text', value))

    def link(self, value, url):
        self.parts.append(('link', value, url))

    def tag(self, value, tag):
        self.parts.append(('tag', '#' + value, tag))

    def mention(self, value, did):
        self.parts.append(('mention', value, did))

    def build_text(self):
        return ''.join(part[1] for part in self.parts)


class Model(NS):
    pass


class FakeBluesky:

    def __init__(self):
        #: nom ou did -> profil
        self.profiles = {}
        #: nom de la liste -> pages successives
        self.pages = {'feed': [[]], 'followers': [[]], 'follows': [[]]}
        self.thread = None
        self.logins = []
        self.posted = []
        self.blobs = []
        self.fail = None

    # -- module atproto ---------------------------------------------------
    def atproto(self):
        def model(**kwargs):
            return Model(**kwargs)
        models = NS(
            AppBskyEmbedExternal=NS(External=model, Main=model),
            AppBskyEmbedImages=NS(Image=model, Main=model),
            AppBskyEmbedDefs=NS(AspectRatio=model),
            AppBskyFeedPost=NS(ReplyRef=model),
            create_strong_ref=lambda data: NS(cid=data.cid, uri=data.uri))
        return NS(Client=lambda: FakeClient(self), models=models,
            client_utils=NS(TextBuilder=TextBuilder))


class FakeClient:

    def __init__(self, network):
        self.network = network

    def login(self, user, apikey):
        self.network.logins.append((user, apikey))

    def get_profile(self, handle):
        return self.network.profiles.get(handle, profile(str(handle)))

    def _page(self, kind, attribute, cursor):
        pages = self.network.pages[kind]
        index = cursor or 0
        following = index + 1 if index + 1 < len(pages) else None
        return Page(**{attribute: pages[index]}, cursor=following)

    def get_author_feed(self, handle, cursor=None, limit=None, filter=None):
        return self._page('feed', 'feed', cursor)

    def get_followers(self, handle, cursor=None):
        return self._page('followers', 'followers', cursor)

    def get_follows(self, handle, cursor=None):
        return self._page('follows', 'follows', cursor)

    def get_actor_likes(self, handle, cursor=None):
        return NS(handle=handle, cursor=cursor)

    def get_post_thread(self, uri):
        return NS(thread=self.network.thread, uri=uri)

    def upload_blob(self, data):
        self.network.blobs.append(data)
        return NS(blob=f'blob{len(self.network.blobs)}')

    def _send(self, kind, **kwargs):
        if self.network.fail:
            raise self.network.fail
        self.network.posted.append((kind, kwargs))
        number = len(self.network.posted)
        return NS(cid=f'cid{number}', uri=f'at://{number}')

    def post(self, **kwargs):
        return self._send('post', **kwargs)

    def send_video(self, **kwargs):
        return self._send('video', **kwargs)


# -- analyse ------------------------------------------------------------------

class Analyzer:
    """Humeur : positive avec « great », négative avec « awful »."""

    def polarity_scores(self, text):
        compound = 0.8 if 'great' in text else -0.8 if 'awful' in text else 0.0
        return {'compound': compound}


class Profanity:

    def load_censor_words(self):
        pass

    def contains_profanity(self, text):
        return 'f*ck' in text


class SpellChecker:

    def __init__(self, language):
        self.language = language

    def unknown(self, words):
        return {word for word in words if word.startswith('zz')}


class LangDetectException(Exception):
    pass


class Chunk:

    def __init__(self, label, words):
        self._label = label
        self.words = words

    def label(self):
        return self._label

    def leaves(self):
        return [(word, 'NNP') for word in self.words]


def classifier(text, top_k='unset', **kwargs):
    """Comme ``transformers.pipeline`` : toujours une liste."""
    if 'crash' in text:
        raise RuntimeError('model')
    if top_k is None:
        toxic = 0.9 if 'awful' in text else 0.1
        return [{'label': 'toxic', 'score': toxic}]
    return [{'label': 'Fake', 'score': 0.7}]


def nltk_modules():
    nltk = NS(download=lambda *a, **k: True, pos_tag=lambda tokens: tokens,
        ne_chunk=lambda tokens: [Chunk('PERSON', [t]) if t[:1].isupper() else t
            for t in tokens])
    stop = {'english': ['the', 'and', 'this'], 'french': ['les', 'des']}
    return {
        '_imp_nltk': nltk,
        '_imp_nltk_tokenize': NS(word_tokenize=str.split),
        '_imp_nltk_sentiment': NS(SentimentIntensityAnalyzer=Analyzer),
        '_imp_nltk_corpus': NS(stopwords=NS(words=lambda lang: stop[lang])),
    }
