# -*- encoding: utf-8 -*-
"""
The Threads plugin
----------------------------

``threadspost``, ``threadsprofile`` and ``threadsstory`` directives.
"""
from __future__ import annotations

__author__ = 'bibi21000 aka Sébastien GALLET'
__email__ = 'bibi21000@gmail.com'

from .socialbase import SocialPlugin


class Threads(SocialPlugin):
    name = platform = 'threads'
    title = 'Threads'
    order = 53
