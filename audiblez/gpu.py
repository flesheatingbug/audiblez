"""Optional CUDA PyTorch for the AppImage.

The AppImage ships a CPU-only PyTorch so it stays under GitHub's 2 GB limit. "Enable GPU" downloads
a CUDA build of PyTorch (about 3 GB with NVIDIA's libraries) into ~/.local/share/audiblez/gpu-torch.
The AppImage's launcher puts that folder first on the Python path when an NVIDIA driver is loaded,
so the GPU is used from then on; without a driver, or with AUDIBLEZ_GPU=0, the bundled CPU build
is used as before.

Command line:  python -m audiblez.gpu install | remove | status
"""
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

# CUDA 13 wheels (the default torch on PyPI) need NVIDIA driver 580 or newer; older drivers
# get the CUDA 12.6 build from PyTorch's own index.
CUDA13_MIN_DRIVER = 580
CUDA12_INDEX = 'https://download.pytorch.org/whl/cu126'
APPROX_DOWNLOAD_GB = 3


def gpu_dir():
    base = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')
    return base / 'audiblez' / 'gpu-torch'


def driver_version():
    """NVIDIA kernel driver version as (major, minor), or None if no NVIDIA driver is loaded."""
    try:
        text = Path('/proc/driver/nvidia/version').read_text()
        m = re.search(r'Kernel Module(?: for [\w ]+)?\s+(\d+)\.(\d+)', text) or re.search(r'\s(\d{3,})\.(\d+)', text)
        if m:
            return int(m.group(1)), int(m.group(2))
    except OSError:
        pass
    try:
        out = subprocess.run(['nvidia-smi', '--query-gpu=driver_version', '--format=csv,noheader'],
                             capture_output=True, text=True, timeout=10).stdout
        m = re.search(r'(\d+)\.(\d+)', out)
        if m:
            return int(m.group(1)), int(m.group(2))
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def has_nvidia_gpu():
    return driver_version() is not None


def installed_version():
    """Version of the downloaded CUDA PyTorch, or None."""
    marker = gpu_dir() / 'READY'
    return marker.read_text().strip() if marker.exists() else None


def active():
    """True when this process loaded the downloaded CUDA PyTorch."""
    try:
        import torch
        return Path(torch.__file__).resolve().is_relative_to(gpu_dir().resolve())
    except Exception:
        return False


def cuda_available():
    try:
        import torch
        return torch.cuda.is_available()
    except Exception:
        return False


def in_appimage():
    return bool(os.environ.get('APPIMAGE'))


def pip_command(target):
    cmd = [sys.executable, '-m', 'pip', 'install', '--target', str(target), '--progress-bar', 'raw',
           '--no-input', '--disable-pip-version-check']
    index = os.environ.get('AUDIBLEZ_TORCH_INDEX')
    drv = driver_version()
    if not index and drv and drv[0] < CUDA13_MIN_DRIVER:
        index = CUDA12_INDEX
    if index:
        cmd += ['--index-url', index]
    return cmd + ['torch']


def _bundled_distributions():
    """Normalized names of packages already in this Python, ignoring the GPU folder."""
    import importlib.metadata as md
    skip = str(gpu_dir().resolve())
    paths = [p for p in sys.path if not str(Path(p).resolve() if p else '').startswith(skip)]
    return {re.sub(r'[-_.]+', '-', d.metadata['Name']).lower()
            for d in md.distributions(path=paths) if d.metadata['Name']}


def _prune_duplicates(target):
    """Remove packages that pip put in target but the AppImage already has (numpy, sympy, ...),
    so the folder holds only torch and NVIDIA's libraries and shadows nothing else."""
    import importlib.metadata as md
    have = _bundled_distributions()
    for dist in list(md.distributions(path=[str(target)])):
        name = re.sub(r'[-_.]+', '-', dist.metadata['Name'] or '').lower()
        if name == 'torch' or name not in have:
            continue
        for f in dist.files or []:
            p = (Path(target) / f).resolve()
            if p.is_relative_to(Path(target).resolve()) and p.is_file():
                p.unlink()
        shutil.rmtree(Path(dist._path), ignore_errors=True)
    for d in sorted(Path(target).rglob('*'), reverse=True):  # drop folders left empty
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()


