"""
Tests de plugins/analyselib.py : les engines, OSIntAnalyse, les nœuds et
la directive. Les bibliothèques d'analyse sont simulées (cf. analyse_fakes).
"""
from __future__ import annotations

import json
import os
import subprocess
from types import SimpleNamespace

import analyse_fakes as fakes
import pytest
from docutils import nodes
from sphinx.util import texescape

from sphinxcontrib.osint.plugins import analyselib as lib


@pytest.fixture(autouse=True)
def engines():
    yield from fakes.isolate()


def report(tmp_path, data, name='a1'):
    (tmp_path / 'report').mkdir(exist_ok=True)
    (tmp_path / 'report' / f'{name}.json').write_text(json.dumps(data))


def processor(tmp_path, moods=None):
    config = SimpleNamespace(osint_analyse_report='report', osint_analyse_moods=moods,
        osint_analyse_mood_font='Emoji', osint_analyse_font='Sans')
    return SimpleNamespace(env=SimpleNamespace(srcdir=str(tmp_path), config=config,
        app=SimpleNamespace(outdir=str(tmp_path / 'out'))))


def analyse_node(**attrs):
    node = lib.analyse_node()
    node['osint_name'] = 'a1'
    for key, value in attrs.items():
        node[key.replace('_', '-')] = value
    return node


def domain(**stores):
    quest = SimpleNamespace(idents={}, orgs={}, countries={}, cities={})
    for name, labels in stores.items():
        setattr(quest, name, {k: SimpleNamespace(slabel=v) for k, v in labels.items()})
    return SimpleNamespace(quest=quest)


@pytest.fixture
def clouds(monkeypatch):
    """Capture les compteurs passés au nuage de mots, sans générer d'image."""
    calls = []

    def generate(self, processor, words_counts, *args, **kwargs):
        calls.append(words_counts)
        return os.path.join('_images', f'{len(calls)}.png')

    monkeypatch.setattr(lib.Engine, 'wordcloud_generate', generate)
    return calls


# --- Base -----------------------------------------------------------------

@pytest.mark.parametrize('given, expected', [
    (None, lib.ENGINES), ('', lib.ENGINES), (['mood'], ['mood']),
    ('mood,,words', ['mood', 'words']),
])
def test_split_engines(given, expected):
    assert lib.OSIntAnalyse.split_engines(given) == expected


def test_engine_defaults():
    engine = lib.Engine()
    assert engine.to_dict() == {}
    assert engine.analyse(None, 'text') == 'text'
    assert engine.node_process(None, None, 'doc', None, None) == []
    assert lib.Engine.init(None) is None
    assert engine.clean_text("L'été, OUI!") == 'l été  oui '


@pytest.mark.parametrize('badwords, expected', [
    (None, ['a', 'b']), ([], ['a', 'b']), (['a'], ['b'])])
def test_clean_badwords(badwords, expected):
    assert lib.Engine.clean_badwords(['a', 'b'], badwords) == expected


@pytest.mark.parametrize('cls, name, module', [
    (lib.Engine, '_imp_re', 're'),
    (lib.Engine, '_imp_json', 'json'),
    (lib.Engine, '_imp_hashlib', 'hashlib'),
])
def test_lazy_imports(cls, name, module):
    assert getattr(cls, name).__name__ == module


def test_index_is_sorted_by_signature():
    index = SimpleNamespace(domain=SimpleNamespace(
        get_entries_analyses=lambda: [('n2', 'b'), ('n1', 'a')]))
    assert lib.IndexAnalyse.get_datas(index) == [('n1', 'a'), ('n2', 'b')]


# --- Initialisation nltk / spaCy -------------------------------------------

@pytest.mark.parametrize('download', [True, False])
def test_nltk_engine_init(monkeypatch, download):
    fakes.install()
    seen = []
    monkeypatch.setattr(lib.NltkEngine, 'init_nltk',
        classmethod(lambda cls, **kwargs: seen.append(kwargs)))
    lib.MoodEngine.init(SimpleNamespace(
        config=SimpleNamespace(osint_analyse_nltk_download=download)))
    assert seen == [{'nltk_download': download}]


