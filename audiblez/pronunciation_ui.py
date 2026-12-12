# -*- coding: utf-8 -*-
"""wx dialog for editing the pronunciation list of the open book."""
import subprocess
import threading
from tempfile import NamedTemporaryFile

import wx
import wx.grid

from audiblez import pronunciation
from audiblez.pronunciation import Pronunciation
from audiblez import theme

HELP = ('Write how each name should sound. Use a respelling such as "her-MY-oh-nee" (CAPITALS for the '
        'stressed part help), or phonemes between slashes such as "/kˈOkəɹO/" for English voices.\n'
        'Matching is whole-word and ignores case. The list is saved next to the book as '
        '"<book>.pronunciations.txt" and is also used by the command line.')


class PronunciationDialog(wx.Dialog):
    def __init__(self, parent, entries, book_path, get_voice, get_speed):
        super().__init__(parent, title='Name Pronunciations', size=(760, 600),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.book_path = book_path
        self.get_voice = get_voice
        self.get_speed = get_speed
        self.test_thread = None

        self.SetBackgroundColour(theme.BG)
        pad = theme.PAD
        sizer = wx.BoxSizer(wx.VERTICAL)
        self.SetSizer(sizer)

        sizer.Add(theme.label(self, 'Pronunciations', 13, weight=wx.FONTWEIGHT_MEDIUM), 0,
                  wx.LEFT | wx.RIGHT | wx.TOP, pad)
        help_text = theme.label(self, HELP, 9, theme.TEXT_MUTED)
        help_text.Wrap(680)
        sizer.Add(help_text, 0, wx.ALL, pad)
        sizer.Add(theme.Divider(self), 0, wx.EXPAND)

        self.grid = wx.grid.Grid(self, style=wx.BORDER_NONE)
        self.grid.CreateGrid(0, 2)
        self.grid.SetColLabelValue(0, 'Name in the book')
        self.grid.SetColLabelValue(1, 'Sounds like')
        self.grid.SetColSize(0, 220)
        self.grid.SetColSize(1, 340)
        self.grid.SetRowLabelSize(40)
        self.grid.SetDefaultRowSize(30)
        self.grid.SetColLabelSize(30)
        self.grid.SetBackgroundColour(theme.BG)
        self.grid.SetDefaultCellBackgroundColour(theme.BG_INPUT)
        self.grid.SetDefaultCellTextColour(theme.TEXT)
        self.grid.SetDefaultCellFont(theme.font(10))
        self.grid.SetDefaultCellAlignment(wx.ALIGN_LEFT, wx.ALIGN_CENTRE)
        self.grid.SetGridLineColour(theme.BORDER)
        self.grid.SetLabelBackgroundColour(theme.BG_ALT)
        self.grid.SetLabelTextColour(theme.TEXT_MUTED)
        self.grid.SetLabelFont(theme.font(9, weight=wx.FONTWEIGHT_MEDIUM))
        self.grid.SetCellHighlightColour(theme.ACCENT)
        self.grid.SetSelectionBackground(theme.BG_SELECTED)
        self.grid.SetSelectionForeground(theme.TEXT)
        self.grid.GetGridWindow().SetBackgroundColour(theme.BG)
        for e in entries:
            self._append_row(e.word, e.sounds_like)
        if not entries:
            self._append_row('', '')
        sizer.Add(self.grid, 1, wx.ALL | wx.EXPAND, pad)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        for label, kind, icon, handler in [('Add', 'secondary', 'plus', self.on_add),
                                           ('Remove', 'danger', None, self.on_remove),
                                           ('Test selected', 'secondary', 'speaker', self.on_test),
                                           ('Import…', 'ghost', None, self.on_import),
                                           ('Export…', 'ghost', None, self.on_export)]:
            b = theme.Button(self, label, kind=kind, icon=icon)
            b.Bind(wx.EVT_BUTTON, handler)
            buttons.Add(b, 0, wx.RIGHT, 8)
            if label.startswith('Test'):
                self.test_button = b
        sizer.Add(buttons, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, pad)

        sizer.Add(theme.Divider(self), 0, wx.EXPAND)
        footer = wx.BoxSizer(wx.HORIZONTAL)
        footer.AddStretchSpacer()
        cancel = theme.Button(self, 'Cancel', id=wx.ID_CANCEL)
        cancel.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_CANCEL))
        ok = theme.Button(self, 'Save names', kind='primary', id=wx.ID_OK)
        ok.Bind(wx.EVT_BUTTON, self.on_ok)
        footer.Add(cancel, 0, wx.RIGHT, 8)
        footer.Add(ok, 0)
        sizer.Add(footer, 0, wx.ALL | wx.EXPAND, pad)
        self.entries_on_ok = []

    def on_ok(self, event):
        # Commit the cell being typed in *before* the dialog closes; otherwise the last edit
        # (often the only one) is lost and the pronunciation "doesn't stick".
        if self.grid.IsCellEditControlEnabled():
            self.grid.DisableCellEditControl()
        self.entries_on_ok = self.get_entries()
        self.EndModal(wx.ID_OK)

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
