#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# audiblez - A program to convert e-books into audiobooks using
# Kokoro-82M model for high-quality text-to-speech synthesis.
# by Claudio Santini 2025 - https://claudio.uk
import os
import traceback
from glob import glob

import torch.cuda
import spacy
import ebooklib
import soundfile
import numpy as np
import time
import shutil
import subprocess
import platform
import re
from io import StringIO
from types import SimpleNamespace
from tabulate import tabulate
from pathlib import Path
from string import Formatter
from bs4 import BeautifulSoup
from kokoro import KPipeline
from ebooklib import epub
from pick import pick

from audiblez import pronunciation

sample_rate = 24000


def ensure_spacy_model(name):
    """
    Install a spaCy model into the Python that is running audiblez.

    spacy.cli.download can install into the wrong environment (with uv-made venvs it runs
    `uv pip install` without --python, which lands in whatever venv uv finds first), so we
    check afterwards and fall back to installing the wheel into sys.executable ourselves.
    """
    import importlib
    import sys
    if spacy.util.is_package(name):
        return
    print(f"Downloading Spacy model {name}...")
    try:
        spacy.cli.download(name)
    except BaseException as e:  # download() calls sys.exit on failure
        print(f'spacy download of {name} failed: {e}')
    importlib.invalidate_caches()
    if spacy.util.is_package(name):
        return
    try:
        from spacy.cli.download import get_compatibility, get_version
        version = get_version(name, get_compatibility())
    except Exception:
        version = '3.8.0'
    url = (f'https://github.com/explosion/spacy-models/releases/download/'
           f'{name}-{version}/{name}-{version}-py3-none-any.whl')
    if shutil.which('uv'):
        cmd = ['uv', 'pip', 'install', '--python', sys.executable, url]
    else:
        cmd = [sys.executable, '-m', 'pip', 'install', url]
    print('Installing', name, 'with:', ' '.join(cmd))
    subprocess.run(cmd, check=False)
    importlib.invalidate_caches()
    if not spacy.util.is_package(name):
        print(f'Could not install the spaCy model {name}. Install it by hand with:\n  {" ".join(cmd)}')


def load_spacy():
    ensure_spacy_model("xx_ent_wiki_sm")


def make_pipeline(lang_code):
    """KPipeline for a language, making sure the spaCy model Kokoro's English G2P needs is installed."""
    if lang_code in 'ab':
        ensure_spacy_model('en_core_web_sm')
    return KPipeline(lang_code=lang_code, repo_id='hexgrad/Kokoro-82M')


def set_espeak_library():
    """Find the espeak library path"""
    try:

        if os.environ.get('ESPEAK_LIBRARY'):
            library = os.environ['ESPEAK_LIBRARY']
        elif platform.system() == 'Darwin':
            from subprocess import check_output
            try:
                cellar = Path(check_output(["brew", "--cellar"], text=True).strip())
                pattern = cellar / "espeak-ng" / "*" / "lib" / "*.dylib"
                if not (library := next(iter(glob(str(pattern))), None)):
                    raise RuntimeError("No espeak-ng library found; please set the path manually")
            except (subprocess.CalledProcessError, FileNotFoundError) as e:
                raise RuntimeError("Cannot locate Homebrew Cellar. Is 'brew' installed and in PATH?") from e
        elif platform.system() == 'Linux':
            # Debian/Ubuntu: /usr/lib/x86_64-linux-gnu/, Arch: /usr/lib/, Fedora: /usr/lib64/
            candidates = []
            for pattern in ('/usr/lib/*/libespeak-ng.so*', '/usr/lib/libespeak-ng.so*', '/usr/lib64/libespeak-ng.so*',
                            '/usr/local/lib/libespeak-ng.so*', '/usr/lib/*/libespeak-ng*', '/usr/lib/libespeak-ng*'):
                candidates += sorted(glob(pattern))
            if candidates:
                library = candidates[0]
            else:
                # Fall back to the copy bundled with the espeakng-loader package (a kokoro dependency).
                import espeakng_loader
                library = espeakng_loader.get_library_path()
        elif platform.system() == 'Windows':
            library = 'C:\\Program Files*\\eSpeak NG\\libespeak-ng.dll'
        else:
            print('Unsupported OS, please set the espeak library path manually')
            return
        print('Using espeak library:', library)
        from phonemizer.backend.espeak.wrapper import EspeakWrapper
        EspeakWrapper.set_library(library)
    except Exception:
        traceback.print_exc()
        print("Error finding espeak-ng library:")
        print("Probably you haven't installed espeak-ng.")
        print("On Mac: brew install espeak-ng")
        print("On Linux: sudo apt install espeak-ng")


