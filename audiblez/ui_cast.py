#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
"Characters & Voices" dialog for the audiblez GUI.

Scan the selected chapters for characters, review the guessed sex/age, pick a voice
(or a pitch offset of the narrator voice) for each one, and set how names are said.
Pronunciations are pronunciation.Pronunciation entries (the same list as the 🗣️ Edit names
dialog and <book>.pronunciations.txt); the main window saves them when this dialog closes.
"""
import subprocess
import threading
from tempfile import NamedTemporaryFile

import numpy as np
import soundfile
import wx

from audiblez import pronunciation
from audiblez.pronunciation import Pronunciation
from audiblez.voices import voice_label, voice_from_label, voice_labels
from audiblez.characters import (
    Casting, Character, AGE_GROUPS, SEX_VALUES, ALL_TITLES, build_casting, auto_cast, describe_voice,
    synth_pitched, default_cast_path, parse_voice, blend_spec, prepare_voice,
)

NARRATOR_CHOICE = '(narrator voice)'
NO_BLEND_CHOICE = '(no blend)'


def all_voice_choices():
    return [NARRATOR_CHOICE] + voice_labels()


def voice_from_choice(choice):
    return '' if choice in (NARRATOR_CHOICE, NO_BLEND_CHOICE, '') else voice_from_label(choice)


def choice_from_voice(voice):
    if not voice:
        return NARRATOR_CHOICE
    return voice_label(voice)


def play_preview(text, voice, pitch, speed=1.0, pronunciations=None, done=None):
    """Synthesize a short text with a voice/pitch on a background thread and play it with ffplay."""
    def run():
        try:
            import audiblez.core as core
            pipeline = core.make_pipeline(voice[0])
            spoken = pronunciation.apply(text, pronunciations or [], voice[0])
            voice_arg = prepare_voice(pipeline, voice)
            if pitch:
                segs = synth_pitched(pipeline, spoken, voice_arg, speed, pitch)
            else:
                segs = [a for _, _, a in pipeline(spoken, voice=voice_arg, speed=speed)]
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
    def __init__(self, parent, casting, narrator_voice, get_texts, book_path=None, speed=1.0, pronunciations=None,
                 book_info=None):
        super().__init__(parent, title='Characters & Voices', size=(1060, 840),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.casting = casting or Casting(narrator_voice=narrator_voice)
        self.casting.narrator_voice = narrator_voice
        self.get_texts = get_texts          # callable -> list of chapter texts to scan
        self.book_path = book_path
        self.speed = speed
        self.book_info = dict(book_info or {})   # title / author / series, for the online lookup
        # our own copy of the pronunciation list; the caller reads it back after OK
        self.pronunciations = [Pronunciation(p.word, p.sounds_like) for p in (pronunciations or [])]
        self.current = None                 # Character being edited
        self._loading = False
        self.build()
        self.refresh_table()
        self.refresh_pron_table()
        self.CentreOnParent()

    # ------------------------------------------------------------------ layout
    def build(self):
        root = wx.BoxSizer(wx.VERTICAL)
        self.SetSizer(root)

        top = wx.BoxSizer(wx.HORIZONTAL)
        scan_btn = wx.Button(self, label='🔍 Scan book for characters')
        scan_btn.Bind(wx.EVT_BUTTON, self.on_scan)
        top.Add(scan_btn, 0, wx.ALL, 5)
        self.lookup_btn = wx.Button(self, label='🌐 Look up online')
        self.lookup_btn.SetToolTip('Optional: look the characters up on a fan wiki and Wikipedia to fix sex and age,\n'
                                   'merge other names (e.g. a false name with the real one), add descriptions\n'
                                   'and find characters the scan missed. Results are saved next to the book.')
        self.lookup_btn.Bind(wx.EVT_BUTTON, self.on_lookup)
        top.Add(self.lookup_btn, 0, wx.ALL, 5)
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
                                       ('Sex', 80), ('Age', 100), ('Voice', 230)]):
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
        self.blend_ctrl = wx.ComboBox(ed_parent, choices=[NO_BLEND_CHOICE] + all_voice_choices()[1:],
                                      style=wx.CB_READONLY)
        self.blend_ctrl.SetToolTip('Mix a second voice into the first to make a new voice.\n'
                                   'Pick voices of the same language for best results.')
        self.mix_ctrl = wx.Slider(ed_parent, value=65, minValue=10, maxValue=90,
                                  style=wx.SL_HORIZONTAL | wx.SL_VALUE_LABEL)
        self.mix_ctrl.SetToolTip('How much of the first voice is in the mix (%)')
        self.pitch_ctrl = wx.SpinCtrlDouble(ed_parent, min=-12, max=12, inc=0.5, initial=0)
        self.pitch_ctrl.SetToolTip('Semitones. Negative = deeper, positive = higher.')
        self.sample_ctrl = wx.TextCtrl(ed_parent, style=wx.TE_MULTILINE, size=(-1, 44))
        self.about_ctrl = wx.TextCtrl(ed_parent, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_WORDWRAP,
                                      size=(-1, 70))
        self.about_ctrl.SetToolTip('From the online lookup (🌐), if any')
        say_row = wx.Panel(ed_parent)
        say_sizer = wx.BoxSizer(wx.HORIZONTAL)
        say_row.SetSizer(say_sizer)
        self.say_ctrl = wx.TextCtrl(say_row)
        self.say_ctrl.SetHint('e.g. SER-say  or  /sˈɜːsi/')
        self.say_ctrl.SetToolTip('How to say this name. Leave empty to let the voice guess.\n'
                                 'Respelling (CAPITALS = stressed part) or IPA between slashes (English voices).')
        self.say_ctrl.Bind(wx.EVT_TEXT, self.on_say_edit)
        self.hear_name_btn = wx.Button(say_row, label='🔊', style=wx.BU_EXACTFIT)
        self.hear_name_btn.SetToolTip('Hear the name in this character\'s voice')
        self.hear_name_btn.Bind(wx.EVT_BUTTON, self.on_hear_name)
        say_sizer.Add(self.say_ctrl, 1, wx.RIGHT, 4)
        say_sizer.Add(self.hear_name_btn, 0)
        for label, ctrl in [('Name', self.name_ctrl), ('Say name as', say_row), ('Also called', self.aliases_ctrl),
                            ('Sex', self.sex_ctrl), ('Age', self.age_ctrl), ('Voice', self.voice_ctrl),
                            ('Blend with', self.blend_ctrl), ('% first voice', self.mix_ctrl),
                            ('Pitch', self.pitch_ctrl), ('Preview line', self.sample_ctrl),
                            ('About', self.about_ctrl)]:
            grid.Add(wx.StaticText(ed_parent, label=label + ':'), 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(ctrl, 1, wx.EXPAND)
        for ctrl, evt in [(self.name_ctrl, wx.EVT_TEXT), (self.aliases_ctrl, wx.EVT_TEXT),
                          (self.sex_ctrl, wx.EVT_CHOICE), (self.age_ctrl, wx.EVT_CHOICE),
                          (self.voice_ctrl, wx.EVT_COMBOBOX), (self.pitch_ctrl, wx.EVT_SPINCTRLDOUBLE),
                          (self.blend_ctrl, wx.EVT_COMBOBOX), (self.mix_ctrl, wx.EVT_SLIDER),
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

        # all pronunciations (character names and any other word: places, houses, ...)
        pr_box = wx.StaticBoxSizer(wx.VERTICAL, self, 'How names and words are said')
        root.Add(pr_box, 0, wx.ALL | wx.EXPAND, 5)
        pr_parent = pr_box.GetStaticBox()
        pr_row = wx.BoxSizer(wx.HORIZONTAL)
        pr_box.Add(pr_row, 1, wx.EXPAND)
        self.pron_table = wx.ListCtrl(pr_parent, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN,
                                      size=(-1, 120))
        self.pron_table.InsertColumn(0, 'Written')
        self.pron_table.InsertColumn(1, 'Say it as')
        self.pron_table.SetColumnWidth(0, 180)
        self.pron_table.SetColumnWidth(1, 240)
        self.pron_table.Bind(wx.EVT_LIST_ITEM_SELECTED, self.on_pron_selected)
        pr_row.Add(self.pron_table, 1, wx.ALL | wx.EXPAND, 5)
        pr_ed = wx.BoxSizer(wx.VERTICAL)
        pr_row.Add(pr_ed, 1, wx.ALL | wx.EXPAND, 5)
        self.pron_word = wx.TextCtrl(pr_parent)
        self.pron_word.SetHint('Written, e.g. Pycelle')
        self.pron_say = wx.TextCtrl(pr_parent)
        self.pron_say.SetHint('Say as, e.g. PIE-sell   or IPA /pˈaɪsɛl/')
        pr_ed.Add(self.pron_word, 0, wx.EXPAND | wx.BOTTOM, 4)
        pr_ed.Add(self.pron_say, 0, wx.EXPAND | wx.BOTTOM, 4)
        pr_btns = wx.BoxSizer(wx.HORIZONTAL)
        for label, handler in [('✔ Set', self.on_pron_set), ('🔊 Hear', self.on_pron_hear),
                               ('🗑 Remove', self.on_pron_remove)]:
            b = wx.Button(pr_parent, label=label)
            b.Bind(wx.EVT_BUTTON, handler)
            pr_btns.Add(b, 0, wx.RIGHT, 4)
        pr_ed.Add(pr_btns)
        pr_ed.Add(wx.StaticText(pr_parent, label='Saved next to the book when you press "Use this cast".\n'
                                                 'IPA between slashes only works with English (UK/US) voices.'), 0, wx.TOP, 4)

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

    def refresh_pron_table(self, select_word=None):
        self.pron_table.DeleteAllItems()
        for i, p in enumerate(self.pronunciations):
            self.pron_table.Append([p.word, p.sounds_like])
            if select_word and p.word.lower() == select_word.lower():
                self.pron_table.Select(i)
                self.pron_table.EnsureVisible(i)

    # ------------------------------------------------------------------ pronunciations
    def find_pron(self, word):
        for p in self.pronunciations:
            if p.word.lower() == word.lower():
                return p
        return None

    def set_pron(self, word, say):
        word, say = word.strip(), say.strip()
        if not word:
            return
        p = self.find_pron(word)
        if not say:
            if p:
                self.pronunciations.remove(p)
        elif p:
            p.sounds_like = say
        else:
            self.pronunciations.append(Pronunciation(word, say))
        self.refresh_pron_table(word)

    @staticmethod
    def spoken_name(name):
        """The part of a character's name worth a pronunciation: 'Ser Hyle Hunt' -> 'Hyle Hunt'."""
        words = name.split()
        while len(words) > 1 and words[0].strip('.').lower() in ALL_TITLES:
            words = words[1:]
        return ' '.join(words)

    def name_pron_word(self, c):
        """The pronunciation entry that covers this character: full name, or any single word of it."""
        full = self.spoken_name(c.name)
        if self.find_pron(full):
            return full
        for w in full.split():
            if self.find_pron(w):
                return w
        return full

    def on_say_edit(self, event):
        if self._loading or self.current is None:
            return
        self.set_pron(self.name_pron_word(self.current), self.say_ctrl.GetValue())

    def on_hear_name(self, event):
        c = self.current
        if not c:
            return
        voice, pitch = self.casting.voice_for(c)
        name = self.spoken_name(c.name)
        play_preview(f'{name}. My name is {name}.', voice, pitch, self.speed, self.pronunciations)

    def on_pron_selected(self, event):
        i = event.GetIndex()
        self.pron_word.SetValue(self.pron_table.GetItemText(i, 0))
        self.pron_say.SetValue(self.pron_table.GetItemText(i, 1))

    def on_pron_set(self, event):
        self.set_pron(self.pron_word.GetValue(), self.pron_say.GetValue())
        if self.current:
            self.load_editor(self.current)

    def on_pron_remove(self, event):
        self.set_pron(self.pron_word.GetValue(), '')
        if self.current:
            self.load_editor(self.current)

    def on_pron_hear(self, event):
        word, say = self.pron_word.GetValue().strip(), self.pron_say.GetValue().strip()
        if not word:
            return
        prons = [p for p in self.pronunciations if p.word.lower() != word.lower()]
        if say:
            prons.append(Pronunciation(word, say))
        play_preview(f'{word}. This is {word}.', self.casting.narrator_voice, 0, self.speed, prons)

    def set_editor_enabled(self, on):
        for ctrl in (self.name_ctrl, self.aliases_ctrl, self.sex_ctrl, self.age_ctrl, self.voice_ctrl,
                     self.pitch_ctrl, self.sample_ctrl, self.preview_btn, self.say_ctrl, self.hear_name_btn):
            ctrl.Enable(on)
        self.voice_ctrl.Enable(on and self.casting.mode == 'voices')
        self.blend_ctrl.Enable(on and self.casting.mode == 'voices')
        self.mix_ctrl.Enable(on and self.casting.mode == 'voices'
                             and self.blend_ctrl.GetValue() not in ('', NO_BLEND_CHOICE))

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

    def on_lookup(self, event):
        from audiblez import online
        texts = self.get_texts()
        if not self.casting.characters:
            wx.MessageBox('Scan the book first (🔍), then look the characters up.', 'Nothing to look up')
            return
        cached = online.load_cache(self.book_path) if self.book_path else None
        dlg = LookupDialog(self, self.book_info, cached)
        if dlg.ShowModal() != wx.ID_OK:
            dlg.Destroy()
            return
        info, wiki, refresh = dlg.values()
        dlg.Destroy()
        self.book_info.update(info)

        progress = wx.ProgressDialog('Looking up characters online', 'Starting…', parent=self,
                                     style=wx.PD_APP_MODAL | wx.PD_CAN_ABORT | wx.PD_ELAPSED_TIME)
        state = dict(cancel=False)

        def report(text):
            # called from the worker thread
            if state['cancel']:
                raise online.LookupError_('cancelled')
            wx.CallAfter(pulse, text)

        def pulse(text):
            if not state.get('done'):
                keep_going, _ = progress.Pulse(text[:80])
                if not keep_going:
                    state['cancel'] = True

        casting = self.casting

        def work():
            try:
                out = online.enrich_casting(casting, self.book_path, info, texts, wiki=wiki, refresh=refresh,
                                            progress=report)
                wx.CallAfter(finished, out, None)
            except Exception as e:
                import traceback
                traceback.print_exc()
                wx.CallAfter(finished, None, e)

        def finished(out, error):
            state['done'] = True
            progress.Destroy()
            if error is not None:
                msg = 'Cancelled.' if state['cancel'] else f'The lookup failed: {error}'
                wx.MessageBox(msg + '\n\nThe cast is unchanged.', 'Look up online')
                return
            summary, result, from_cache = out
            self.current = None
            self.set_editor_enabled(False)
            self.refresh_table()
            if not result.get('entries') and not result.get('extra'):
                wx.MessageBox('Nothing found online for this book. You can name a wiki and try again.',
                              'Look up online')
                return
            wx.MessageBox(('Using the saved results. ' if from_cache else '') + online.summary_text(summary, result)
                          + '\n\nSelect a character to see what the wiki says about them.', 'Look up online')

        # The lookup only edits the casting from its own thread while this modal progress dialog is up.
        threading.Thread(target=work, daemon=True).start()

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
        parts = parse_voice(c.voice)
        self.voice_ctrl.SetValue(choice_from_voice(parts[0][0] if parts else ''))
        if len(parts) > 1:
            self.blend_ctrl.SetValue(choice_from_voice(parts[1][0]))
            self.mix_ctrl.SetValue(int(round(parts[0][1] * 100)))
        else:
            self.blend_ctrl.SetValue(NO_BLEND_CHOICE)
            self.mix_ctrl.SetValue(65)
        self.pitch_ctrl.SetValue(c.pitch)
        self.sample_ctrl.SetValue(c.sample or f'Hello, my name is {self.spoken_name(c.name)}.')
        p = self.find_pron(self.name_pron_word(c))
        self.say_ctrl.SetValue(p.sounds_like if p else '')
        about = c.description or ''
        if c.source:
            about += ('\n' if about else '') + f'Source: {c.source}'
        self.about_ctrl.SetValue(about)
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
        first = voice_from_choice(self.voice_ctrl.GetValue())
        blend = self.blend_ctrl.GetValue()
        second = '' if blend == NO_BLEND_CHOICE else voice_from_choice(blend)
        if not first and second:
            first = self.casting.narrator_voice   # "(narrator voice)" blended with another
        c.voice = blend_spec(first, second, self.mix_ctrl.GetValue()) if first else ''
        self.mix_ctrl.Enable(bool(second) and self.casting.mode == 'voices')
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


