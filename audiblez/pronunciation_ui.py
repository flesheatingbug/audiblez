# -*- coding: utf-8 -*-
"""wx dialog for editing the pronunciation list of the open book."""
import subprocess
import threading
from tempfile import NamedTemporaryFile

import wx
import wx.grid

from audiblez import pronunciation
from audiblez.pronunciation import Pronunciation

HELP = ('Write how each name should sound. Use a respelling such as "her-MY-oh-nee" (CAPITALS for the '
        'stressed part help), or phonemes between slashes such as "/kˈOkəɹO/" for English voices.\n'
        'Matching is whole-word and ignores case. The list is saved next to the book as '
        '"<book>.pronunciations.txt" and is also used by the command line.')


class PronunciationDialog(wx.Dialog):
    def __init__(self, parent, entries, book_path, get_voice, get_speed):
        super().__init__(parent, title='Name Pronunciations', size=(720, 520),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.book_path = book_path
        self.get_voice = get_voice
        self.get_speed = get_speed
        self.test_thread = None

        sizer = wx.BoxSizer(wx.VERTICAL)
        self.SetSizer(sizer)

        help_text = wx.StaticText(self, label=HELP)
        help_text.Wrap(680)
        sizer.Add(help_text, 0, wx.ALL, 8)

        self.grid = wx.grid.Grid(self)
        self.grid.CreateGrid(0, 2)
        self.grid.SetColLabelValue(0, 'Name in the book')
        self.grid.SetColLabelValue(1, 'Sounds like')
        self.grid.SetColSize(0, 220)
        self.grid.SetColSize(1, 340)
        self.grid.SetRowLabelSize(40)
        for e in entries:
            self._append_row(e.word, e.sounds_like)
        if not entries:
            self._append_row('', '')
        sizer.Add(self.grid, 1, wx.ALL | wx.EXPAND, 8)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        for label, handler in [('➕ Add', self.on_add), ('➖ Remove', self.on_remove),
                               ('🔊 Test selected', self.on_test),
                               ('📂 Import…', self.on_import), ('💾 Export…', self.on_export)]:
            b = wx.Button(self, label=label)
            b.Bind(wx.EVT_BUTTON, handler)
            buttons.Add(b, 0, wx.ALL, 4)
            if label.startswith('🔊'):
                self.test_button = b
        sizer.Add(buttons, 0, wx.ALL, 4)

        sizer.Add(self.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL), 0, wx.ALL | wx.ALIGN_RIGHT, 8)
        self.entries_on_ok = []
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)

    def on_ok(self, event):
        # Commit the cell being typed in *before* the dialog closes; otherwise the last edit
        # (often the only one) is lost and the pronunciation "doesn't stick".
        if self.grid.IsCellEditControlEnabled():
            self.grid.DisableCellEditControl()
        self.entries_on_ok = self.get_entries()
        event.Skip()

    def _append_row(self, word, sounds_like):
        self.grid.AppendRows(1)
        row = self.grid.GetNumberRows() - 1
        self.grid.SetCellValue(row, 0, word)
        self.grid.SetCellValue(row, 1, sounds_like)

    def get_entries(self):
        if self.grid.IsCellEditControlEnabled():
            self.grid.SaveEditControlValue()
            self.grid.HideCellEditControl()
        entries = []
        for row in range(self.grid.GetNumberRows()):
            word = self.grid.GetCellValue(row, 0).strip()
            sounds_like = self.grid.GetCellValue(row, 1).strip()
            if word and sounds_like:
                entries.append(Pronunciation(word, sounds_like))
        return entries

    def _selected_row(self):
        rows = self.grid.GetSelectedRows()
        return rows[0] if rows else self.grid.GetGridCursorRow()

    def on_add(self, event):
        self._append_row('', '')
        self.grid.SetGridCursor(self.grid.GetNumberRows() - 1, 0)

    def on_remove(self, event):
        row = self._selected_row()
        if 0 <= row < self.grid.GetNumberRows():
            self.grid.DeleteRows(row, 1)

    def on_test(self, event):
        """Speak a short sentence using the selected name, with the current voice."""
        row = self._selected_row()
        entries = self.get_entries()
        if row < 0 or row >= self.grid.GetNumberRows():
            return
        word = self.grid.GetCellValue(row, 0).strip()
        if not word:
            return
        voice, speed = self.get_voice(), self.get_speed()
        self.test_button.Disable()

        def speak():
            try:
                import numpy as np
                import soundfile
                import audiblez.core as core
                pipeline = core.make_pipeline(voice[0])
                core.load_spacy()
                segments = core.gen_audio_segments(
                    pipeline, f'{word}. This is {word}.', voice=voice, speed=speed, pronunciations=entries)
                tmp = NamedTemporaryFile(suffix='.wav', delete=False)
                soundfile.write(tmp, np.concatenate(segments), core.sample_rate)
                subprocess.run(['ffplay', '-autoexit', '-nodisp', tmp.name])
            finally:
                wx.CallAfter(self.test_button.Enable)

        if self.test_thread and self.test_thread.is_alive():
            return
        self.test_thread = threading.Thread(target=speak, daemon=True)
        self.test_thread.start()

    def on_import(self, event):
        with wx.FileDialog(self, 'Import pronunciation list', wildcard='Text files (*.txt)|*.txt|All files|*',
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() == wx.ID_CANCEL:
                return
            existing = {e.word.lower() for e in self.get_entries()}
            for e in pronunciation.load(dialog.GetPath()):
                if e.word.lower() not in existing:
                    self._append_row(e.word, e.sounds_like)

    def on_export(self, event):
        default = pronunciation.default_path_for(self.book_path)
        with wx.FileDialog(self, 'Export pronunciation list', defaultDir=str(default.parent),
                           defaultFile=default.name, wildcard='Text files (*.txt)|*.txt',
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            if dialog.ShowModal() == wx.ID_CANCEL:
                return
            pronunciation.save(dialog.GetPath(), self.get_entries())
