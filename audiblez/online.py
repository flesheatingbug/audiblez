# -*- coding: utf-8 -*-
"""
Optional online lookup of a book's characters, to correct the scan's guesses.

Nothing here runs unless the user asks for it (the "Look up online" button, or the CLI's
--lookup). It uses public MediaWiki APIs, so no keys are needed:

  * a fan wiki for the book or series (Fandom, or any MediaWiki the user names), looked up
    character by character: infobox gender and aliases, the first sentence as a description,
    and age hints from the lead ("is eleven years old", "an old knight");
  * Wikipedia's "List of ... characters" page, for names the scan missed and descriptions.

Results are cached next to the book as "<book>.characters-online.json", so a second lookup
is instant and works offline. apply_lookup() merges them into a Casting: it fixes sex and
age guesses (never what the user set by hand), adds aliases, merges two scanned names that
the wiki says are the same person (e.g. "Alayne" is Sansa Stark), adds descriptions, and
adds characters the scan missed.
"""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

USER_AGENT = 'audiblez-character-lookup/1.0 (https://github.com/flesheatingbug/audiblez)'
CACHE_SUFFIX = '.characters-online.json'
TIMEOUT = 20


# --------------------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------------------

class LookupError_(Exception):
    pass


def _get_json(url, params, retries=3):
    query = urllib.parse.urlencode({**params, 'format': 'json', 'formatversion': 2})
    req = urllib.request.Request(f'{url}?{query}', headers={'User-Agent': USER_AGENT,
                                                             'Accept': 'application/json'})
    delay = 2.0
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                body = resp.read().decode('utf-8', 'replace')
            return json.loads(body)
        except urllib.error.HTTPError as e:
            if e.code in (429, 503) and attempt < retries - 1:   # rate limited: back off and retry
                time.sleep(delay)
                delay *= 2
                continue
            raise LookupError_(f'{url}: HTTP {e.code}') from e
        except ValueError as e:   # not JSON: not a MediaWiki API (e.g. a missing Fandom wiki)
            raise LookupError_(f'{url}: not a wiki API') from e
        except OSError as e:
            if attempt < retries - 1:
                time.sleep(delay)
                continue
            raise LookupError_(f'{url}: {e}') from e
    raise LookupError_(f'{url}: gave up')


def api_url(wiki):
    """'iceandfire.fandom.com', 'https://awoiaf.westeros.org/index.php/X' -> the api.php URL."""
    wiki = wiki.strip()
    if not wiki.startswith('http'):
        wiki = 'https://' + wiki
    p = urllib.parse.urlparse(wiki)
    if p.path.endswith('api.php'):
        return f'{p.scheme}://{p.netloc}{p.path}'
    if 'wikipedia.org' in p.netloc or 'fandom.com' in p.netloc:
        return f'{p.scheme}://{p.netloc}/api.php' if 'fandom.com' in p.netloc else f'{p.scheme}://{p.netloc}/w/api.php'
    # other MediaWikis: try the common locations
    return f'{p.scheme}://{p.netloc}/api.php'


def wiki_exists(api):
    try:
        data = _get_json(api, {'action': 'query', 'meta': 'siteinfo'}, retries=1)
        return bool(data.get('query', {}).get('general'))
    except LookupError_:
        return False


# --------------------------------------------------------------------------------------
# Wikitext cleaning
# --------------------------------------------------------------------------------------

def _strip_templates(text):
    """Remove {{...}} templates (nested)."""
    out, depth, i = [], 0, 0
    while i < len(text):
        if text.startswith('{{', i):
            depth += 1
            i += 2
        elif text.startswith('}}', i) and depth:
            depth -= 1
            i += 2
        else:
            if depth == 0:
                out.append(text[i])
            i += 1
    return ''.join(out)