class LookupDialog(wx.Dialog):
    """Ask what to search for before going online."""

    def __init__(self, parent, info, cached):
        super().__init__(parent, title='Look up characters online')
        sizer = wx.BoxSizer(wx.VERTICAL)
        self.SetSizer(sizer)
        sizer.Add(wx.StaticText(self, label=(
            'Searches a fan wiki for the book or series (Fandom) and Wikipedia\'s character lists.\n'
            'Only the book title, series, author and character names are sent.')), 0, wx.ALL, 8)
        grid = wx.FlexGridSizer(cols=2, vgap=6, hgap=6)
        grid.AddGrowableCol(1)
        self.title_ctrl = wx.TextCtrl(self, value=info.get('title', ''), size=(360, -1))
        self.series_ctrl = wx.TextCtrl(self, value=info.get('series', ''))
        self.series_ctrl.SetHint('e.g. A Song of Ice and Fire (helps find the wiki)')
        self.author_ctrl = wx.TextCtrl(self, value=info.get('author', ''))
        self.wiki_ctrl = wx.TextCtrl(self, value=(cached or {}).get('wiki') or '')
        self.wiki_ctrl.SetHint('optional, e.g. iceandfire.fandom.com')
        for label, ctrl in [('Title', self.title_ctrl), ('Series', self.series_ctrl),
                            ('Author', self.author_ctrl), ('Wiki', self.wiki_ctrl)]:
            grid.Add(wx.StaticText(self, label=label + ':'), 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(ctrl, 1, wx.EXPAND)
        sizer.Add(grid, 0, wx.ALL | wx.EXPAND, 8)
        self.refresh_ctrl = wx.CheckBox(self, label='Search again (ignore saved results)')
        if cached:
            self.refresh_ctrl.SetLabel(f"Search again (saved results from {cached.get('fetched', 'earlier')})")
        else:
            self.refresh_ctrl.Hide()
        sizer.Add(self.refresh_ctrl, 0, wx.ALL, 8)
        btns = wx.StdDialogButtonSizer()
        ok = wx.Button(self, wx.ID_OK, label='🌐 Look up')
        ok.SetDefault()
        btns.AddButton(ok)
        btns.AddButton(wx.Button(self, wx.ID_CANCEL, label='Cancel'))
        btns.Realize()
        sizer.Add(btns, 0, wx.ALL | wx.EXPAND, 8)
        self.Fit()
        self.CentreOnParent()

    def values(self):
        info = dict(title=self.title_ctrl.GetValue().strip(), series=self.series_ctrl.GetValue().strip(),
                    author=self.author_ctrl.GetValue().strip())
        wiki = self.wiki_ctrl.GetValue().strip() or None
        return info, wiki, self.refresh_ctrl.GetValue()