def main(file_path, voice, pick_manually, speed, output_folder='.',
         max_chapters=None, max_sentences=None, selected_chapters=None, post_event=None,
         pronunciations=None, pronunciations_file=None, casting=None, stop_event=None):
    """
    casting: optional audiblez.characters.Casting with per-character voices/pitch.
    stop_event: optional threading.Event; when set, synthesis stops after the current sentence
    and everything made so far stays on disk. Calling main again with the same settings resumes.
    Returns 'finished' or 'stopped'.
    """
    if post_event: post_event('CORE_STARTED')
    if pronunciations is None:
        pronunciations = pronunciation.load_for_book(file_path, pronunciations_file)
    load_spacy()
    if output_folder != '.':
        Path(output_folder).mkdir(parents=True, exist_ok=True)

    filename = Path(file_path).name
    # Chapter wavs and other working files go in a subfolder; the .m4b goes in output_folder.
    work_folder = chapter_folder(output_folder, file_path)
    work_folder.mkdir(parents=True, exist_ok=True)

    extension = '.epub'
    book = epub.read_epub(file_path)
    meta_title = book.get_metadata('DC', 'title')
    title = meta_title[0][0] if meta_title else ''
    meta_creator = book.get_metadata('DC', 'creator')
    creator = meta_creator[0][0] if meta_creator else ''

    cover_maybe = find_cover(book)
    cover_image = cover_maybe.get_content() if cover_maybe else b""
    if cover_maybe:
        print(f'Found cover image {cover_maybe.file_name} in {cover_maybe.media_type} format')

    document_chapters = find_document_chapters_and_extract_texts(book)

    if not selected_chapters:
        if pick_manually is True:
            selected_chapters = pick_chapters(document_chapters)
        else:
            selected_chapters = find_good_chapters(document_chapters)
    print_selected_chapters(document_chapters, selected_chapters)
    texts = [c.extracted_text for c in selected_chapters]
    if casting:
        casting.narrator_voice = voice
        print_casting(casting)

    has_ffmpeg = shutil.which('ffmpeg') is not None
    if not has_ffmpeg:
        print('\033[91m' + 'ffmpeg not found. Please install ffmpeg to create mp3 and m4b audiobook files.' + '\033[0m')

    stats = SimpleNamespace(
        total_chars=sum(map(len, texts)),
        processed_chars=0,
        chars_per_sec=500 if torch.cuda.is_available() else 50)
    print('Started at:', time.strftime('%H:%M:%S'))
    print(f'Total characters: {stats.total_chars:,}')
    print('Total words:', len(' '.join(texts).split()))
    eta = strfdelta((stats.total_chars - stats.processed_chars) / stats.chars_per_sec)
    print(f'Estimated time remaining (assuming {stats.chars_per_sec} chars/sec): {eta}')
    set_espeak_library()
    pipeline = make_pipeline(voice[0])  # a for american or b for british etc.

    chapter_wav_files = []
    for i, chapter in enumerate(selected_chapters, start=1):
        if max_chapters and i > max_chapters: break
        text = chapter.extracted_text
        xhtml_file_name = chapter.get_name().replace(' ', '_').replace('/', '_').replace('\\', '_')
        voice_tag = f'{voice}_cast' if casting else voice
        wav_name = filename.replace(extension, f'_chapter_{i}_{voice_tag}_{xhtml_file_name}.wav')
        chapter_wav_path = work_folder / wav_name
        _adopt_legacy_files(Path(output_folder) / wav_name, chapter_wav_path)
        chapter_wav_files.append(chapter_wav_path)
        if is_usable_wav(chapter_wav_path):
            print(f'File for chapter {i} already exists. Skipping')
            stats.processed_chars += len(text)
            if post_event:
                post_event('CORE_CHAPTER_FINISHED', chapter_index=chapter.chapter_index)
            continue
        if len(text.strip()) < 10:
            print(f'Skipping empty chapter {i}')
            chapter_wav_files.remove(chapter_wav_path)
            continue
        if i == 1:
            # add intro text
            text = f'{title} – {creator}.\n\n' + text
        start_time = time.time()
        if post_event: post_event('CORE_CHAPTER_STARTED', chapter_index=chapter.chapter_index)
        store = ChunkStore(Path(str(chapter_wav_path)[:-4] + '.parts'), stop_event)
        try:
            if casting:
                audio_segments = gen_audio_segments_cast(
                    pipeline, text, casting, speed, stats, post_event=post_event, max_sentences=max_sentences,
                    pronunciations=pronunciations, store=store)
            else:
                audio_segments = gen_audio_segments(
                    pipeline, text, voice, speed, stats, post_event=post_event, max_sentences=max_sentences,
                    pronunciations=pronunciations, store=store)
        except (SynthesisStopped, KeyboardInterrupt):
            print(f'\nPaused in chapter {i}. Finished chapters and the part of this chapter done so far '
                  f'are saved in {work_folder}. Start again with the same settings to resume.')
            if post_event: post_event('CORE_STOPPED', chapter_index=chapter.chapter_index)
            return 'stopped'
        if audio_segments:
            final_audio = np.concatenate([np.asarray(a.cpu() if hasattr(a, 'cpu') else a) for a in audio_segments])
            tmp_wav = Path(str(chapter_wav_path)[:-4] + '.tmp.wav')
            soundfile.write(tmp_wav, final_audio, sample_rate)
            tmp_wav.replace(chapter_wav_path)   # never leave a half-written chapter behind
            store.done()
            end_time = time.time()
            delta_seconds = end_time - start_time
            chars_per_sec = len(text) / delta_seconds
            print('Chapter written to', chapter_wav_path)
            if post_event: post_event('CORE_CHAPTER_FINISHED', chapter_index=chapter.chapter_index)
            print(f'Chapter {i} read in {delta_seconds:.2f} seconds ({chars_per_sec:.0f} characters per second)')
        else:
            print(f'Warning: No audio generated for chapter {i}')
            chapter_wav_files.remove(chapter_wav_path)

    # Leftovers from an interrupted run can be empty; ffmpeg would choke on them.
    empty = [p for p in chapter_wav_files if not is_usable_wav(p)]
    for p in empty:
        print(f'Warning: skipping empty chapter file {p}')
    chapter_wav_files = [p for p in chapter_wav_files if p not in empty]

    if has_ffmpeg and chapter_wav_files:
        create_index_file(title, creator, chapter_wav_files, work_folder)
        create_m4b(chapter_wav_files, filename, cover_image, output_folder, post_event=post_event,
                   work_folder=work_folder)
    if post_event: post_event('CORE_FINISHED')
    return 'finished'


