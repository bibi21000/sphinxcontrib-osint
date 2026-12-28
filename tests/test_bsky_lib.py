# -*- encoding: utf-8 -*-
"""Bibliothèque bsky : collecte, analyses et publication, sans réseau."""
import json
import logging
import warnings
from io import BytesIO
from types import SimpleNamespace as NS

import pytest

from bsky_fakes import account, feed, profile, reply_to

DID = 'did:plc:bob'


@pytest.fixture
def lib(offline_bsky):
    from sphinxcontrib.osint.plugins import bskylib
    return bskylib


@pytest.fixture
def network(offline_bsky):
    return offline_bsky


@pytest.fixture
def dirs(tmp_path):
    for name in ('bsky_store', 'bsky_cache'):
        (tmp_path / name).mkdir(exist_ok=True)
    return {'osint_bsky_store': str(tmp_path / 'bsky_store'),
        'osint_bsky_cache': str(tmp_path / 'bsky_cache')}


def account_file(dirs, store='osint_bsky_cache', name='profile_bob'):
    from pathlib import Path
    return Path(dirs[store]) / f'{name}.json'


def write(dirs, store='osint_bsky_cache', name='profile_bob', **data):
    content = {'profile': {}, 'feeds': {}, 'follows': {}, 'followers': {}, 'diff': {}}
    content.update(data)
    account_file(dirs, store, name).write_text(json.dumps(content), 'utf-8')


def read(dirs):
    return json.loads(account_file(dirs).read_text('utf-8'))


# -- client et identifiants -----------------------------------------------

@pytest.mark.parametrize('value', ['bob', 'plc:bob', DID])
def test_normalize_did(lib, value):
    assert lib.BSkyInterface.normalize_did(value) == DID
    assert lib.BSkyInterface.normalize_did(None) is None


def test_urls(lib):
    base = 'https://bsky.app/profile/bob.example'
    assert lib.BSkyInterface.post2atp(f'{base}/post/abc') == ('bob.example', 'abc')
    assert lib.BSkyInterface.post2atp(base) == (None, None)
    assert lib.BSkyInterface.profile2atp(base) == 'bob.example'
    assert lib.BSkyInterface.profile2atp(f'{base}/post/abc') is None


def test_client_is_reused_per_user(lib, network):
    cls = lib.OSIntBSkyProfile
    first = cls.get_bsky_client(user='a', apikey='k')
    assert cls.get_bsky_client(user='a', apikey='k') is first
    assert cls.get_bsky_client(user='b', apikey='k') is not first
    assert network.logins == [('a', 'k'), ('b', 'k')]


def test_tools_are_created_once(lib):
    cls = lib.OSIntBSkyProfile
    for getter in (cls.get_language_tool, cls.get_shortener,
            cls.get_sentiment_analyzer, cls.get_profanity_filter):
        assert getter() is getter()
    assert cls.get_toxicity_classifier('m') is cls.get_toxicity_classifier('m')


def test_json_encoder(lib):
    assert json.dumps([object], cls=lib.OSIntBSkyProfile.JSONEncoder) == \
        '["<class \'object\'>"]'


def test_actor_calls(lib, network):
    cls = lib.OSIntBSkyProfile
    cls.handle = 'me'
    try:
        assert cls.get_likes(user='u', apikey='k').handle == 'me'
        assert cls.get_likes(user='u', apikey='k', did=DID).handle == DID
        for name in ('get_feeds', 'get_followers', 'get_follows'):
            assert getattr(cls, name)(user='u', apikey='k').cursor is None
        assert cls.get_profile(user='u', apikey='k').handle == 'me'
    finally:
        del cls.handle
    client = cls.get_bsky_client(user='u', apikey='k')
    url = 'https://bsky.app/profile/bob.example'
    assert cls.get_profile(client=client, url=url).handle == 'bob.example'
    assert cls.get_profile(client=client, did=DID).handle == DID


