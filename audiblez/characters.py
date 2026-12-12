# -*- coding: utf-8 -*-
"""
Character scanning, dialogue attribution and voice casting.
Name pronunciations live in audiblez/pronunciation.py and are applied by core after this
module has split the text, so character names still match.

Everything in here is a heuristic: names, sex and age are *guesses* made from the
text (speech verbs, pronouns, titles, age words). Each guess carries a confidence
and the user is expected to review and edit the cast before synthesis.

The cast is stored as a JSON file next to the book (<book>.cast.json) so it can be
edited by hand, from the GUI, or reused between runs.
"""
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

import numpy as np

from audiblez.voices import voices as ALL_VOICES

# --------------------------------------------------------------------------------------
# Word lists used by the heuristics
# --------------------------------------------------------------------------------------

SPEECH_VERBS = (
    'said|says|say|asked|asks|replied|replies|answered|cried|shouted|whispered|murmured|muttered|'
    'exclaimed|called|added|continued|began|repeated|observed|remarked|returned|snapped|sighed|'
    'laughed|yelled|screamed|growled|declared|insisted|demanded|protested|interrupted|pleaded|'
    'groaned|gasped|stammered|retorted|suggested|admitted|agreed|explained|told|went on|thought'
)

MALE_TITLES = {'mr', 'mister', 'sir', 'ser', 'lord', 'maester', 'septon', 'khal', 'king', 'prince', 'duke', 'earl', 'baron', 'count',
               'father', 'brother', 'uncle', 'colonel', 'captain', 'major', 'general', 'sergeant',
               'master', 'monsieur', 'señor', 'herr', 'signor', 'don', 'grandpa', 'grandfather'}
FEMALE_TITLES = {'mrs', 'miss', 'ms', 'lady', 'septa', 'queen', 'princess', 'duchess', 'countess', 'baroness',
                 'mother', 'sister', 'aunt', 'madam', 'madame', 'mademoiselle', 'señora', 'frau',
                 'signora', 'dame', 'grandma', 'grandmother', 'mistress', 'nurse'}
NEUTRAL_TITLES = {'dr', 'doctor', 'professor', 'prof', 'rev', 'reverend', 'saint', 'st', 'old', 'young',
                  'little', 'poor', 'dear', 'cousin'}
ALL_TITLES = MALE_TITLES | FEMALE_TITLES | NEUTRAL_TITLES
EPITHETS = {'poor', 'dear', 'little', 'old', 'young', 'cousin', 'good', 'sweet', 'kind', 'my'}

# A small list of common first names helps when pronouns are ambiguous.
MALE_NAMES = set('''james john robert michael william david richard joseph thomas charles christopher daniel
matthew anthony mark paul steven andrew kenneth joshua kevin brian george timothy ronald edward jason jeffrey
ryan jacob gary nicholas eric jonathan stephen larry justin scott brandon benjamin samuel frank gregory
raymond alexander patrick jack dennis jerry tyler aaron henry adam peter harry arthur fred albert tom bob
jim bill joe sam ben ned toby oliver hugh philip fitzwilliam charles darcy bingley wickham collins edmund
walter frederick harold ralph roger louis luke simon victor hans pierre jean carlos juan pedro tomas
'''.split())
FEMALE_NAMES = set('''mary patricia jennifer linda elizabeth barbara susan jessica sarah karen nancy lisa
betty margaret sandra ashley dorothy kimberly emily donna michelle carol amanda melissa deborah stephanie
rebecca laura sharon cynthia kathleen amy shirley angela helen anna brenda pamela nicole emma samantha
katherine christine debra rachel catherine carolyn janet ruth maria heather diane virginia julie joyce
victoria kelly christina lauren joan evelyn olivia judith megan cheryl martha andrea frances hannah jacqueline
ann jean alice kathryn gloria teresa doris sara janice julia marie madison grace judy theresa beverly denise
marilyn amber danielle rose brittany diana abigail jane lydia kitty lizzy lizzie jane charlotte georgiana
caroline harriet fanny lucy eliza beth meg jo amy wendy dora sophie sophia isabella lily nora clara edith
'''.split())

AGE_WORDS = {
    'child': ['child', 'kid', 'boy', 'girl', 'baby', 'little', 'toddler', 'infant', 'schoolboy',
              'schoolgirl', 'lad', 'lass', 'tiny', 'youngster'],
    'young adult': ['young', 'youth', 'teen', 'teenager', 'youthful', 'maiden', 'student', 'bride',
                    'young man', 'young woman', 'young lady'],
    'elderly': ['old', 'elderly', 'aged', 'grey', 'gray', 'wrinkled', 'grandfather', 'grandmother',
                'grandpa', 'grandma', 'ancient', 'widow', 'widower', 'white-haired', 'feeble'],
}
AGE_GROUPS = ['child', 'young adult', 'adult', 'elderly', 'unknown']
SEX_VALUES = ['male', 'female', 'unknown']

