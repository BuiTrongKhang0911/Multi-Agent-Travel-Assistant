"""Small text and time helpers shared by every module."""
from __future__ import annotations

import re
import unicodedata


def norm(text):
    text = unicodedata.normalize('NFC', str(text or '')).casefold()
    return re.sub(r'\s+', ' ', text).strip()


def fold(text):
    """Accent-free, punctuation-free lower case: 'Đông Du –' and 'dong du' compare equal."""
    text = unicodedata.normalize('NFKD', str(text or '')).replace('đ', 'd').replace('Đ', 'D')
    text = ''.join(c for c in text if not unicodedata.combining(c)).casefold()
    return re.sub(r'[^0-9a-z]+', ' ', text).strip()


def ascii_slug(text, limit=60):
    text = unicodedata.normalize('NFKD', str(text)).replace('đ', 'd').replace('Đ', 'D')
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9]+', '_', text.lower()).strip('_')[:limit].strip('_')


def to_min(clock):
    if clock is None:
        return None
    h, m = str(clock).split(':')
    return int(h) * 60 + int(m)


def to_clock(minutes):
    minutes = int(round(minutes))
    return f'{(minutes // 60) % 24:02d}:{minutes % 60:02d}'


def money(vnd):
    return f'{vnd:,.0f}'.replace(',', '.') + 'đ'