def thread(text, author=DID, replies=None):
    record = NS(text=text, created_at='d', langs=['fr'], tags=None)
    return NS(post=NS(author=NS(display_name='Bob', did=author), record=record,
        uri='at://x'), replies=replies)


def test_thread_follows_the_author(lib, network):
    network.thread = thread('un', replies=[thread('autre', author='x'),
        thread('deux', replies=[])])
    url = 'https://bsky.app/profile/bob.example/post/abc'
    found = lib.OSIntBSkyPost.get_thread(url, user='u', apikey='k')
    result = lib.OSIntBSkyPost.follow_thread(found)
    assert result['text'] == 'un\ndeux'
    assert result['did'] == DID


# -- fichiers des comptes --------------------------------------------------

def test_load_prefers_store(lib, dirs, caplog):
    write(dirs, profile={'handle': 'cache'})
    write(dirs, 'osint_bsky_store', profile={'handle': 'store'})
    path, data = lib.OSIntBSkyProfile.load_json(did=DID, **dirs)
    assert data['profile']['handle'] == 'store' and 'bsky_store' in path
    assert 'both cache and store' in caplog.text
    lib.OSIntBSkyProfile.dump_json(data, did=DID, **dirs)
    assert read(dirs)['profile']['handle'] == 'cache'


def test_dump_to_cache(lib, dirs):
    lib.OSIntBSkyProfile.dump_json({'a': 1}, did=DID, **dirs)
    assert read(dirs) == {'a': 1}


def test_update(lib, network, dirs):
    network.profiles[DID] = profile()
    network.pages['followers'] = [[account('a')], [account('b')]]
    network.pages['follows'] = [[account('c')], [account('d')]]
    network.pages['feed'] = [
        [feed('1', 'post'), feed('2', 'r', reply=reply_to('a'))],
        [feed(str(n), 'r', reply=reply_to('a', root=root)) for n, root in
            enumerate(['no_author', 'no_cid', 'blocked', 'parent_without_cid'], 3)]]
    args = dict(did=DID, user='u', apikey='k', **dirs)
    assert lib.OSIntBSkyProfile.update(**args) == {}
    data = read(dirs)
    assert set(data['followers']) == {'did:plc:a', 'did:plc:b'}
    assert set(data['follows']) == {'did:plc:c', 'did:plc:d'}
    feeds = data['feeds']
    assert (feeds['1']['is_reply'], feeds['2']['is_reply']) == (False, True)
    assert feeds['2']['root_cid'] == 'root'
    assert feeds['3']['root_did'] is None
    assert feeds['4']['root_did'] == 'did:plc:root'
    assert feeds['5']['root_did'] is None
    assert feeds['6']['reply_cid'] is None

    network.profiles[DID] = profile(handle='new.example', display_name='New',
        description='new', followers_count=3, follows_count=2, posts_count=3)
    network.pages['followers'] = [[account('e'), account('a')], [account('z')]]
    network.pages['follows'] = [[account('f'), account('c')], [account('z')]]
    network.pages['feed'] = [[feed('7', 'new'), feed('1', 'post')], [feed('8', 'no')]]
    diff = lib.OSIntBSkyProfile.update(**args)
    assert diff == {'handle': 'bob.example', 'display_name': 'Bob',
        'description': 'Bio', 'followers_count': 2, 'follows_count': 1, 'posts_count': 2}
    data = read(dirs)
    assert 'did:plc:e' in data['followers'] and 'did:plc:z' not in data['followers']
    assert 'did:plc:f' in data['follows'] and '7' in data['feeds']
    assert '8' not in data['feeds']


def test_update_reports_missing_collections(lib, network, dirs):
    network.profiles[DID] = profile()
    diff = lib.OSIntBSkyProfile.update(did=DID, user='u', apikey='k', **dirs)
    assert diff == {'posts_count': 2, 'followers': 2, 'follows': 1}


