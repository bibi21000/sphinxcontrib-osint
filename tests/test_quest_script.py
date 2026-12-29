"""Commande ``osint_quest`` : listes, doublons, intégrité et publication."""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from sphinxcontrib.osint import remotesync
from sphinxcontrib.osint.scripts import quest as script

RST = '''
Index
=====

.. osint:source:: s1
   :label: Un
   :url: http://example.com/a

.. osint:source:: s2
   :label: Deux
   :url: http://example.com/a

.. osint:source:: s3
   :label: Trois
   :url: http://example.com/a

.. osint:source:: l1
   :label: Lien un
   :link: http://example.com/l

.. osint:source:: l2
   :label: Lien deux
   :link: http://example.com/l

.. osint:org:: acme
   :label: ACME
   :cats: alpha
   :sources: s1,s2

.. osint:ident:: bob
   :label: Bob
   :cats: beta
'''


def invoke(command, docdir, *args, **kwargs):
    result = CliRunner().invoke(command, list(args),
        obj=SimpleNamespace(docdir=str(docdir)), **kwargs)
    return result


def ok(command, docdir, *args, **kwargs):
    result = invoke(command, docdir, *args, **kwargs)
    assert result.exit_code == 0, result.output + repr(result.exception)
    return result.output


def first_json(output, opening='{'):
    """Le premier document JSON de la sortie (précédé de messages)."""
    start = output.index(f'\n{opening}') + 1
    return json.JSONDecoder().raw_decode(output[start:])[0]


# -- sur une vraie quête ------------------------------------------------------

@pytest.fixture
def docdir(build_osint, monkeypatch, tmp_path):
    quest = build_osint(RST).quest
    monkeypatch.setattr(script, 'load_quest', lambda builddir: quest)
    path = tmp_path / 'docdir'
    path.mkdir()
    (path / 'Makefile').write_text('SOURCEDIR = src\nBUILDDIR = build\n')
    return path


def test_cats(docdir):
    cats = first_json(ok(script.cats, docdir))
    assert 'alpha' in cats['orgs'] and 'beta' in cats['idents']


def test_cat(docdir):
    found = first_json(ok(script.cat, docdir, 'alpha'))
    assert found['orgs'] == ['org.acme'] and found['idents'] == []


def test_dump_one(docdir):
    orgs = first_json(ok(script.dump, docdir, 'orgs'))
    assert list(orgs) == ['orgs'] and len(orgs['orgs']) == 1


@pytest.mark.xfail(strict=True, reason="argument OBJ obligatoire malgré "
    "default=None : impossible de tout exporter")
def test_dump_all(docdir):
    everything = first_json(ok(script.dump, docdir))
    assert {'orgs', 'idents', 'sources'} <= set(everything)


def test_duplicates(docdir):
    output = ok(script.duplicates, docdir)
    dupes = first_json(output, '[')
    # s2 et s3 répètent l'adresse de s1, l2 le lien de l1 : deux fiches par cas
    assert len(dupes) == 6 and output.strip().endswith('6')


# -- intégrité ----------------------------------------------------------------

FOLDERS = ('pdf_store', 'pdf_cache', 'text_store', 'text_cache', 'local_store',
           'youtube_store', 'youtube_cache', 'analyse_store', 'analyse_cache')


def source(name, **kwargs):
    values = {'name': f'source.{name}', 'docname': 'index', 'url': None,
              'link': None, 'youtube': None, 'bsky': None, 'local': None}
    values.update(kwargs)
    return SimpleNamespace(**values)


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """Dossiers d'un projet, configuration et quête simulées."""
    (tmp_path / 'Makefile').write_text('SOURCEDIR = .\nBUILDDIR = build\n')
    for folder in FOLDERS:
        (tmp_path / folder).mkdir()
    config = SimpleNamespace(**{f'osint_{name}_enabled': True
        for name in ('pdf', 'text', 'youtube', 'analyse')})
    for folder in FOLDERS:
        setattr(config, f'osint_{folder}', folder)
    config.osint_text_translate = 'fr'
    quest = SimpleNamespace(sources={}, ytchannels={})
    monkeypatch.setattr(script, 'get_app',
        lambda **kwargs: SimpleNamespace(config=config))
    monkeypatch.setattr(script, 'load_quest', lambda builddir: quest)

    def write(path, data='x' * 30):
        target = tmp_path / path
        target.write_text(data if isinstance(data, str) else json.dumps(data))
        return target

    def add(name, **kwargs):
        quest.sources[f'source.{name}'] = source(name, **kwargs)

    def run(*args, **kwargs):
        output = ok(script.integrity, tmp_path, *args, **kwargs)
        return first_json(output), output

    return SimpleNamespace(path=tmp_path, config=config, quest=quest,
        write=write, add=add, run=run)


def names(paths):
    return sorted(os.path.basename(p) for p in paths)


def text(value, **kwargs):
    return dict(text=value, padding='x' * 30, **kwargs)


FRENCH = 'Ceci est un texte entièrement rédigé en langue française, sans ambiguïté.'
ENGLISH = 'This is a text written entirely in the English language, without doubt.'