def print_casting(casting):
    from audiblez.characters import describe_voice
    print(f'Character voices ({casting.mode} mode, narrator {casting.narrator_voice}):')
    print(tabulate([[c.name, c.lines, c.display_sex(), c.display_age(), describe_voice(casting, c)]
                    for c in casting.characters.values()],
                   headers=['Character', 'Lines', 'Sex', 'Age', 'Voice']))


def find_cover(book):
    def is_image(item):
        return item is not None and item.media_type.startswith('image/')

    for item in book.get_items_of_type(ebooklib.ITEM_COVER):
        if is_image(item):
            return item

    # https://idpf.org/forum/topic-715
    for meta in book.get_metadata('OPF', 'cover'):
        if is_image(item := book.get_item_with_id(meta[1]['content'])):
            return item

    if is_image(item := book.get_item_with_id('cover')):
        return item

    for item in book.get_items_of_type(ebooklib.ITEM_IMAGE):
        if 'cover' in item.get_name().lower() and is_image(item):
            return item

    return None


def print_selected_chapters(document_chapters, chapters):
    ok = 'X' if platform.system() == 'Windows' else '✅'
    print(tabulate([
        [i, c.get_name(), len(c.extracted_text), ok if c in chapters else '', chapter_beginning_one_liner(c)]
        for i, c in enumerate(document_chapters, start=1)
    ], headers=['#', 'Chapter', 'Text Length', 'Selected', 'First words']))

def split_long_sentence(text, max_length=400):
    """Split a long sentence around the 500 chars, picking the first whitespace after the 500th character. """
    if len(text) <= max_length:
        return [text]
    parts = []
    while len(text) > max_length:
        split_index = text.rfind(' ', 0, max_length)
        if split_index == -1:
            split_index = max_length
        parts.append(text[:split_index].strip())
        text = text[split_index:].strip()
    if text:
        parts.append(text)
    return parts


def _load_sentencizer():
    nlp = spacy.load('xx_ent_wiki_sm')
    nlp.add_pipe('sentencizer')
    return nlp


def split_sentences(nlp, text, lang_code):
    doc = nlp(text)
    if lang_code in 'ab':
        sentences = [s.text for s in doc.sents]
    else:
        # For non-english languages, Kokoro truncates long sentences, so we split them manually
        sentences = []
        for sent in list(doc.sents):
            if len(sent.text) > 400:
                print(f'Warning: Sentence too long ({len(sent.text)} chars), splitting into smaller sentences.')
                sents = split_long_sentence(sent.text, 400)
                sentences.extend(sents)
            else:
                sentences.append(sent.text)
    return sentences