def clean_wikitext(text):
    text = re.sub(r'<ref[^>]*/>', '', text)
    text = re.sub(r'<ref[^>]*>.*?</ref>', '', text, flags=re.S)
    text = re.sub(r'<small>.*?</small>', '', text, flags=re.S)
    text = re.sub(r'<br\s*/?>', '; ', text)
    text = _strip_templates(text)
    text = re.sub(r'\[\[(?:File|Image|Category):[^\]]*\]\]', '', text)
    text = re.sub(r'\[\[[^\]|]*\|([^\]]*)\]\]', r'\1', text)
    text = re.sub(r'\[\[([^\]]*)\]\]', r'\1', text)
    text = re.sub(r'\[https?://\S+ ([^\]]*)\]', r'\1', text)
    text = re.sub(r"'{2,}", '', text)
    text = re.sub(r'<[^>]+>', '', text)
    text = text.replace('&nbsp;', ' ')
    return re.sub(r'[ \t]+', ' ', text).strip()


def parse_infobox(wikitext):
    """Return ({field: raw value}, text after the infobox) for the first {{Infobox ...}}."""
    m = re.search(r'\{\{\s*Infobox', wikitext, re.I)
    if not m:
        return {}, wikitext
    depth, i = 0, m.start()
    while i < len(wikitext):
        if wikitext.startswith('{{', i):
            depth += 1
            i += 2
            continue
        if wikitext.startswith('}}', i):
            depth -= 1
            i += 2
            if depth == 0:
                break
            continue
        i += 1
    body = wikitext[m.end():i - 2]
    fields, depth, cur = {}, 0, ''
    parts = []
    j = 0
    while j < len(body):   # split on top-level '|'
        two = body[j:j + 2]
        if two in ('{{', '[['):
            depth += 1
            cur += two
            j += 2
            continue
        if two in ('}}', ']]'):
            depth -= 1
            cur += two
            j += 2
            continue
        if body[j] == '|' and depth == 0:
            parts.append(cur)
            cur = ''
        else:
            cur += body[j]
        j += 1
    parts.append(cur)
    for p in parts:
        if '=' in p:
            k, v = p.split('=', 1)
            fields[k.strip().lower()] = v.strip()
    return fields, wikitext[i:]


# --------------------------------------------------------------------------------------
# Reading a character page
# --------------------------------------------------------------------------------------

AGE_WORDS_ONLINE = [
    (r'\b(?:infant|baby|toddler)\b', 'child'),
    (r'\b(?:is|was) (?:a|an) (?!only |eldest |youngest |middle |first |second |third )(?:\w+ )?(?:boy|girl|child)\b', 'child'),
    (r'\b(?:teenage|adolescent|young (?:man|woman|lady|knight|squire))\b', 'young adult'),
    (r'\b(?:is|was) (?:a|an|the) (?:\w+ )?squire\b', 'young adult'),
    (r'\b(?:is|was) (?:a|an|the) (?:\w+ )?(?:old|elderly|aged|aging|grey-haired|white-haired|ancient)\b', 'elderly'),
]
NUMBER_WORDS = dict(one=1, two=2, three=3, four=4, five=5, six=6, seven=7, eight=8, nine=9, ten=10, eleven=11,
                    twelve=12, thirteen=13, fourteen=14, fifteen=15, sixteen=16, seventeen=17, eighteen=18,
                    nineteen=19, twenty=20, thirty=30, forty=40, fifty=50, sixty=60, seventy=70, eighty=80)


def _sex_from(fields, lead):
    g = clean_wikitext(fields.get('gender', '') or fields.get('sex', '')).lower()
    if g.startswith('f') or 'female' in g or g == 'woman':
        return 'female', 0.98
    if g.startswith('m') or 'male' in g or g == 'man':
        return 'male', 0.98
    # Sentences that start with "He"/"She" nearly always mean the page's subject.
    he_start = len(re.findall(r'(?:^|[.!?]\s+)He\b', lead))
    she_start = len(re.findall(r'(?:^|[.!?]\s+)She\b', lead))
    if he_start != she_start:
        return ('male' if he_start > she_start else 'female'), 0.9
    he = len(re.findall(r'\b(?:he|his|him|himself)\b', lead, re.I))
    she = len(re.findall(r'\b(?:she|her|hers|herself)\b', lead, re.I))
    if he + she >= 3 and max(he, she) / (he + she) >= 0.75:
        return ('male' if he > she else 'female'), 0.85
    # "X is the eldest daughter of ...": the noun right after "is/was (a|the) ..."
    m = re.search(r'\b(?:is|was)\s+(?:a|an|the)\s+(?:[\w-]+\s+){0,3}?'
                  r'(daughter|wife|mother|sister|queen|lady|princess|woman|girl|widow|maid|'
                  r'septa|son|husband|father|brother|king|lord|prince|knight|man|boy|ser|maester|septon|khal)\b', lead[:400], re.I)
    if m:
        female = m.group(1).lower() in ('daughter', 'wife', 'mother', 'sister', 'queen', 'lady', 'princess',
                                        'woman', 'girl', 'widow', 'maid', 'septa')
        return ('female' if female else 'male'), 0.75
    return 'unknown', 0.0