def populate(tree):
    for name in ('dup', 'store', 'cache', 'absent'):
        tree.add(name, url=f'http://example.com/{name}')
    tree.add('lien', link='http://example.com/l')
    tree.add('doc', local='present.pdf')
    tree.add('perdu', local='perdu.pdf')
    tree.write('local_store/present.pdf')
    tree.write('local_store/orphelin.pdf')
    # pdf : un doublon, un par dossier, un orphelin de chaque côté
    tree.write('pdf_store/dup.pdf', 'x' * 5000)
    tree.write('pdf_cache/dup.pdf', 'x' * 100)
    tree.write('pdf_store/store.pdf')
    tree.write('pdf_cache/cache.pdf')
    tree.write('pdf_store/vieux_s.pdf')
    tree.write('pdf_cache/vieux_c.pdf')
    # textes
    tree.write('text_store/dup.json', text(FRENCH * 100))
    tree.write('text_cache/dup.json', text(FRENCH))
    tree.write('text_store/store.json', text(ENGLISH))
    tree.write('text_cache/cache.json', text(''))
    tree.write('text_store/orphelin_s.json', text(FRENCH))
    tree.write('text_cache/orphelin_c.json', text(FRENCH))
    tree.write('text_store/vide.json', '{}')
    tree.write('text_cache/petit.json', '{}')
    (tree.path / 'text_store' / 'dossier').mkdir()
    (tree.path / 'text_cache' / 'dossier').mkdir()
    # youtube
    tree.quest.ytchannels.update({'ytchannel.a': None, 'ytchannel.b': None, 'ytchannel.c': None})
    tree.write('youtube_store/ytchannel__a.json')
    tree.write('youtube_cache/ytchannel__b.json')
    tree.write('youtube_store/vieux.json')
    tree.write('youtube_cache/ancien.json')
    # analyses trop petites ou illisibles
    for folder in ('analyse_store', 'analyse_cache'):
        tree.write(f'{folder}/mauvais.json', '{}')
        tree.write(f'{folder}/bon.json')
        (tree.path / folder / 'dossier.d').mkdir()


def test_report_only_changes_nothing(tree):
    populate(tree)
    before = sorted(tree.path.rglob('*'))
    report, output = tree.run()
    assert sorted(tree.path.rglob('*')) == before and 'Fixing' not in output
    assert [d['name'] for d in report['pdf']['duplicates']] == ['dup.pdf']
    assert 'absent.pdf' in report['pdf']['missing']
    assert names(report['pdf']['orphans']['store']) == ['vieux_s.pdf']
    assert names(report['pdf']['orphans']['cache']) == ['vieux_c.pdf']
    assert [d['name'] for d in report['text']['duplicates']] == ['dup.json']
    assert 'absent.json' in report['text']['missing']
    assert report['text']['bad_translation']['store']['store.json']['lang'] == 'en'
    assert report['text']['bad_translation']['cache']['cache.json']['lang'] == 'unknown'
    assert 'vide.json' in report['text']['bad']['store']
    assert report['local']['missing'] == ['perdu.pdf']
    assert names(report['local']['orphans']) == ['orphelin.pdf']
    assert report['youtube']['missing'] == ['ytchannel__c.json']
    assert names(report['youtube']['orphans']) == ['ancien.json', 'vieux.json']
    assert 'mauvais.json' in report['analyse']['bad']['store']
    assert 'bon.json' not in report['analyse']['bad']['cache']


@pytest.mark.parametrize('folder', ['text_store', 'text_cache'])
@pytest.mark.parametrize('data, flagged', [
    (text(None), False),                       # rien à traduire
    (text(None, text_orig='x'), True),         # traduction perdue
    (text(FRENCH), False),
    (text(ENGLISH), True),
])
def test_translation_check(tree, folder, data, flagged):
    tree.add('a', url='http://example.com/a')
    tree.write(f'{folder}/a.json', data)
    report, _ = tree.run()
    assert ('a.json' in report['text']['bad_translation'][folder[5:]]) is flagged


def test_duplicate_urls(tree):
    for name in ('a', 'b', 'c'):
        tree.add(name, url='http://example.com/x')
    report, _ = tree.run()
    assert [e['src'] for e in report['urls']['duplicates']['http://example.com/x']] == [
        'source.a', 'source.b', 'source.c']


def test_remove_everything_dry_run(tree):
    populate(tree)
    before = sorted(tree.path.rglob('*'))
    _, output = tree.run('--remove', '--remove-bad', '--dry-run')
    assert sorted(tree.path.rglob('*')) == before
    assert '[dry-run] would remove' in output and '[dry-run] would open' in output


def test_remove_orphans_one_category(tree):
    populate(tree)
    tree.run('--remove-orphans', '--orphans', 'youtube')
    assert not (tree.path / 'youtube_store' / 'vieux.json').exists()
    assert (tree.path / 'pdf_store' / 'vieux_s.pdf').exists()