def test_update_without_answers(lib, network, dirs, monkeypatch):
    network.profiles[DID] = profile(followers_count=0, follows_count=0, posts_count=0)
    for name in ('get_followers', 'get_follows', 'get_feeds'):
        monkeypatch.setattr(lib.OSIntBSkyProfile, name, lambda **kwargs: None)
    assert lib.OSIntBSkyProfile.update(did=DID, user='u', apikey='k', **dirs) == {}


# -- analyses ---------------------------------------------------------------

POSTS = {
    'a': {'text': 'This is a great day with Alice #Osint @Bob.example zzfaux merde',
        'created_at': '2024-03-04T12:00:00Z', 'reply_created_at': '2024-03-04T11:00:00Z'},
    'b': {'text': 'awful f*ck', 'is_reply': True, 'created_at': 'never'},
    'c': {'text': 'crash', 'reply_did': 'x'},
    'd': {'text': None},
}


def analyse(lib, dirs, **kwargs):
    return lib.OSIntBSkyProfile.analyse(did=DID, osint_text_translate='fr', **dirs, **kwargs)


def account_report(lib, dirs, **kwargs):
    return lib.OSIntBSkyProfile.analyse_account(did=DID, osint_bsky_swearwords=['day'],
        top_words=5, osint_bsky_toxicity_model='m', osint_bsky_toxicity_threshold=0.5,
        osint_bsky_suspicious_cluster_size=5, osint_bsky_suspicious_cluster_ratio=0.02,
        **dirs, **kwargs)


def test_analyse(lib, dirs):
    write(dirs, feeds=POSTS)
    summary = analyse(lib, dirs)
    assert summary['posts_analysed'] == 4
    assert summary['ai_generated']['posts_too_short'] == 2
    assert summary['spelling'] == {'posts_with_errors': 1, 'total_errors': 1}
    assert summary['response_time'] == {'posts_with_reply_timing': 1,
        'average_seconds': 3600.0}
    assert read(dirs)['feeds']['a']['spell'] == ['zzfaux']


def test_analyse_language_error_is_logged(lib, dirs, monkeypatch, caplog):
    from bsky_fakes import LangDetectException

    def broken(self, words):
        raise LangDetectException
    monkeypatch.setattr('bsky_fakes.SpellChecker.unknown', broken)
    write(dirs, feeds={'a': {'text': 'x'}})
    analyse(lib, dirs)
    assert 'Problem spelling' in caplog.text


def test_account_analysis(lib, dirs):
    write(dirs, feeds=dict(POSTS, e={'text': 'x', 'ai_result': {'label': 'Fake',
        'score': 0.5}}))
    report = account_report(lib, dirs)
    assert report['posts_analysed'] == 4
    assert report['by_kind']['post']['count'] == 2
    assert report['by_kind']['reply']['count'] == 2
    assert report['by_kind']['post']['mood']['label'] == 'positive'
    assert report['insults']['words'] == {'day': 1, 'merde': 1}
    assert report['insults']['posts_with_insults'] == 2
    assert report['top_hashtags'] == [('osint', 1)]
    assert report['top_mentions'] == [('bob.example', 1)]
    assert {'type': 'PERSON', 'text': 'Alice', 'count': 1} in report['top_entities']
    assert report['toxicity']['posts_flagged'] == 1
    assert report['ai_generated']['average_score'] == 0.5
    assert report['rhythm']['by_weekday']['Monday'] == 1
    assert report['network']['note']
    assert read(dirs)['account_analysis']['did'] == DID


@pytest.mark.parametrize('text, label', [('awful', 'negative'), ('plain', 'neutral'),
    ('great', 'positive')])
def test_account_mood(lib, dirs, text, label):
    write(dirs, feeds={'a': {'text': text}})
    report = account_report(lib, dirs, include_toxicity=False, include_rhythm=False,
        include_entities=False, include_network=False)
    assert report['mood']['label'] == label
    assert report['toxicity'] is report['rhythm'] is report['network'] is None