def _update_stats(stats, n_chars, post_event):
    if not stats:
        return
    stats.processed_chars += n_chars
    stats.progress = stats.processed_chars * 100 // stats.total_chars
    stats.eta = strfdelta((stats.total_chars - stats.processed_chars) / stats.chars_per_sec)
    if post_event: post_event('CORE_PROGRESS', stats=stats)
    print(f'Estimated time remaining: {stats.eta}')
    print('Progress:', f'{stats.progress}%\n')


class SynthesisStopped(Exception):
    """Raised between sentences when the user pauses; finished work is kept on disk."""


class ChunkStore:
    """
    Keeps a chapter's audio on disk while it is being made, so a paused or crashed run can
    resume mid-chapter. Sentences are saved in groups of `group` as <folder>/<n>.npy; on
    resume, saved groups are loaded instead of synthesized. Pausing checks `stop_event`
    before each sentence; the unsaved part of the current group (at most `group` sentences)
    is redone on resume.
    """

    def __init__(self, folder=None, stop_event=None, group=10):
        self.folder = Path(folder) if folder else None
        self.stop_event = stop_event
        self.group = group
        self.pending = []
        if self.folder:
            self.folder.mkdir(parents=True, exist_ok=True)

    def _path(self, g):
        return self.folder / f'{g:05d}.npy'

    def chunk(self, i, synth):
        """Audio arrays for sentence i: from disk if its group was saved, else from synth()."""
        if self.stop_event is not None and self.stop_event.is_set():
            raise SynthesisStopped()
        if self.folder is None:
            return list(synth())
        g, pos = divmod(i, self.group)
        if self._path(g).exists():
            return [np.load(self._path(g))] if pos == 0 else []
        if pos == 0:
            self.pending = []
        audio = [np.asarray(a.cpu() if hasattr(a, 'cpu') else a, dtype=np.float32) for a in synth()]
        self.pending.extend(audio)
        if pos == self.group - 1 and self.pending:
            tmp = self.folder / f'{g:05d}.tmp.npy'
            np.save(tmp, np.concatenate(self.pending))
            tmp.replace(self._path(g))
            self.pending = []
        return audio

    def done(self):
        if self.folder and self.folder.exists():
            shutil.rmtree(self.folder, ignore_errors=True)


# --------------------------------------------------------------------------------------
# ALL-CAPS words: TTS engines spell them out letter by letter ("T-H-E  E-N-D")
# --------------------------------------------------------------------------------------

# Kept as capitals, i.e. still spelled out.
ACRONYMS = {
    'AI', 'BBC', 'CEO', 'CIA', 'CD', 'DNA', 'DVD', 'EU', 'FBI', 'GPS', 'HIV', 'ID', 'IQ', 'IT', 'KGB', 'MI5', 'MI6',
    'NASA', 'NATO', 'NHS', 'NYC', 'OK', 'PC', 'PhD', 'PS', 'RAF', 'RSVP', 'SOS', 'TV', 'UFO', 'UK', 'UN', 'US', 'USA',
    'USSR', 'VIP', 'WWI', 'WWII', 'AM', 'PM', 'BC', 'AD', 'MD', 'DC', 'LA', 'UCLA', 'MIT', 'IBM', 'CPU', 'URL', 'HQ',
}
# Short words that are words, not acronyms, when written in capitals.
SHORT_WORDS = {
    'A', 'AN', 'AND', 'ARE', 'AS', 'AT', 'BE', 'BUT', 'BY', 'DO', 'FOR', 'GO', 'HE', 'HER', 'HIM', 'HIS', 'HOW',
    'IF', 'IN', 'IS', 'ITS', 'ME', 'MY', 'NO', 'NOT', 'NOW', 'OF', 'OH', 'ON', 'ONE', 'OR', 'OUT', 'SHE', 'SO',
    'THE', 'TO', 'TWO', 'UP', 'WAS', 'WE', 'WHO', 'WHY', 'YES', 'YOU', 'ALL', 'GOD', 'MAN', 'OLD', 'NEW', 'BIG',
    'RED', 'SIX', 'TEN', 'END', 'DAY', 'WAR', 'SEA', 'SKY', 'KING', 'LORD', 'LADY', 'BOOK', 'PART',
}
_ROMAN = re.compile(r'^(?=[MDCLXVI])M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})$')
_CAPS_WORD = re.compile(r"\b[A-Z][A-Z'’]*[A-Z]\b|\b[A-Z]\b")


