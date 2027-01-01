# -*- encoding: utf-8 -*-
"""
The Telegram plugin
----------------------------

``telegrampost``, ``telegramprofile`` and ``telegramstory`` directives.
"""
from __future__ import annotations

__author__ = 'bibi21000 aka Sébastien GALLET'
__email__ = 'bibi21000@gmail.com'

from .socialbase import SocialPlugin


class Telegram(SocialPlugin):
    name = platform = 'telegram'
    title = 'Telegram'
    order = 54
