# -*- encoding: utf-8 -*-
"""Fixtures pour valider et tester les plugins de sphinxcontrib-osint.

Elles sont enregistrées par ``conftest.py`` (``pytest_plugins``).

``plugin_state``
    Les plugins modifient ``OSIntDomain``, ``OSIntQuest`` et
    ``OSIntProcessor`` au chargement : cette fixture restaure ces classes
    après le test.

``build_osint``
    Construit un vrai projet Sphinx avec les plugins demandés.

``offline_carto``
    Géocodeur et fonds de carte simulés : aucun accès réseau.

``offline_youtube``
    Faux ``pytubefix`` : chaînes et vidéos définies par le test.

``offline_whois``
    Faux module ``whois`` : réponses définies par le test.

``offline_bsky``
    Faux Bluesky et bibliothèques d'analyse (voir ``bsky_fakes.py``).

``fake_openwebui``
    Open WebUI simulé en mémoire (voir ``fake_openwebui.py``).

``replace_lazy``
    Remplace un import paresseux (``_imp_*``) sans importer le vrai module.

``plot_spy``
    Enregistre ce que matplotlib/cartopy dessine réellement.

Pour tester un nouveau plugin ``foo`` ::

    def test_foo(build_osint):
        result = build_osint('T\\n=\\n\\n.. osint:foo:: f1\\n', plugins=['foo'])
        assert 'foo.f1' in result.quest.foos
"""
from __future__ import annotations

import os
import shutil
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).parent / 'roots' / 'osint_plugins'

#: Coordonnées (latitude, longitude) rendues par le géocodeur simulé
GEO_PLACES = {
    'French Republic': (46.6, 2.4),
    'Federal Republic of Germany': (51.1, 10.4),
    'Kingdom of Spain': (40.4, -3.7),
    'Japan': (36.2, 138.2),
}


@pytest.fixture
def plugin_state():
    """Restaure les classes modifiées par les plugins."""
    import sphinxcontrib.osint as osint
    from sphinxcontrib.osint.osintlib import OSIntQuest

    classes = (osint.OSIntDomain, osint.OSIntQuest, osint.OSIntProcessor, OSIntQuest)
    saved = [(cls, dict(cls.__dict__)) for cls in classes]
    indices = set(osint.OSIntDomain.indices)
    directives = dict(osint.OSIntDomain.directives)
    plugins = osint.osint_plugins

    yield

    for cls, attrs in saved:
        for name in list(cls.__dict__):
            if name not in attrs:
                delattr(cls, name)
        for name, value in attrs.items():
            if cls.__dict__.get(name) is not value:
                setattr(cls, name, value)
    osint.OSIntDomain.indices.clear()
    osint.OSIntDomain.indices.update(indices)
    osint.OSIntDomain.directives.clear()
    osint.OSIntDomain.directives.update(directives)
    osint.osint_plugins = plugins


class FakeGeocoder:
    """Remplace ``geopy.geocoders.Nominatim``.

    ``places`` : nom de pays -> (lat, lon), exception à lever, ou absent
    (``None``, comme un lieu introuvable). ``calls`` garde les noms demandés.
    """

    def __init__(self):
        self.places = dict(GEO_PLACES)
        self.calls = []

    def Nominatim(self, user_agent=None):
        return self

    def geocode(self, name, timeout=None):
        self.calls.append(name)
        place = self.places.get(name)
        if isinstance(place, Exception):
            raise place
        if place is None:
            return None
        return SimpleNamespace(latitude=place[0], longitude=place[1])


@pytest.fixture
def replace_lazy():
    """Remplace un attribut ``reify_classmethod`` sans l'évaluer.

    ``monkeypatch.setattr`` lit l'ancienne valeur, ce qui importe le vrai
    module : le test échouerait là où il n'est pas installé.
    """
    saved = []

    def _replace(cls, name, value):
        saved.append((cls, name, cls.__dict__.get(name)))
        setattr(cls, name, value)

    yield _replace
    for cls, name, original in reversed(saved):
        if original is None:      # hérité d'une classe parente
            delattr(cls, name)
        else:
            setattr(cls, name, original)


@pytest.fixture
def offline_carto(monkeypatch, replace_lazy):
    """Cartes sans réseau : géocodeur simulé, fonds Natural Earth vides."""
    pytest.importorskip('cartopy')
    pytest.importorskip('pycountry')
    pytest.importorskip('geopy')
    import matplotlib
    matplotlib.use('Agg')
    from cartopy import crs
    from cartopy.feature import ShapelyFeature
    from sphinxcontrib.osint.plugins.carto import OSIntCarto

    empty = ShapelyFeature([], crs.PlateCarree())
    geocoder = FakeGeocoder()
    replace_lazy(OSIntCarto, '_imp_cartopy_feature', SimpleNamespace(
        LAND=empty, OCEAN=empty, COASTLINE=empty, BORDERS=empty))
    replace_lazy(OSIntCarto, '_imp_geopy_geocoders', geocoder)
    return geocoder