_AMBIGUOUS = {'AM', 'PM', 'IT', 'US', 'AD', 'LA', 'MD', 'DC', 'ID', 'PS', 'PC', 'UN'}


def _soften(word, in_caps_run):
    if in_caps_run and word in _AMBIGUOUS:
        return word[0] + word[1:].lower()
    if word in ACRONYMS or _ROMAN.match(word) or word == 'I':
        return word
    if word in SHORT_WORDS or (len(word) >= 4 and re.search('[AEIOUY]', word)) or (in_caps_run and len(word) >= 2):
        return word[0] + word[1:].lower()
    return word


def soften_caps(text):
    """
    Turn ALL-CAPS words into normal words so they are read, not spelled: "THE LONG NIGHT" ->
    "The Long Night", "he was FURIOUS" -> "he was Furious". Known acronyms (FBI, NASA),
    Roman numerals and short unknown capitals (e.g. "JFK") are left alone.
    """
    if not re.search(r'[A-Z]{2}', text):
        return text
    letters = [c for c in text if c.isalpha()]
    upper = sum(c.isupper() for c in letters)
    caps_line = len(letters) >= 4 and upper / len(letters) > 0.6
    if caps_line and len(_CAPS_WORD.findall(text)) == 1:
        caps_line = False   # one capitalised word on its own, e.g. a heading "FBI"
    return _CAPS_WORD.sub(lambda m: _soften(m.group(0), caps_line), text)


def gen_audio_segments(pipeline, text, voice, speed, stats=None, max_sentences=None, post_event=None,
                       pronunciations=None, store=None):
    nlp = _load_sentencizer()
    store = store or ChunkStore()
    audio_segments = []
    lang_code = voice[0]
    sentences = split_sentences(nlp, text, lang_code)

    for i, sent_text in enumerate(sentences):
        if max_sentences and i > max_sentences: break
        spoken_text = pronunciation.apply(soften_caps(sent_text), pronunciations, lang_code)
        audio_segments.extend(store.chunk(i, lambda: [
            audio for _, _, audio in pipeline(spoken_text, voice=voice, speed=speed, split_pattern=r'\n\n\n')]))
        _update_stats(stats, len(sent_text), post_event)
    return audio_segments


_ABBREV_END = re.compile(r'\b(?:Mr|Mrs|Ms|Dr|St|Mt|Jr|Sr|Prof|Rev|Gen|Col|Capt|Lt|Sgt|vs|etc|[A-Z])\.$')


def split_english(text):
    """Sentence split that keeps 'Mr. Darcy' and 'J. R. R.' together."""
    out, start = [], 0
    for m in re.finditer(r'[.!?…]+["”’)\]]*\s+(?=["“‘(]?[A-Z0-9])', text):
        if _ABBREV_END.search(text[start:m.start() + 1].rstrip('"”’)]')):
            continue
        out.append(text[start:m.end()].strip())
        start = m.end()
    if text[start:].strip():
        out.append(text[start:].strip())
    return out


