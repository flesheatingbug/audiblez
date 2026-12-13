# -*- coding: utf-8 -*-
"""
Dark, flat look for the audiblez GUI: colours, fonts and a few owner-drawn widgets
(buttons, segmented control, cards, progress bar, speed stepper) shared by the main
window and its dialogs.

Native widgets (text fields, choices, lists, file and message dialogs) follow the GTK
theme, so `use_dark_gtk()` asks GTK for Adwaita's dark variant before wx starts.
Set AUDIBLEZ_THEME=system to keep the desktop's own GTK theme instead.
"""
import os
import sys

import wx

# ---------------------------------------------------------------- palette
BG = wx.Colour(28, 29, 32)          # main panels
BG_ALT = wx.Colour(33, 34, 37)      # right-hand settings column
BG_HEADER = wx.Colour(24, 25, 28)   # header bar
BG_INPUT = wx.Colour(22, 23, 26)    # text fields, cards
BG_HOVER = wx.Colour(40, 42, 47)
BG_SELECTED = wx.Colour(38, 41, 49)
BORDER = wx.Colour(48, 50, 55)
BORDER_STRONG = wx.Colour(62, 65, 72)
TEXT = wx.Colour(228, 229, 232)
TEXT_MUTED = wx.Colour(150, 154, 162)
TEXT_DIM = wx.Colour(100, 104, 112)
ACCENT = wx.Colour(79, 125, 245)
ACCENT_HOVER = wx.Colour(101, 142, 250)
ACCENT_TEXT = wx.Colour(255, 255, 255)
SUCCESS = wx.Colour(62, 201, 140)
WARNING = wx.Colour(232, 176, 76)
DANGER = wx.Colour(235, 99, 99)

PAD = 16


def use_dark_gtk():
    """Call before wx.App() is created."""
    if os.environ.get('AUDIBLEZ_THEME', '').lower() == 'system':
        return
    if sys.platform.startswith('linux'):
        os.environ['GTK_THEME'] = 'Adwaita:dark'


# ---------------------------------------------------------------- fonts
_faces = None


def _face(candidates):
    global _faces
    if _faces is None:
        _faces = set(wx.FontEnumerator.GetFacenames())
    for name in candidates:
        if name in _faces:
            return name
    return None


def font(size=10, bold=False, mono=False, weight=None):
    if weight is None:
        weight = wx.FONTWEIGHT_BOLD if bold else wx.FONTWEIGHT_NORMAL
    if mono:
        f = wx.Font(wx.FontInfo(size).Family(wx.FONTFAMILY_TELETYPE))
        face = _face(['JetBrains Mono', 'IBM Plex Mono', 'Fira Mono', 'Source Code Pro', 'DejaVu Sans Mono',
                      'Menlo', 'Consolas'])
    else:
        f = wx.Font(wx.FontInfo(size).Family(wx.FONTFAMILY_SWISS))
        face = _face(['Inter', 'Inter Variable', 'Segoe UI', 'Cantarell', 'Noto Sans'])
    if face:
        f.SetFaceName(face)
    f.SetWeight(weight)
    return f


# ---------------------------------------------------------------- helpers
def colourise(win, bg=None, fg=TEXT):
    """Set colours on a window and every plain child (panels, labels, text fields, lists)."""
    bg = bg or win.GetBackgroundColour()
    win.SetBackgroundColour(bg)
    win.SetForegroundColour(fg)
    for child in win.GetChildren():
        if isinstance(child, (_Painted, wx.Choice, wx.ComboBox, wx.Slider)):
            continue   # owner-drawn, or native widgets that the GTK theme already draws dark
        if isinstance(child, (wx.TextCtrl, wx.ListCtrl, wx.SpinCtrlDouble, wx.SpinCtrl)):
            style_input(child)
        elif isinstance(child, (wx.Panel, wx.ScrolledWindow)):
            colourise(child, child.GetBackgroundColour() if getattr(child, '_keep_bg', False) else bg, fg)
        elif isinstance(child, wx.StaticText):
            if not getattr(child, '_keep_fg', False):
                child.SetForegroundColour(fg)
            child.SetBackgroundColour(bg)
        else:
            child.SetBackgroundColour(bg)
            child.SetForegroundColour(fg)


