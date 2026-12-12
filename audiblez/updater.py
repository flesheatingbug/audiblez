"""Check this fork's GitHub releases for a newer version and, for the AppImage, update in place.

The GUI checks once a day in the background (can be turned off) and has Help > Check for updates.
An AppImage downloads the new AppImage next to itself and swaps it in; other installs get the
command to upgrade with uv or pip.
"""
import json
import os
import re
import shutil
import ssl
import sys
import threading
import time
import urllib.request
from pathlib import Path

REPO = 'flesheatingbug/audiblez'
RELEASES_URL = f'https://github.com/{REPO}/releases'
API_LATEST = f'https://api.github.com/repos/{REPO}/releases/latest'
CHECK_EVERY = 24 * 3600


def current_version():
    from audiblez import __version__
    return __version__


def parse_version(text):
    """'v0.4.9-voices.2' -> (0, 4, 9, 2). Missing parts count as 0."""
    nums = [int(n) for n in re.findall(r'\d+', text or '')]
    return tuple((nums + [0, 0, 0, 0])[:4])


def is_newer(latest, current):
    return parse_version(latest) > parse_version(current)


def running_appimage():
    """Path of the AppImage file we run from, or None (the AppImage runtime sets $APPIMAGE)."""
    path = os.environ.get('APPIMAGE')
    return Path(path) if path and Path(path).is_file() else None


def _ssl_context():
    if os.environ.get('SSL_CERT_FILE'):
        return ssl.create_default_context(cafile=os.environ['SSL_CERT_FILE'])
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _open(url, timeout=15):
    req = urllib.request.Request(url, headers={'User-Agent': 'audiblez-updater',
                                               'Accept': 'application/vnd.github+json'})
    return urllib.request.urlopen(req, timeout=timeout, context=_ssl_context())


def fetch_latest():
    """Latest published (non-pre-release) release: dict(tag, url, notes, appimage_url, appimage_size)."""
    with _open(API_LATEST) as r:
        data = json.load(r)
    asset = next((a for a in data.get('assets', []) if a['name'].endswith('.AppImage')), None)
    return {
        'tag': data['tag_name'],
        'url': data.get('html_url', RELEASES_URL),
        'notes': data.get('body') or '',
        'appimage_url': asset['browser_download_url'] if asset else None,
        'appimage_name': asset['name'] if asset else None,
        'appimage_size': asset['size'] if asset else 0,
    }


def upgrade_command(tag):
    src = f'git+https://github.com/{REPO}@{tag}'
    if shutil.which('uv'):
        return f'uv pip install --python "{sys.executable}" --upgrade "{src}"'
    return f'"{sys.executable}" -m pip install --upgrade "{src}"'


def download_appimage(info, progress=None, cancelled=lambda: False):
    """Download the release's AppImage next to the running one and swap it in.

    progress(done_bytes, total_bytes) is called while downloading. Returns the AppImage path.
    The old file is replaced atomically; the running program keeps working until it restarts.
    """
    target = running_appimage()
    if target is None:
        raise RuntimeError('Not running from an AppImage.')
    if not info.get('appimage_url'):
        raise RuntimeError('This release has no AppImage attached yet.')
    if not os.access(target.parent, os.W_OK):
        raise PermissionError(f'Cannot write to {target.parent}. Download the new version from {info["url"]}.')
    tmp = target.with_name(target.name + '.download')
    total = info.get('appimage_size') or 0
    done = 0
    try:
        with _open(info['appimage_url'], timeout=60) as r, open(tmp, 'wb') as f:
            total = int(r.headers.get('Content-Length') or total)
            while True:
                if cancelled():
                    raise InterruptedError('Update cancelled.')
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if total and done != total:
            raise IOError(f'Download incomplete ({done} of {total} bytes).')
        with open(tmp, 'rb') as f:
            magic = f.read(16)
        if not magic.startswith(b'\x7fELF'):
            raise IOError('The downloaded file is not an AppImage.')
        tmp.chmod(target.stat().st_mode | 0o111)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()
    return target


def restart_appimage(path):
    os.execv(str(path), [str(path)])


# --- settings -----------------------------------------------------------------------------------

def _settings_path():
    base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return base / 'audiblez' / 'updates.json'


def load_settings():
    try:
        return json.loads(_settings_path().read_text())
    except Exception:
        return {'auto_check': True, 'last_check': 0, 'skipped': ''}


def save_settings(settings):
    try:
        p = _settings_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(settings, indent=1))
    except OSError:
        pass


# --- GUI ----------------------------------------------------------------------------------------

def add_update_items(frame, menu):
    """'Check for updates…', 'Check automatically' and the version, appended to an existing menu."""
    import wx
    check = menu.Append(wx.ID_ANY, 'Check for &updates…')
    frame.Bind(wx.EVT_MENU, lambda e: check_now(frame, quiet=False), check)
    settings = load_settings()
    auto = menu.AppendCheckItem(wx.ID_ANY, 'Check for updates &automatically')
    auto.Check(settings.get('auto_check', True))

    def toggle(e):
        s = load_settings()
        s['auto_check'] = auto.IsChecked()
        save_settings(s)
    frame.Bind(wx.EVT_MENU, toggle, auto)
    about = menu.Append(wx.ID_ANY, f'Version {current_version()}')
    about.Enable(False)