def _age_from(lead):
    m = re.search(r'\b(\d{1,2}|' + '|'.join(NUMBER_WORDS) + r')[- ]years?[- ]old\b', lead, re.I)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else NUMBER_WORDS[m.group(1).lower()]
        if re.match(r'\s+(?:at the start|when|in)\b', lead[m.end():]):
            n += 3   # "eleven years old when the first book begins": series move on, later books are older
        group = 'child' if n < 13 else 'young adult' if n < 25 else 'adult' if n < 60 else 'elderly'
        return group, 0.8
    first = lead[:400]
    for pattern, group in AGE_WORDS_ONLINE:
        if re.search(pattern, first, re.I):
            return group, 0.6
    return 'unknown', 0.0


def _aliases_from(fields, lead, title):
    aliases = []
    for key in ('alias', 'aliases', 'nickname', 'nicknames', 'other names', 'othernames', 'also known as', 'aka'):
        if key in fields:
            for a in re.split(r'[;\n*]+', clean_wikitext(fields[key])):
                a = a.strip(' ,."\'')
                if a and len(a) < 40:
                    aliases.append(a)
    # bold names in the first sentence: "'''Sansa Stark''', also known as '''Alayne Stone'''"
    for b in re.findall(r"'''([^']{2,40})'''", lead[:600]):
        b = clean_wikitext(b)
        if b and b != title:
            aliases.append(b)
    seen, out = set(), []
    for a in aliases:
        if a.lower() not in seen and a.lower() != title.lower():
            seen.add(a.lower())
            out.append(a)
    return out


def _first_sentences(text, n=2, limit=300):
    text = re.sub(r'\s+', ' ', text).strip()
    parts = re.split(r'(?<=[.!?])\s+(?=[A-Z])', text)
    out = ' '.join(parts[:n])
    return out if len(out) <= limit else out[:limit].rsplit(' ', 1)[0] + '…'


def read_character_page(api, title):
    """Fetch one wiki page and turn it into an entry dict."""
    data = _get_json(api, {'action': 'parse', 'page': title, 'prop': 'wikitext', 'section': 0, 'redirects': 1})
    parse = data.get('parse') or {}
    wikitext = parse.get('wikitext') or ''
    if isinstance(wikitext, dict):
        wikitext = wikitext.get('*', '')
    real_title = parse.get('title', title)
    fields, rest = parse_infobox(wikitext)
    lead_raw = rest.strip()
    lead = clean_wikitext(lead_raw)
    sex, sex_conf = _sex_from(fields, lead)
    age, age_conf = _age_from(lead)
    return dict(title=real_title, aliases=_aliases_from(fields, lead_raw, real_title), sex=sex,
                sex_confidence=sex_conf, age=age, age_confidence=age_conf,
                description=_first_sentences(lead), url=api.replace('api.php', 'wiki/') +
                urllib.parse.quote(real_title.replace(' ', '_')))


def search_page(api, name):
    """Best page title for a character name, or None."""
    data = _get_json(api, {'action': 'query', 'list': 'search', 'srsearch': name, 'srlimit': 5,
                           'srnamespace': 0})
    hits = [h['title'] for h in data.get('query', {}).get('search', [])]
    words = [w.lower() for w in re.findall(r"[\w'’-]+", name)]
    for h in hits:
        hw = h.lower()
        if all(w in hw for w in words) and not re.search(r'\b(?:chapter|episode|season|house|family)\b|[ivx]+ -', hw):
            return h
    return None