def style_input(ctrl):
    ctrl.SetBackgroundColour(BG_INPUT)
    ctrl.SetForegroundColour(TEXT)
    if isinstance(ctrl, wx.ListCtrl):
        ctrl.SetTextColour(TEXT)
    return ctrl


def label(parent, text, size=10, colour=TEXT, bold=False, mono=False, weight=None):
    t = wx.StaticText(parent)
    t.SetLabelText(text)   # no '&' mnemonics: 'Voice & Speed' shows its ampersand
    t.SetFont(font(size, bold, mono, weight))
    t.SetForegroundColour(colour)
    t._keep_fg = True
    return t


def section_label(parent, text, extra=None):
    """Small, spaced capitals like 'VOICE & SPEED', optionally followed by a dim mono note ('24/27')."""
    row = wx.BoxSizer(wx.HORIZONTAL)
    t = label(parent, text.upper(), 8, TEXT_MUTED, weight=wx.FONTWEIGHT_BOLD)
    row.Add(t, 0, wx.ALIGN_CENTER_VERTICAL)
    note = None
    if extra is not None:
        note = label(parent, extra, 8, TEXT_DIM, mono=True)
        row.Add(note, 0, wx.LEFT | wx.ALIGN_CENTER_VERTICAL, 8)
    return row, t, note


class Divider(wx.Panel):
    def __init__(self, parent, vertical=False, colour=BORDER):
        super().__init__(parent, size=(1, 1))
        self.SetBackgroundColour(colour)
        self._keep_bg = True
        self.SetMinSize((1, -1) if vertical else (-1, 1))


def rounded(dc, rect, radius, fill, border=None):
    gc = wx.GraphicsContext.Create(dc)
    if gc is None:
        dc.SetBrush(wx.Brush(fill))
        dc.SetPen(wx.Pen(border) if border else wx.TRANSPARENT_PEN)
        dc.DrawRoundedRectangle(rect, radius)
        return
    gc.SetBrush(wx.Brush(fill))
    gc.SetPen(wx.Pen(border, 1) if border else wx.TRANSPARENT_PEN)
    x, y, w, h = rect
    if border:
        gc.DrawRoundedRectangle(x + 0.5, y + 0.5, w - 1, h - 1, radius)
    else:
        gc.DrawRoundedRectangle(x, y, w, h, radius)
    return gc


def parent_bg(win):
    p = win.GetParent()
    return p.GetBackgroundColour() if p else BG


# ---------------------------------------------------------------- owner-drawn widgets
class _Painted(wx.Control):
    """Base for flat, owner-drawn controls with hover tracking."""

    def __init__(self, parent, id=wx.ID_ANY, size=wx.DefaultSize):
        super().__init__(parent, id, size=size, style=wx.BORDER_NONE | wx.WANTS_CHARS)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.hover = False
        self.pressed = False
        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_ENTER_WINDOW, lambda e: self._set_hover(True))
        self.Bind(wx.EVT_LEAVE_WINDOW, lambda e: self._set_hover(False))
        self.Bind(wx.EVT_ERASE_BACKGROUND, lambda e: None)

    def _set_hover(self, on):
        self.hover = on
        if not on:
            self.pressed = False
        self.Refresh()

    def Enable(self, enable=True):
        r = super().Enable(enable)
        self.Refresh()
        return r

    def Disable(self):
        return self.Enable(False)

    def _on_paint(self, event):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(parent_bg(self)))
        dc.Clear()
        self.draw(dc, self.GetClientSize())

    def draw(self, dc, size):
        pass

    def AcceptsFocusFromKeyboard(self):
        return self.IsEnabled()