def smooth_edges(parts, lead=0.05, tail=0.2, fade=0.01, threshold=0.004):
    """
    Join one sentence's audio and tidy its edges, so that switching between voices doesn't
    click or stutter: trim silence down to `lead`/`tail` seconds (voices differ in how much
    they leave) and fade the first and last `fade` seconds (resampled, pitch-shifted audio
    can start or end mid-wave).
    """
    parts = [np.asarray(p.cpu() if hasattr(p, 'cpu') else p, dtype=np.float32).reshape(-1)
             for p in parts if p is not None]
    if not parts:
        return []
    audio = np.concatenate(parts)
    if not len(audio):
        return []
    loud = np.flatnonzero(np.abs(audio) > threshold)
    if len(loud):
        start = max(0, loud[0] - int(lead * sample_rate))
        end = min(len(audio), loud[-1] + 1 + int(tail * sample_rate))
        audio = audio[start:end].copy()
    n = min(int(fade * sample_rate), len(audio) // 2)
    if n:
        ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
        audio[:n] *= ramp
        audio[-n:] *= ramp[::-1]
    return [audio]


def gen_audio_segments_cast(pipeline, text, casting, speed, stats=None, max_sentences=None, post_event=None,
                            pronunciations=None, store=None):
    """
    Like gen_audio_segments, but splits the text into narration and dialogue, reads each
    character's lines with their own voice / pitch. Pronunciations are applied after the
    dialogue split, so speaker names in the text still match the cast.
    Characters whose voice is in another language get their own KPipeline.
    """
    from audiblez.characters import split_dialogue, synth_pitched, prepare_voice
    nlp = _load_sentencizer()
    pipelines = {pipeline.lang_code: pipeline}
    store = store or ChunkStore()
    audio_segments = []
    n_sent = 0
    for seg in split_dialogue(text, casting):
        character = casting.characters.get(seg.speaker) if seg.is_dialogue else None
        if seg.is_dialogue and character is None and casting.unknown_speaker_voice:
            voice, pitch = casting.unknown_speaker_voice, casting.unknown_speaker_pitch
        else:
            voice, pitch = casting.voice_for(character)
        lang_code = voice[0]
        if lang_code not in pipelines:
            pipelines[lang_code] = make_pipeline(lang_code)
        pipe = pipelines[lang_code]
        voice = prepare_voice(pipe, voice)   # blends like "bm_george:65+bm_lewis:35"
        # Sentence-sized chunks keep pausing responsive; English uses a splitter that keeps "Mr. Darcy".
        chunks = split_english(seg.text) if lang_code in 'ab' else split_sentences(nlp, seg.text, lang_code)
        for sent_text in chunks:
            if max_sentences and n_sent >= max_sentences: return audio_segments
            spoken = pronunciation.apply(soften_caps(sent_text), pronunciations, lang_code)

            def synth(pipe=pipe, spoken=spoken, voice=voice, pitch=pitch):
                if not re.search(r'\w', spoken):
                    return []   # a stray dash or quote between voices: Kokoro makes a blip of it
                if pitch:
                    return smooth_edges(synth_pitched(pipe, spoken, voice, speed, pitch))
                return smooth_edges([a for _, _, a in pipe(spoken, voice=voice, speed=speed,
                                                           split_pattern=r'\n\n\n')])
            audio_segments.extend(store.chunk(n_sent, synth))
            n_sent += 1
            _update_stats(stats, len(sent_text), post_event)
    return audio_segments


def gen_text(text, voice='af_heart', output_file='text.wav', speed=1, play=False, pronunciations=None):
    lang_code = voice[:1]
    pipeline = make_pipeline(lang_code)
    load_spacy()
    audio_segments = gen_audio_segments(pipeline, text, voice=voice, speed=speed, pronunciations=pronunciations)
    final_audio = np.concatenate(audio_segments)
    soundfile.write(output_file, final_audio, sample_rate)
    if play:
        subprocess.run(['ffplay', '-autoexit', '-nodisp', output_file])


def find_document_chapters_and_extract_texts(book):
    """Returns every chapter that is an ITEM_DOCUMENT and enriches each chapter with extracted_text."""
    document_chapters = []
    for chapter in book.get_items():
        if chapter.get_type() != ebooklib.ITEM_DOCUMENT:
            continue
        xml = chapter.get_body_content()
        soup = BeautifulSoup(xml, features='lxml')
        chapter.extracted_text = ''
        html_content_tags = ['title', 'p', 'h1', 'h2', 'h3', 'h4', 'li']
        for text in [c.text.strip() for c in soup.find_all(html_content_tags) if c.text]:
            if not text.endswith('.'):
                text += '.'
            chapter.extracted_text += text + '\n'
        document_chapters.append(chapter)
    for i, c in enumerate(document_chapters):
        c.chapter_index = i  # this is used in the UI to identify chapters
    return document_chapters


def find_chapter_titles(book, document_chapters):
    """Give each chapter a human title in chapter.display_title (or '' when none is found).
    Uses the book's table of contents first, then the chapter's first h1-h3 heading,
    then a short first line of text (many books start a chapter with just 'BRIENNE')."""
    def strip_href(href):
        return (href or '').split('#', 1)[0]

    toc = {}

    def walk(entries):
        for entry in entries:
            if isinstance(entry, (tuple, list)) and len(entry) == 2:
                section, children = entry
                href = strip_href(getattr(section, 'href', ''))
                if href and getattr(section, 'title', None):
                    toc.setdefault(href, section.title)
                walk(children)
            else:
                href = strip_href(getattr(entry, 'href', ''))
                if href and getattr(entry, 'title', None):
                    toc.setdefault(href, entry.title)

    try:
        walk(book.toc or [])
    except Exception:
        traceback.print_exc()

    def lookup(name):
        if name in toc:
            return toc[name]
        for href, title in toc.items():  # hrefs are relative to the nav file; compare file names
            if href.endswith('/' + name) or name.endswith('/' + href) or os.path.basename(href) == os.path.basename(name):
                return title
        return ''

    for c in document_chapters:
        title = lookup(c.get_name()).strip()
        if not title:
            try:
                soup = BeautifulSoup(c.get_body_content(), features='lxml')
                h = soup.find(['h1', 'h2', 'h3'])
                title = h.get_text(' ', strip=True) if h else ''
            except Exception:
                title = ''
        if not title:
            first = c.extracted_text.strip().split('\n', 1)[0].strip().rstrip('.')
            if 0 < len(first) <= 40 and len(first.split()) <= 6:
                title = first
        title = ' '.join(title.split())
        if title.isupper() and len(title) > 3:
            title = title.title()
        c.display_title = title[:80]
    return document_chapters


def is_chapter(c):
    name = c.get_name().lower()
    has_min_len = len(c.extracted_text) > 100
    title_looks_like_chapter = bool(
        'chapter' in name.lower()
        or re.search(r'part_?\d{1,3}', name)
        or re.search(r'split_?\d{1,3}', name)
        or re.search(r'ch_?\d{1,3}', name)
        or re.search(r'chap_?\d{1,3}', name)
    )
    return has_min_len and title_looks_like_chapter


def chapter_beginning_one_liner(c, chars=20):
    s = c.extracted_text[:chars].strip().replace('\n', ' ').replace('\r', ' ')
    return s + '…' if len(s) > 0 else ''


def find_good_chapters(document_chapters):
    chapters = [c for c in document_chapters if c.get_type() == ebooklib.ITEM_DOCUMENT and is_chapter(c)]
    if len(chapters) == 0:
        print('Not easy to recognize the chapters, defaulting to all non-empty documents.')
        chapters = [c for c in document_chapters if c.get_type() == ebooklib.ITEM_DOCUMENT and len(c.extracted_text) > 10]
    return chapters


def pick_chapters(chapters):
    # Display the document name, the length and first 50 characters of the text
    chapters_by_names = {
        f'{c.get_name()}\t({len(c.extracted_text)} chars)\t[{chapter_beginning_one_liner(c, 50)}]': c
        for c in chapters}
    title = 'Select which chapters to read in the audiobook'
    ret = pick(list(chapters_by_names.keys()), title, multiselect=True, min_selection_count=1)
    selected_chapters_out_of_order = [chapters_by_names[r[0]] for r in ret]
    selected_chapters = [c for c in chapters if c in selected_chapters_out_of_order]
    return selected_chapters


def strfdelta(tdelta, fmt='{D:02}d {H:02}h {M:02}m {S:02}s'):
    remainder = int(tdelta)
    f = Formatter()
    desired_fields = [field_tuple[1] for field_tuple in f.parse(fmt)]
    possible_fields = ('W', 'D', 'H', 'M', 'S')
    constants = {'W': 604800, 'D': 86400, 'H': 3600, 'M': 60, 'S': 1}
    values = {}
    for field in possible_fields:
        if field in desired_fields and field in constants:
            values[field], remainder = divmod(remainder, constants[field])
    return f.format(fmt, **values)


def is_usable_wav(path, min_bytes=1024):
    """A chapter wav that exists and holds more than a header (interrupted runs leave 0-byte files)."""
    p = Path(path)
    return p.exists() and p.stat().st_size >= min_bytes


def aac_encoder():
    """libfdk_aac if this ffmpeg has it (most distro builds don't), else ffmpeg's native aac."""
    try:
        out = subprocess.run(['ffmpeg', '-hide_banner', '-encoders'], capture_output=True, text=True).stdout
    except OSError:
        return 'aac'
    return 'libfdk_aac' if 'libfdk_aac' in out else 'aac'


def chapter_folder(output_folder, book_path):
    """Where a book's chapter .wav files (and resume data) go: '<output>/<book> chapters'."""
    return Path(output_folder) / f'{Path(book_path).stem} chapters'


def _adopt_legacy_files(old_wav, new_wav):
    """Older versions kept chapter wavs next to the .m4b: move them (and resume data) in."""
    for old, new in [(old_wav, new_wav),
                     (Path(str(old_wav)[:-4] + '.parts'), Path(str(new_wav)[:-4] + '.parts'))]:
        if old.exists() and not new.exists():
            try:
                shutil.move(str(old), str(new))
            except OSError:
                pass


def wav_list_file(chapter_files, output_folder, filename):
    wav_list_txt = Path(output_folder) / filename.replace('.epub', '_wav_list.txt')
    with open(wav_list_txt, 'w', encoding='utf-8') as f:
        for wav_file in chapter_files:
            # Absolute paths (ffmpeg resolves relative entries against the list's folder),
            # with single quotes escaped the way the concat demuxer expects.
            path = str(Path(wav_file).resolve()).replace("'", "'\\''")
            f.write(f"file '{path}'\n")
    return wav_list_txt


def run_ffmpeg_with_progress(args, total_seconds, on_progress=None):
    """
    Run ffmpeg, calling on_progress(percent, seconds_left) as it encodes (from -progress output).
    Returns the exit code.
    """
    import time
    cmd = [args[0], '-nostats', '-progress', 'pipe:1', *args[1:]]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, errors='replace')
    started, last = time.monotonic(), -1
    for line in proc.stdout:
        key, _, value = line.strip().partition('=')
        if key != 'out_time_us' or not value.isdigit() or not total_seconds:
            continue
        done = int(value) / 1e6
        percent = max(0, min(100, int(done * 100 / total_seconds)))
        if percent == last:
            continue
        last = percent
        elapsed = time.monotonic() - started
        left = elapsed * (total_seconds - done) / done if done > 0 else None
        if on_progress:
            on_progress(percent, left)
    return proc.wait()