def install(on_line=None, on_progress=None, cancelled=lambda: False):
    """Download CUDA PyTorch into gpu_dir(). on_line(text) gets pip's output; on_progress(done, total,
    name) gets byte progress of the file being downloaded. Returns the installed torch version."""
    final = gpu_dir()
    tmp = final.with_name(final.name + '.partial')
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    env = dict(os.environ)
    env.pop('PYTHONPATH', None)
    proc = subprocess.Popen(pip_command(tmp), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, bufsize=1, env=env)
    current = ''
    tail = []
    try:
        for line in proc.stdout:
            line = line.rstrip()
            if cancelled():
                proc.terminate()
                raise InterruptedError('GPU download cancelled.')
            m = re.match(r'Progress (\d+) of (\d+)', line)
            if m:
                if on_progress:
                    on_progress(int(m.group(1)), int(m.group(2)), current)
                continue
            m = re.match(r'\s*(?:Downloading|Collecting) (\S+)', line)
            if m:
                current = m.group(1).split('/')[-1]
            tail = (tail + [line])[-15:]
            if on_line:
                on_line(line)
        if proc.wait() != 0:
            raise RuntimeError('pip could not install CUDA PyTorch:\n' + '\n'.join(tail))
        _prune_duplicates(tmp)
        version = next((d.name[len('torch-'):-len('.dist-info')] for d in tmp.glob('torch-*.dist-info')), 'unknown')
        (tmp / 'READY').write_text(version + '\n')
        shutil.rmtree(final, ignore_errors=True)
        tmp.rename(final)
        return version
    finally:
        if proc.poll() is None:
            proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)


def remove():
    shutil.rmtree(gpu_dir(), ignore_errors=True)


def status_text():
    drv = driver_version()
    lines = [f'NVIDIA driver: {"%d.%d" % drv if drv else "not found"}',
             f'CUDA PyTorch: {installed_version() or "not downloaded"} ({gpu_dir()})',
             f'Running on: {"GPU (CUDA)" if cuda_available() else "CPU"}']
    if os.environ.get('AUDIBLEZ_GPU') == '0':
        lines.append('AUDIBLEZ_GPU=0 is set, so the GPU build is not used.')
    return '\n'.join(lines)


# --- GUI ----------------------------------------------------------------------------------------

def build_menu(frame):
    """A GPU menu: status, enable (download) and remove. Only in the AppImage, else None."""
    if not in_appimage():
        return None
    import wx
    menu = wx.Menu()
    enable = menu.Append(wx.ID_ANY, f'&Enable GPU (download CUDA, about {APPROX_DOWNLOAD_GB} GB)…')
    status = menu.Append(wx.ID_ANY, 'GPU &status…')
    remove_item = menu.Append(wx.ID_ANY, '&Remove GPU download')
    enable.Enable(installed_version() is None)
    remove_item.Enable(installed_version() is not None)
    frame.Bind(wx.EVT_MENU, lambda e: enable_dialog(frame), enable)
    frame.Bind(wx.EVT_MENU, lambda e: wx.MessageBox(status_text(), 'GPU status', wx.OK, frame), status)

    def on_remove(e):
        if wx.MessageBox('Delete the downloaded CUDA PyTorch? Audiblez will use the CPU after a restart.',
                         'Remove GPU download', wx.YES_NO | wx.ICON_QUESTION, frame) == wx.YES:
            remove()
            remove_item.Enable(False)
            enable.Enable(True)
    frame.Bind(wx.EVT_MENU, on_remove, remove_item)
    return menu


def add_menu(frame, menubar):
    menu = build_menu(frame)
    if menu is not None:
        menubar.Append(menu, '&GPU')