def test_remove_all_orphans(tree):
    populate(tree)
    _, output = tree.run('--remove-orphans')
    for path in ('pdf_store/vieux_s.pdf', 'pdf_cache/vieux_c.pdf',
                 'text_store/orphelin_s.json', 'text_cache/orphelin_c.json',
                 'local_store/orphelin.pdf', 'youtube_cache/ancien.json'):
        assert not (tree.path / path).exists(), path
    assert (tree.path / 'local_store' / 'present.pdf').exists()
    assert 'could not remove' in output            # le dossier parmi les textes


@pytest.mark.parametrize('keep, removed, kept', [
    ('store', 'pdf_cache', 'pdf_store'), ('cache', 'pdf_store', 'pdf_cache')])
def test_remove_duplicates(tree, keep, removed, kept):
    populate(tree)
    tree.run('--remove-duplicates', '--no-interactive-pdf', '--keep', keep)
    assert not (tree.path / removed / 'dup.pdf').exists()
    assert (tree.path / kept / 'dup.pdf').exists()
    # textes : le plus petit de la paire disparaît
    assert (tree.path / 'text_store' / 'dup.json').exists()
    assert not (tree.path / 'text_cache' / 'dup.json').exists()


class Viewer:
    def __init__(self, running=True, stubborn=False):
        self.running, self.stubborn = running, stubborn
        self.calls = []

    def poll(self):
        return None if self.running else 0

    def terminate(self):
        self.calls.append('terminate')

    def wait(self, timeout):
        if self.stubborn:
            raise TimeoutError

    def kill(self):
        self.calls.append('kill')
        if self.stubborn:
            raise OSError


@pytest.mark.parametrize('answer, removed', [('y\n', 'pdf_store'), ('n\n', 'pdf_cache')])
@pytest.mark.parametrize('stubborn', [False, True])
def test_interactive_review(tree, monkeypatch, answer, removed, stubborn):
    populate(tree)
    viewer, commands = Viewer(stubborn=stubborn), []

    def popen(command, **kwargs):
        commands.append(command)
        return viewer

    def run(command, **kwargs):
        raise OSError('pas de pkill')
    monkeypatch.setattr(script, 'subprocess',
        SimpleNamespace(Popen=popen, run=run, DEVNULL=None))
    tree.run('--remove-duplicates', '--pdf-viewer', 'liseuse', input=answer)
    assert commands == [['liseuse', str(tree.path / 'pdf_cache' / 'dup.pdf')]]
    assert viewer.calls == (['terminate', 'kill'] if stubborn else ['terminate'])
    assert not (tree.path / removed / 'dup.pdf').exists()


def test_review_without_viewer(tree):
    populate(tree)
    _, output = tree.run('--remove-duplicates', '--pdf-viewer', '/absent', input='y\n')
    assert 'could not open pdf viewer' in output


def test_remove_bad(tree):
    populate(tree)
    tree.run('--remove-bad')
    for path in ('text_store/vide.json', 'text_cache/petit.json',
                 'analyse_store/mauvais.json', 'analyse_cache/mauvais.json'):
        assert not (tree.path / path).exists(), path
    assert (tree.path / 'analyse_store' / 'bon.json').exists()


@pytest.mark.xfail(strict=True, reason="« import json » local : UnboundLocalError "
    "quand le plugin text est désactivé")
def test_without_text_plugin(tree):
    tree.config.osint_text_enabled = False
    tree.run()


@pytest.mark.xfail(strict=True, reason="le cache est filtré avec la liste des "
    "fichiers invalides du store : KeyError sur un petit fichier du cache")
def test_bad_cache_file_of_a_source(tree):
    tree.add('a', url='http://example.com/a')
    tree.write('text_cache/a.json', '{}')
    tree.run()


@pytest.mark.xfail(strict=True, reason="tailles comparées après arrondi à "
    "0,001 Mo : le plus gros des deux textes peut être supprimé")
def test_close_sizes_keep_the_biggest(tree):
    tree.add('a', url='http://example.com/a')
    tree.write('text_store/a.json', text(FRENCH * 3))
    tree.write('text_cache/a.json', text(FRENCH))
    tree.run('--remove-duplicates')
    assert (tree.path / 'text_store' / 'a.json').exists()


# -- publication --------------------------------------------------------------

def test_publish(tmp_path, monkeypatch):
    (tmp_path / 'Makefile').write_text('SOURCEDIR = .\nBUILDDIR = build\n')
    (tmp_path / 'conf.py').write_text("sync_default = {'host': 'serveur'}\n")
    synced, configs = [], []

    class Sync:
        def __init__(self, conffile, section):
            configs.append((conffile.read_text(), section))

        def sync_directory(self, path, target):
            synced.append((path.name, target))

        def sync_file(self, path):
            synced.append(path.name)

    monkeypatch.setattr(remotesync, 'RemoteSync', Sync)
    ok(script.publish, tmp_path)
    assert synced == [('build', '_build/'), 'Makefile', 'conf.py', 'private_conf.py']
    assert configs == [('[remotesync]\nhost = serveur\n\n', 'remotesync')]
