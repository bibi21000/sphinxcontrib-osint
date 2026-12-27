# -*- encoding: utf-8 -*-
"""Contrôle, réparation et compactage d'un index abîmé (vrai Xapian)."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from xapian_helpers import quest_index, xapian, xapianlib  # noqa: F401


@pytest.fixture
def idx(quest_index, monkeypatch):
    built = quest_index()
    built.monkeypatch = monkeypatch
    return built


def repair(idx, **kwargs):
    said = []
    result = idx.indexer.repair(progress_callback=said.append, **kwargs)
    return result, '\n'.join(said)


def backups(idx):
    return list(Path(idx.path).parent.glob('xapian.corrupt-*'))


def damage(idx):
    """Table des synonymes illisible, la base restant ouvrable."""
    broken = []

    def scan(db):
        # seule la base d'origine est abîmée, pas la copie reconstruite
        if not broken:
            broken.append(db)
            return 'synonyms table unreadable (DatabaseError: EOF reading block 3)'
        return None
    idx.monkeypatch.setattr(idx.indexer, '_scan_tables', scan)


def test_healthy_and_leftovers(idx):
    os.mkdir(idx.path + '.compact.tmp')
    result, said = repair(idx)
    assert result['status'] == 'healthy' and result['salvaged'] == 6
    assert 'Removed leftover' in said and not os.path.exists(idx.path + '.compact.tmp')


def test_check_only_changes_nothing(idx):
    os.mkdir(idx.path + '.compact.tmp')
    result, _ = repair(idx, check_only=True)
    assert result['status'] == 'healthy' and os.path.exists(idx.path + '.compact.tmp')


def test_missing(quest_index):
    result, said = repair(quest_index(index=False))
    assert result['status'] == 'missing' and 'No index found' in said


@pytest.mark.parametrize('check_only, status, exists', [
    (True, 'damaged', False), (False, 'healthy', True)])
def test_interrupted_compaction(idx, check_only, status, exists):
    os.rename(idx.path, idx.path + '.pre-compact')
    result, _ = repair(idx, check_only=check_only)
    assert result['status'] == status
    assert os.path.exists(idx.path) is exists


def test_locked(idx):
    writer = xapian.WritableDatabase(idx.path, xapian.DB_OPEN)
    try:
        result, said = repair(idx)
        assert result['status'] == 'locked' and 'another process' in said
        assert idx.indexer.embed(lambda line: None) is None
    finally:
        writer.close()


def test_unopenable(idx):
    for name in Path(idx.path).iterdir():
        name.write_bytes(b'rien')
    result, said = repair(idx)
    assert result['status'] == 'unrecoverable' and 'repair --rebuild' in said


def test_damaged_table(idx):
    damage(idx)
    result, said = repair(idx, check_only=True)
    assert result['status'] == 'damaged' and 'EOF reading block' in said


def test_salvage(idx):
    damage(idx)
    result, said = repair(idx)
    assert result['status'] == 'repaired', said
    assert (result['salvaged'], result['lost']) == (6, 0)
    assert len(backups(idx)) == 1 and result['backup'] == str(backups(idx)[0])
    assert repair(idx, check_only=True)[0]['status'] == 'healthy'
    assert idx.names('paris') == ['paris']
    # les synonymes perdus sont régénérés par la réindexation
    idx.run()


def test_salvage_without_backup(idx):
    damage(idx)
    result, _ = repair(idx, keep_backup=False)
    assert result['status'] == 'repaired' and not backups(idx)


def test_salvage_failure_keeps_original(idx, monkeypatch):
    damage(idx)

    def boom(*args, **kwargs):
        raise OSError('disque plein')
    monkeypatch.setattr(idx.indexer, '_salvage', boom)
    result, said = repair(idx)
    assert result['status'] == 'unrecoverable' and 'left untouched' in said
    assert os.path.exists(idx.path) and not backups(idx)


def test_unreadable_document_is_lost(idx, monkeypatch):
    original = xapianlib.XapianIndexer._read_document

    def read(db, docid):
        if docid == 2:
            raise xapian.DatabaseCorruptError('bloc illisible')
        return original(db, docid)
    monkeypatch.setattr(idx.indexer, '_read_document', read)
    result, said = repair(idx)
    assert '1 unreadable document(s)' in said
    assert (result['status'], result['salvaged'], result['lost']) == ('repaired', 5, 1)
    assert idx.indexer.doc_count() == 5
    # l'indexation suivante rétablit le document perdu
    assert 'Index terminated: 1 entries added' in idx.run()


@pytest.mark.parametrize('failures, ok', [(1, True), (2, False)])
def test_read_document_retries(failures, ok):
    calls = []

    class Database:
        def get_document(self, docid):
            calls.append(docid)
            if len(calls) <= failures:
                raise xapian.DatabaseModifiedError('modifiée')
            return xapian.Document()

        def reopen(self):
            pass

    if ok:
        assert xapianlib.XapianIndexer._read_document(Database(), 1)
    else:
        with pytest.raises(xapian.DatabaseModifiedError):
            xapianlib.XapianIndexer._read_document(Database(), 1)


def test_compact_refuses_damaged_index(idx, monkeypatch):
    monkeypatch.setattr(xapian.Database, 'check', lambda *args: 3)
    said = []
    assert idx.indexer.compact(said.append) is False
    assert 'looks damaged' in said[0]


def test_discard(idx):
    said = []
    backup = idx.indexer.discard(progress_callback=said.append)
    assert os.path.isdir(backup) and not os.path.exists(idx.path) and backup in said[0]
    assert idx.indexer.discard(progress_callback=said.append) is None


def test_discard_without_backup(idx):
    assert idx.indexer.discard(keep_backup=False, progress_callback=lambda line: None) is None
    assert not os.path.exists(idx.path) and not backups(idx)


def test_compaction_failure_keeps_index(idx, monkeypatch):
    rename = os.rename

    def fail(source, target):
        if source.endswith('.compact.tmp'):
            raise OSError('bascule impossible')
        rename(source, target)
    monkeypatch.setattr(os, 'rename', fail)
    assert idx.indexer.compact(lambda line: None) is False
    assert idx.names('paris') == ['paris']


def test_reader_survives_replacement(idx):
    assert idx.names('paris') == ['paris']
    shutil.copytree(idx.path, idx.path + '.copy')
    shutil.rmtree(idx.path)
    os.rename(idx.path + '.copy', idx.path)
    assert idx.names('paris') == ['paris']