def test_people_engine_init_loads_both(monkeypatch):
    seen = []
    monkeypatch.setattr(lib.PeopleEngine, 'init_nltk',
        classmethod(lambda cls, **kwargs: seen.append('nltk')))
    monkeypatch.setattr(lib.PeopleEngine, 'init_spacy',
        classmethod(lambda cls, env: seen.append('spacy')))
    lib.PeopleEngine.init(SimpleNamespace(
        config=SimpleNamespace(osint_analyse_nltk_download=False)))
    assert seen == ['nltk', 'spacy']


def fake_spacy(*available):
    """spaCy qui ne sait charger que les modèles de ``available``."""
    loaded = []

    def load(name):
        loaded.append(name)
        if name not in available:
            raise OSError(name)
        return SimpleNamespace(name=name, max_length=0)

    lib.SpacyEngine._imp_spacy = SimpleNamespace(load=load)
    lib.SpacyEngine.nlp = None
    return loaded


SPACY_ENV = SimpleNamespace(config=SimpleNamespace(osint_text_translate='fr'))


@pytest.mark.parametrize('available, expected', [
    (('fr_core_news_md', 'en_core_web_md'), 'fr_core_news_md'),
    (('en_core_web_md',), 'en_core_web_md'),
])
def test_init_spacy_loads_language_then_english(available, expected):
    fake_spacy(*available)
    lib.SpacyEngine.init(SPACY_ENV)
    assert lib.SpacyEngine.nlp.name == expected
    assert lib.SpacyEngine.nlp.max_length == 2000000


def test_init_spacy_only_once():
    loaded = fake_spacy('fr_core_news_md')
    lib.SpacyEngine.init_spacy(SPACY_ENV)
    lib.SpacyEngine.init_spacy(SPACY_ENV)
    assert loaded == ['fr_core_news_md']


def test_download_spacy_runs_pip(monkeypatch):
    loaded = fake_spacy('module')
    commands = []
    monkeypatch.setattr(subprocess, 'check_call', commands.append)
    assert lib.SpacyEngine.download_spacy('module').name == 'module'
    assert commands[0][1:] == ['-m', 'spacy', 'download', 'module']
    assert loaded == ['module']


def test_download_spacy_loads_downloaded_model(monkeypatch):
    loaded = fake_spacy('xx_model', 'module')
    monkeypatch.setattr(subprocess, 'check_call', lambda cmd: None)
    lib.SpacyEngine.download_spacy('xx_model')
    assert loaded == ['xx_model']


@pytest.mark.parametrize('failures, error, expected', [
    (0, None, 'fr_core_news_md'),
    (1, subprocess.CalledProcessError(1, 'spacy'), 'en_core_web_md'),
    (1, OSError('load'), 'en_core_web_md'),
    (2, subprocess.CalledProcessError(1, 'spacy'), None),
])
def test_init_spacy_downloads_missing_models(monkeypatch, failures, error, expected):
    fake_spacy()
    calls = []

    def download(cls, name):
        calls.append(name)
        if len(calls) <= failures:
            raise error
        return SimpleNamespace(name=name, max_length=0)

    monkeypatch.setattr(lib.SpacyEngine, 'download_spacy', classmethod(download))
    lib.SpacyEngine.init_spacy(SPACY_ENV)
    assert getattr(lib.SpacyEngine.nlp, 'name', None) == expected


# --- MoodEngine -------------------------------------------------------------

@pytest.mark.parametrize('polarity, label', [
    (0.5, 'Positive'), (-0.5, 'Negative'), (0.1, 'Neutral'), (-0.1, 'Neutral')])
def test_mood_analyse(polarity, label):
    fakes.install(polarity=polarity)
    ret = lib.MoodEngine.analyse(None, 'text')
    assert ret == {'sentiment_general': label, 'polarite': polarity, 'subjectivite': 0.444,
        'scores_vader': {'positif': 0.667, 'neutre': 0.3, 'negatif': 0.033, 'compose': 0.8}}


def test_mood_merge_accumulates():
    one = {'mood': {'sentiment_general': 'Positive', 'scores_vader': {'positif': 1}}}
    two = {'mood': {'sentiment_general': 'Negative', 'scores_vader': {'positif': 2}}}
    merged = lib.MoodEngine.merge(one, two)
    assert merged == {'sentiment_general': ['Positive', 'Negative'],
        'scores_vader': {'positif': [1, 2]}}
    three = lib.MoodEngine.merge({'mood': merged}, one)
    assert three == {'sentiment_general': ['Positive', 'Negative', 'Positive'],
        'scores_vader': {'positif': [1, 2, 1]}}
    assert lib.MoodEngine.most_common(three) is three


