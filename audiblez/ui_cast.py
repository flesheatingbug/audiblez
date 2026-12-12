#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
"Characters & Voices" dialog for the audiblez GUI.

Scan the selected chapters for characters, review the guessed sex/age, pick a voice
(or a pitch offset of the narrator voice) for each one. Name pronunciations have their own
dialog (audiblez/pronunciation_ui.py); previews here use them.
"""
import subprocess
import threading
from tempfile import NamedTemporaryFile

import numpy as np
import soundfile
import wx

from audiblez import pronunciation
from audiblez.voices import voices, flags
from audiblez.characters import (
    Casting, Character, AGE_GROUPS, SEX_VALUES, build_casting, auto_cast, describe_voice,
    synth_pitched, default_cast_path,
)

NARRATOR_CHOICE = '(narrator voice)'


def all_voice_choices():
    out = [NARRATOR_CHOICE]
    for code, lst in voices.items():
        for v in lst:
            out.append(f'{flags[code]} {v}')
    return out


def voice_from_choice(choice):
    return '' if choice == NARRATOR_CHOICE else choice.split(' ')[-1]


def choice_from_voice(voice):
    if not voice:
        return NARRATOR_CHOICE
    return f'{flags.get(voice[0], "")} {voice}'


def play_preview(text, voice, pitch, speed=1.0, pronunciations=None, done=None):
    """Synthesize a short text with a voice/pitch on a background thread and play it with ffplay."""
    def run():
        try:
            import audiblez.core as core
            from kokoro import KPipeline
            pipeline = KPipeline(lang_code=voice[0])
            spoken = pronunciation.apply(text, pronunciations or [], voice[0])
            if pitch:
                segs = synth_pitched(pipeline, spoken, voice, speed, pitch)
            else:
                segs = [a for _, _, a in pipeline(spoken, voice=voice, speed=speed)]
            if not segs:
                return
            tmp = NamedTemporaryFile(suffix='.wav', delete=False)
            soundfile.write(tmp, np.concatenate(segs), core.sample_rate)
            subprocess.run(['ffplay', '-autoexit', '-nodisp', '-loglevel', 'quiet', tmp.name])
        except Exception as e:
            print('Preview failed:', e)
        finally:
            if done:
                wx.CallAfter(done)
    threading.Thread(target=run, daemon=True).start()


class CastDialog(wx.Dialog):
    def __init__(self, parent, casting, narrator_voice, get_texts, book_path=None, speed=1.0, pronunciations=None):
        super().__init__(parent, title='Characters & Voices', size=(1000, 560),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.casting = casting or Casting(narrator_voice=narrator_voice)
        self.casting.narrator_voice = narrator_voice
        self.get_texts = get_texts          # callable -> list of chapter texts to scan
        self.book_path = book_path
        self.speed = speed
        self.pronunciations = pronunciations or []   # list of pronunciation.Pronunciation, for previews
        self.current = None                 # Character being edited
        self._loading = False
        self.build()
        self.refresh_table()
        self.CentreOnParent()

    # ------------------------------------------------------------------ layout
    def build(self):
        root = wx.BoxSizer(wx.VERTICAL)
        self.SetSizer(root)

        top = wx.BoxSizer(wx.HORIZONTAL)
        scan_btn = wx.Button(self, label='🔍 Scan book for characters')
        scan_btn.Bind(wx.EVT_BUTTON, self.on_scan)
        top.Add(scan_btn, 0, wx.ALL, 5)
        self.mode_voices = wx.RadioButton(self, label='Different voice per character', style=wx.RB_GROUP)
        self.mode_pitch = wx.RadioButton(self, label='One voice (narrator), pitch-shifted per character')
        (self.mode_pitch if self.casting.mode == 'pitch' else self.mode_voices).SetValue(True)
        self.mode_voices.Bind(wx.EVT_RADIOBUTTON, self.on_mode)
        self.mode_pitch.Bind(wx.EVT_RADIOBUTTON, self.on_mode)
        top.Add(self.mode_voices, 0, wx.ALL | wx.ALIGN_CENTER_VERTICAL, 5)
        top.Add(self.mode_pitch, 0, wx.ALL | wx.ALIGN_CENTER_VERTICAL, 5)
        root.Add(top, 0, wx.EXPAND)

        hint = wx.StaticText(self, label=(
            f'Narrator: {self.casting.narrator_voice}.  Sex and age ending in "?" are guesses from the text; '
            'select a row to correct them. Editing a character marks it as reviewed.'))
        root.Add(hint, 0, wx.ALL, 5)

        mid = wx.BoxSizer(wx.HORIZONTAL)
        root.Add(mid, 1, wx.EXPAND)

        # characters table
        self.table = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN)
        for i, (name, w) in enumerate([('Character', 170), ('Mentions', 75), ('Lines', 55),
                                       ('Sex', 80), ('Age', 100), ('Voice', 160)]):
            self.table.InsertColumn(i, name)
            self.table.SetColumnWidth(i, w)
        self.table.Bind(wx.EVT_LIST_ITEM_SELECTED, self.on_row_selected)
        mid.Add(self.table, 3, wx.ALL | wx.EXPAND, 5)

        # editor for the selected character
        ed_box = wx.StaticBoxSizer(wx.VERTICAL, self, 'Selected character')
        mid.Add(ed_box, 2, wx.ALL | wx.EXPAND, 5)
        ed_parent = ed_box.GetStaticBox()
        grid = wx.FlexGridSizer(cols=2, vgap=6, hgap=6)
        grid.AddGrowableCol(1)
        ed_box.Add(grid, 0, wx.ALL | wx.EXPAND, 5)

        self.name_ctrl = wx.TextCtrl(ed_parent)
        self.aliases_ctrl = wx.TextCtrl(ed_parent)
        self.aliases_ctrl.SetToolTip('Other names used in the text, comma separated (e.g. "Mr. Darcy, Fitzwilliam")')
        self.sex_ctrl = wx.Choice(ed_parent, choices=SEX_VALUES)
        self.age_ctrl = wx.Choice(ed_parent, choices=AGE_GROUPS)
        self.voice_ctrl = wx.ComboBox(ed_parent, choices=all_voice_choices(), style=wx.CB_READONLY)
        self.pitch_ctrl = wx.SpinCtrlDouble(ed_parent, min=-12, max=12, inc=0.5, initial=0)
        self.pitch_ctrl.SetToolTip('Semitones. Negative = deeper, positive = higher.')
        self.sample_ctrl = wx.TextCtrl(ed_parent, style=wx.TE_MULTILINE, size=(-1, 60))
        for label, ctrl in [('Name', self.name_ctrl), ('Also called', self.aliases_ctrl), ('Sex', self.sex_ctrl),
                            ('Age', self.age_ctrl), ('Voice', self.voice_ctrl), ('Pitch', self.pitch_ctrl),
                            ('Preview line', self.sample_ctrl)]:
            grid.Add(wx.StaticText(ed_parent, label=label + ':'), 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(ctrl, 1, wx.EXPAND)
        for ctrl, evt in [(self.name_ctrl, wx.EVT_TEXT), (self.aliases_ctrl, wx.EVT_TEXT),
                          (self.sex_ctrl, wx.EVT_CHOICE), (self.age_ctrl, wx.EVT_CHOICE),
                          (self.voice_ctrl, wx.EVT_COMBOBOX), (self.pitch_ctrl, wx.EVT_SPINCTRLDOUBLE),
                          (self.sample_ctrl, wx.EVT_TEXT)]:
            ctrl.Bind(evt, self.on_edit)

        btns = wx.BoxSizer(wx.HORIZONTAL)
        self.preview_btn = wx.Button(ed_parent, label='🔊 Preview')
        self.preview_btn.Bind(wx.EVT_BUTTON, self.on_preview_character)
        add_btn = wx.Button(ed_parent, label='➕ Add')
        add_btn.Bind(wx.EVT_BUTTON, self.on_add_character)
        rm_btn = wx.Button(ed_parent, label='🗑 Remove')
        rm_btn.Bind(wx.EVT_BUTTON, self.on_remove_character)
        for b in (self.preview_btn, add_btn, rm_btn):
            btns.Add(b, 0, wx.ALL, 3)
        ed_box.Add(btns, 0, wx.ALL, 3)
        recast_btn = wx.Button(ed_parent, label='🎲 Re-pick voices for unreviewed characters')
        recast_btn.Bind(wx.EVT_BUTTON, self.on_recast)
        ed_box.Add(recast_btn, 0, wx.ALL, 3)
        self.set_editor_enabled(False)

        # bottom buttons
        bottom = wx.BoxSizer(wx.HORIZONTAL)
        for label, handler in [('📂 Load cast…', self.on_load), ('💾 Save cast…', self.on_save)]:
            b = wx.Button(self, label=label)
            b.Bind(wx.EVT_BUTTON, handler)
            bottom.Add(b, 0, wx.ALL, 5)
        bottom.AddStretchSpacer()
        off_btn = wx.Button(self, label='Turn off character voices')
        off_btn.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_NO))
        ok_btn = wx.Button(self, wx.ID_OK, label='✅ Use this cast')
        cancel_btn = wx.Button(self, wx.ID_CANCEL, label='Cancel')
        for b in (off_btn, cancel_btn, ok_btn):
            bottom.Add(b, 0, wx.ALL, 5)
        root.Add(bottom, 0, wx.EXPAND)

    # ------------------------------------------------------------------ tables
    def refresh_table(self, select_name=None):
        self.table.DeleteAllItems()
        self.rows = list(self.casting.characters.values())
        for c in self.rows:
            self.table.Append([c.name, str(c.mentions), str(c.lines), c.display_sex(), c.display_age(),
                               describe_voice(self.casting, c)])
        if select_name:
            for i, c in enumerate(self.rows):
                if c.name == select_name:
                    self.table.Select(i)
                    self.table.EnsureVisible(i)

    def update_row(self, c):
        if c not in self.rows:
            return
        i = self.rows.index(c)
        for col, val in enumerate([c.name, str(c.mentions), str(c.lines), c.display_sex(), c.display_age(),
                                   describe_voice(self.casting, c)]):
            self.table.SetItem(i, col, val)

    def set_editor_enabled(self, on):
        for ctrl in (self.name_ctrl, self.aliases_ctrl, self.sex_ctrl, self.age_ctrl, self.voice_ctrl,
                     self.pitch_ctrl, self.sample_ctrl, self.preview_btn):
            ctrl.Enable(on)
        self.voice_ctrl.Enable(on and self.casting.mode == 'voices')

    # ------------------------------------------------------------------ handlers
    def on_scan(self, event):
        texts = self.get_texts()
        if not texts:
            wx.MessageBox('Open a book and select some chapters first.', 'Nothing to scan')
            return
        if self.casting.characters and wx.MessageBox(
                'Scanning replaces the current character list. Continue?',
                'Scan again?', wx.YES_NO) != wx.YES:
            return
        mode = 'pitch' if self.mode_pitch.GetValue() else 'voices'
        try:
            with wx.BusyInfo('Scanning the book for characters…'):
                new = build_casting(texts, narrator_voice=self.casting.narrator_voice, mode=mode)
        except Exception as e:
            import traceback
            traceback.print_exc()
            wx.MessageBox(f'Scanning failed: {e}\n\nThe full error is in the terminal.', 'Scan failed')
            return
        self.casting = new
        self.current = None
        self.set_editor_enabled(False)
        self.refresh_table()
        if not new.characters:
            wx.MessageBox('No characters found. You can add them by hand with ➕ Add.', 'Scan finished')

    def on_mode(self, event):
        self.casting.mode = 'pitch' if self.mode_pitch.GetValue() else 'voices'
        # Pitch means different things in the two modes, so recompute voice + pitch for everyone
        # from their (possibly corrected) sex and age.
        auto_cast(self.casting, overwrite=True)
        self.refresh_table(self.current.name if self.current else None)
        if self.current:
            self.load_editor(self.current)

    def on_recast(self, event):
        auto_cast(self.casting)
        self.refresh_table(self.current.name if self.current else None)
        if self.current:
            self.load_editor(self.current)

    def on_row_selected(self, event):
        self.current = self.rows[event.GetIndex()]
        self.load_editor(self.current)

    def load_editor(self, c):
        self._loading = True
        self.name_ctrl.SetValue(c.name)
        self.aliases_ctrl.SetValue(', '.join(c.aliases))
        self.sex_ctrl.SetStringSelection(c.sex if c.sex in SEX_VALUES else 'unknown')
        self.age_ctrl.SetStringSelection(c.age if c.age in AGE_GROUPS else 'unknown')
        self.voice_ctrl.SetValue(choice_from_voice(c.voice))
        self.pitch_ctrl.SetValue(c.pitch)
        self.sample_ctrl.SetValue(c.sample or f'Hello, my name is {c.name}.')
        self._loading = False
        self.set_editor_enabled(True)

    def on_edit(self, event):
        c = self.current
        if self._loading or c is None:
            return
        new_name = self.name_ctrl.GetValue().strip()
        if new_name and new_name != c.name and new_name not in self.casting.characters:
            del self.casting.characters[c.name]
            c.name = new_name
            self.casting.characters[new_name] = c
        c.aliases = [a.strip() for a in self.aliases_ctrl.GetValue().split(',') if a.strip()]
        c.sex = self.sex_ctrl.GetStringSelection() or 'unknown'
        c.age = self.age_ctrl.GetStringSelection() or 'unknown'
        c.voice = voice_from_choice(self.voice_ctrl.GetValue())
        c.pitch = float(self.pitch_ctrl.GetValue())
        c.sample = self.sample_ctrl.GetValue()
        c.guessed = False
        self.update_row(c)

    def on_add_character(self, event):
        with wx.TextEntryDialog(self, 'Character name:', 'Add character') as dlg:
            if dlg.ShowModal() != wx.ID_OK or not dlg.GetValue().strip():
                return
            name = dlg.GetValue().strip()
        c = Character(name=name, guessed=False)
        self.casting.characters[name] = c
        self.refresh_table(name)

    def on_remove_character(self, event):
        if self.current:
            self.casting.characters.pop(self.current.name, None)
            self.current = None
            self.set_editor_enabled(False)
            self.refresh_table()

    def on_preview_character(self, event):
        c = self.current
        if not c:
            return
        voice, pitch = self.casting.voice_for(c)
        self.preview_btn.Disable()
        self.preview_btn.SetLabel('⏳')

        def done():
            self.preview_btn.SetLabel('🔊 Preview')
            self.preview_btn.Enable()
        play_preview(self.sample_ctrl.GetValue(), voice, pitch, self.speed, self.pronunciations, done)

    def on_save(self, event):
        default = default_cast_path(self.book_path) if self.book_path else 'book.cast.json'
        with wx.FileDialog(self, 'Save cast', defaultDir=str(getattr(default, 'parent', '.')),
                           defaultFile=getattr(default, 'name', str(default)), wildcard='*.cast.json|*.cast.json|*.json|*.json',
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.casting.save(dlg.GetPath())

    def on_load(self, event):
        with wx.FileDialog(self, 'Load cast', wildcard='*.json|*.json',
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dlg:
            if dlg.ShowModal() != wx.ID_OK:
                return
            try:
                loaded = Casting.load(dlg.GetPath())
            except Exception as e:
                wx.MessageBox(f'Could not read cast file:\n{e}', 'Load failed')
                return
        loaded.narrator_voice = self.casting.narrator_voice
        self.casting = loaded
        (self.mode_pitch if loaded.mode == 'pitch' else self.mode_voices).SetValue(True)
        self.current = None
        self.set_editor_enabled(False)
        self.refresh_table()