def test_account_analysis_of_unknown_account(lib, dirs, caplog):
    report = account_report(lib, dirs)
    assert report['posts_analysed'] == 0 and 'No feeds found' in caplog.text


def test_account_analysis_survives_tool_failures(lib, dirs, monkeypatch, caplog):
    def broken(*args):
        raise RuntimeError
    monkeypatch.setattr(lib.OSIntBSkyProfile, 'extract_entities', broken)
    monkeypatch.setattr(lib.OSIntBSkyProfile._imp_nltk_corpus.stopwords, 'words', broken)
    write(dirs, feeds={'a': {'text': 'crash'}},
        followers={'x': {'created_at': 'never'}, 'y': {}})
    account_report(lib, dirs, quest=NS(bskyprofiles=None))
    for message in ('Toxicity classification failed', 'Entity extraction failed',
            'Nltk stopwords', "Can't parse follower", 'common_network computation failed'):
        assert message in caplog.text


def test_account_network(lib, dirs):
    followers = {f'f{n}': {'created_at': '2024-01-01T00:00:00Z'} for n in range(5)}
    write(dirs, feeds={'a': {'text': 'x'}}, followers=followers, follows={'z': {}},
        profile={'followers_count': 5, 'follows_count': 1},
        diff={'10': {'followers_count': 2}, '20': {'follows_count': 4}})
    write(dirs, name='profile_other', followers={'f1': {}}, follows={'z': {}})
    write(dirs, name='profile_alone')
    quest = NS(bskyprofiles={name: NS(name=f'did:plc:{name}')
        for name in ('bob', 'other', 'alone')})
    network = account_report(lib, dirs, quest=quest)['network']
    assert network['ratio'] == 5.0
    assert network['ratio_history'][-1]['ratio'] == 5.0
    assert network['suspicious_creation_clusters'][0]['accounts_created'] == 5
    assert network['common_network'] == [{'did': 'did:plc:other', 'name': 'other',
        'common_followers': ['f1'], 'common_followers_count': 1,
        'common_follows': ['z'], 'common_follows_count': 1}]


def test_common_network_needs_a_quest(lib):
    with pytest.raises(RuntimeError):
        lib.OSIntBSkyProfile.common_network(None, did=DID)


def test_common_network_skips_unreadable_account(lib, dirs, caplog):
    write(dirs)
    account_file(dirs, name='profile_bad').write_text('x', 'utf-8')
    quest = NS(bskyprofiles={'bad': NS(name='did:plc:bad')})
    assert lib.OSIntBSkyProfile.common_network(quest, did=DID, **dirs) == []
    assert "Can't load" in caplog.text


def test_word_frequency(lib, dirs, monkeypatch, caplog):
    write(dirs, feeds={'a': {'text': 'the Paris paris de'}, 'b': {}})
    assert lib.OSIntBSkyProfile.word_frequency(did=DID, **dirs) == [('paris', 2)]

    def broken(lang):
        raise LookupError
    monkeypatch.setattr(lib.OSIntBSkyProfile._imp_nltk_corpus.stopwords, 'words', broken)
    assert ('the', 1) in lib.OSIntBSkyProfile.word_frequency(did=DID, **dirs)
    assert 'Nltk stopwords' in caplog.text


# -- histoires ---------------------------------------------------------------

@pytest.fixture
def quest(tmp_path):
    for name in ('bsky_store', 'bsky_cache', 'local_store'):
        (tmp_path / name).mkdir(exist_ok=True)
    config = NS(osint_bsky_store='bsky_store', osint_bsky_cache='bsky_cache',
        osint_local_store='local_store')
    env = NS(srcdir=str(tmp_path), config=config, app=NS(outdir=str(tmp_path / 'build')))
    return NS(sphinx_env=env, bskystories={}, sources={}, timelines={}, cartos={},
        default_country=None)


def story(lib, quest, name='s1', content=('Bonjour le monde',), **kwargs):
    item = lib.OSIntBSkyStory(name, quest=quest, content=list(content), **kwargs)
    quest.bskystories[item.name] = item
    return item