@pytest.mark.parametrize('moods, expected', [
    (None, {'Positive': 2, 'Negative': 1, 'Neutral': 1}),
    ([':(', ':|', ':)'], {':)': 2, ':(': 1, ':|': 1}),
])
def test_mood_node_counts(tmp_path, clouds, moods, expected):
    report(tmp_path, {'mood': {'sentiment_general':
        ['Positive', 'Negative', 'Neutral', 'Positive']}})
    lib.MoodEngine().node_process(processor(tmp_path, moods), None, 'index', None, analyse_node())
    assert dict(clouds[0][0][0]) == expected


def test_mood_node_single_source(tmp_path, clouds):
    report(tmp_path, {'mood': {'sentiment_general': 'Positive'}})
    lib.MoodEngine().node_process(processor(tmp_path), None, 'index', None, analyse_node())
    assert dict(clouds[0][0][0]) == {'Positive': 1}


# --- WordsEngine ------------------------------------------------------------

def test_words_analyse_filters_and_counts():
    fakes.install()
    text = 'The spy and the spy met Bob in May, 42 times. Secret secret secret!'
    ret = lib.WordsEngine.analyse(None, text, day_month=['may'], words=['spy', 'may'],
        badwords=['times'], words_max=2)
    assert ret == {'commons': [('secret', 3), ('spy', 2)], 'lists': [('spy', 2)]}


def test_words_analyse_without_stopwords():
    fakes.install()

    def fail(name):
        raise OSError(name)

    lib.WordsEngine._imp_nltk_corpus = SimpleNamespace(stopwords=SimpleNamespace(words=fail))
    ret = lib.WordsEngine.analyse(None, 'the the', day_month=[], words=[], badwords=[])
    assert ret['commons'] == [('the', 2)]


# --- PeopleEngine -----------------------------------------------------------

@pytest.mark.parametrize('name, expected', [
    ('John Doe', False), ('see https://x', True), ('a]', True), ('Spam', True),
    ('Alice', True), ('France', True),
])
def test_filter_bads(name, expected):
    assert lib.PeopleEngine.filter_bads(name, {'alice': 'ident.alice'}, ['spam'],
        {'france': 'country.FR'}) is expected


def people(text='John Doe met Jane Roe', nltk=None, quest=None, **kwargs):
    fakes.install()
    lib.PeopleEngine.nlp = fakes.fake_nlp(
        ('John Doe ', 'PER'), ('Paris', 'LOC'), ('Al', 'PERSON'))
    lib.PeopleEngine._imp_nltk = nltk or fakes.fake_nltk(chunks=[
        fakes.Chunk('PERSON', ['Jane', 'Roe']), fakes.Chunk('GPE', ['Lyon']), ('met', 'VB'),
        fakes.Chunk('PERSON', ['John', 'Doe'])])
    kwargs.setdefault('idents', {})
    return lib.PeopleEngine.analyse(quest, text, **kwargs)


def test_people_merges_spacy_and_nltk():
    assert people() == {'commons': [('John Doe', 2), ('Jane Roe', 1)]}


def test_people_excludes_known_and_bad_names():
    assert people(idents={'john doe': 'ident.jd'}, badpeoples=['jane roe']) == {'commons': []}


def test_people_without_spacy():
    fakes.install()
    lib.PeopleEngine.nlp = None
    lib.PeopleEngine._imp_nltk = fakes.fake_nltk(chunks=[fakes.Chunk('PERSON', ['Jane'])])
    assert lib.PeopleEngine.analyse(None, 'Jane', idents={}) == {'commons': [('Jane', 1)]}


@pytest.mark.parametrize('errors, downloaded', [
    ([NotImplementedError], []),
    ([NotImplementedError, LookupError], ['averaged_perceptron_tagger_eng']),
    ([LookupError], ['averaged_perceptron_tagger_english']),
    ([LookupError, LookupError],
        ['averaged_perceptron_tagger_english', 'averaged_perceptron_tagger_eng']),
])
def test_people_tagger_fallbacks(errors, downloaded):
    pending = list(errors)

    def pos_tag(tokens, **kwargs):
        if pending:
            raise pending.pop(0)
        return []

    nltk = fakes.fake_nltk(pos_tag=pos_tag)
    quest = SimpleNamespace(sphinx_env=SimpleNamespace(
        config=SimpleNamespace(osint_analyse_nltk_download=True)))
    people(nltk=nltk, quest=quest)
    assert nltk.downloads == downloaded