# Capitalised words that start sentences or are otherwise not names.
STOPWORDS = set('''the a an and but or if then when while what who whom whose which where why how this that these
those there here it its he she they we you i me my your his her their our him them us not no yes oh ah well
now so yet still once after before chapter book part volume page project gutenberg ebook end mr mrs miss ms
dr sir lord lady god heaven monday tuesday wednesday thursday friday saturday sunday january february march
april may june july august september october november december english french london paris do does did is
are was were be been have has had will would shall should can could might must let come go see look why
perhaps indeed however nothing everything something anything nobody everybody somebody anybody one two three
four five six seven eight nine ten first second third last next every each all both some any many much more
most such other another same own only very too also just even never always often sometimes good great little
old young dear poor said says asked replied as at by for from in into of on to with without about above
below over under up down out off again further than through during until upon whether because though although
indeed alas grace majesty highness lordship ladyship excellency honour honor thank thanks hello goodbye please sorry mother father sister brother aunt uncle cousin king queen
prince princess captain colonel'''.split())

PRONOUNS_MALE = re.compile(r'\b(he|him|his|himself)\b', re.I)
PRONOUNS_FEMALE = re.compile(r'\b(she|her|hers|herself)\b', re.I)

QUOTE_RE = re.compile(r'(“[^”]*”|"[^"]*"|«[^»]*»|„[^“”]*[“”])', re.S)
# British style single quotes. Apostrophes inside words (don't, Alice's) never open or close a quote.
SINGLE_QUOTE_RE = re.compile(r"((?<![\w’'])[‘'](?=\S).*?(?<=[^\s\w]|\w)[’'](?![\w‘’']))", re.S)


def detect_quote_re(text):
    """Books use either double quotes or single quotes for dialogue; pick the one in use."""
    doubles = len(re.findall(r'[“"«„]', text))
    singles = len(re.findall(r"(?<![\w’'])[‘']", text))
    return SINGLE_QUOTE_RE if singles > doubles * 2 and singles > 4 else QUOTE_RE
NAME_TOKEN = r"[A-Z][a-zA-Z'’]+(?:-[A-Za-z]+)*"
# "Title Name" or "Name Name" or "Name"
NAME_PHRASE = rf"(?:(?:{NAME_TOKEN}\.?\s)?{NAME_TOKEN}(?:\s{NAME_TOKEN})?)"
SAID_NAME_RE = re.compile(rf"\b(?:{SPEECH_VERBS})\s+({NAME_PHRASE})")
NAME_SAID_RE = re.compile(rf"({NAME_PHRASE})\s+(?:{SPEECH_VERBS})\b")
DESCRIPTOR_SAID_RE = re.compile(
    rf"\bthe\s+(?:(old|young|little|elderly|tall|short|older|younger)\s+)?(man|woman|boy|girl|lady|gentleman|child|lad)\s+(?:{SPEECH_VERBS})\b",
    re.I)
PRONOUN_SAID_RE = re.compile(rf"^\W*(?:(?:{SPEECH_VERBS})\s+(he|she)\b|(he|she)\s+(?:{SPEECH_VERBS})\b)", re.I)


# --------------------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------------------

@dataclass
class Character:
    name: str
    mentions: int = 0
    lines: int = 0                   # number of dialogue lines attributed to this character
    sex: str = 'unknown'             # male / female / unknown
    sex_confidence: float = 0.0      # 0..1, how sure the guess is
    age: str = 'unknown'             # child / young adult / adult / elderly / unknown
    age_confidence: float = 0.0
    aliases: list = field(default_factory=list)   # other spellings, e.g. "Mr. Darcy", "Fitzwilliam Darcy"
    voice: str = ''                  # Kokoro voice id; empty = narrator voice
    pitch: float = 0.0               # semitones, applied on top of the voice
    guessed: bool = True             # False once the user has reviewed/edited it
    sample: str = ''                 # one line of dialogue, for previews
    description: str = ''            # short note, e.g. from an online wiki lookup
    source: str = ''                 # where sex/age/description came from (wiki URL), if online

    @property
    def is_guess_sex(self):
        return self.guessed and self.sex_confidence < 0.99

    def display_sex(self):
        sure = self.source and self.sex_confidence >= 0.9
        return self.sex + ('?' if self.guessed and not sure and self.sex != 'unknown' else '')

    def display_age(self):
        sure = self.source and self.age_confidence >= 0.9
        return self.age + ('?' if self.guessed and not sure and self.age != 'unknown' else '')