class Web:
    """``httpx`` et ``requests`` simulés."""

    class RequestError(Exception):
        request = NS(url='u')

    def __init__(self, text='', content=b'', status=200, error=None):
        self.text, self.content, self.status, self.error = text, content, status, error
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        if self.error:
            raise self.error
        return NS(text=self.text, content=self.content,
            raise_for_status=self.check)

    def check(self):
        if self.status >= 400:
            raise RuntimeError(self.status)

    def head(self, url, **kwargs):
        if self.status >= 400:
            raise RuntimeError(self.status)
        return NS(status_code=200)


@pytest.fixture
def web(lib, replace_lazy):
    def _web(**kwargs):
        fake = Web(**kwargs)
        replace_lazy(lib.OSIntBSkyStory, '_imp_httpx', fake)
        replace_lazy(lib.OSIntBSkyStory, '_imp_requests', fake)
        return fake
    return _web


PAGE = ('<meta property="og:image" content="http://img/x.png">'
    '<meta property="og:title" content="A &amp; B">'
    '<meta property="og:description" content="C &amp; D">')


def png():
    from PIL import Image
    buffer = BytesIO()
    Image.new('RGB', (2, 2)).save(buffer, 'PNG')
    return buffer.getvalue()


def test_og_data_is_fetched_once(lib, quest, web):
    fake = web(text=PAGE, content=png())
    item = story(lib, quest)
    expected = (png(), 'A & B', 'C & D')
    assert item.get_og_data('http://x') == expected
    assert item.get_og_data('http://x') == expected
    assert fake.calls == ['http://x', 'http://img/x.png']


@pytest.mark.parametrize('page, content, status, message', [
    (PAGE, b'bad', 200, 'Bad JPG'),
    ('', b'', 200, 'Bad img URL'),
])
def test_og_data_without_image(lib, quest, web, page, content, status, message):
    web(text=page, content=content, status=status)
    with pytest.warns(UserWarning, match=message):
        assert story(lib, quest).get_og_data('http://x', dryrun=True)[0] is None


def test_og_http_errors(lib, quest, web):
    item = story(lib, quest)
    web(status=500)
    assert item.get_og_tags('http://x') == (None, None, None)
    assert item.check_url('http://x') is False
    web(error=Web.RequestError())
    with pytest.raises(Web.RequestError):
        item.get_og_tags('http://x')
    assert item._get_tag_content('<meta>') is None


@pytest.mark.parametrize('method, args', [('json_file', ('http://x',)),
    ('json_publish', ()), ('short_file', ())])
def test_store_file_wins(lib, quest, method, args):
    item = story(lib, quest)
    cached = getattr(item, method)(*args)
    assert 'bsky_cache' in cached
    stored = cached.replace('bsky_cache', 'bsky_store')
    open(stored, 'w').close()
    assert getattr(item, method)(*args) == stored


def test_short_url(lib, quest):
    item = story(lib, quest)
    first = item.short_url('http://long')
    assert first.startswith('https://is.gd/') and item.short_url('http://long') == first
    assert story(lib, quest, 's2', shortener=False).short_url('http://long') == 'http://long'


def test_short_stats(lib, quest, web):
    cell = '</td><td><b>{}</b></td></tr><tr><td>'
    page = ('>Visits since creation:' + cell.format(3) + 'Visits this week:'
        + cell.format(2) + 'Visits today:</td><td><b>1</b></td></tr></table>')
    web(content=page.encode())
    root = story(lib, quest)
    story(lib, quest, 's2', parent='s1')
    root.short_url('http://a')
    stats = root.short_stats()
    assert stats['http://a'] == ['3', '2', '1']
    assert stats['childs'][0]['name'] == 'bskystory.s2'
    web(content=b'')
    assert root.short_stats(tree=False)['http://a'] == [None, None, None]


