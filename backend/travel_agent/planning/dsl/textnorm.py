"""Normalized_Text: NFC, casefold, collapsed whitespace."""
import re
import unicodedata


def normalize_text(value: str) -> str:
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', value).casefold()).strip()


def normalize_name(value: str) -> str:
    """normalize_text without punctuation, for fuzzy POI names."""
    text = normalize_text(value)
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s]', ' ', text)).strip()
