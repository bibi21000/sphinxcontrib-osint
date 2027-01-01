# -*- encoding: utf-8 -*-
"""
The X plugin
----------------------------

``xpost``, ``xprofile`` and ``xstory`` directives.
"""
from __future__ import annotations

__author__ = 'bibi21000 aka Sébastien GALLET'
__email__ = 'bibi21000@gmail.com'

from .socialbase import SocialPlugin


class X(SocialPlugin):
    name = platform = 'x'
    title = 'X'
    order = 51