def test_tree(lib, quest):
    root = story(lib, quest)
    story(lib, quest, 's2', parent='s1')
    story(lib, quest, 's3', parent='s2')
    tree = root.get_tree()
    assert tree['childs'][0]['childs'][0] == {'name': 'bskystory.s3', 'childs': [],
        'pager': 3}
    assert root.get_tree(pager=False)['childs'][0]['pager'] is None


def test_spelling(lib, quest, monkeypatch):
    item = story(lib, quest)
    match = NS(message='m', context='c', offset=1, error_length=2,
        replacements=list('abcdefg'), rule_id='r', category='k')
    monkeypatch.setattr(item, 'get_language_tool', lambda: NS(check=lambda text: [match]))
    error, = item.check_spelling('x')
    assert error['position'] == (1, 3) and len(error['suggestions']) == 5


CONTENT = ('Voir :osint:extsrc:`source.a` et :osint:exturl:`source.a`, ici',
    '`Site <http://site>`_ #osint @bob.example fin.', '', 'Suite', ', virgule')


@pytest.fixture
def external(lib, monkeypatch):
    monkeypatch.setattr(lib, 'get_external_src_data',
        lambda env, role: ('Article', 'http://article'))


def test_to_atproto(lib, quest, external, network):
    item = story(lib, quest, content=CONTENT, shortener=False)
    text, embed, video = item.to_atproto(user='u', apikey='k', pager=2)
    assert embed is None and video == {}
    built = text.build_text()
    assert built.startswith('Voir Article') and built.endswith('2/')
    assert ('mention', '@bob.example', 'did:plc:bob.example') in text.parts
    assert ('tag', '#osint', 'osint') in text.parts
    assert ('link', 'Site', 'http://site') in text.parts


def test_to_atproto_language_error(lib, quest, monkeypatch, capsys):
    item = story(lib, quest)

    def broken(text):
        raise RuntimeError('x')
    monkeypatch.setattr(item, 'detect_lang', broken)
    with pytest.raises(RuntimeError):
        item.to_atproto(user='u', apikey='k')
    assert 'Error translating' in capsys.readouterr().out


@pytest.mark.parametrize('page, content, title, thumb', [
    (PAGE, True, '[fr] A & B', 'blob1'),
    ('', False, '[fr] Article', None),
])
def test_embed_url(lib, quest, web, external, page, content, title, thumb):
    web(text=page, content=png() if content else b'')
    item = story(lib, quest, embed_url='source.a')
    _, embed, _ = item.to_atproto(env=quest.sphinx_env, user='u', apikey='k', pager=False)
    assert (embed.external.title, embed.external.thumb) == (title, thumb)
    assert embed.external.uri == 'http://article'


@pytest.mark.parametrize('kind', ['source', 'timeline', 'carto'])
def test_embed_image(lib, quest, tmp_path, network, kind):
    folder = tmp_path / ('local_store' if kind == 'source' else 'build/html/_images')
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'a.jpg').write_bytes(b'image')
    target = NS(local='a.jpg', filepath='a.jpg', sdescription='Legende')
    getattr(quest, f'{kind}s')[f'{kind}.a'] = target
    item = story(lib, quest, embed_image=f'{kind}.a')
    _, embed, _ = item.to_atproto(env=quest.sphinx_env, user='u', apikey='k', pager=False)
    assert embed.images[0].alt == '[fr] Legende'
    assert network.blobs == [b'image']


def test_embed_unknown_image(lib, quest):
    item = story(lib, quest, embed_image='other.a')
    with pytest.raises(ValueError, match='Unknown embed-image'):
        item.to_atproto(env=quest.sphinx_env, user='u', apikey='k')


def add_video(quest, tmp_path):
    (tmp_path / 'local_store' / 'v.mp4').write_bytes(b'video')
    quest.sources['source.v'] = NS(local='v.mp4', slabel='Film')