def create_m4b(chapter_files, filename, cover_image, output_folder, post_event=None, work_folder=None):
    """Join the chapter wavs, encode to AAC and add chapters + cover in one ffmpeg pass."""
    work_folder = Path(work_folder or output_folder)
    final_filename = Path(output_folder) / filename.replace('.epub', '.m4b')
    chapters_txt_path = work_folder / "chapters.txt"
    wav_list_txt = wav_list_file(chapter_files, work_folder, filename)
    print('Creating M4B file...')

    cover_image_args = []
    if cover_image:
        cover_file_path = work_folder / 'cover'
        with open(cover_file_path, 'wb') as f:
            f.write(cover_image)
        cover_image_args = ['-i', f'{cover_file_path}']

    total = 0.0
    for c in chapter_files:
        try:
            total += soundfile.info(str(c)).duration
        except Exception:
            pass

    def on_progress(percent, seconds_left):
        eta = strfdelta(seconds_left) if seconds_left is not None else '…'
        print(f'M4B: {percent}%, about {eta} left')
        if post_event:
            from types import SimpleNamespace
            post_event('CORE_PROGRESS', stats=SimpleNamespace(progress=percent, eta=eta, stage='Creating M4B'))

    tmp_file = final_filename.with_name(final_filename.stem + '.tmp.m4b')
    code = run_ffmpeg_with_progress([
        'ffmpeg', '-y', '-hide_banner', '-loglevel', 'error',
        '-f', 'concat', '-safe', '0', '-i', f'{wav_list_txt}',  # chapter audio
        '-i', f'{chapters_txt_path}',  # chapter marks
        *cover_image_args,
        '-map', '0:a', '-c:a', aac_encoder(), '-b:a', '64k',
        *(['-map', '2:v', '-disposition:v', 'attached_pic', '-c:v', 'copy'] if cover_image_args else []),
        '-map_metadata', '1',
        '-f', 'mp4', f'{tmp_file}',
    ], total, on_progress)
    Path(wav_list_txt).unlink(missing_ok=True)
    if code == 0 and tmp_file.exists():
        tmp_file.replace(final_filename)
        on_progress(100, 0)
        print(f'{final_filename} created. Enjoy your audiobook.')
        print('Feel free to delete the intermediary .wav chapter files, the .m4b is all you need.')
        return True
    tmp_file.unlink(missing_ok=True)
    print('\033[91mCreating the .m4b failed (see the ffmpeg output above). The chapter .wav files are kept.\033[0m')
    return False