# --------------------------------------------------------------------------------------
# Finding the wiki
# --------------------------------------------------------------------------------------

def _slug_candidates(*names):
    """'A Song of Ice and Fire' -> asongoficeandfire, songoficeandfire, iceandfire, ..."""
    out = []
    for name in names:
        words = [w for w in re.findall(r'[a-z0-9]+', (name or '').lower())]
        if not words:
            continue
        n = len(words)
        for length in range(n, 0, -1):
            for start in range(0, n - length + 1):
                part = words[start:start + length]
                if part[0] in ('a', 'an', 'the', 'of', 'and') or part[-1] in ('of', 'and', 'the', 'a'):
                    continue
                slug = ''.join(part)
                if len(slug) >= 5 and slug not in out:
                    out.append(slug)
    return out[:12]


def find_fandom_wiki(title, series, probe_names, progress=None):
    """Try likely Fandom wikis; return the api URL that knows most of probe_names."""
    best, best_hits = None, 0
    for slug in _slug_candidates(series, title):
        api = f'https://{slug}.fandom.com/api.php'
        if progress:
            progress(f'Looking for a wiki: {slug}.fandom.com')
        if not wiki_exists(api):
            continue
        hits = 0
        for name in probe_names[:4]:
            try:
                if search_page(api, name):
                    hits += 1
            except LookupError_:
                pass
        if hits > best_hits:
            best, best_hits = api, hits
        if hits >= min(3, len(probe_names)):
            break
    return best if best_hits >= 2 or (best_hits and len(probe_names) < 3) else None


# --------------------------------------------------------------------------------------
# Wikipedia "List of ... characters"
# --------------------------------------------------------------------------------------

WIKIPEDIA_API = 'https://en.wikipedia.org/w/api.php'


def wikipedia_character_list(title, series, author, progress=None):
    """Entries from Wikipedia's list-of-characters page for the book or series, if there is one."""
    for q in [f'List of {series} characters' if series else None, f'List of {title} characters',
              f'{series or title} characters {author}']:
        if not q:
            continue
        if progress:
            progress(f'Searching Wikipedia: {q}')
        try:
            data = _get_json(WIKIPEDIA_API, {'action': 'query', 'list': 'search', 'srsearch': q, 'srlimit': 5})
        except LookupError_:
            continue
        hits = [h['title'] for h in data.get('query', {}).get('search', [])]
        for hit in hits:
            if 'character' in hit.lower() and _about_book(hit, title, series):
                return _parse_list_page(hit)
        # No list page: the novel's own article often has a "Characters" section
        for hit in hits:
            if title and hit.lower() in (title.lower(), f'{title} (novel)'.lower()):
                entries = _parse_list_page(hit, only_characters_section=True)
                if entries:
                    return entries
    return []


def _about_book(page_title, title, series):
    """Is a "List of X characters" page about this book or series (and not some TV show)?"""
    page = page_title.lower()
    for name in (series, title):
        words = [w for w in re.findall(r'[a-z0-9]+', (name or '').lower()) if w not in ('a', 'an', 'the', 'of', 'and')]
        if words and all(w in page for w in words):
            return True
    return False


def _characters_section(wikitext):
    m = re.search(r'^(={2,4})\s*(?:Main |Principal )?Characters?\b[^=\n]*\1\s*$', wikitext, re.M | re.I)
    if not m:
        return ''
    level = len(m.group(1))
    end = re.compile(r'^={2,%d}[^=]' % level, re.M).search(wikitext, m.end())
    return wikitext[m.end():end.start() if end else len(wikitext)]


def _parse_list_page(page, only_characters_section=False):
    data = _get_json(WIKIPEDIA_API, {'action': 'parse', 'page': page, 'prop': 'wikitext', 'redirects': 1})
    wikitext = (data.get('parse') or {}).get('wikitext') or ''
    if only_characters_section:
        wikitext = _characters_section(wikitext)
    return parse_list_wikitext(wikitext, 'https://en.wikipedia.org/wiki/' + urllib.parse.quote(page.replace(' ', '_')))