def test_publish(lib, quest, tmp_path, network):
    add_video(quest, tmp_path)
    root = story(lib, quest, pager=True)
    story(lib, quest, 's2', parent='s1', embed_video='source.v')
    tree = root.publish(env=quest.sphinx_env, user='u', apikey='k', dryrun=False)
    (first, a), (second, b) = network.posted
    assert (first, second) == ('post', 'video')
    assert a['reply_to'] is None
    assert b['reply_to'].root.cid == b['reply_to'].parent.cid == 'cid1'
    assert b['video'] == b'video' and b['video_alt'] == 'Film'
    assert a['text'].build_text().endswith('1/')
    assert tree['childs'][0]['root_cid'] == 'cid1'
    with open(root.json_publish()) as f:
        assert json.load(f)['root_uri'] == 'at://1'


def test_publish_as_reply(lib, quest, network):
    target = NS(root=NS(cid='r', uri='u'), parent=NS(cid='p', uri='u'))
    client = lib.OSIntBSkyStory.get_bsky_client(user='u', apikey='k')
    story(lib, quest).publish(reply_to=target, client=client, tree=False, dryrun=False)
    assert network.posted[0][1]['reply_to'].parent.cid == 'p'


def test_publish_failure_is_logged(lib, quest, network, caplog):
    network.fail = RuntimeError('refused')
    with pytest.raises(RuntimeError):
        story(lib, quest).publish(user='u', apikey='k', dryrun=False)
    assert 'Error posting' in caplog.text


def test_dry_run_reports_problems(lib, quest, network, monkeypatch):
    item = story(lib, quest, content=['mot ' * 100])
    monkeypatch.setattr(lib.OSIntBSkyStory, 'check_spelling', lambda self, text: ['x'])
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        tree = item.publish(user='u', apikey='k')
    messages = ' '.join(str(w.message) for w in caught)
    assert 'too long' in messages and 'Spelling warning' in messages
    assert tree['length'] == 400 and not network.posted


# -- Régressions --------------------------------------------------------------

def test_ai_results_are_counted(lib, dirs):
    write(dirs, feeds={'a': {'text': 'un texte assez long pour être classé, vraiment'}})
    assert analyse(lib, dirs)['ai_generated']['posts_scored'] == 1


def test_analyse_without_language(lib, dirs):
    write(dirs)
    lib.OSIntBSkyProfile.analyse(did=DID, **dirs)


def test_explicit_folders_are_honoured(lib, dirs, tmp_path):
    lib.OSIntBSkyProfile.load_json(did=DID, **dirs)
    path, _ = lib.OSIntBSkyProfile.load_json(did=DID, osint_bsky_store=str(tmp_path / 'x'),
        osint_bsky_cache=str(tmp_path / 'y'))
    assert path.startswith(str(tmp_path / 'y'))


def test_common_network_of_declared_profiles(lib, dirs, quest):
    write(dirs, followers={'f': {}})
    write(dirs, name='profile_other', followers={'f': {}})
    other = lib.OSIntBSkyProfile('did:plc:other', 'Autre', quest=quest)
    assert lib.OSIntBSkyProfile.common_network(NS(bskyprofiles={other.name: other}),
        did=DID, **dirs)


def test_thread_without_replies(lib):
    assert lib.OSIntBSkyPost.follow_thread(thread('seul'))['text'] == 'seul'


def test_stored_file_alone_is_not_an_error(lib, quest, caplog):
    item = story(lib, quest)
    open(item.short_file().replace('bsky_cache', 'bsky_store'), 'w').close()
    item.short_file()
    assert 'both cache and store' not in caplog.text


def test_og_failure_is_retried(lib, quest, web):
    item = story(lib, quest)
    web(status=500)
    item.get_og_data('http://x')
    web(text=PAGE, content=png())
    assert item.get_og_data('http://x')[1] == 'A & B'