def probe_duration(file_name):
    args = ['ffprobe', '-i', file_name, '-show_entries', 'format=duration', '-v', 'quiet', '-of', 'default=noprint_wrappers=1:nokey=1']
    proc = subprocess.run(args, capture_output=True, text=True, check=True)
    return float(proc.stdout.strip())


def create_index_file(title, creator, chapter_mp3_files, output_folder):
    with open(Path(output_folder) / "chapters.txt", "w", encoding="utf-8") as f:
        f.write(f";FFMETADATA1\ntitle={title}\nartist={creator}\n\n")
        start = 0
        i = 0
        for c in chapter_mp3_files:
            duration = probe_duration(c)
            end = start + (int)(duration * 1000)
            f.write(f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={start}\nEND={end}\ntitle=Chapter {i}\n\n")
            i += 1
            start = end


def unmark_element(element, stream=None):
    """auxiliarry function to unmark markdown text"""
    if stream is None:
        stream = StringIO()
    if element.text:
        stream.write(element.text)
    for sub in element:
        unmark_element(sub, stream)
    if element.tail:
        stream.write(element.tail)
    return stream.getvalue()


def unmark(text):
    """Unmark markdown text"""
    Markdown.output_formats["plain"] = unmark_element  # patching Markdown
    __md = Markdown(output_format="plain")
    __md.stripTopLevelTags = False
    return __md.convert(text)
