# -*- coding: utf-8 -*-
"""
Saved synthesis sessions, so a long audiobook can be paused and resumed later.

The GUI writes "<book>.audiblez-session.json" next to the book (or in the output folder if
the book's folder is read-only) when synthesis starts, and deletes it when the audiobook is
finished. It records the settings needed to carry on: narrator voice, speed, output folder,
which chapters were selected and the character cast. The audio itself is resumed from the
output folder: finished chapter .wav files and the "<chapter>.parts" folder of the chapter
that was in progress.
"""
import json
import time
from pathlib import Path

SUFFIX = '.audiblez-session.json'


def candidate_paths(book_path, output_folder=None):
    book = Path(book_path)
    paths = [book.with_name(book.stem + SUFFIX)]
    if output_folder:
        paths.append(Path(output_folder) / (book.stem + SUFFIX))
    return paths


def save(book_path, output_folder, voice, speed, chapter_names, casting=None, progress=0):
    data = dict(book=str(Path(book_path).resolve()), output_folder=str(Path(output_folder).resolve()),
                voice=voice, speed=speed, chapters=list(chapter_names), progress=progress,
                casting=json.loads(casting.to_json()) if casting is not None else None,
                saved_at=time.strftime('%Y-%m-%d %H:%M'))
    for path in candidate_paths(book_path, output_folder):
        try:
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
            return path
        except OSError:
            continue
    return None


def load(book_path, output_folder=None):
    for path in candidate_paths(book_path, output_folder):
        if path.exists():
            try:
                return json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                return None
    return None


def update_progress(book_path, output_folder, progress):
    for path in candidate_paths(book_path, output_folder):
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
                data['progress'] = progress
                data['saved_at'] = time.strftime('%Y-%m-%d %H:%M')
                path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
            except (OSError, ValueError):
                pass


def clear(book_path, output_folder=None):
    for path in candidate_paths(book_path, output_folder):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def casting_from(data):
    if not data or not data.get('casting'):
        return None
    from audiblez.characters import Casting
    return Casting.from_json(json.dumps(data['casting']))