def test_dry_run_uploads_nothing(lib, quest, tmp_path, network):
    (tmp_path / 'local_store' / 'a.jpg').write_bytes(b'image')
    quest.sources['source.a'] = NS(local='a.jpg', sdescription='x')
    story(lib, quest, embed_image='source.a').publish(env=quest.sphinx_env,
        user='u', apikey='k')
    assert not network.blobs


def test_partial_publication_is_recorded(lib, quest, network, monkeypatch):
    import os
    root = story(lib, quest)
    story(lib, quest, 's2', parent='s1')
    client = lib.OSIntBSkyStory.get_bsky_client(user='u', apikey='k')
    send = client.post

    def fail_on_second(**kwargs):
        if network.posted:
            raise RuntimeError('refused')
        return send(**kwargs)
    monkeypatch.setattr(client, 'post', fail_on_second)
    with pytest.raises(RuntimeError):
        root.publish(client=client, dryrun=False)
    assert os.path.isfile(root.json_publish())


def test_resume_does_not_post_twice(lib, quest, network, monkeypatch):
    root = story(lib, quest)
    story(lib, quest, 's2', parent='s1')
    client = lib.OSIntBSkyStory.get_bsky_client(user='u', apikey='k')
    send = client.post

    def fail_on_second(**kwargs):
        if network.posted:
            raise RuntimeError('refused')
        return send(**kwargs)
    monkeypatch.setattr(client, 'post', fail_on_second)
    with pytest.raises(RuntimeError):
        root.publish(client=client, dryrun=False)
    with open(root.json_publish()) as f:
        record = f.read()
    # un essai ne touche pas à la trace
    root.publish(client=client)
    with open(root.json_publish()) as f:
        assert f.read() == record

    monkeypatch.setattr(client, 'post', send)
    tree = root.publish(client=client, dryrun=False)
    assert len(network.posted) == 2
    reply = network.posted[1][1]['reply_to']
    assert (reply.root.cid, reply.parent.cid) == ('cid1', 'cid1')
    assert tree['complete'] is True
    # une publication terminée peut être refaite
    root.publish(client=client, dryrun=False)
    assert len(network.posted) == 4


def test_unreadable_publication_file(lib, quest, network, caplog):
    item = story(lib, quest)
    with open(item.json_publish(), 'w') as f:
        f.write('x')
    item.publish(user='u', apikey='k', dryrun=False)
    assert len(network.posted) == 1 and 'Unreadable' in caplog.text


def test_dry_run_creates_no_short_link(lib, quest, external):
    item = story(lib, quest, content=['`Site <http://site>`_'])
    text, _, _ = item.to_atproto(user='u', apikey='k', pager=False, dryrun=True)
    assert ('link', 'Site', 'http://site') in text.parts
    assert item.short_url('http://site').startswith('https://is.gd/')
    assert item.short_url('http://site', dryrun=True).startswith('https://is.gd/')


def test_stored_ai_lists_are_counted(lib, dirs):
    write(dirs, feeds={'a': {'text': 'x', 'ai_result': [{'label': 'Real', 'score': 1}]}})
    assert analyse(lib, dirs)['ai_generated']['posts_scored'] == 1
    assert account_report(lib, dirs, include_toxicity=False)['ai_generated']['posts_scored'] == 1


def test_common_network_uses_the_declared_did(lib, dirs, quest):
    write(dirs, followers={'f': {}})
    write(dirs, name='profile_xyz', followers={'f': {}})
    other = lib.OSIntBSkyProfile('wsj', 'Journal', quest=quest, did='plc:xyz')
    found = lib.OSIntBSkyProfile.common_network(NS(bskyprofiles={other.name: other}),
        did=DID, **dirs)
    assert [item['did'] for item in found] == ['did:plc:xyz']


def test_dry_run_keeps_the_publication_record(lib, quest, network):
    item = story(lib, quest)
    item.publish(user='u', apikey='k', dryrun=False)
    with open(item.json_publish()) as f:
        record = f.read()
    item.publish(user='u', apikey='k')
    with open(item.json_publish()) as f:
        assert f.read() == record