def should_offer():
    return in_appimage() and has_nvidia_gpu() and installed_version() is None and not cuda_available()


def enable_dialog(frame):
    import wx
    drv = driver_version()
    if drv is None:
        if wx.MessageBox('No NVIDIA driver is loaded, so the GPU build would not be used. Download it anyway?',
                         'Enable GPU', wx.YES_NO | wx.ICON_WARNING, frame) != wx.YES:
            return
    elif wx.MessageBox(f'Download CUDA PyTorch (about {APPROX_DOWNLOAD_GB} GB, 5 GB once installed) into\n{gpu_dir()}?\n\n'
                       'Audiblez will use your NVIDIA GPU from the next start, and fall back to the CPU '
                       'if the GPU is unavailable.', 'Enable GPU', wx.YES_NO | wx.ICON_QUESTION, frame) != wx.YES:
        return

    dlg = wx.ProgressDialog('Enable GPU', 'Starting download…', maximum=1000, parent=frame,
                            style=wx.PD_APP_MODAL | wx.PD_CAN_ABORT | wx.PD_ELAPSED_TIME)
    state = {'cancel': False, 'done_mb': 0.0, 'last': (0, 0)}

    def ui_update(text, value=None):
        if state.get('closed'):
            return
        keep, _ = dlg.Update(value, text) if value is not None else dlg.Pulse(text)
        if not keep:
            state['cancel'] = True

    def on_progress(done, total, name):
        prev_done, prev_total = state['last']
        if total != prev_total or done < prev_done:  # new file
            state['done_mb'] += prev_done / 1e6
        state['last'] = (done, total)
        mb = state['done_mb'] + done / 1e6
        text = f'Downloading {name or "PyTorch"}: {done / 1e6:.0f} of {total / 1e6:.0f} MB\n' \
               f'{mb:.0f} MB so far (about {APPROX_DOWNLOAD_GB * 1000} MB in all)'
        wx.CallAfter(ui_update, text, min(999, int(1000 * done / max(total, 1))))

    def on_line(line):
        if line.startswith(('Collecting', 'Installing', 'Successfully')):
            wx.CallAfter(ui_update, line[:90])

    def run():
        try:
            version = install(on_line, on_progress, cancelled=lambda: state['cancel'])
            wx.CallAfter(finished, version, None)
        except Exception as e:
            wx.CallAfter(finished, None, e)

    def finished(version, error):
        state['closed'] = True
        dlg.Destroy()
        if error is not None:
            if not isinstance(error, InterruptedError):
                wx.MessageBox(f'Enabling the GPU failed:\n{error}', 'Enable GPU', wx.OK | wx.ICON_ERROR, frame)
            return
        msg = f'CUDA PyTorch {version} is ready. Restart Audiblez to use the GPU. Restart now?'
        if wx.MessageBox(msg, 'Enable GPU', wx.YES_NO | wx.ICON_QUESTION, frame) == wx.YES:
            app = os.environ.get('APPIMAGE')
            if app:
                os.execv(app, [app])

    threading.Thread(target=run, daemon=True).start()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    cmd = argv[0] if argv else 'status'
    if cmd == 'install':
        print(f'Downloading CUDA PyTorch (about {APPROX_DOWNLOAD_GB} GB) into {gpu_dir()}')
        print(' '.join(pip_command(gpu_dir().with_name('gpu-torch.partial'))))

        def progress(done, total, name):
            print(f'\r  {name[:50]:50} {done / 1e6:7.0f} / {total / 1e6:.0f} MB', end='', flush=True)
        version = install(on_line=lambda l: print('\n' + l if not l.startswith(' ') else l), on_progress=progress)
        print(f'\nCUDA PyTorch {version} installed. It is used from the next start when an NVIDIA GPU is present.')
    elif cmd == 'remove':
        remove()
        print('Removed', gpu_dir())
    elif cmd == 'status':
        print(status_text())
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