class Button(_Painted):
    """Flat button. kind: 'primary' (blue), 'secondary' (outlined), 'ghost' (text only)."""

    def __init__(self, parent, label='', kind='secondary', id=wx.ID_ANY, size=None, small=False,
                 icon=None, font_size=None):
        super().__init__(parent, id)
        self.kind = kind
        self.small = small
        self.icon = icon        # 'play', 'pause', 'folder', 'speaker', 'chevron' or None
        self._label = label
        self.SetFont(font(font_size or (9 if small else 10), weight=wx.FONTWEIGHT_MEDIUM))
        self.fixed_size = size
        self.Bind(wx.EVT_LEFT_DOWN, self._on_down)
        self.Bind(wx.EVT_LEFT_UP, self._on_up)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))
        self._resize()

    def SetLabel(self, text):
        self._label = text
        self._resize()
        self.Refresh()
        if self.GetParent():
            self.GetParent().Layout()

    def GetLabel(self):
        return self._label

    def _resize(self):
        dc = wx.ClientDC(self)
        dc.SetFont(self.GetFont())
        tw, th = dc.GetTextExtent(self._label or 'X')
        icon_w = 16 + (6 if self._label else 0) if self.icon else 0
        w = tw + icon_w + (20 if self.small else 28)
        h = 28 if self.small else 34
        if self.kind == 'ghost':
            w -= 8
        if self.fixed_size:
            w = self.fixed_size[0] if self.fixed_size[0] > 0 else w
            h = self.fixed_size[1] if self.fixed_size[1] > 0 else h
        self.SetMinSize((w, h))
        self.SetSize((w, h))
        self.InvalidateBestSize()

    def DoGetBestSize(self):
        return self.GetMinSize()

    def _on_down(self, event):
        if self.IsEnabled():
            self.pressed = True
            self.Refresh()

    def _on_up(self, event):
        if self.pressed and self.IsEnabled():
            self.pressed = False
            self.Refresh()
            self.click()

    def _on_key(self, event):
        if event.GetKeyCode() in (wx.WXK_SPACE, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.click()
        else:
            event.Skip()

    def click(self):
        evt = wx.CommandEvent(wx.wxEVT_BUTTON, self.GetId())
        evt.SetEventObject(self)
        self.GetEventHandler().ProcessEvent(evt)

    def colours(self):
        enabled = self.IsEnabled()
        if self.kind == 'primary':
            if not enabled:
                return wx.Colour(52, 63, 92), wx.Colour(150, 160, 185), None
            return (ACCENT_HOVER if self.hover else ACCENT), ACCENT_TEXT, None
        if self.kind == 'ghost':
            fg = TEXT if enabled else TEXT_DIM
            return (BG_HOVER if self.hover and enabled else None), fg, None
        if self.kind == 'danger':
            fg = DANGER if enabled else TEXT_DIM
            return (BG_HOVER if self.hover and enabled else BG_INPUT), fg, BORDER
        fg = TEXT if enabled else TEXT_DIM
        return (BG_HOVER if self.hover and enabled else BG_INPUT), fg, (BORDER_STRONG if self.hover else BORDER)

    def draw(self, dc, size):
        bg, fg, border = self.colours()
        w, h = size
        gc = None
        if bg is not None:
            gc = rounded(dc, (0, 0, w, h), 4, bg, border)
        if gc is None:
            gc = wx.GraphicsContext.Create(dc)
        dc.SetFont(self.GetFont())
        dc.SetTextForeground(fg)
        tw, th = dc.GetTextExtent(self._label)
        icon_w = (16 + (6 if self._label else 0)) if self.icon else 0
        x = (w - tw - icon_w) // 2
        if self.icon:
            draw_icon(gc, self.icon, x, (h - 16) / 2, 16, ACCENT if (self.kind != 'primary' and self.icon == 'speaker'
                                                                         and self.IsEnabled()) else fg)
            x += icon_w
        dc.DrawText(self._label, x, (h - th) // 2)
        if self.HasFocus() and self.kind != 'ghost':
            dc.SetBrush(wx.TRANSPARENT_BRUSH)
            dc.SetPen(wx.Pen(ACCENT_HOVER, 1))
            dc.DrawRoundedRectangle(0, 0, w, h, 4)


def draw_icon(gc, name, x, y, s, colour):
    """Tiny vector icons, drawn so we need no image files."""
    if gc is None:
        return
    gc.SetPen(gc.CreatePen(wx.GraphicsPenInfo(colour).Width(1.6).Cap(wx.CAP_ROUND).Join(wx.JOIN_ROUND)))
    gc.SetBrush(wx.TRANSPARENT_BRUSH)
    if name == 'play':
        path = gc.CreatePath()
        path.MoveToPoint(x + s * 0.28, y + s * 0.18)
        path.AddLineToPoint(x + s * 0.82, y + s * 0.5)
        path.AddLineToPoint(x + s * 0.28, y + s * 0.82)
        path.CloseSubpath()
        gc.SetBrush(wx.Brush(colour))
        gc.SetPen(wx.TRANSPARENT_PEN)
        gc.FillPath(path)
    elif name == 'pause':
        gc.DrawRoundedRectangle(x + s * 0.25, y + s * 0.2, s * 0.17, s * 0.6, 1)
        gc.DrawRoundedRectangle(x + s * 0.58, y + s * 0.2, s * 0.17, s * 0.6, 1)
    elif name == 'folder':
        path = gc.CreatePath()
        path.MoveToPoint(x + s * 0.1, y + s * 0.25)
        path.AddLineToPoint(x + s * 0.4, y + s * 0.25)
        path.AddLineToPoint(x + s * 0.5, y + s * 0.35)
        path.AddLineToPoint(x + s * 0.9, y + s * 0.35)
        path.AddLineToPoint(x + s * 0.9, y + s * 0.8)
        path.AddLineToPoint(x + s * 0.1, y + s * 0.8)
        path.CloseSubpath()
        gc.StrokePath(path)
    elif name == 'speaker':
        path = gc.CreatePath()
        path.MoveToPoint(x + s * 0.1, y + s * 0.38)
        path.AddLineToPoint(x + s * 0.3, y + s * 0.38)
        path.AddLineToPoint(x + s * 0.52, y + s * 0.18)
        path.AddLineToPoint(x + s * 0.52, y + s * 0.82)
        path.AddLineToPoint(x + s * 0.3, y + s * 0.62)
        path.AddLineToPoint(x + s * 0.1, y + s * 0.62)
        path.CloseSubpath()
        gc.StrokePath(path)
        arc = gc.CreatePath()
        arc.AddArc(x + s * 0.5, y + s * 0.5, s * 0.22, -0.9, 0.9, True)
        gc.StrokePath(arc)
        arc = gc.CreatePath()
        arc.AddArc(x + s * 0.5, y + s * 0.5, s * 0.38, -0.9, 0.9, True)
        gc.StrokePath(arc)
    elif name == 'chevron':
        gc.StrokeLines([(x + s * 0.38, y + s * 0.22), (x + s * 0.66, y + s * 0.5), (x + s * 0.38, y + s * 0.78)])
    elif name == 'check':
        gc.StrokeLines([(x + s * 0.2, y + s * 0.52), (x + s * 0.42, y + s * 0.74), (x + s * 0.8, y + s * 0.28)])
    elif name == 'search':
        gc.DrawEllipse(x + s * 0.15, y + s * 0.15, s * 0.5, s * 0.5)
        gc.StrokeLine(x + s * 0.58, y + s * 0.58, x + s * 0.85, y + s * 0.85)
    elif name == 'plus':
        gc.StrokeLine(x + s * 0.5, y + s * 0.2, x + s * 0.5, y + s * 0.8)
        gc.StrokeLine(x + s * 0.2, y + s * 0.5, x + s * 0.8, y + s * 0.5)
    elif name == 'minus':
        gc.StrokeLine(x + s * 0.2, y + s * 0.5, x + s * 0.8, y + s * 0.5)


class Segmented(_Painted):
    """Two or more joined toggle buttons (like CPU | CUDA). Sends wx.EVT_CHOICE with the new index."""

    def __init__(self, parent, choices, selection=0, height=34):
        super().__init__(parent)
        self.choices = list(choices)
        self.selection = selection
        self.hover_index = -1
        self.SetFont(font(10, weight=wx.FONTWEIGHT_MEDIUM))
        dc = wx.ClientDC(self)
        dc.SetFont(self.GetFont())
        w = sum(max(70, dc.GetTextExtent(c)[0] + 32) for c in self.choices)
        self.SetMinSize((w, height))
        self.Bind(wx.EVT_LEFT_UP, self._on_click)
        self.Bind(wx.EVT_MOTION, self._on_motion)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))

    def DoGetBestSize(self):
        return self.GetMinSize()

    def _index_at(self, x):
        w = self.GetClientSize().width
        return min(len(self.choices) - 1, max(0, int(x * len(self.choices) / max(w, 1))))

    def _on_motion(self, event):
        i = self._index_at(event.GetX())
        if i != self.hover_index:
            self.hover_index = i
            self.Refresh()

    def _set_hover(self, on):
        if not on:
            self.hover_index = -1
        super()._set_hover(on)

    def _on_click(self, event):
        if not self.IsEnabled():
            return
        i = self._index_at(event.GetX())
        if i != self.selection:
            self.SetSelection(i)
            evt = wx.CommandEvent(wx.wxEVT_CHOICE, self.GetId())
            evt.SetInt(i)
            evt.SetString(self.choices[i])
            evt.SetEventObject(self)
            self.GetEventHandler().ProcessEvent(evt)

    def SetSelection(self, i):
        self.selection = i
        self.Refresh()

    def GetSelection(self):
        return self.selection

    def draw(self, dc, size):
        w, h = size
        gc = rounded(dc, (0, 0, w, h), 4, BG_INPUT, BORDER)
        n = len(self.choices)
        seg = w / n
        dc.SetFont(self.GetFont())
        for i, text in enumerate(self.choices):
            x0 = i * seg
            if i == self.selection:
                gc.SetBrush(wx.Brush(ACCENT if self.IsEnabled() else wx.Colour(52, 63, 92)))
                gc.SetPen(wx.TRANSPARENT_PEN)
                gc.DrawRoundedRectangle(x0 + 2, 2, seg - 4, h - 4, 3)
                dc.SetTextForeground(ACCENT_TEXT)
            else:
                if i == self.hover_index and self.IsEnabled():
                    gc.SetBrush(wx.Brush(BG_HOVER))
                    gc.SetPen(wx.TRANSPARENT_PEN)
                    gc.DrawRoundedRectangle(x0 + 2, 2, seg - 4, h - 4, 3)
                dc.SetTextForeground(TEXT_MUTED if self.IsEnabled() else TEXT_DIM)
            tw, th = dc.GetTextExtent(text)
            dc.DrawText(text, int(x0 + (seg - tw) / 2), (h - th) // 2)


class Card(_Painted):
    """Clickable row with a title, a dim subtitle and a chevron. Sends wx.EVT_BUTTON."""

    def __init__(self, parent, title, subtitle=''):
        super().__init__(parent)
        self.title = title
        self.subtitle = subtitle
        self.title_font = font(10, weight=wx.FONTWEIGHT_MEDIUM)
        self.sub_font = font(9)
        self.SetMinSize((-1, 56))
        self.Bind(wx.EVT_LEFT_UP, self._on_click)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))

    def DoGetBestSize(self):
        return wx.Size(260, 56)

    def SetSubtitle(self, text):
        self.subtitle = text
        self.Refresh()

    def _on_key(self, event):
        if event.GetKeyCode() in (wx.WXK_SPACE, wx.WXK_RETURN):
            self._on_click(event)
        else:
            event.Skip()

    def _on_click(self, event):
        if not self.IsEnabled():
            return
        evt = wx.CommandEvent(wx.wxEVT_BUTTON, self.GetId())
        evt.SetEventObject(self)
        self.GetEventHandler().ProcessEvent(evt)

    def draw(self, dc, size):
        w, h = size
        gc = rounded(dc, (0, 0, w, h), 5, BG_HOVER if self.hover and self.IsEnabled() else BG_INPUT,
                     BORDER_STRONG if self.hover or self.HasFocus() else BORDER)
        enabled = self.IsEnabled()
        dc.SetFont(self.title_font)
        dc.SetTextForeground(TEXT if enabled else TEXT_DIM)
        _, th = dc.GetTextExtent('Ag')
        dc.DrawText(self.title, 14, h // 2 - th - 1)
        dc.SetFont(self.sub_font)
        dc.SetTextForeground(TEXT_MUTED if enabled else TEXT_DIM)
        dc.DrawText(self.subtitle, 14, h // 2 + 2)
        draw_icon(gc, 'chevron', w - 30, (h - 16) / 2, 16, TEXT_MUTED)


class Progress(_Painted):
    """Thin progress bar."""

    def __init__(self, parent, height=3):
        super().__init__(parent)
        self.value = 0
        self.range = 100
        self.SetMinSize((-1, height))

    def DoGetBestSize(self):
        return self.GetMinSize()

    def SetValue(self, v):
        self.value = max(0, min(self.range, v))
        self.Refresh()

    def GetValue(self):
        return self.value

    def draw(self, dc, size):
        w, h = size
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.SetBrush(wx.Brush(BORDER))
        dc.DrawRectangle(0, 0, w, h)
        dc.SetBrush(wx.Brush(ACCENT))
        dc.DrawRectangle(0, 0, int(w * self.value / max(self.range, 1)), h)


class Stepper(wx.Panel):
    """'–  1.0x  +' number box for the speed. Sends wx.EVT_SPINCTRLDOUBLE-like wx.EVT_TEXT on change."""

    def __init__(self, parent, value=1.0, minimum=0.5, maximum=2.0, step=0.1, suffix='x'):
        super().__init__(parent)
        self.SetBackgroundColour(parent.GetBackgroundColour())
        self.minimum, self.maximum, self.step, self.suffix = minimum, maximum, step, suffix
        self.value = value
        sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.SetSizer(sizer)
        self.minus = Button(self, '', kind='secondary', size=(34, 34), icon='minus')
        self.text = wx.TextCtrl(self, value=self.fmt(value), style=wx.TE_CENTRE | wx.TE_PROCESS_ENTER,
                                size=(70, -1))
        style_input(self.text)
        self.text.SetFont(font(10, mono=True))
        self.plus = Button(self, '', kind='secondary', size=(34, 34), icon='plus')
        sizer.Add(self.minus, 0, wx.EXPAND)
        sizer.Add(self.text, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 4)
        sizer.Add(self.plus, 0, wx.EXPAND)
        self.minus.Bind(wx.EVT_BUTTON, lambda e: self.SetValue(self.value - self.step, notify=True))
        self.plus.Bind(wx.EVT_BUTTON, lambda e: self.SetValue(self.value + self.step, notify=True))
        self.text.Bind(wx.EVT_TEXT_ENTER, self._on_typed)
        self.text.Bind(wx.EVT_KILL_FOCUS, self._on_typed)

    def fmt(self, v):
        return f'{v:.1f}{self.suffix}'

    def _on_typed(self, event):
        raw = self.text.GetValue().strip().rstrip(self.suffix).strip()
        try:
            self.SetValue(float(raw), notify=True)
        except ValueError:
            self.text.ChangeValue(self.fmt(self.value))
        event.Skip()

    def SetValue(self, v, notify=False):
        v = round(max(self.minimum, min(self.maximum, float(v))), 2)
        changed = v != self.value
        self.value = v
        self.text.ChangeValue(self.fmt(v))
        if notify and changed:
            evt = wx.CommandEvent(wx.wxEVT_SPINCTRLDOUBLE, self.GetId())
            evt.SetString(str(v))
            evt.SetEventObject(self)
            self.GetEventHandler().ProcessEvent(evt)

    def GetValue(self):
        return self.value


def footer_buttons(parent, buttons):
    """Right-aligned row of themed buttons: [(label, kind, handler), ...]. None = stretch spacer."""
    row = wx.BoxSizer(wx.HORIZONTAL)
    made = []
    for spec in buttons:
        if spec is None:
            row.AddStretchSpacer()
            continue
        text, kind, handler = spec
        b = Button(parent, text, kind=kind)
        b.Bind(wx.EVT_BUTTON, handler)
        row.Add(b, 0, wx.LEFT, 8)
        made.append(b)
    return row, made
