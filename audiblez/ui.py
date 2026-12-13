#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# A simple wxWidgets UI for audiblez (dark, flat look: see theme.py)

import torch.cuda
import numpy as np
import soundfile
import threading
import platform
import subprocess
import io
import os
import wx
from wx.lib.newevent import NewEvent
from wx.lib.scrolledpanel import ScrolledPanel
from PIL import Image
from tempfile import NamedTemporaryFile
from pathlib import Path

from audiblez.voices import voice_label, voice_from_label, voice_labels
from audiblez import pronunciation
from audiblez import session
from audiblez import theme

EVENTS = {
    'CORE_STARTED': NewEvent(),
    'CORE_PROGRESS': NewEvent(),
    'CORE_CHAPTER_STARTED': NewEvent(),
    'CORE_CHAPTER_FINISHED': NewEvent(),
    'CORE_FINISHED': NewEvent(),
    'CORE_STOPPED': NewEvent(),
}

STATUS_STYLE = {
    'Planned': ('Queued', theme.TEXT_MUTED),
    'In Progress': ('● Working', theme.ACCENT_HOVER),
    'Done': ('✓ Done', theme.SUCCESS),
    'Paused': ('Paused', theme.WARNING),
}


class ChapterList(wx.VListBox):
    """Owner-drawn chapter list: checkbox, title (or file name), length and synthesis status."""
    ROW_H = 44
    BOX = 14

    def __init__(self, parent, chapters, on_toggle, on_select):
        super().__init__(parent, style=wx.BORDER_NONE | wx.LB_SINGLE)
        self.chapters = chapters
        self.on_toggle = on_toggle
        self.on_select = on_select
        self.statuses = [''] * len(chapters)
        self.checkboxes_enabled = True
        self.hover_row = -1
        self.SetBackgroundColour(theme.BG)
        self.font_title = theme.font(10)
        self.font_mono = theme.font(9, mono=True)
        self.font_small = theme.font(8, mono=True)
        self.SetItemCount(len(chapters))
        self.Bind(wx.EVT_LEFT_DOWN, self._on_left_down)
        self.Bind(wx.EVT_LISTBOX, lambda e: self.on_select(e.GetSelection()))
        self.Bind(wx.EVT_MOTION, self._on_motion)
        self.Bind(wx.EVT_LEAVE_WINDOW, self._on_leave)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key)

    # -- API used by the main window
    def set_checked(self, i, on):
        self.chapters[i].is_selected = on
        self.RefreshRow(i)

    def set_status(self, i, status):
        self.statuses[i] = status
        self.RefreshRow(i)

    def get_status(self, i):
        return self.statuses[i]

    def enable_checkboxes(self, on):
        self.checkboxes_enabled = on
        self.Refresh()

    # -- events
    def _on_left_down(self, event):
        row = self.VirtualHitTest(event.GetY())
        if row != wx.NOT_FOUND and event.GetX() < 12 + self.BOX + 10 and self.checkboxes_enabled:
            self.on_toggle(row, not self.chapters[row].is_selected)
            self.RefreshRow(row)
            return
        event.Skip()

    def _on_key(self, event):
        sel = self.GetSelection()
        if event.GetKeyCode() == wx.WXK_SPACE and sel != wx.NOT_FOUND and self.checkboxes_enabled:
            self.on_toggle(sel, not self.chapters[sel].is_selected)
            self.RefreshRow(sel)
        else:
            event.Skip()

    def _on_motion(self, event):
        row = self.VirtualHitTest(event.GetY())
        if row != self.hover_row:
            old, self.hover_row = self.hover_row, row
            for r in (old, row):
                if r != wx.NOT_FOUND and 0 <= r < self.GetItemCount():
                    self.RefreshRow(r)
        event.Skip()

    def _on_leave(self, event):
        old, self.hover_row = self.hover_row, -1
        if 0 <= old < self.GetItemCount():
            self.RefreshRow(old)
        event.Skip()

    # -- drawing
    def OnMeasureItem(self, n):
        return self.ROW_H

    def OnDrawBackground(self, dc, rect, n):
        if self.IsSelected(n):
            colour = theme.BG_SELECTED
        elif n == self.hover_row:
            colour = theme.BG_HOVER
        else:
            colour = theme.BG
        dc.SetBrush(wx.Brush(colour))
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.DrawRectangle(rect)
        if self.IsSelected(n):
            dc.SetBrush(wx.Brush(theme.ACCENT))
            dc.DrawRectangle(rect.x, rect.y, 2, rect.height)

    def OnDrawItem(self, dc, rect, n):
        c = self.chapters[n]
        x, y, w, h = rect.x, rect.y, rect.width, rect.height
        included = c.is_selected
        gc = wx.GraphicsContext.Create(dc)
        # checkbox
        bx, by = x + 12, y + (h - self.BOX) // 2
        if included:
            fill = theme.ACCENT if self.checkboxes_enabled else wx.Colour(60, 78, 125)
            gc.SetBrush(wx.Brush(fill))
            gc.SetPen(wx.TRANSPARENT_PEN)
            gc.DrawRoundedRectangle(bx, by, self.BOX, self.BOX, 3)
            theme.draw_icon(gc, 'check', bx, by, self.BOX, wx.WHITE)
        else:
            gc.SetBrush(wx.Brush(theme.BG_INPUT))
            gc.SetPen(wx.Pen(theme.BORDER_STRONG, 1))
            gc.DrawRoundedRectangle(bx + 0.5, by + 0.5, self.BOX - 1, self.BOX - 1, 3)
        # status (right) and length
        status_text, status_colour = STATUS_STYLE.get(self.statuses[n], ('', theme.TEXT_MUTED))
        right = x + w - 16
        dc.SetFont(self.font_small)
        if status_text:
            dc.SetTextForeground(status_colour)
            sw, sh = dc.GetTextExtent(status_text)
            dc.DrawText(status_text, right - sw, y + (h - sh) // 2)
        status_col = 84
        n_chars = len(c.extracted_text)
        length = f'{n_chars:,}' if n_chars else '0 chars'
        dc.SetFont(self.font_mono)
        dc.SetTextForeground(theme.TEXT_DIM if not included else theme.TEXT_MUTED)
        lw, lh = dc.GetTextExtent(length)
        dc.DrawText(length, right - status_col - lw, y + (h - lh) // 2)
        # title + file name, clipped before the length column
        text_x = bx + self.BOX + 12
        clip_w = right - status_col - lw - 16 - text_x
        dc.SetClippingRegion(text_x, y, max(clip_w, 0), h)
        title = getattr(c, 'display_title', '') or ''
        if title:
            dc.SetFont(self.font_title)
            dc.SetTextForeground(theme.TEXT if included else theme.TEXT_DIM)
            tw, th = dc.GetTextExtent(title)
            dc.DrawText(title, text_x, y + (h - th) // 2)
            dc.SetFont(self.font_small)
            dc.SetTextForeground(theme.TEXT_DIM)
            fw, fh = dc.GetTextExtent(c.short_name)
            dc.DrawText(c.short_name, text_x + tw + 10, y + (h - fh) // 2 + 1)
        else:
            dc.SetFont(self.font_mono)
            dc.SetTextForeground(theme.TEXT if included else theme.TEXT_DIM)
            fw, fh = dc.GetTextExtent(c.short_name)
            dc.DrawText(c.short_name, text_x, y + (h - fh) // 2)
        dc.DestroyClippingRegion()


def default_output_folder(book_path):
    """Save the audiobook next to the epub, unless that folder can't be written to."""
    if book_path:
        folder = os.path.dirname(os.path.abspath(book_path))
        if os.access(folder, os.W_OK):
            return folder
    return os.path.abspath('.')


class MainWindow(wx.Frame):
    def __init__(self, parent, title):
        screen_width, screen_h = wx.GetDisplaySize()
        self.window_width = max(1100, int(screen_width * 0.6))
        height = min(int(screen_h * 0.9), max(720, self.window_width * 3 // 4))
        super().__init__(parent, title=title, size=(self.window_width, height))
        self.SetMinSize((960, 640))
        self.SetBackgroundColour(theme.BG)
        self.preview_threads = []
        self.selected_chapter = None
        self.selected_book = None
        self.selected_file_path = None
        self.document_chapters = []
        self.synthesis_in_progress = False
        self.pronunciations = []
        self.casting = None  # audiblez.characters.Casting when character voices are on
        self.last_casting = None
        self.selected_speed = 1.0

        self.Bind(EVENTS['CORE_STARTED'][1], self.on_core_started)
        self.Bind(EVENTS['CORE_CHAPTER_STARTED'][1], self.on_core_chapter_started)
        self.Bind(EVENTS['CORE_CHAPTER_FINISHED'][1], self.on_core_chapter_finished)
        self.Bind(EVENTS['CORE_PROGRESS'][1], self.on_core_progress)
        self.Bind(EVENTS['CORE_FINISHED'][1], self.on_core_finished)
        self.Bind(EVENTS['CORE_STOPPED'][1], self.on_core_stopped)
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.stop_event = None
        self.last_saved_progress = 0

        self.create_menu()
        self.create_layout()
        self.update_controls()
        self.Centre()
        self.Show(True)
        from audiblez import updater
        wx.CallLater(3000, updater.check_in_background, self)
        if Path('../epub/lewis.epub').exists(): self.open_epub('../epub/lewis.epub')

    # ------------------------------------------------------------------ menu
    def create_menu(self):
        """No menu bar (the header replaces it): the header's About button pops this menu up."""
        from audiblez import updater, gpu
        menu = self.app_menu = wx.Menu()
        open_item = menu.Append(wx.ID_OPEN, "&Open EPUB…\tCtrl+O")
        self.Bind(wx.EVT_MENU, self.on_open, open_item)
        menu.AppendSeparator()
        updater.add_update_items(self, menu)
        gpu_menu = gpu.build_menu(self)
        if gpu_menu is not None:
            menu.AppendSubMenu(gpu_menu, '&GPU')
        menu.AppendSeparator()
        about_item = menu.Append(wx.ID_ABOUT, "&About Audiblez")
        self.Bind(wx.EVT_MENU, lambda e: self.about_dialog(), about_item)
        exit_item = menu.Append(wx.ID_EXIT, "&Quit\tCtrl+Q")
        self.Bind(wx.EVT_MENU, self.on_exit, exit_item)
        self.SetAcceleratorTable(wx.AcceleratorTable([
            (wx.ACCEL_CTRL, ord('O'), wx.ID_OPEN),
            (wx.ACCEL_CTRL, ord('Q'), wx.ID_EXIT),
        ]))

    def show_app_menu(self, event):
        button = event.GetEventObject()
        pos = button.GetScreenPosition() + wx.Point(0, button.GetSize().height + 2)
        self.PopupMenu(self.app_menu, self.ScreenToClient(pos))

    # ------------------------------------------------------------------ layout
    def create_layout(self):
        # root
        #   header            Audiblez  [Open EPUB]  Title · Author · 653,867 chars        About
        #   body
        #     left            CHAPTERS list / CONTENT preview+editor (or the empty state)
        #     right           VOICE & SPEED, ENGINE & OUTPUT, CUSTOMIZATION, then progress + Start/Pause
        root = wx.BoxSizer(wx.VERTICAL)
        self.SetSizer(root)
        root.Add(self.create_header(), 0, wx.EXPAND)
        root.Add(theme.Divider(self), 0, wx.EXPAND)

        body = wx.BoxSizer(wx.HORIZONTAL)
        root.Add(body, 1, wx.EXPAND)
        self.left_panel = wx.Panel(self)
        self.left_panel.SetBackgroundColour(theme.BG)
        self.left_sizer = wx.BoxSizer(wx.VERTICAL)
        self.left_panel.SetSizer(self.left_sizer)
        self.left_sizer.Add(self.create_empty_state(self.left_panel), 1, wx.EXPAND)
        body.Add(self.left_panel, 11, wx.EXPAND)
        body.Add(theme.Divider(self, vertical=True), 0, wx.EXPAND)
        body.Add(self.create_right_panel(self), 9, wx.EXPAND)

    def create_header(self):
        header = self.header = wx.Panel(self, size=(-1, 46))
        header.SetBackgroundColour(theme.BG_HEADER)
        sizer = wx.BoxSizer(wx.HORIZONTAL)
        header.SetSizer(sizer)
        sizer.Add(theme.label(header, 'Audiblez', 11, bold=True), 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 12)
        open_button = theme.Button(header, 'Open EPUB', small=True, icon='folder')
        open_button.Bind(wx.EVT_BUTTON, self.on_open)
        sizer.Add(open_button, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 14)
        self.cover_bitmap = wx.StaticBitmap(header)
        self.cover_bitmap.Hide()
        sizer.Add(self.cover_bitmap, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 16)
        self.book_title_label = theme.label(header, '', 10, weight=wx.FONTWEIGHT_MEDIUM)
        self.book_author_label = theme.label(header, '', 10, theme.TEXT_MUTED)
        self.book_length_label = theme.label(header, '', 9, theme.TEXT_MUTED, mono=True)
        self.header_dots = [theme.label(header, '·', 10, theme.TEXT_DIM) for _ in range(2)]
        sizer.Add(self.book_title_label, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 10)
        sizer.Add(self.header_dots[0], 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT | wx.RIGHT, 8)
        sizer.Add(self.book_author_label, 0, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(self.header_dots[1], 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT | wx.RIGHT, 8)
        sizer.Add(self.book_length_label, 0, wx.ALIGN_CENTER_VERTICAL)
        for dot in self.header_dots:
            dot.Hide()
        sizer.AddStretchSpacer()
        about_button = theme.Button(header, 'About', kind='ghost', small=True)
        about_button.SetToolTip('Updates, GPU, about Audiblez and quit')
        about_button.Bind(wx.EVT_BUTTON, self.show_app_menu)
        sizer.Add(about_button, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        return header

    def update_header(self):
        has_book = self.selected_book is not None
        total_len = sum(len(c.extracted_text) for c in self.document_chapters)
        self.book_title_label.SetLabelText(self.selected_book_title if has_book else '')
        self.book_author_label.SetLabelText(self.selected_book_author if has_book else '')
        self.book_length_label.SetLabel(f'{total_len:,} chars' if has_book else '')
        self.header_dots[0].Show(has_book and bool(self.selected_book_author))
        self.header_dots[1].Show(has_book)
        self.header.Layout()

    def create_empty_state(self, parent):
        panel = self.empty_panel = wx.Panel(parent)
        panel.SetBackgroundColour(theme.BG)
        sizer = wx.BoxSizer(wx.VERTICAL)
        panel.SetSizer(sizer)
        sizer.AddStretchSpacer(2)
        sizer.Add(theme.label(panel, 'No book open', 14, weight=wx.FONTWEIGHT_MEDIUM), 0, wx.ALIGN_CENTER)
        sizer.Add(theme.label(panel, 'Open an EPUB to pick chapters, voices and characters.', 10,
                              theme.TEXT_MUTED), 0, wx.ALIGN_CENTER | wx.TOP, 8)
        button = theme.Button(panel, 'Open EPUB', kind='primary', icon='folder')
        button.Bind(wx.EVT_BUTTON, self.on_open)
        sizer.Add(button, 0, wx.ALIGN_CENTER | wx.TOP, 20)
        sizer.AddStretchSpacer(3)
        return panel

    def create_book_view(self, parent):
        """Chapters list on top, the selected chapter's text below."""
        panel = wx.Panel(parent)
        panel.SetBackgroundColour(theme.BG)
        sizer = wx.BoxSizer(wx.VERTICAL)
        panel.SetSizer(sizer)

        head = wx.BoxSizer(wx.HORIZONTAL)
        row, _, self.chapters_count_label = theme.section_label(panel, 'Chapters', '')
        head.Add(row, 0, wx.ALIGN_CENTER_VERTICAL)
        head.AddStretchSpacer()
        self.select_all_button = theme.Button(panel, 'Select All', kind='ghost', small=True)
        self.select_all_button.Bind(wx.EVT_BUTTON, self.on_select_all)
        head.Add(self.select_all_button, 0, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(head, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 12)
        sizer.SetItemMinSize(head, -1, 40)
        sizer.Add(theme.Divider(panel), 0, wx.EXPAND)

        self.table = ChapterList(panel, self.document_chapters, self.on_chapter_toggled, self.on_chapter_selected)
        sizer.Add(self.table, 1, wx.EXPAND)
        sizer.Add(theme.Divider(panel), 0, wx.EXPAND)

        content_head = wx.BoxSizer(wx.HORIZONTAL)
        row, _, _ = theme.section_label(panel, 'Content')
        content_head.Add(row, 0, wx.ALIGN_CENTER_VERTICAL)
        self.chapter_label = theme.label(panel, '', 10)
        self.chapter_length_label = theme.label(panel, '', 8, theme.TEXT_DIM, mono=True)
        content_head.Add(self.chapter_label, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 12)
        content_head.Add(self.chapter_length_label, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 10)
        content_head.AddStretchSpacer()
        self.preview_button = theme.Button(panel, 'Preview', small=True, icon='speaker')
        self.preview_button.SetToolTip('Hear the start of this chapter with the chosen voice and speed')
        self.preview_button.Bind(wx.EVT_BUTTON, self.on_preview_chapter)
        content_head.Add(self.preview_button, 0, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(content_head, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 12)
        sizer.SetItemMinSize(content_head, -1, 44)
        sizer.Add(theme.Divider(panel), 0, wx.EXPAND)

        self.text_area = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.BORDER_NONE | wx.TE_RICH2)
        self.text_area.SetBackgroundColour(theme.BG)
        self.text_area.SetForegroundColour(theme.TEXT)
        self.text_area.SetFont(theme.font(11))
        # On text change, update the extracted_text attribute of the selected_chapter:
        self.text_area.Bind(wx.EVT_TEXT, self.on_text_edited)
        sizer.Add(self.text_area, 1, wx.EXPAND | wx.LEFT | wx.TOP, 12)
        return panel

    def about_dialog(self):
        from audiblez import updater
        msg = ("A simple tool to generate audiobooks from EPUB files using Kokoro-82M models\n" +
               "Distributed under the MIT License.\n\n" +
               "by Claudio Santini 2025\nand many contributors.\n\n" +
               "https://claudio.uk\n\n" +
               f"Version {updater.current_version()}")
        wx.MessageBox(msg, "Audiblez")

    def create_right_panel(self, parent):
        self.right_panel = wx.Panel(parent)
        self.right_panel.SetBackgroundColour(theme.BG_ALT)
        right_sizer = wx.BoxSizer(wx.VERTICAL)
        self.right_panel.SetSizer(right_sizer)

        scroll = ScrolledPanel(self.right_panel, style=wx.BORDER_NONE)
        scroll.SetBackgroundColour(theme.BG_ALT)
        scroll_sizer = wx.BoxSizer(wx.HORIZONTAL)
        scroll.SetSizer(scroll_sizer)
        self.params_panel = wx.Panel(scroll)
        self.params_panel.SetBackgroundColour(theme.BG_ALT)
        scroll_sizer.AddStretchSpacer(1)
        scroll_sizer.Add(self.params_panel, 8, wx.EXPAND | wx.TOP | wx.BOTTOM, 20)
        scroll_sizer.AddStretchSpacer(1)
        self.create_params_panel()
        scroll.SetupScrolling(scroll_x=False)
        right_sizer.Add(scroll, 1, wx.EXPAND)
        right_sizer.Add(theme.Divider(self.right_panel), 0, wx.EXPAND)

        footer = wx.BoxSizer(wx.HORIZONTAL)
        footer.AddStretchSpacer(1)
        self.synth_panel = wx.Panel(self.right_panel)
        self.synth_panel.SetBackgroundColour(theme.BG_ALT)
        footer.Add(self.synth_panel, 8, wx.EXPAND | wx.TOP | wx.BOTTOM, 18)
        footer.AddStretchSpacer(1)
        self.create_synthesis_panel()
        right_sizer.Add(footer, 0, wx.EXPAND)
        return self.right_panel

    def create_params_panel(self):
        panel = self.params_panel
        sizer = wx.BoxSizer(wx.VERTICAL)
        panel.SetSizer(sizer)

        # Voice & speed
        sizer.Add(theme.section_label(panel, 'Voice & Speed')[0], 0, wx.BOTTOM, 14)
        row = wx.FlexGridSizer(rows=2, cols=2, vgap=6, hgap=16)
        row.AddGrowableCol(0, 1)
        row.Add(theme.label(panel, 'Voice', 9, theme.TEXT_MUTED))
        row.Add(theme.label(panel, 'Speed', 9, theme.TEXT_MUTED))
        # Plain-text voice names ("Emma · UK female"), British first; no emoji flags
        # (some GTK themes draw colour emoji huge in dropdowns).
        self.voice_choices = voice_labels()
        default_voice = voice_label('bf_emma')
        self.selected_voice = default_voice
        self.voice_dropdown = wx.Choice(panel, choices=self.voice_choices)
        self.voice_dropdown.SetStringSelection(default_voice)
        self.voice_dropdown.SetFont(theme.font(10))
        self.voice_dropdown.Bind(wx.EVT_CHOICE, self.on_select_voice)
        row.Add(self.voice_dropdown, 1, wx.EXPAND | wx.ALIGN_CENTER_VERTICAL)
        self.speed_stepper = theme.Stepper(panel, value=1.0)
        self.speed_stepper.SetToolTip('Reading speed (0.5x to 2.0x)')
        self.speed_stepper.Bind(wx.EVT_SPINCTRLDOUBLE, self.on_select_speed)
        row.Add(self.speed_stepper, 0, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(row, 0, wx.EXPAND)

        sizer.Add(theme.Divider(panel), 0, wx.EXPAND | wx.TOP | wx.BOTTOM, 22)

        # Engine & output
        sizer.Add(theme.section_label(panel, 'Engine & Output')[0], 0, wx.BOTTOM, 14)
        grid = wx.FlexGridSizer(cols=2, vgap=6, hgap=16)
        grid.AddGrowableCol(1, 1)
        grid.Add(theme.label(panel, 'Engine', 9, theme.TEXT_MUTED))
        grid.Add(theme.label(panel, 'Output Folder', 9, theme.TEXT_MUTED))
        engine_col = wx.BoxSizer(wx.VERTICAL)
        self.engine_toggle = theme.Segmented(panel, ['CPU', 'CUDA'], 1 if torch.cuda.is_available() else 0)
        self.engine_toggle.SetMinSize((180, 34))
        self.engine_toggle.Bind(wx.EVT_CHOICE, self.on_select_engine)
        engine_col.Add(self.engine_toggle, 0, wx.EXPAND)
        from audiblez import gpu
        if gpu.should_offer():
            enable_gpu = theme.Button(panel, 'Enable GPU…', kind='ghost', small=True)
            enable_gpu.SetToolTip('Download CUDA PyTorch (about 3 GB) so the NVIDIA GPU can be used')
            enable_gpu.Bind(wx.EVT_BUTTON, lambda event: gpu.enable_dialog(self))
            engine_col.Add(enable_gpu, 0, wx.TOP, 4)
        grid.Add(engine_col, 0)
        out_row = wx.BoxSizer(wx.HORIZONTAL)
        self.output_folder_text_ctrl = wx.TextCtrl(panel, value=default_output_folder(None), style=wx.TE_READONLY)
        theme.style_input(self.output_folder_text_ctrl)
        self.output_folder_text_ctrl.SetFont(theme.font(9, mono=True))
        self.output_folder_text_ctrl.SetMinSize((120, 34))
        output_folder_button = theme.Button(panel, 'Select')
        output_folder_button.Bind(wx.EVT_BUTTON, self.open_output_folder_dialog)
        out_row.Add(self.output_folder_text_ctrl, 1, wx.ALIGN_CENTER_VERTICAL)
        out_row.Add(output_folder_button, 0, wx.LEFT | wx.ALIGN_CENTER_VERTICAL, 8)
        grid.Add(out_row, 1, wx.EXPAND)
        sizer.Add(grid, 0, wx.EXPAND)

        sizer.Add(theme.Divider(panel), 0, wx.EXPAND | wx.TOP | wx.BOTTOM, 22)

        # Customization: the two sub-pages
        sizer.Add(theme.section_label(panel, 'Customization')[0], 0, wx.BOTTOM, 14)
        self.characters_card = theme.Card(panel, 'Characters & Voices', 'Off (one voice for everything)')
        self.characters_card.SetToolTip('Scan the book for characters and give them their own voices')
        self.characters_card.Bind(wx.EVT_BUTTON, self.on_characters)
        sizer.Add(self.characters_card, 0, wx.EXPAND | wx.BOTTOM, 10)
        self.pronunciations_card = theme.Card(panel, 'Pronunciations', self.pronunciations_card_subtitle())
        self.pronunciations_card.SetToolTip('Tell the voices how to say names and other words')
        self.pronunciations_card.Bind(wx.EVT_BUTTON, self.on_edit_pronunciations)
        sizer.Add(self.pronunciations_card, 0, wx.EXPAND)

    def pronunciations_card_subtitle(self):
        n = len(self.pronunciations)
        return f"{n} custom name{'s' if n != 1 else ''}" if n else 'None yet: set how names are said'

    def on_edit_pronunciations(self, event):
        from audiblez.pronunciation_ui import PronunciationDialog
        with PronunciationDialog(self, self.pronunciations, self.selected_file_path,
                                 self.get_selected_voice, self.get_selected_speed) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            entries = dialog.entries_on_ok
        self.set_pronunciations(entries)

    def create_synthesis_panel(self):
        panel = self.synth_panel
        sizer = wx.BoxSizer(wx.VERTICAL)
        panel.SetSizer(sizer)

        top = wx.BoxSizer(wx.HORIZONTAL)
        self.progress_bar_label = theme.label(panel, 'Ready', 10, weight=wx.FONTWEIGHT_MEDIUM)
        self.eta_label = theme.label(panel, '', 9, theme.TEXT_MUTED, mono=True)
        top.Add(self.progress_bar_label, 0, wx.ALIGN_CENTER_VERTICAL)
        top.AddStretchSpacer()
        top.Add(self.eta_label, 0, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(top, 0, wx.EXPAND)
        self.progress_bar = theme.Progress(panel)
        sizer.Add(self.progress_bar, 0, wx.EXPAND | wx.TOP | wx.BOTTOM, 12)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.start_button = theme.Button(panel, "Start Synthesis", kind='primary', icon='play')
        self.start_button.Bind(wx.EVT_BUTTON, self.on_start)
        self.pause_button = theme.Button(panel, "Pause", icon='pause')
        self.pause_button.SetToolTip('Stop after the current sentence and keep everything made so far.\n'
                                     'Resume now, or later after reopening the book.')
        self.pause_button.Bind(wx.EVT_BUTTON, self.on_pause)
        buttons.Add(self.start_button, 1, wx.RIGHT, 6)
        buttons.Add(self.pause_button, 1, wx.LEFT, 6)
        sizer.Add(buttons, 0, wx.EXPAND)

    def update_controls(self):
        """Enable what makes sense for 'no book' / 'book open' / 'synthesis running'."""
        has_book = self.selected_book is not None
        running = self.synthesis_in_progress
        self.start_button.Enable(has_book and not running)
        self.pause_button.Enable(running and not (self.stop_event and self.stop_event.is_set()))
        for card in (self.characters_card, self.pronunciations_card):
            card.Enable(has_book and not running)
        self.params_panel.Enable(not running)
        if has_book:
            self.update_chapter_count()

    def update_chapter_count(self):
        chosen = sum(1 for c in self.document_chapters if c.is_selected)
        self.chapters_count_label.SetLabel(f'{chosen}/{len(self.document_chapters)}')
        all_on = chosen == len(self.document_chapters)
        self.select_all_button.SetLabel('Select None' if all_on else 'Select All')
        self.chapters_count_label.GetContainingSizer().Layout()

    # ------------------------------------------------------------------ synthesis events
    def on_core_started(self, event):
        print('CORE_STARTED')
        self.progress_bar.SetValue(0)
        self.progress_bar_label.SetLabel('Synthesis Progress: 0%')
        self.synth_panel.Layout()

    def on_core_chapter_started(self, event):
        self.set_table_chapter_status(event.chapter_index, "In Progress")

    def on_core_chapter_finished(self, event):
        self.set_table_chapter_status(event.chapter_index, "Done")

    def on_core_progress(self, event):
        self.progress_bar.SetValue(event.stats.progress)
        stage = getattr(event.stats, 'stage', 'Synthesis')  # 'Creating M4B' during the final step
        self.progress_bar_label.SetLabel(f"{stage} Progress: {event.stats.progress}%")
        eta = str(event.stats.eta)
        if eta.startswith('00d '):
            eta = eta[4:]
        self.eta_label.SetLabel(f"{eta} remaining")
        self.synth_panel.Layout()
        if event.stats.progress >= self.last_saved_progress + 1:   # keep the session's % fresh
            self.last_saved_progress = event.stats.progress
            session.update_progress(self.selected_file_path, self.output_folder_text_ctrl.GetValue(),
                                    event.stats.progress)

    def on_core_finished(self, event):
        self.synthesis_in_progress = False
        self.start_button.SetLabel("Start Synthesis")
        self.progress_bar.SetValue(100)
        self.progress_bar_label.SetLabel('Finished')
        self.eta_label.SetLabel('')
        self.table.enable_checkboxes(True)
        self.update_controls()
        self.synth_panel.Layout()
        session.clear(self.selected_file_path, self.output_folder_text_ctrl.GetValue())
        self.open_folder_with_explorer(self.output_folder_text_ctrl.GetValue())

    def on_core_stopped(self, event):
        """Synthesis paused (or failed): let the user change nothing important and resume."""
        self.synthesis_in_progress = False
        self.stop_event = None
        self.pause_button.SetLabel("Pause")
        self.start_button.SetLabel("Resume Synthesis")
        self.table.enable_checkboxes(True)
        for i, chapter in enumerate(self.document_chapters):
            if self.table.get_status(i) in ('Planned', 'In Progress'):
                self.set_table_chapter_status(i, 'Paused')
        error = getattr(event, 'error', None)
        self.progress_bar_label.SetLabel('Stopped by an error' if error else 'Paused')
        self.eta_label.SetLabel('see the terminal, then Resume' if error else 'resume now or later')
        self.update_controls()
        self.synth_panel.Layout()

    def on_pause(self, event):
        if self.stop_event is not None:
            self.stop_event.set()
            self.pause_button.SetLabel("Pausing after this sentence…")
            self.pause_button.Disable()
            self.synth_panel.Layout()

    def on_close(self, event):
        thread = getattr(self, 'core_thread', None)
        if thread is not None and thread.is_alive():
            if wx.MessageBox('An audiobook is being made. Pause it and quit? You can resume it later.',
                             'Pause and quit?', wx.YES_NO | wx.ICON_QUESTION) != wx.YES:
                event.Veto()
                return
            self.stop_event.set()
            with wx.BusyInfo('Saving progress…'):
                thread.join(timeout=300)
        event.Skip()

    # ------------------------------------------------------------------ settings handlers
    def open_output_folder_dialog(self, event):
        with wx.DirDialog(self, "Choose a directory:", defaultPath=self.output_folder_text_ctrl.GetValue(),
                          style=wx.DD_DEFAULT_STYLE) as dialog:
            if dialog.ShowModal() == wx.ID_CANCEL:
                return
            output_folder = dialog.GetPath()
            print(f"Selected output folder: {output_folder}")
            self.output_folder_text_ctrl.SetValue(output_folder)

    def on_select_engine(self, event):
        torch.set_default_device('cuda' if event.GetInt() == 1 else 'cpu')

    def on_characters(self, event):
        from audiblez.ui_cast import CastDialog
        def selected_texts():
            return [c.extracted_text for c in self.document_chapters if c.is_selected]
        casting = self.casting or self.last_casting
        dlg = CastDialog(self, casting, self.get_selected_voice(), selected_texts,
                         book_path=self.selected_file_path, speed=self.get_selected_speed(),
                         pronunciations=self.pronunciations, book_info=self.current_book_info())
        result = dlg.ShowModal()
        if result == wx.ID_OK:
            self.casting = dlg.casting
        elif result == wx.ID_NO:
            self.last_casting = dlg.casting  # keep edits in case they turn it back on
            self.casting = None
        if result in (wx.ID_OK, wx.ID_NO):
            self.set_pronunciations(dlg.pronunciations)
        dlg.Destroy()
        self.update_characters_status()

    def current_book_info(self):
        book = getattr(self, 'selected_book', None)
        if book is None:
            return {}
        from audiblez.online import book_info
        return book_info(book)

    def set_pronunciations(self, entries):
        """Use a new pronunciation list and save it next to the book, so it sticks between runs."""
        self.pronunciations = entries
        if self.selected_file_path:
            path = pronunciation.default_path_for(self.selected_file_path)
            try:
                pronunciation.save(path, entries)
                print(f'Saved {len(entries)} pronunciations to {path}')
            except OSError as e:
                wx.MessageBox(f"Could not save {path}:\n{e}", "Pronunciations")
        self.pronunciations_card.SetSubtitle(self.pronunciations_card_subtitle())

    def update_characters_status(self):
        c = self.casting
        if c is None:
            label = "Off (one voice for everything)"
        else:
            mode = 'one voice, pitch-shifted' if c.mode == 'pitch' else 'own voices'
            label = f"{len(c.characters)} characters, {mode}"
        self.characters_card.SetSubtitle(label)

    def on_select_voice(self, event):
        self.selected_voice = event.GetString()

    def on_select_speed(self, event):
        self.selected_speed = self.speed_stepper.GetValue()
        print('Selected speed', self.selected_speed)

    # ------------------------------------------------------------------ book
    def open_epub(self, file_path):
        self.selected_file_path = file_path
        try:
            self.pronunciations = pronunciation.load_for_book(file_path)
        except Exception as e:
            print('Could not load pronunciations:', e)
            self.pronunciations = []
        self.casting = None
        self.last_casting = None
        self.last_saved_progress = 0
        print(f"Opening file: {file_path}")

        from ebooklib import epub
        from audiblez.core import (find_document_chapters_and_extract_texts, find_good_chapters, find_cover,
                                   find_chapter_titles)
        book = epub.read_epub(file_path)
        meta_title = book.get_metadata('DC', 'title')
        self.selected_book_title = meta_title[0][0] if meta_title else Path(file_path).stem
        meta_creator = book.get_metadata('DC', 'creator')
        self.selected_book_author = meta_creator[0][0] if meta_creator else ''
        self.selected_book = book

        self.document_chapters = find_document_chapters_and_extract_texts(book)
        find_chapter_titles(book, self.document_chapters)
        good_chapters = find_good_chapters(self.document_chapters)
        self.selected_chapter = good_chapters[0] if good_chapters else self.document_chapters[0]
        for chapter in self.document_chapters:
            chapter.short_name = chapter.get_name().replace('.xhtml', '').replace('xhtml/', '').replace('.html', '').replace('Text/', '')
            chapter.is_selected = chapter in good_chapters

        # replace the left side (empty state or the previous book) with this book's view
        self.Freeze()
        try:
            for child in list(self.left_panel.GetChildren()):
                child.Destroy()
            self.left_sizer.Clear()
            self.left_sizer.Add(self.create_book_view(self.left_panel), 1, wx.EXPAND)
            self.show_cover(book, find_cover)
            self.update_header()
            self.output_folder_text_ctrl.SetValue(default_output_folder(file_path))
            self.pronunciations_card.SetSubtitle(self.pronunciations_card_subtitle())
            self.update_characters_status()
            self.progress_bar.SetValue(0)
            self.progress_bar_label.SetLabel('Ready')
            self.eta_label.SetLabel('')
            self.start_button.SetLabel('Start Synthesis')
            self.update_controls()
            index = self.document_chapters.index(self.selected_chapter)
            self.table.SetSelection(index)
            self.left_panel.Layout()
            self.Layout()
        finally:
            self.Thaw()
        # Fill the text view only once it is shown: replacing a GtkTextView's text while the
        # window is frozen can trip a GTK assertion (gtktextbtree.c) and abort.
        wx.CallAfter(self.on_chapter_selected, index)

        saved = session.load(file_path)
        if saved:
            wx.CallAfter(self.offer_resume, saved)

    def show_cover(self, book, find_cover):
        cover = None
        try:
            cover = find_cover(book)
        except Exception as e:
            print('Could not read cover:', e)
        if cover is None:
            self.cover_bitmap.Hide()
            return
        try:
            pil_image = Image.open(io.BytesIO(cover.content)).convert("RGB")
            cover_h = 30
            cover_w = max(1, int(cover_h * pil_image.size[0] / pil_image.size[1]))
            pil_image = pil_image.resize((cover_w, cover_h), Image.LANCZOS)
            wx_img = wx.Image(cover_w, cover_h)
            wx_img.SetData(pil_image.tobytes())
            self.cover_bitmap.SetBitmap(wx_img.ConvertToBitmap())
            self.cover_bitmap.Show()
        except Exception as e:
            print('Could not show cover:', e)
            self.cover_bitmap.Hide()

    def offer_resume(self, saved):
        """A previous run of this book was paused or interrupted: offer to restore its settings."""
        msg = (f"This book has an unfinished audiobook ({saved.get('progress', 0)}% done, "
               f"saved {saved.get('saved_at', '')}).\n\n"
               f"Restore its voice, speed, chapters, output folder and cast so you can resume?")
        if wx.MessageBox(msg, 'Resume audiobook?', wx.YES_NO | wx.ICON_QUESTION) != wx.YES:
            return
        voice = saved.get('voice')
        if voice:
            for choice in self.voice_choices:
                if voice_from_label(choice) == voice:
                    self.voice_dropdown.SetStringSelection(choice)
                    self.selected_voice = choice
        if saved.get('speed'):
            self.speed_stepper.SetValue(float(saved['speed']))
            self.selected_speed = self.speed_stepper.GetValue()
        if saved.get('output_folder'):
            self.output_folder_text_ctrl.SetValue(saved['output_folder'])
        names = set(saved.get('chapters') or [])
        if names:
            for i, chapter in enumerate(self.document_chapters):
                self.table.set_checked(i, chapter.get_name() in names)
        casting = session.casting_from(saved)
        if casting is not None:
            self.casting = casting
            self.update_characters_status()
        self.last_saved_progress = saved.get('progress', 0)
        self.progress_bar.SetValue(self.last_saved_progress)
        self.progress_bar_label.SetLabel(f'Synthesis Progress: {self.last_saved_progress}%')
        self.eta_label.SetLabel('paused')
        self.start_button.SetLabel("Resume Synthesis")
        self.update_controls()
        self.synth_panel.Layout()

    def on_chapter_toggled(self, index, on):
        if self.synthesis_in_progress:
            return
        self.table.set_checked(index, on)
        self.update_chapter_count()

    def on_select_all(self, event):
        if self.synthesis_in_progress:
            return
        all_on = all(c.is_selected for c in self.document_chapters)
        for i in range(len(self.document_chapters)):
            self.table.set_checked(i, not all_on)
        self.update_chapter_count()

    def on_chapter_selected(self, index):
        if index is None or index < 0 or index >= len(self.document_chapters):
            return
        chapter = self.document_chapters[index]
        self.selected_chapter = chapter
        self.text_area.ChangeValue(chapter.extracted_text)
        self.text_area.SetInsertionPoint(0)
        self.chapter_label.SetLabelText(getattr(chapter, 'display_title', '') or chapter.short_name)
        self.update_chapter_length()

    def update_chapter_length(self):
        c = self.selected_chapter
        name = c.short_name if getattr(c, 'display_title', '') else ''
        self.chapter_length_label.SetLabel(f"{name}   {len(c.extracted_text):,} chars".strip())
        self.chapter_label.GetContainingSizer().Layout()

    def on_text_edited(self, event):
        if self.selected_chapter is None:
            return
        self.selected_chapter.extracted_text = self.text_area.GetValue()
        self.update_chapter_length()
        self.table.RefreshRow(self.document_chapters.index(self.selected_chapter))

    def get_selected_voice(self):
        return voice_from_label(self.selected_voice)

    def get_selected_speed(self):
        return float(self.selected_speed)

    def on_preview_chapter(self, event):
        lang_code = self.get_selected_voice()[0]
        button = self.preview_button
        button.SetLabel("Generating…")
        button.Disable()

        def generate_preview():
            import audiblez.core as core
            try:
                text = self.selected_chapter.extracted_text[:300]
                if len(text) == 0: return
                pipeline = core.make_pipeline(lang_code)
                core.load_spacy()
                audio_segments = core.gen_audio_segments(
                    pipeline,
                    text,
                    voice=self.get_selected_voice(),
                    speed=self.get_selected_speed(),
                    pronunciations=self.pronunciations)
                final_audio = np.concatenate(audio_segments)
                tmp_preview_wav_file = NamedTemporaryFile(suffix='.wav', delete=False)
                soundfile.write(tmp_preview_wav_file, final_audio, core.sample_rate)
                wx.CallAfter(button.SetLabel, "Playing…")
                cmd = ['ffplay', '-autoexit', '-nodisp', tmp_preview_wav_file.name]
                subprocess.run(cmd)
            except Exception:
                import traceback
                traceback.print_exc()
            finally:
                wx.CallAfter(button.SetLabel, "Preview")
                wx.CallAfter(button.Enable)

        if len(self.preview_threads) > 0:
            for thread in self.preview_threads:
                thread.join()
            self.preview_threads = []
        thread = threading.Thread(target=generate_preview)
        thread.start()
        self.preview_threads.append(thread)

    def on_start(self, event):
        file_path = self.selected_file_path
        voice = voice_from_label(self.selected_voice)
        speed = float(self.selected_speed)
        selected_chapters = [chapter for chapter in self.document_chapters if chapter.is_selected]
        if not selected_chapters:
            wx.MessageBox('Tick at least one chapter first.', 'No chapters selected')
            return
        self.synthesis_in_progress = True
        self.stop_event = threading.Event()
        self.pause_button.SetLabel("Pause")
        self.progress_bar_label.SetLabel(f'Synthesis Progress: {self.last_saved_progress}%')
        self.eta_label.SetLabel('starting…')
        self.update_controls()
        self.synth_panel.Layout()
        session.save(file_path, self.output_folder_text_ctrl.GetValue(), voice, speed,
                     [c.get_name() for c in selected_chapters], self.casting, self.last_saved_progress)

        self.table.enable_checkboxes(False)
        for chapter_index, chapter in enumerate(self.document_chapters):
            if chapter in selected_chapters:
                self.set_table_chapter_status(chapter_index, "Planned")

        print('Starting Audiobook Synthesis', dict(file_path=file_path, voice=voice, pick_manually=False, speed=speed))
        self.core_thread = CoreThread(params=dict(
            file_path=file_path, voice=voice, pick_manually=False, speed=speed,
            output_folder=self.output_folder_text_ctrl.GetValue(),
            selected_chapters=selected_chapters,
            pronunciations=self.pronunciations, casting=self.casting, stop_event=self.stop_event))
        self.core_thread.start()

    def on_open(self, event):
        with wx.FileDialog(self, "Open EPUB File", wildcard="EPUB books (*.epub)|*.epub",
                           style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dialog:
            if dialog.ShowModal() == wx.ID_CANCEL:
                return
            file_path = dialog.GetPath()
            print(f"Selected file: {file_path}")
            if not file_path:
                print('No filepath?')
                return
            if self.synthesis_in_progress:
                wx.MessageBox("Audiobook synthesis is still in progress. Pause it or wait for it to finish.",
                              "Audiobook Synthesis in Progress")
            else:
                wx.CallAfter(self.open_epub, file_path)

    def on_exit(self, event):
        self.Close()

    def set_table_chapter_status(self, chapter_index, status):
        self.table.set_status(chapter_index, status)

    def open_folder_with_explorer(self, folder_path):
        try:
            if platform.system() == 'Windows':
                subprocess.Popen(['explorer', folder_path])
            elif platform.system() == 'Linux':
                subprocess.Popen(['xdg-open', folder_path])
            elif platform.system() == 'Darwin':
                subprocess.Popen(['open', folder_path])
        except Exception as e:
            print(e)


class CoreThread(threading.Thread):
    def __init__(self, params):
        super().__init__()
        self.params = params

    def run(self):
        from audiblez import core
        try:
            core.main(**self.params, post_event=self.post_event)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.post_event('CORE_STOPPED', error=str(e))

    def post_event(self, event_name, **kwargs):
        # eg. 'EVENT_CORE_PROGRESS' -> EventCoreProgress, EVENT_CORE_PROGRESS
        EventObject, EVENT_CODE = EVENTS[event_name]
        event_object = EventObject()
        for k, v in kwargs.items():
            setattr(event_object, k, v)
        wx.PostEvent(wx.GetApp().GetTopWindow(), event_object)


def main():
    print('Starting GUI...')
    theme.use_dark_gtk()
    app = wx.App(False)
    frame = MainWindow(None, "Audiblez - Generate Audiobooks from E-books")
    frame.Show(True)
    frame.Layout()
    app.SetTopWindow(frame)
    print('Done.')
    app.MainLoop()


if __name__ == '__main__':
    main()