class FakeVideo:
    """Vidéo pytubefix. ``broken`` : attributs qui lèvent une exception."""

    def __init__(self, video_id, broken=(), **attrs):
        self.broken = set(broken)
        self.attrs = {
            'watch_url': f'https://youtube.com/watch?v={video_id}',
            'title': f'Titre {video_id}',
            'thumbnail_url': f'https://img.example/{video_id}.jpg',
            'publish_date': '2024-01-02',
            'views': 10,
            'keywords': ['osint', video_id],
            'key_moments': [],
            'description': f'Description {video_id}',
        }
        self.attrs.update(attrs)

    def __getattr__(self, name):
        if name in ('attrs', 'broken'):
            raise AttributeError(name)
        if name in self.broken:
            raise KeyError(name)
        try:
            return self.attrs[name]
        except KeyError:
            raise AttributeError(name) from None


class FakeYoutube:
    """Module ``pytubefix`` simulé.

    ``channels`` : url -> liste de ``FakeVideo`` (la plus récente d'abord)
    ou exception. ``calls`` garde les urls demandées.
    """

    def __init__(self):
        self.channels = {}
        self.calls = []

    def Channel(self, url):
        self.calls.append(url)
        videos = self.channels.get(url, [])
        if isinstance(videos, Exception):
            raise videos
        return SimpleNamespace(videos=videos)

    def YouTube(self, url):
        self.calls.append(url)
        for videos in self.channels.values():
            for video in videos:
                if video.watch_url == url:
                    return video
        return FakeVideo(url.split('=')[-1])


@pytest.fixture
def offline_youtube(monkeypatch, replace_lazy):
    """YouTube sans réseau (plugin et commande ``channel``)."""
    import sys
    from sphinxcontrib.osint.plugins.youtube import OSIntYtChannel

    fake = FakeYoutube()
    replace_lazy(OSIntYtChannel, '_imp_pytubefix', fake)
    monkeypatch.setitem(sys.modules, 'pytubefix', fake)
    return fake


class FakeWhois:
    """Module ``whois`` simulé.

    ``records`` : nom demandé -> dict de réponse ou exception ; les noms
    absents reçoivent ``default``. ``calls`` garde les noms demandés.
    """

    def __init__(self):
        self.records = {}
        self.calls = []
        self.default = {
            'domain_name': 'EXAMPLE.COM',
            'registrar': 'Bureau SA',
            'creation_date': '2000-01-02',
            'expiration_date': '2030-01-02',
            'updated_date': '2024-05-06',
        }

    def whois(self, name):
        self.calls.append(name)
        record = self.records.get(name, self.default)
        if isinstance(record, Exception):
            raise record
        return record


@pytest.fixture
def offline_whois(replace_lazy):
    """whois sans réseau."""
    from sphinxcontrib.osint.plugins.whois import OSIntWhois

    fake = FakeWhois()
    replace_lazy(OSIntWhois, '_imp_whois', fake)
    return fake


@pytest.fixture
def offline_bsky(monkeypatch, replace_lazy):
    """Bluesky sans réseau, et analyses sans modèle ni téléchargement."""
    pytest.importorskip('textparser')
    pytest.importorskip('dateutil')
    from types import SimpleNamespace as NS

    import bsky_fakes as fakes
    from sphinxcontrib.osint.interfaces import NltkInterface
    from sphinxcontrib.osint.plugins import bskylib

    network = fakes.FakeBluesky()
    classes = (bskylib.BSkyInterface, bskylib.OSIntBSkyStory,
        bskylib.OSIntBSkyProfile, bskylib.OSIntBSkyPost)
    libraries = {
        '_imp_atproto': network.atproto(),
        '_imp_better_profanity': NS(Profanity=fakes.Profanity),
        '_imp_transformers': NS(pipeline=lambda task, **k: fakes.classifier),
        '_imp_spellchecker': NS(SpellChecker=fakes.SpellChecker),
        '_imp_language_tool_python': NS(LanguageTool=lambda lang: NS(check=lambda text: [])),
        '_imp_gdshortener': NS(ISGDShortener=lambda: NS(
            shorten=lambda url, log_stat: (f'https://is.gd/{len(url)}', f'{url}/stats'))),
        '_imp_langdetect': NS(detect=lambda text: 'fr' if 'bonjour' in text.lower() else 'en',
            lang_detect_exception=NS(LangDetectException=fakes.LangDetectException)),
        '_imp_translators': NS(translate_text=lambda text, **k:
            f"[{k['to_language']}] {text}"),
        **fakes.nltk_modules(),
    }
    for cls in classes:
        for name, value in libraries.items():
            replace_lazy(cls, name, value)
    monkeypatch.setattr(bskylib.BSkyInterface, 'bsky_tools', {})
    monkeypatch.setattr(NltkInterface, '_setup_nltk', True)

    def forget_config():
        # get_config mémorise les valeurs sur la classe qui les demande
        for cls in classes:
            for name in [n for n in cls.__dict__ if n.startswith('osint_')]:
                if cls is bskylib.BSkyInterface:
                    setattr(cls, name, None)
                else:
                    delattr(cls, name)

    forget_config()
    network.forget_config = forget_config
    yield network
    forget_config()