def parse_list_wikitext(wikitext, url=''):
    """Character entries from a list page: headings (=== Name ===) or list items (* '''Name''' - text)."""
    wikitext = wikitext.replace('&nbsp;', ' ')
    entries, seen = [], set()

    def add(name, body):
        name = re.sub(r'\s*\([^)]*\)\s*$', '', name).strip()   # "Jon Snow (character)"
        if _looks_like_name(name) and body and name.lower() not in seen:
            seen.add(name.lower())
            entries.append(_entry_from_text(name, body, url))

    for m in re.finditer(r'^(={2,5})\s*([^=\n]+?)\s*\1\s*$\n(.*?)(?=^={2,5}[^=]|\Z)', wikitext, re.M | re.S):
        add(clean_wikitext(m.group(2)), clean_wikitext(m.group(3)))
    for line in re.findall(r'^[;*:]+[ \t]*(.+)$', wikitext, re.M):
        bold = re.match(r"'''(.+?)'''", line)
        if bold:
            name, rest = clean_wikitext(bold.group(1)), line[bold.end():]
        else:
            parts = re.split(r'\s+[–—-]\s+|\s*:\s+', line, maxsplit=1)
            if len(parts) < 2:
                continue
            name, rest = clean_wikitext(parts[0]), parts[1]
        add(name, clean_wikitext(rest).lstrip(' :,;–—-'))
    return entries


_NOT_NAMES = re.compile(r'\b(?:characters?|family|house|references|notes|see also|external links|overview|'
                        r'reception|adaptations?|appearances|minor|main|supporting|other|history|background|'
                        r'creation|development|cast|novels?|books?|series|bibliography|further reading)\b', re.I)


def _looks_like_name(text):
    return (2 < len(text) < 40 and text[0].isupper() and not _NOT_NAMES.search(text)
            and len(text.split()) <= 5)


def _entry_from_text(name, body, url):
    sex, sc = _sex_from({}, body)
    if sex == 'unknown':
        sex, sc = _sex_from_title(name)
    age, ac = _age_from(body)
    return dict(title=name, aliases=[], sex=sex, sex_confidence=min(sc, 0.9), age=age, age_confidence=ac,
                description=_first_sentences(body), url=url)


def _sex_from_title(name):
    first = name.split()[0].rstrip('.').lower()
    if first in ('mr', 'sir', 'ser', 'lord', 'king', 'prince', 'colonel', 'captain', 'uncle', 'father', 'brother'):
        return 'male', 0.85
    if first in ('mrs', 'miss', 'ms', 'lady', 'queen', 'princess', 'aunt', 'mother', 'sister', 'septa'):
        return 'female', 0.85
    return 'unknown', 0.0


# --------------------------------------------------------------------------------------
# Lookup + cache
# --------------------------------------------------------------------------------------

def cache_path(book_path):
    p = Path(book_path)
    return p.with_name(p.stem + CACHE_SUFFIX)


def load_cache(book_path):
    for path in (cache_path(book_path), Path.home() / '.cache' / 'audiblez' / (Path(book_path).stem + CACHE_SUFFIX)):
        if path.exists():
            try:
                return json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                pass
    return None


def save_cache(book_path, data):
    for path in (cache_path(book_path), Path.home() / '.cache' / 'audiblez' / (Path(book_path).stem + CACHE_SUFFIX)):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
            return path
        except OSError:
            continue
    return None


def lookup(names, title='', series='', author='', wiki=None, progress=None, max_names=40, pause=0.15):
    """
    Look up character names online. Returns
      {'wiki': api url or None, 'entries': {scanned name: entry}, 'extra': [entries from Wikipedia lists]}
    progress(text) is called with status lines; raise from it to cancel.
    """
    names = list(dict.fromkeys(n for n in names if n))[:max_names]
    probe = [n for n in names][:6]
    api = api_url(wiki) if wiki else None
    if api and not wiki_exists(api):
        raise LookupError_(f'No wiki found at {wiki}')
    if api is None:
        api = find_fandom_wiki(title, series, probe, progress)
    entries = {}
    if api:
        for i, name in enumerate(names, 1):
            if progress:
                progress(f'Looking up {name} ({i}/{len(names)})')
            try:
                page = search_page(api, _strip_title(name))
                if page:
                    entries[name] = read_character_page(api, page)
            except LookupError_ as e:
                print('Lookup failed for', name, e)
            time.sleep(pause)
    _prefer_alias_matches(entries)
    extra = []
    try:
        extra = wikipedia_character_list(title, series, author, progress)
    except LookupError_ as e:
        print('Wikipedia lookup failed:', e)
    return dict(wiki=api, entries=entries, extra=extra, title=title, series=series,
                fetched=time.strftime('%Y-%m-%d %H:%M'))


