# -*- encoding: utf-8 -*-
"""Les index d'un projet sans entité à lister ne doivent pas casser le build."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from sphinxcontrib.osint import IndexGlobal, IndexRelated


class EmptyDomain:
    def __getattr__(self, name):
        return lambda *args, **kwargs: []


@pytest.mark.parametrize('index', [IndexGlobal, IndexRelated])
def test_empty_index(index):
    obj = SimpleNamespace(domain=EmptyDomain())
    obj.get_datas = lambda: index.get_datas(obj)
    assert index.get_datas(obj) == []
    assert index.generate(obj) == ([], True)