@pytest.fixture
def plot_spy(monkeypatch):
    """Capture les appels de dessin, qui sont ensuite réellement exécutés."""
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib.axes import Axes

    spy = SimpleNamespace(plots=[], texts=[], extents=[])

    def record(cls, name, store):
        original = getattr(cls, name)

        def wrapper(self, *args, **kwargs):
            store.append((args, kwargs))
            return original(self, *args, **kwargs)
        monkeypatch.setattr(cls, name, wrapper)

    record(Axes, 'plot', spy.plots)
    record(Axes, 'text', spy.texts)
    try:
        from cartopy.mpl.geoaxes import GeoAxes
    except ImportError:
        pass
    else:
        # GeoAxes.plot passe par Axes.plot, déjà enregistré
        record(GeoAxes, 'set_extent', spy.extents)
    return spy


class OSIntBuild:
    """Un projet Sphinx temporaire, constructible plusieurs fois."""

    def __init__(self, tmp_path, plugins, builder, conf, parallel):
        self.src = tmp_path / 'src'
        self.out = tmp_path / 'out'
        self.doctrees = tmp_path / 'doctrees'
        self.builder = builder
        self.parallel = parallel
        self.conf = {f'osint_{name}_enabled': True for name in plugins}
        self.conf.update(conf or {})
        self.app = None
        self.warnings = ''

    def write(self, name, content):
        (self.src / name).write_text(content, encoding='utf-8')

    def build(self, freshenv=True):
        from sphinx.application import Sphinx
        from sphinx.util.docutils import docutils_namespace, patch_docutils

        warnings = StringIO()
        with patch_docutils(str(self.src)), docutils_namespace():
            self.app = Sphinx(self.src, self.src, self.out, self.doctrees,
                self.builder, status=None, warning=warnings, freshenv=freshenv,
                confoverrides=self.conf, parallel=self.parallel)
            self.app.build()
        self.warnings = warnings.getvalue()
        return self

    @property
    def domain(self):
        return self.app.env.domains['osint']

    @property
    def quest(self):
        return self.domain.quest

    def read(self, name='index.html'):
        return (self.out / name).read_text('utf-8')

    def images(self, prefix):
        return sorted((self.out / '_images').glob(f'{prefix}_*.jpg'))


@pytest.fixture
def fake_openwebui(monkeypatch):
    """Remplace le réseau d'``OwebuiAPI`` par un serveur en mémoire."""
    from urllib3.connection import HTTPConnection

    from fake_openwebui import FakeOpenWebUI, FakeSession
    from sphinxcontrib.osint import owebuilib

    server = FakeOpenWebUI()
    # remplacé dans owebuilib seulement : Sphinx utilise aussi requests
    monkeypatch.setattr(owebuilib, 'requests', SimpleNamespace(
        Session=lambda: FakeSession(server), exceptions=owebuilib.requests.exceptions))
    # OwebuiAPI complète cette liste globale à chaque session
    monkeypatch.setattr(HTTPConnection, 'default_socket_options',
        list(HTTPConnection.default_socket_options))
    return server


@pytest.fixture
def build_osint(request, tmp_path, monkeypatch, plugin_state):
    """Fabrique de builds.

    :param rst: contenu de ``index.rst`` (par défaut celui de
        ``roots/osint_plugins``).
    :param plugins: noms des plugins à activer. Avec le projet de référence,
        carto et timeline le sont toujours (il utilise leurs directives).
        Pour carto, youtube, whois, bsky et webui, la fixture simulant le
        réseau est activée automatiquement.
    :param files: autres documents, ``{nom: contenu}``.
    :param chdir: se placer dans le dossier source, comme ``make html``.
    :param run: lancer le build tout de suite.
    """
    def _build(rst=None, plugins=(), builder='html', conf=None, files=None,
               chdir=True, run=True, parallel=1):
        if rst is None:
            plugins = {'carto', 'timeline', *plugins}
        if 'carto' in plugins:
            request.getfixturevalue('offline_carto')
        if 'youtube' in plugins:
            request.getfixturevalue('offline_youtube')
        if 'whois' in plugins:
            request.getfixturevalue('offline_whois')
        if 'bsky' in plugins:
            request.getfixturevalue('offline_bsky')
        if 'webui' in plugins:
            request.getfixturevalue('fake_openwebui')
        result = OSIntBuild(tmp_path, plugins, builder, conf, parallel)
        shutil.copytree(ROOT, result.src, dirs_exist_ok=True)
        if rst is not None:
            result.write('index.rst', rst)
        for name, content in (files or {}).items():
            result.write(name, content)
        monkeypatch.chdir(result.src if chdir else tmp_path)
        return result.build() if run else result
    return _build


def jpeg_size(path):
    """Valide que ``path`` est une image JPEG et renvoie sa taille."""
    from PIL import Image
    assert os.path.getsize(path) > 0
    with Image.open(path) as image:
        assert image.format == 'JPEG'
        image.load()
        return image.size
