# -*- encoding: utf-8 -*-
"""
The Facebook plugin
----------------------------

``facebookpost``, ``facebookprofile`` and ``facebookstory`` directives.
"""
from __future__ import annotations

__author__ = 'bibi21000 aka Sébastien GALLET'
__email__ = 'bibi21000@gmail.com'

from .socialbase import SocialPlugin


class Facebook(SocialPlugin):
    name = platform = 'facebook'
    title = 'Facebook'
    order = 52