def _prefer_alias_matches(entries):
    """
    A one-word name can hit the wrong page: "Alayne" finds "Alayne Royce", but in the book it is
    Sansa Stark's false name ("Alayne Stone"). When another looked-up character's alias starts
    with the name, that character wins.
    """
    for name, e in list(entries.items()):
        n = _strip_title(name)
        if ' ' in n or e['title'].lower() == n.lower():
            continue
        for other_name, other in entries.items():
            if other is e or other['title'] == e['title']:
                continue
            if any(a.split()[0].lower() == n.lower() for a in other.get('aliases', []) if a.split()):
                entries[name] = other
                break


_TITLES = r'(?:Mr|Mrs|Ms|Miss|Dr|Sir|Ser|Lord|Lady|King|Queen|Prince|Princess|Maester|Septon|Septa|Captain|Uncle|Aunt)\.?\s+'


def _strip_title(name):
    return re.sub(rf'^{_TITLES}', '', name).strip()


# --------------------------------------------------------------------------------------
# Merging into a cast
# --------------------------------------------------------------------------------------

def apply_lookup(casting, result, text=None, min_mentions=5):
    """
    Merge lookup results into the cast. Returns a short summary dict.
    Characters the user edited (guessed=False) keep their sex, age and voice.
    """
    from audiblez.characters import Character
    summary = dict(updated=0, merged=[], added=[], described=0)
    entries = result.get('entries', {})

    # 1. same wiki page for two scanned names -> one person (e.g. "Alayne" and "Sansa")
    by_title = {}
    for name, e in entries.items():
        if name in casting.characters:
            by_title.setdefault(e['title'], []).append(name)
    for title, names in by_title.items():
        if len(names) < 2:
            continue
        chars = sorted((casting.characters[n] for n in names), key=lambda c: (not c.guessed, c.lines, c.mentions),
                       reverse=True)
        main, others = chars[0], chars[1:]
        for o in others:
            main.aliases = sorted(set(main.aliases) | {o.name} | set(o.aliases))
            main.mentions += o.mentions
            main.lines += o.lines
            del casting.characters[o.name]
            summary['merged'].append((o.name, main.name))

    # 2. update each character from its entry
    for name, e in entries.items():
        c = casting.characters.get(name)
        if c is None:
            continue
        changed = False
        if c.guessed and e.get('sex') in ('male', 'female') and e.get('sex_confidence', 0) > c.sex_confidence:
            changed |= c.sex != e['sex']
            c.sex, c.sex_confidence = e['sex'], e['sex_confidence']
        if c.guessed and e.get('age') not in (None, 'unknown') and e.get('age_confidence', 0) > c.age_confidence:
            changed |= c.age != e['age']
            c.age, c.age_confidence = e['age'], e['age_confidence']
        new_aliases = [a for a in e.get('aliases', []) + [e['title']]
                       if a != c.name and a not in c.aliases and (text is None or a in text)]
        if new_aliases:
            c.aliases = c.aliases + new_aliases
        if e.get('description') and not c.description:
            c.description = e['description']
            summary['described'] += 1
        c.source = e.get('url', '')
        summary['updated'] += changed

    # 3. names the scan missed (from Wikipedia lists), if they appear in the book
    known = set()
    for c in casting.characters.values():
        known |= {c.name.lower(), *[a.lower() for a in c.aliases]}
        known |= {w.lower() for w in c.name.split() if len(w) > 3}
    for e in result.get('extra', []):
        name = e['title']
        bare = _strip_title(name)
        first = bare.split()[0] if bare else name
        if name.lower() in known or bare.lower() in known or first.lower() in known:
            continue
        count = len(re.findall(rf'\b{re.escape(first)}\b', text)) if text else 0
        if count < min_mentions:
            continue
        casting.characters[name] = Character(
            name=name, mentions=count, sex=e.get('sex', 'unknown'), sex_confidence=e.get('sex_confidence', 0),
            age=e.get('age') if e.get('age') != 'unknown' else 'adult', age_confidence=e.get('age_confidence', 0.3),
            aliases=[a for a in dict.fromkeys([bare, first]) if a != name], description=e.get('description', ''),
            source=e.get('url', ''))
        known |= {name.lower(), first.lower()}
        summary['added'].append(name)
    return summary