def test_people_keeps_spacy_results_when_nltk_fails(caplog):
    def pos_tag(tokens, **kwargs):
        raise ValueError('boom')

    assert people(nltk=fakes.fake_nltk(pos_tag=pos_tag)) == {'commons': [('John Doe', 1)]}
    assert 'Exception in PeopleEngine' in caplog.text


# --- Ident / Countries / Cities ---------------------------------------------

def test_ident_analyse():
    fakes.install()
    ret = lib.IdentEngine.analyse(None, 'Then Alice, Bob at ACME in Paris, France, too.',
        idents={'alice': 'ident.alice', 'bob': 'ident.bob', 'carol': 'ident.carol',
            'acme': 'ident.acme', 'paris': 'ident.paris', 'france': 'ident.france'},
        orgs={'acme': 'org.acme', 'other': 'org.other'},
        countries={'france': 'country.FR'}, cities={'paris': 'city.paris'})
    assert dict(ret['idents']) == {'ident.alice': 1, 'ident.bob': 1}
    assert ret['orgs'] == [('org.acme', 1)]


def test_ident_analyse_reraises_language_errors(caplog):
    fakes.install()

    def fail(text):
        raise ValueError('no language')

    lib.IdentEngine._imp_langdetect = SimpleNamespace(detect=fail)
    with pytest.raises(ValueError):
        lib.IdentEngine.analyse(None, '123', idents={}, orgs={}, countries={}, cities={})
    assert 'Exception for lang' in caplog.text


def test_countries_analyse():
    ret = lib.CountriesEngine.analyse(None, 'France, french republic.', countries={
        'france': 'country.FR', 'french republic': 'country.FR', 'spain': 'country.ES'})
    assert ret == {'countries': [('country.FR', 2)]}


def test_cities_analyse():
    fakes.install()
    ret = lib.CitiesEngine.analyse(None, 'Go to Paris! not Lyonnais',
        cities={'paris': 'city.paris', 'lyon': 'city.lyon'})
    assert ret == {'cities': [('city.paris', 1)]}


@pytest.mark.parametrize('cls', [lib.IdentEngine, lib.CitiesEngine])
def test_first_and_last_word_are_found(cls):
    fakes.install()
    found = {'paris': 'x.paris', 'lyon': 'x.lyon'}
    ret = cls.analyse(None, 'Paris and Lyon', idents=found, orgs={}, countries={},
        cities={} if cls is lib.IdentEngine else found)
    assert len(ret['idents' if cls is lib.IdentEngine else 'cities']) == 2


# --- merge / most_common ------------------------------------------------------

COUNTERS = [(lib.WordsEngine, 'commons'), (lib.PeopleEngine, 'commons'),
    (lib.IdentEngine, 'idents'), (lib.CountriesEngine, 'countries'),
    (lib.CitiesEngine, 'cities')]


@pytest.mark.parametrize('cls, key', COUNTERS)
def test_merge_adds_counts(cls, key):
    one = {cls.name: {key: [['x', 1], ['y', 5]]}}
    two = {cls.name: {key: [['x', 2]]}}
    assert cls.merge(one, two) == {key: [('y', 5), ('x', 3)]}


@pytest.mark.parametrize('cls', lib.ENGINES.values())
def test_merge_with_missing_data(cls):
    data = {cls.name: {'k': []}}
    assert cls.merge({}, {}) == {}
    assert cls.merge(data, {}) == {'k': []}
    assert cls.merge({}, data) == {'k': []}


@pytest.mark.parametrize('cls', [lib.PeopleEngine, lib.IdentEngine, lib.CitiesEngine])
def test_most_common_without_data(cls):
    assert cls.most_common({}) == {}
    assert cls.most_common({cls.name: {}}) == {}


def test_countries_most_common_without_data():
    assert lib.CountriesEngine.most_common({}) == {}


@pytest.mark.parametrize('cls, key', COUNTERS[1:])
def test_most_common_with_data(cls, key):
    assert cls.most_common({cls.name: {key: [['x', 1], ['y', 3]]}}) == {
        key: [('y', 3), ('x', 1)]}


# --- node_process ---------------------------------------------------------------