def add_help_menu(frame, menubar):
    import wx
    menu = wx.Menu()
    add_update_items(frame, menu)
    menubar.Append(menu, '&Help')


def check_in_background(frame):
    """At startup: check at most once a day, and only speak up if there is something new."""
    settings = load_settings()
    if not settings.get('auto_check', True):
        return
    if time.time() - settings.get('last_check', 0) < CHECK_EVERY:
        return
    check_now(frame, quiet=True)


def check_now(frame, quiet):
    import wx

    def run():
        try:
            info = fetch_latest()
        except Exception as e:
            if not quiet:
                wx.CallAfter(wx.MessageBox, f'Could not check for updates:\n{e}', 'Check for updates',
                             wx.OK | wx.ICON_WARNING, frame)
            return
        s = load_settings()
        s['last_check'] = time.time()
        save_settings(s)
        newer = is_newer(info['tag'], current_version())
        if quiet and (not newer or s.get('skipped') == info['tag']):
            return
        wx.CallAfter(_show_result, frame, info, newer)

    threading.Thread(target=run, daemon=True).start()


def _show_result(frame, info, newer):
    import wx
    if not newer:
        wx.MessageBox(f'You have the latest version ({current_version()}).', 'Check for updates',
                      wx.OK | wx.ICON_INFORMATION, frame)
        return
    appimage = running_appimage()
    notes = info['notes'].strip()
    if len(notes) > 1200:
        notes = notes[:1200] + '…'
    head = f'Audiblez {info["tag"]} is available (you have {current_version()}).'
    if appimage and info['appimage_url']:
        size = info['appimage_size'] / 1e6
        dlg = wx.MessageDialog(frame, f'{head}\n\n{notes}', 'Update available',
                               wx.YES_NO | wx.CANCEL | wx.ICON_INFORMATION)
        dlg.SetYesNoCancelLabels(f'Update now ({size:.0f} MB)', 'Skip this version', 'Later')
        answer = dlg.ShowModal()
        dlg.Destroy()
        if answer == wx.ID_YES:
            _download_with_progress(frame, info)
        elif answer == wx.ID_NO:
            _skip(info['tag'])
        return
    if appimage:
        body = f'{head}\n\nIts AppImage is not attached yet. Get it later from:\n{info["url"]}'
    else:
        body = (f'{head}\n\n{notes}\n\nTo upgrade, run:\n{upgrade_command(info["tag"])}\n\n'
                f'Release page: {info["url"]}')
    dlg = wx.MessageDialog(frame, body, 'Update available', wx.YES_NO | wx.CANCEL | wx.ICON_INFORMATION)
    dlg.SetYesNoCancelLabels('Open release page', 'Skip this version', 'Close')
    answer = dlg.ShowModal()
    dlg.Destroy()
    if answer == wx.ID_YES:
        wx.LaunchDefaultBrowser(info['url'])
    elif answer == wx.ID_NO:
        _skip(info['tag'])


def _skip(tag):
    s = load_settings()
    s['skipped'] = tag
    save_settings(s)


def _download_with_progress(frame, info):
    import wx
    total = max(info.get('appimage_size') or 1, 1)
    progress = wx.ProgressDialog('Updating Audiblez', f'Downloading {info["appimage_name"]}…', maximum=1000,
                                 parent=frame, style=wx.PD_APP_MODAL | wx.PD_CAN_ABORT | wx.PD_AUTO_HIDE
                                 | wx.PD_ELAPSED_TIME | wx.PD_REMAINING_TIME)
    state = {'cancel': False}

    def on_progress(done, size):
        def update():
            if not progress:
                return
            keep_going, _ = progress.Update(min(999, int(1000 * done / max(size or total, 1))),
                                            f'Downloading… {done / 1e6:.0f} of {(size or total) / 1e6:.0f} MB')
            if not keep_going:
                state['cancel'] = True
        wx.CallAfter(update)

    def run():
        try:
            path = download_appimage(info, on_progress, cancelled=lambda: state['cancel'])
            wx.CallAfter(finished, path, None)
        except Exception as e:
            wx.CallAfter(finished, None, e)

    def finished(path, error):
        progress.Destroy()
        if error is not None:
            if not isinstance(error, InterruptedError):
                wx.MessageBox(f'The update failed:\n{error}', 'Update', wx.OK | wx.ICON_ERROR, frame)
            return
        busy = getattr(frame, 'synthesis_in_progress', False)
        msg = f'Audiblez {info["tag"]} is installed.'
        if busy:
            wx.MessageBox(msg + ' It will start next time you open Audiblez.', 'Update', wx.OK, frame)
            return
        if wx.MessageBox(msg + ' Restart now?', 'Update', wx.YES_NO | wx.ICON_QUESTION, frame) == wx.YES:
            restart_appimage(path)

    threading.Thread(target=run, daemon=True).start()