def summary_text(summary, result):
    parts = []
    if result.get('wiki'):
        parts.append(f"Wiki: {urllib.parse.urlparse(result['wiki']).netloc}")
    parts.append(f"{len(result.get('entries', {}))} characters found online")
    if summary['updated']:
        parts.append(f"{summary['updated']} sex/age guesses corrected")
    if summary['merged']:
        parts.append('merged ' + ', '.join(f'{a} → {b}' for a, b in summary['merged']))
    if summary['added']:
        parts.append(f"added {len(summary['added'])} the scan missed: " + ', '.join(summary['added'][:8]))
    return '. '.join(parts) + '.'


# --------------------------------------------------------------------------------------
# Book metadata + one-call helpers for the GUI and CLI
# --------------------------------------------------------------------------------------

def book_info(book):
    """Title, author and series of an ebooklib book (series from calibre or EPUB 3 metadata)."""
    def first(ns, name):
        try:
            items = book.get_metadata(ns, name)
        except Exception:
            items = []
        return items[0][0] if items and items[0][0] else ''
    series = ''
    try:
        for value, attrs in book.get_metadata('OPF', None):
            attrs = attrs or {}
            if attrs.get('name') == 'calibre:series' and attrs.get('content'):
                series = attrs['content']
                break
            if attrs.get('property') == 'belongs-to-collection' and value:
                series = value
                break
    except Exception:
        pass
    return dict(title=first('DC', 'title'), author=first('DC', 'creator'), series=series)


def enrich_casting(casting, book_path, info, texts, wiki=None, refresh=False, progress=None):
    """
    Look the cast up online (or reuse the saved results), merge into the casting and re-pick voices
    for characters whose sex/age changed. Returns (summary, result, from_cache).
    """
    from audiblez.characters import auto_cast
    result, from_cache = None, False
    if book_path and not refresh:
        cached = load_cache(book_path)
        if cached and (not wiki or (cached.get('wiki') or '') == api_url(wiki)):
            result, from_cache = cached, True
    if result is None:
        names = sorted(casting.characters, key=lambda n: -(casting.characters[n].lines * 3 +
                                                             casting.characters[n].mentions))
        result = lookup(names, title=info.get('title', ''), series=info.get('series', ''),
                        author=info.get('author', ''), wiki=wiki, progress=progress)
        if book_path and (result['entries'] or result['extra']):
            save_cache(book_path, result)
    text = '\n'.join(texts) if not isinstance(texts, str) else texts
    summary = apply_lookup(casting, result, text=text)
    auto_cast(casting)
    return summary, result, from_cache


def enrich_book_casting(epub_path, casting, wiki=None, refresh=False):
    """CLI helper: read the epub's metadata and chapters, then enrich_casting()."""
    from ebooklib import epub
    from audiblez.core import find_document_chapters_and_extract_texts, find_good_chapters
    book = epub.read_epub(epub_path)
    texts = [c.extracted_text for c in find_good_chapters(find_document_chapters_and_extract_texts(book))]
    info = book_info(book)
    print(f"Looking up characters online for {info['title']!r}"
          + (f" ({info['series']})" if info['series'] else '') + '…')
    summary, result, cached = enrich_casting(casting, epub_path, info, texts, wiki=wiki, refresh=refresh,
                                             progress=print)
    print(('(saved results) ' if cached else '') + summary_text(summary, result))
    return summary