NODES = [
    (lib.MoodEngine, {'sentiment_general': ['Positive']}, 'Mood :'),
    (lib.WordsEngine, {'commons': [['a', 1]], 'lists': []}, 'Words :'),
    (lib.PeopleEngine, {'commons': [['John', 1]]}, 'People :'),
    (lib.IdentEngine, {'idents': [], 'orgs': []}, 'Idents/Orgs :'),
    (lib.CountriesEngine, {'countries': []}, 'Countries :'),
    (lib.CitiesEngine, {'cities': []}, 'Cities :'),
]


@pytest.mark.parametrize('cls, data, title', NODES)
@pytest.mark.parametrize('caption', [None, 'Mine'])
def test_node_process(tmp_path, clouds, cls, data, title, caption):
    report(tmp_path, {cls.name: data})
    attrs = {f'caption_{cls.name}': caption} if caption else {}
    ret = cls().node_process(processor(tmp_path), None, 'index', domain(), analyse_node(**attrs))
    assert ret[0].astext() == (f'{caption} :' if caption else title)
    images = list(ret.findall(nodes.image))
    assert len(images) == (2 if cls is lib.IdentEngine else 1)
    assert images[0]['uri'] == '/_images/1.png'


@pytest.mark.parametrize('cls', lib.ENGINES.values())
def test_node_process_without_data(tmp_path, cls):
    report(tmp_path, {})
    assert cls().node_process(processor(tmp_path), None, 'index', None, analyse_node()) == []


@pytest.mark.parametrize('cls, key, store', [
    (lib.IdentEngine, 'idents', 'idents'), (lib.IdentEngine, 'orgs', 'orgs'),
    (lib.CountriesEngine, 'countries', 'countries'), (lib.CitiesEngine, 'cities', 'cities'),
])
def test_node_process_uses_labels(tmp_path, clouds, cls, key, store):
    data = {'idents': [], 'orgs': []} if cls is lib.IdentEngine else {}
    data[key] = [['known', 2], ['unknown', 1]]
    report(tmp_path, {cls.name: data})
    cls().node_process(processor(tmp_path), None, 'index',
        domain(**{store: {'known': 'Nice label'}}), analyse_node())
    assert [('Nice label', 2), ('unknown', 1)] in [cloud[0][0] for cloud in clouds]


def test_node_image_alt_is_text(tmp_path, clouds):
    report(tmp_path, {'words': {'commons': [['a', 1]], 'lists': []}})
    ret = lib.WordsEngine().node_process(
        processor(tmp_path), None, 'index', domain(), analyse_node())
    assert isinstance(next(iter(ret.findall(nodes.image)))['alt'], str)


# --- Nuage de mots ------------------------------------------------------------

def test_wordcloud_empty_input():
    assert lib.Engine().wordcloud_generate(None, [], 10, 10, 'white', 'v', 1, 2) is None


def test_wordcloud_generates_then_reuses_image(tmp_path, monkeypatch):
    matplotlib = pytest.importorskip('matplotlib')
    pytest.importorskip('wordcloud')
    matplotlib.use('Agg')
    proc = processor(tmp_path)
    words = [(), ([], 'normal'), ([['alpha', 3], ['beta', 1]], 'normal')]
    path = lib.Engine().wordcloud_generate(proc, words, 200, 100, 'white', 'viridis', 12, 60)
    assert path.startswith('_images') and path.endswith('_200x100.png')
    assert (tmp_path / 'out' / path).stat().st_size > 0

    monkeypatch.setattr(lib.Engine, '_imp_wordcloud', None)
    assert lib.Engine().wordcloud_generate(
        proc, words, 200, 100, 'white', 'viridis', 12, 60) == path


def test_wordcloud_without_any_word(tmp_path):
    pytest.importorskip('wordcloud')
    assert lib.Engine().wordcloud_generate(processor(tmp_path), [([], 'normal')],
        200, 100, 'white', 'viridis', 12, 60) is None
    assert lib.Engine().wordcloud_node_process(processor(tmp_path), [([], 'normal')],
        None, 'index', None, analyse_node()) == []


# --- Visiteurs HTML / LaTeX -----------------------------------------------------

def test_html_visitors():
    seen = []
    translator = SimpleNamespace(visit_admonition=seen.append, depart_admonition=seen.append)
    lib.visit_analyse_node(translator, 'n')
    lib.depart_analyse_node(translator, 'n')
    assert seen == ['n', 'n']


