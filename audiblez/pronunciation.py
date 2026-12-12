# -*- coding: utf-8 -*-
"""Custom pronunciations for names (characters, places, made-up words).

A pronunciation list is a plain text file, one entry per line:

    # comments start with #
    Hermione = her-MY-oh-nee        respelling: the word is simply replaced
    Kokoro   = /kˈOkəɹO/            phonemes between slashes (English voices only)
    Siobhan  = shi-VAWN

Respellings work with every voice. Phonemes between slashes are passed to
Kokoro's English phonemizer (misaki) with its inline syntax "[word](/phonemes/)",
so they only work with American (a*) and British (b*) voices; for other
languages the entry is skipped with a warning.

Matching is whole-word and case-insensitive, and keeps possessives working
("Hermione's" -> "her-MY-oh-nee's"). Longer names are matched first, so
"Mary Jane" wins over "Mary".
"""
import re
from dataclasses import dataclass
from pathlib import Path

SUFFIX = '.pronunciations.txt'


@dataclass
class Pronunciation:
    word: str
    sounds_like: str

    @property
    def is_phonemes(self):
        s = self.sounds_like.strip()
        return len(s) > 2 and s.startswith('/') and s.endswith('/')


def parse(text):
    entries = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if '=' not in line:
            print(f'Pronunciations: ignoring line {line_no}, expected "Word = sounds like": {line!r}')
            continue
        word, sounds_like = (part.strip() for part in line.split('=', 1))
        if word and sounds_like:
            entries.append(Pronunciation(word, sounds_like))
    return entries


def dumps(entries):
    lines = ['# Audiblez pronunciation list: "Word = sounds like"',
             '# Use a respelling (her-MY-oh-nee) or phonemes between slashes (/kˈOkəɹO/, English voices only).']
    lines += [f'{e.word} = {e.sounds_like}' for e in entries if e.word.strip() and e.sounds_like.strip()]
    return '\n'.join(lines) + '\n'


def load(path):
    return parse(Path(path).read_text(encoding='utf-8'))


def save(path, entries):
    Path(path).write_text(dumps(entries), encoding='utf-8')


def default_path_for(book_path):
    """book.epub -> book.pronunciations.txt, next to the book."""
    p = Path(book_path)
    return p.with_name(p.stem + SUFFIX)


def load_for_book(book_path, explicit_path=None):
    """Load the explicit list if given, else the one next to the book if it exists."""
    path = Path(explicit_path) if explicit_path else default_path_for(book_path)
    if path.exists():
        entries = load(path)
        print(f'Loaded {len(entries)} pronunciations from {path}')
        return entries
    if explicit_path:
        raise FileNotFoundError(f'Pronunciation file not found: {path}')
    return []


def apply(text, entries, lang_code='a'):
    """Rewrite text so the TTS says each listed word the way the user wants."""
    if not entries:
        return text
    english = lang_code in 'ab'
    usable = []
    for e in entries:
        if e.is_phonemes and not english:
            print(f'Pronunciations: phonemes for "{e.word}" only work with English voices, skipping it')
            continue
        usable.append(e)
    if not usable:
        return text
    by_word = {e.word.lower(): e for e in usable}
    # Longest first so multi-word names win; \b-style lookarounds keep whole words only.
    alternatives = '|'.join(re.escape(w) for w in sorted(by_word, key=len, reverse=True))
    pattern = re.compile(rf'(?<!\w)({alternatives})(?!\w)', re.IGNORECASE)

    def replace(m):
        e = by_word[m.group(1).lower()]
        if e.is_phonemes:
            return f'[{m.group(1)}]({e.sounds_like.strip()})'
        return e.sounds_like

    return pattern.sub(replace, text)