@dataclass
class Casting:
    narrator_voice: str = 'af_sky'
    mode: str = 'voices'             # 'voices' = a different voice per character; 'pitch' = narrator voice pitch-shifted
    characters: dict = field(default_factory=dict)        # name -> Character
    unknown_speaker_voice: str = ''  # voice for dialogue we can't attribute; empty = narrator
    unknown_speaker_pitch: float = 0.0

    # ---- persistence -------------------------------------------------------------
    def to_json(self):
        d = asdict(self)
        d['characters'] = [asdict(c) for c in self.characters.values()]
        return json.dumps(d, indent=2, ensure_ascii=False)

    @classmethod
    def from_json(cls, s):
        d = json.loads(s)
        chars = d.pop('characters', [])
        casting = cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})
        known = Character.__dataclass_fields__
        for c in chars:
            ch = Character(**{k: v for k, v in c.items() if k in known})
            casting.characters[ch.name] = ch
        return casting

    def save(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(self.to_json(), encoding='utf-8')

    @classmethod
    def load(cls, path):
        return cls.from_json(Path(path).read_text(encoding='utf-8'))

    # ---- lookup ------------------------------------------------------------------
    def find(self, name):
        """Find a character by name or alias (case-insensitive, ignores titles)."""
        if not name:
            return None
        key = _canon(name)
        for c in self.characters.values():
            if _canon(c.name) == key or key in (_canon(a) for a in c.aliases):
                return c
        # last resort: surname/first-name match against a unique character
        hits = [c for c in self.characters.values()
                if key in _canon(c.name).split() or any(key in _canon(a).split() for a in c.aliases)]
        return hits[0] if len(hits) == 1 else None

    def voice_for(self, character: Optional[Character]):
        """Returns (voice, pitch_semitones) for a speaker (None = narrator / unattributed)."""
        if character is None:
            return self.narrator_voice, 0.0
        if self.mode == 'pitch':
            return self.narrator_voice, character.pitch
        return (character.voice or self.narrator_voice), character.pitch


def _canon(name):
    words = [w.strip('.').lower() for w in name.replace('’', "'").split()]
    while words and words[0] in ALL_TITLES:
        words = words[1:]
    return ' '.join(words)


def _title_of(name):
    first = name.split()[0].strip('.').lower() if name.split() else ''
    return first if first in ALL_TITLES else None


# --------------------------------------------------------------------------------------
# Scanning
# --------------------------------------------------------------------------------------

def _clean_name(raw):
    words = raw.replace('’', "'").split()
    # strip trailing possessive
    words = [re.sub(r"'s$", '', w) for w in words]
    # a full stop inside the phrase ends the name ("Clara. She" -> "Clara"), except after titles
    for i, w in enumerate(words):
        if w.endswith('.') and w.strip('.').lower() not in ALL_TITLES:
            words = words[:i + 1]
            words[-1] = w.rstrip('.')
            break
    # drop leading stopwords and epithets (e.g. "Then Alice", "Poor Harriet", "Dear Emma")
    while words and (words[0].strip('.').lower() in EPITHETS or (
            words[0].strip('.').lower() in STOPWORDS and words[0].strip('.').lower() not in ALL_TITLES)):
        words = words[1:]
    if not words or re.match(r"^I['’]", words[0]):
        return None
    if all(w.strip('.').lower() in STOPWORDS for w in words):
        return None
    if len(words) == 1 and words[0].strip('.').lower() in ALL_TITLES:
        return None
    # normalise "Mr" -> "Mr."
    if words[0].strip('.').lower() in {'mr', 'mrs', 'ms', 'dr', 'st', 'prof', 'rev'} and not words[0].endswith('.'):
        words[0] += '.'
    return ' '.join(words)


def find_speaker_candidates(text):
    """Names found next to speech verbs, e.g. 'said Darcy', 'Elizabeth replied'."""
    counts = Counter()
    for m in SAID_NAME_RE.finditer(text):
        n = _clean_name(m.group(1))
        if n: counts[n] += 1
    for m in NAME_SAID_RE.finditer(text):
        n = _clean_name(m.group(1))
        if n: counts[n] += 1
    return counts


def find_name_mentions(text, extra_names=()):
    """Capitalised words/phrases that are not at sentence starts, plus title+name phrases."""
    counts = Counter()
    # Title + Name ("Mr. Darcy", "Lady Catherine")
    title_re = re.compile(rf"\b((?:{'|'.join(sorted((t.capitalize() for t in ALL_TITLES), key=len, reverse=True))})\.?\s{NAME_TOKEN}(?:\s{NAME_TOKEN})?)")
    for m in title_re.finditer(text):
        n = _clean_name(m.group(1))
        if n: counts[n] += 1
    # Mid-sentence capitalised tokens
    for m in re.finditer(rf"(?<=[a-z,;:]\s)({NAME_TOKEN}(?:\s{NAME_TOKEN})?)", text):
        n = _clean_name(m.group(1))
        if n and _title_of(n) is None: counts[n] += 1
    for name in extra_names:
        counts[name] += len(re.findall(rf"\b{re.escape(name)}\b", text))
    return counts


def _name_sex(name):
    """Sex implied by a title or a well-known first name, or None."""
    t = _title_of(name)
    if t and _sex_of_title(t):
        return _sex_of_title(t)
    words = _canon(name).split()
    if words and words[0] in MALE_NAMES and words[0] not in FEMALE_NAMES:
        return 'male'
    if words and words[0] in FEMALE_NAMES and words[0] not in MALE_NAMES:
        return 'female'
    return None


def _compatible(a, b):
    sa, sb = _name_sex(a), _name_sex(b)
    return not (sa and sb and sa != sb)


def _merge_variants(names):
    """
    Group 'Mr. Darcy', 'Darcy', 'Fitzwilliam Darcy' together. Returns {canonical: set(variants)}.
    A shorter name joins a longer one only if it is the first or last word of exactly one
    compatible longer name (so 'Jane' stays alone when there is 'Jane Fairfax' and 'Jane Bennet',
    and 'Mr. Bennet' never merges with 'Mrs. Bennet' or 'Lydia Bennet').
    """
    names = sorted(set(names), key=lambda n: (-len(_canon(n).split()), n))
    groups = {}
    for n in names:
        key_words = _canon(n).split()
        if not key_words:
            continue
        exact = [g for g in groups if _canon(g).split() == key_words and all(_compatible(n, v) for v in groups[g])]
        if exact:
            groups[exact[0]].add(n)
            continue
        if len(key_words) <= 2:
            cands = [g for g in groups
                     if len(_canon(g).split()) > len(key_words)
                     and (_canon(g).split()[:len(key_words)] == key_words or _canon(g).split()[-len(key_words):] == key_words)]
            # a surname shared by several people (Mr. Elliot / Anne Elliot / Walter Elliot) stays separate
            if len(cands) == 1 and all(_compatible(n, v) for v in groups[cands[0]]):
                groups[cands[0]].add(n)
                continue
        groups[n] = {n}
    return groups


def _sex_of_title(title):
    if title in MALE_TITLES: return 'male'
    if title in FEMALE_TITLES: return 'female'
    return None


def _pick_display_name(variants, counts):
    # Prefer the most mentioned variant; ties go to the longer one.
    return max(variants, key=lambda v: (counts.get(v, 0), len(v)))


def guess_sex(name, aliases, text):
    """Returns (sex, confidence) from titles, first names and nearby pronouns."""
    for n in [name] + list(aliases):
        s = _sex_of_title(_title_of(n) or '')
        if s:
            return s, 0.95
    first = _canon(name).split()[0] if _canon(name) else ''
    if first in MALE_NAMES:
        name_guess = ('male', 0.7)
    elif first in FEMALE_NAMES:
        name_guess = ('female', 0.7)
    else:
        name_guess = None
    # Pronouns in the sentence fragment right after a mention
    male = female = 0
    for n in set([name] + list(aliases)):
        for m in re.finditer(rf"\b{re.escape(n)}\b", text):
            window = text[m.end(): m.end() + 120]
            window = re.split(r'[.!?;]', window, maxsplit=1)[0] + ' ' + text[m.end():m.end() + 160]
            male += len(PRONOUNS_MALE.findall(window))
            female += len(PRONOUNS_FEMALE.findall(window))
    total = male + female
    if total >= 3:
        ratio = max(male, female) / total
        if ratio >= 0.65:
            sex = 'male' if male > female else 'female'
            conf = min(0.9, 0.4 + ratio * 0.5)
            if name_guess and name_guess[0] != sex:
                return name_guess[0], 0.5
            return sex, conf
    if name_guess:
        return name_guess
    return 'unknown', 0.0


def guess_age(name, aliases, text):
    """Returns (age_group, confidence) from age words near mentions ('old Mr. X', 'the boy Tom')."""
    scores = Counter()
    for t in [name] + list(aliases):
        title = _title_of(t)
        if title in ('grandpa', 'grandfather', 'grandma', 'grandmother'):
            scores['elderly'] += 3
        if title in ('mr', 'mrs', 'sir', 'lord', 'lady', 'colonel', 'captain', 'major', 'general', 'dr', 'doctor', 'professor'):
            scores['adult'] += 1
        if title in ('miss', 'master'):
            scores['young adult'] += 1
    n_mentions = 0
    for n in set([name] + list(aliases)):
        for m in re.finditer(rf"\b{re.escape(n)}\b", text):
            n_mentions += 1
            before = text[max(0, m.start() - 40): m.start()].lower()
            after = text[m.end(): m.end() + 60].lower()
            # "old Mr. Hartley", "the boy Toby", "little Tom"
            prev_word = re.findall(r"[a-z\-]+", before[-15:])
            if prev_word:
                for group, words in AGE_WORDS.items():
                    if prev_word[-1] in words:
                        scores[group] += 3
            # appositive: "Toby, a boy of nine", "Mrs. Smith, the old widow"
            appos = re.match(r"\s*,\s+(?:a|an|the)\s+([a-z\- ]{1,30}?)(?:[,.;]|\s+(?:of|who|with|was))", after)
            if appos:
                for group, words in AGE_WORDS.items():
                    if any(re.search(rf"\b{re.escape(w)}\b", appos.group(1)) for w in words):
                        scores[group] += 2
            # explicit ages: "Tom, aged ten", "she was seventeen", "a man of sixty"
            # explicit ages only: "ten years old", "aged ten", "a boy of ten years"
            num = r'(\d{1,2}|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty)'
            m_age = (re.match(rf"[^.!?\"“”]{{0,40}}?\b{num}\s+years?\s+(?:old|of age)\b", after)
                     or re.match(rf"[^.!?\"“”]{{0,40}}?\b(?:aged|age of)\s+{num}\b", after))
            if m_age:
                scores[_age_from_number(m_age.group(1))] += 3
    # weak evidence spread over hundreds of mentions should not beat the 'adult' default
    scores['adult'] += 1 + n_mentions * 0.02
    if len(scores) == 1:
        return 'adult', 0.3
    group, score = scores.most_common(1)[0]
    total = sum(scores.values())
    return group, round(min(0.9, 0.3 + 0.6 * score / total), 2)


_NUM = dict(ten=10, eleven=11, twelve=12, thirteen=13, fourteen=14, fifteen=15, sixteen=16, seventeen=17,
            eighteen=18, nineteen=19, twenty=20, thirty=30, forty=40, fifty=50, sixty=60, seventy=70, eighty=80)


def _age_from_number(s):
    n = int(s) if s.isdigit() else _NUM.get(s, 30)
    if n < 13: return 'child'
    if n < 25: return 'young adult'
    if n < 60: return 'adult'
    return 'elderly'


def scan_characters(texts, min_mentions=3, max_characters=40, use_spacy=False):
    """
    Scan chapter texts and return a list of Character guesses, most important first.

    Speakers next to speech verbs ("said Darcy") are trusted most. Plain capitalised mentions
    are only kept if they appear often enough. If use_spacy=True and spaCy is installed, its
    PERSON/PER entities are added as extra candidates (spaCy alone is unreliable for fiction).
    """
    text = '\n'.join(texts) if not isinstance(texts, str) else texts
    speakers = find_speaker_candidates(text)
    extra = []
    if use_spacy:
        extra = _spacy_people(text)
    mentions = find_name_mentions(text, extra_names=extra)
    all_counts = Counter(mentions)
    for n, c in speakers.items():
        all_counts[n] += c

    groups = _merge_variants([n for n, c in all_counts.items() if c >= 1])
    chars = []
    for canon, variants in groups.items():
        total = sum(all_counts[v] for v in variants)
        spoke = sum(speakers.get(v, 0) for v in variants)
        # Keep frequent names, and anyone who speaks at least twice.
        if total < min_mentions and spoke < 2:
            continue
        # Single capitalised words that never speak and are never titled are often places.
        if spoke == 0 and all(_title_of(v) is None for v in variants) and total < min_mentions * 3:
            continue
        if spoke < 3 and all(_title_of(v) is None for v in variants) and _looks_like_place(variants, text):
            continue
        display = _pick_display_name(variants, all_counts)
        aliases = sorted(v for v in variants if v != display)
        sex, sc = guess_sex(display, aliases, text)
        age, ac = guess_age(display, aliases, text)
        chars.append(Character(name=display, mentions=total, sex=sex, sex_confidence=round(sc, 2),
                               age=age, age_confidence=ac, aliases=aliases))
    chars.sort(key=lambda c: c.mentions, reverse=True)
    return chars[:max_characters]


PLACE_PREPS = re.compile(r"\b(?:house|at|to|from|in|into|near|towards?|through|of|round|reach(?:ed)?|leave|left|visit(?:ed)?)\s+(?:the\s+)?$", re.I)


def _looks_like_place(variants, text):
    total = place = 0
    for v in variants:
        for m in re.finditer(rf"\b{re.escape(v)}\b", text):
            total += 1
            if PLACE_PREPS.search(text[max(0, m.start() - 20):m.start()]):
                place += 1
    return total > 0 and place / total > 0.3


def _spacy_people(text):
    try:
        import spacy
        nlp = spacy.load('xx_ent_wiki_sm')
    except Exception:
        return []
    nlp.max_length = max(nlp.max_length, len(text) + 1)
    names = Counter(e.text for e in nlp(text).ents if e.label_ in ('PER', 'PERSON'))
    return [n for n, c in names.items() if c >= 2 and _clean_name(n)]


# --------------------------------------------------------------------------------------
# Dialogue attribution
# --------------------------------------------------------------------------------------

@dataclass
class Segment:
    text: str
    speaker: Optional[str] = None    # character name, or None for narration
    is_dialogue: bool = False


def split_dialogue(text, casting: Casting):
    """
    Split text into narration and quoted-dialogue segments, attributing each quote to a
    character where possible. Works paragraph by paragraph:
      1. explicit tag in the same paragraph: '"Hi," said Darcy.' / 'Darcy said, "Hi."'
      2. pronoun tag ('he said') -> most recently mentioned character of that sex
      3. back-and-forth: an untagged quote in a new paragraph goes to whoever spoke two lines before
    """
    quote_re = detect_quote_re(text)
    segments = []
    last_speakers = []      # speaker history for alternation
    last_mentioned = {'male': None, 'female': None, None: None}
    for para in text.split('\n'):
        if not para.strip():
            continue
        parts = quote_re.split(para)
        quotes = [p for p in parts if quote_re.fullmatch(p or '')]
        narration = ' '.join(p for p in parts if p and not quote_re.fullmatch(p))
        speaker = None
        if quotes:
            speaker = _speaker_from_tags(narration, casting, last_mentioned)
            if speaker is None and len(last_speakers) >= 2 and last_speakers[-1] != last_speakers[-2]:
                speaker = last_speakers[-2]   # conversation ping-pong
        for p in parts:
            if not p or not p.strip():
                continue
            if quote_re.fullmatch(p):
                inner = p[1:-1].strip()
                if inner:
                    segments.append(Segment(inner, speaker, True))
            else:
                segments.append(Segment(p.strip(), None, False))
        # remember who was mentioned, for pronoun resolution
        for c in casting.characters.values():
            for n in [c.name] + c.aliases:
                if n and re.search(rf"\b{re.escape(n)}\b", narration):
                    last_mentioned[c.sex if c.sex in ('male', 'female') else None] = c.name
        if quotes:
            last_speakers.append(speaker)
            if speaker:
                ch = casting.characters.get(speaker)
                if ch: last_mentioned[ch.sex if ch.sex in ('male', 'female') else None] = speaker
        else:
            last_speakers.append(None) if len(narration) > 200 else None
        if len(last_speakers) > 6: last_speakers = last_speakers[-6:]
    # merge adjacent segments with the same speaker to reduce pipeline calls
    merged = []
    for s in segments:
        if merged and merged[-1].speaker == s.speaker and merged[-1].is_dialogue == s.is_dialogue:
            merged[-1].text += ' ' + s.text
        else:
            merged.append(s)
    return merged


def _match_descriptor(adj, noun, casting):
    """'the old man' -> the only elderly/adult male character, etc."""
    sex = 'female' if noun in ('woman', 'girl', 'lady') else 'male' if noun in ('man', 'boy', 'gentleman', 'lad') else None
    grown = ['adult', 'elderly', 'young adult']
    ages = {'boy': ['child', 'young adult'], 'girl': ['child', 'young adult'], 'child': ['child'],
            'lad': ['child', 'young adult'], 'man': grown, 'woman': grown, 'lady': grown,
            'gentleman': grown}.get(noun)
    if adj in ('old', 'elderly', 'older'):
        ages = ['elderly', 'adult']
    elif adj in ('young', 'younger', 'little'):
        ages = ['child', 'young adult']
    cands = [c for c in casting.characters.values()
             if (sex is None or c.sex == sex) and (ages is None or c.age in ages)]
    if len(cands) == 1:
        return cands[0]
    if len(cands) > 1 and ages:
        best = [c for c in cands if c.age == ages[0]]
        if len(best) == 1:
            return best[0]
    return None


def _speaker_from_tags(narration, casting, last_mentioned):
    for rx in (SAID_NAME_RE, NAME_SAID_RE):
        for m in rx.finditer(narration):
            ch = casting.find(_clean_name(m.group(1)) or '')
            if ch:
                return ch.name
    m = DESCRIPTOR_SAID_RE.search(narration)
    if m:
        ch = _match_descriptor((m.group(1) or "").lower(), (m.group(2) or "").lower(), casting)
        if ch:
            return ch.name
    m = PRONOUN_SAID_RE.search(narration.strip())
    if m:
        pron = (m.group(1) or m.group(2)).lower()
        return last_mentioned.get('male' if pron == 'he' else 'female')
    # A single known character mentioned in the narration of a dialogue paragraph
    found = [c.name for c in casting.characters.values()
             if any(n and re.search(rf"\b{re.escape(n)}\b", narration) for n in [c.name] + c.aliases)]
    if len(set(found)) == 1:
        return found[0]
    return None


# --------------------------------------------------------------------------------------
# Auto casting
# --------------------------------------------------------------------------------------

# Voices that tend to suit an age group (Kokoro has no child voices; children get a pitch lift).
PREFERRED = {
    ('male', 'elderly'): ['am_onyx', 'bm_george', 'am_santa', 'bm_lewis', 'em_santa', 'pm_santa'],
    ('male', 'adult'): ['am_michael', 'am_adam', 'bm_daniel', 'am_eric', 'am_fenrir', 'bm_lewis', 'am_echo'],
    ('male', 'young adult'): ['am_liam', 'am_puck', 'bm_fable', 'am_echo', 'am_eric'],
    ('male', 'child'): ['am_puck', 'am_liam', 'bm_fable'],
    ('female', 'elderly'): ['af_kore', 'bf_alice', 'af_alloy', 'bf_isabella'],
    ('female', 'adult'): ['af_heart', 'af_bella', 'bf_emma', 'af_sarah', 'af_nicole', 'af_aoede'],
    ('female', 'young adult'): ['af_jessica', 'af_nova', 'bf_lily', 'af_river', 'af_sky'],
    ('female', 'child'): ['af_sky', 'bf_lily', 'af_nova'],
}
# Pitch offsets (semitones) used in single-voice mode, relative to the narrator voice.
PITCH_SHIFT = {
    'male': {'child': 1.0, 'young adult': -1.5, 'adult': -3.0, 'elderly': -4.0, 'unknown': -3.0},
    'female': {'child': 4.0, 'young adult': 2.5, 'adult': 2.0, 'elderly': 1.0, 'unknown': 2.0},
    'unknown': {'child': 3.0, 'young adult': 1.0, 'adult': 0.0, 'elderly': -1.0, 'unknown': 1.0},
}


def voice_sex(voice):
    return 'female' if len(voice) > 1 and voice[1] == 'f' else 'male'


# --------------------------------------------------------------------------------------
# Voice blends
# --------------------------------------------------------------------------------------
# A character's voice is either a Kokoro voice id ("bm_george") or a blend of two or more
# written as "bm_george:60+bm_lewis:40" (percentages). Kokoro voices are style vectors, so a
# weighted average of two gives a new, consistent voice somewhere between them.

def parse_voice(spec):
    """'bm_george:60+bm_lewis:40' -> [('bm_george', 0.6), ('bm_lewis', 0.4)]; 'bm_george' -> [('bm_george', 1.0)]."""
    parts = []
    for part in (spec or '').split('+'):
        part = part.strip()
        if not part:
            continue
        name, _, weight = part.partition(':')
        try:
            w = float(weight) if weight else 1.0
        except ValueError:
            w = 1.0
        if w > 0:
            parts.append((name.strip(), w))
    total = sum(w for _, w in parts) or 1.0
    return [(n, w / total) for n, w in parts]


def blend_spec(a, b=None, percent_a=100):
    """Build a voice spec. Without b (or at 100%) it's just voice a."""
    percent_a = int(round(max(0, min(100, percent_a))))
    if not b or b == a or percent_a >= 100:
        return a
    if percent_a <= 0:
        return b
    return f'{a}:{percent_a}+{b}:{100 - percent_a}'


def is_blend(spec):
    return len(parse_voice(spec)) > 1


def describe_spec(spec):
    parts = parse_voice(spec)
    if len(parts) <= 1:
        return spec
    return ' + '.join(f'{n} {round(w * 100)}%' for n, w in parts)


def prepare_voice(pipeline, spec):
    """
    Make a voice spec usable by a KPipeline and return what to pass as voice=.
    Blends are computed once and cached in the pipeline's own voice cache under the spec
    string, so the pipeline treats them exactly like a built-in voice (CPU or CUDA).
    """
    parts = parse_voice(spec)
    if len(parts) <= 1:
        return parts[0][0] if parts else spec
    cache = getattr(pipeline, 'voices', None)
    if cache is not None and spec not in cache:
        blended = None
        for name, w in parts:
            pack = pipeline.load_single_voice(name) * w
            blended = pack if blended is None else blended + pack
        cache[spec] = blended
    return spec


def auto_cast(casting: Casting, overwrite=False, blends=True):
    """Fill in voice and pitch for every character that hasn't been set by the user."""
    lang = casting.narrator_voice[0]
    lang_voices = ALL_VOICES.get(lang, [])
    narrator_sex = voice_sex(casting.narrator_voice)
    used = Counter({casting.narrator_voice: 1})
    for c in casting.characters.values():   # voices the user picked count as taken
        if not c.guessed and not overwrite and c.voice:
            used[c.voice] += 1
    for c in sorted(casting.characters.values(), key=lambda c: -c.mentions):
        if not overwrite and not c.guessed:
            continue
        sex = c.sex if c.sex in ('male', 'female') else 'unknown'
        age = c.age if c.age in AGE_GROUPS else 'unknown'
        # Only lift the pitch for children we are fairly sure about; a shaky "child?" guess
        # on a grown-up sounds much worse than an adult voice on a real child.
        if age == 'child' and c.guessed and c.age_confidence < 0.6:
            age = 'adult'
        # pitch-shift mode: relative to narrator. A female narrator voicing men must drop further.
        shift = PITCH_SHIFT[sex][age]
        if casting.mode == 'pitch':
            if sex != 'unknown' and narrator_sex != sex:
                shift += -2.0 if sex == 'male' else 2.0
            elif sex == narrator_sex:
                shift = shift / 2   # same-sex narrator: smaller offset is enough
            c.pitch = round(shift, 1)
            c.voice = ''
            continue
        # voices mode: pick the least used preferred voice in the narrator's language. Once every
        # plain voice is taken, use 65/35 blends of two of them, so a big cast stays distinct.
        wanted_sex = sex if sex != 'unknown' else ('male' if narrator_sex == 'female' else 'female')
        prefs = [v for v in PREFERRED.get((wanted_sex, age if age != 'unknown' else 'adult'), []) if v in lang_voices]
        prefs += [v for v in lang_voices if voice_sex(v) == wanted_sex and v not in prefs]
        if not prefs:
            prefs = [casting.narrator_voice]
        if blends:
            prefs = prefs + [blend_spec(a, b, 65) for a in prefs for b in prefs if a != b]
        voice = min(prefs, key=lambda v: (used[v], prefs.index(v)))
        used[voice] += 1
        c.voice = voice
        c.pitch = 2.0 if age == 'child' else 0.0
    return casting


def build_casting(texts, narrator_voice='af_sky', mode='voices', **scan_kwargs):
    casting = Casting(narrator_voice=narrator_voice, mode=mode)
    for c in scan_characters(texts, **scan_kwargs):
        casting.characters[c.name] = c
    auto_cast(casting)
    # attach a sample line to each character, for previews
    for seg in split_dialogue('\n'.join(texts) if not isinstance(texts, str) else texts, casting):
        if seg.speaker and seg.is_dialogue:
            ch = casting.characters[seg.speaker]
            ch.lines += 1
            if not ch.sample and 20 < len(seg.text) < 200:
                ch.sample = seg.text
    return casting


# --------------------------------------------------------------------------------------
# Pitch shifting
# --------------------------------------------------------------------------------------

def pitch_factor(semitones):
    return 2.0 ** (semitones / 12.0)


def resample(audio, factor):
    """Play `audio` `factor` times faster (raises pitch by factor). Uses scipy if available."""
    if abs(factor - 1.0) < 1e-3 or len(audio) == 0:
        return audio
    n_out = max(1, int(round(len(audio) / factor)))
    try:
        from scipy.signal import resample_poly
        from fractions import Fraction
        frac = Fraction(1 / factor).limit_denominator(200)
        out = resample_poly(audio, frac.numerator, frac.denominator)
        return out.astype(np.float32)
    except Exception:
        x_old = np.linspace(0, 1, len(audio), endpoint=False)
        x_new = np.linspace(0, 1, n_out, endpoint=False)
        return np.interp(x_new, x_old, audio).astype(np.float32)


def synth_pitched(pipeline, text, voice, speed, semitones):
    """
    Generate speech with a pitch offset, keeping the original duration.

    Trick: ask Kokoro to speak slower by the pitch factor, then resample the audio to play
    faster by the same factor. Duration comes back to normal and the pitch moves by `semitones`.
    No extra dependencies and no phase-vocoder artefacts; the timbre shifts a bit too, which
    actually helps a single voice sound like different people.
    """
    factor = pitch_factor(semitones)
    out = []
    for _, _, audio in pipeline(text, voice=voice, speed=speed / factor, split_pattern=r'\n\n\n'):
        if audio is None:
            continue
        audio = audio.numpy() if hasattr(audio, 'numpy') else np.asarray(audio)
        out.append(resample(audio, factor))
    return out


def describe_voice(casting, character):
    voice, pitch = casting.voice_for(character)
    return describe_spec(voice) + (f' {pitch:+.1f} st' if pitch else '')


def default_cast_path(book_path, output_folder=None):
    p = Path(book_path)
    folder = Path(output_folder) if output_folder else p.parent
    return folder / (p.stem + '.cast.json')


def scan_book(file_path, narrator_voice='af_sky', mode='voices', selected_chapters=None):
    """Read an epub and build a Casting from the selected (or auto-detected) chapters."""
    from ebooklib import epub
    from audiblez.core import find_document_chapters_and_extract_texts, find_good_chapters
    book = epub.read_epub(file_path)
    chapters = find_document_chapters_and_extract_texts(book)
    selected = selected_chapters or find_good_chapters(chapters)
    return build_casting([c.extracted_text for c in selected], narrator_voice=narrator_voice, mode=mode)