@pytest.mark.parametrize('table', [None, SimpleNamespace()])
def test_latex_visitors(table):
    texescape.init()
    translator = SimpleNamespace(body=[], no_latex_floats=0, table=table,
        hypertarget_to=lambda node: '<target>',
        config=SimpleNamespace(latex_engine='pdflatex'))
    node = lib.analyse_node()
    node += nodes.title('', 'A & B')
    lib.latex_visit_analyse_node(translator, node)
    assert translator.no_latex_floats == 1 and len(node) == 0
    lib.latex_depart_analyse_node(translator, node)
    assert translator.no_latex_floats == 0
    assert ''.join(translator.body) == (
        '\n\\begin{osintanalyse}{<target>A \\& B:}\\end{osintanalyse}\n')
    if table:
        assert table.has_problematic


# --- Directive ----------------------------------------------------------------

def run_directive(options):
    added = []
    osint = SimpleNamespace(add_analyse=lambda *args: added.append(args))
    env = SimpleNamespace(docname='index', get_domain=lambda name: osint)
    directive = SimpleNamespace(options=options, arguments=['a1'], env=env)
    node, = lib.DirectiveAnalyse.run(directive)
    return node, added


def test_directive_defaults_to_all_reports():
    node, added = run_directive({})
    assert node['class'] == ['admonition-analyse']
    assert node['exclude_cats'] == []
    assert all(node[f'report-{name}'] for name in lib.ENGINES)
    assert added[0][:2] == ('a1', 'a1')


def test_directive_keeps_selection():
    node, added = run_directive({'report-mood': '', 'exclude-cats': 'a,b',
        'label': 'Label', 'class': ['c']})
    assert node['exclude_cats'] == ['a', 'b']
    assert 'report-words' not in node
    assert node['class'] == ['c']
    assert added[0][1] == 'Label'


# --- OSIntAnalyse.analyse ------------------------------------------------------

@pytest.fixture
def make_analyse(tmp_path, monkeypatch):
    for name in ('report', 'store', 'cache'):
        (tmp_path / name).mkdir()

    def factory(data):
        config = SimpleNamespace(osint_analyse_report='report', osint_analyse_store='store',
            osint_analyse_cache='cache', osint_analyse_engines=['words'])
        sources = {f'source.{k}': SimpleNamespace(name=f'source.{k}') for k in data}
        quest = SimpleNamespace(sources=sources, load_json_analyse_source=lambda name: data[name],
            sphinx_env=SimpleNamespace(srcdir=str(tmp_path), config=config))
        analyse = lib.OSIntAnalyse('a1', 'A', quest=quest)
        empty = ([], [], [], [], [], [], [], [])
        monkeypatch.setattr(analyse, 'data_filter', lambda *a, **k: (*empty, list(sources)))
        monkeypatch.setattr(analyse, 'data_complete', lambda *a, **k: (*empty, list(sources)))
        return analyse
    return factory


def words(**counts):
    return {'words': {'commons': list(counts.items())}}


def test_analyse_merges_sources(tmp_path, make_analyse):
    analyse = make_analyse({'s1': words(a=1), 's2': words(a=2, b=1)})
    ret_file, full = analyse.analyse()
    assert ret_file == os.path.join('report', 'a1.json')
    with open(full) as handle:
        assert json.load(handle) == {'words': {'commons': [['a', 3], ['b', 1]]}}


@pytest.mark.parametrize('folder', ['store', 'cache'])
def test_analyse_rebuilds_only_when_sources_are_newer(tmp_path, make_analyse, folder):
    data = {'s1': words(a=1)}
    analyse = make_analyse(data)
    _, full = analyse.analyse()
    stat = tmp_path / folder / 's1.json'
    stat.write_text('{}')
    os.utime(stat, (1, 1))
    data['s1'] = words(a=9)
    analyse.analyse()
    with open(full) as handle:
        assert json.load(handle) == {'words': {'commons': [['a', 1]]}}
    newer = os.path.getmtime(full) + 10
    os.utime(stat, (newer, newer))
    analyse.analyse()
    with open(full) as handle:
        assert json.load(handle) == {'words': {'commons': [['a', 9]]}}


def test_analyse_skips_unreadable_source(make_analyse, caplog):
    analyse = make_analyse({'s1': words(a=1)})

    def fail(name):
        raise ValueError(name)

    analyse.quest.load_json_analyse_source = fail
    _, full = analyse.analyse()
    with open(full) as handle:
        assert json.load(handle) == {}
    assert "Can't load analyse for s1" in caplog.text
