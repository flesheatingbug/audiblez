# Audiblez AppImage

One file for x86_64 Linux with everything bundled: Python 3.12, CPU PyTorch, Kokoro, spaCy
models, wxPython/GTK3, ffmpeg/ffprobe/ffplay and espeak-ng. Nothing needs to be installed.

```sh
chmod +x Audiblez-*-x86_64.AppImage
./Audiblez-*-x86_64.AppImage                 # graphical interface
./Audiblez-*-x86_64.AppImage book.epub -v af_sky --cast auto   # command line, same flags as `audiblez`
./Audiblez-*-x86_64.AppImage --help
```

- The Kokoro model (about 330 MB) downloads from Hugging Face on first use into `~/.cache/huggingface`.
- Running AppImages needs FUSE 2 (`fuse2` on Arch). Without it, set `APPIMAGE_EXTRACT_AND_RUN=1`.
- The build is CPU-only to stay under GitHub's 2 GB release limit. **Enable GPU** (GPU menu, or
  `<AppImage> gpu install`) downloads CUDA PyTorch into `~/.local/share/audiblez/gpu-torch`; AppRun
  puts it on `PYTHONPATH` when `/proc/driver/nvidia/version` exists, unless `AUDIBLEZ_GPU=0`.
  Packages the AppImage already has are pruned from that folder so only torch and NVIDIA's libraries
  override the bundle.
- Synthesis uses half your CPU cores by default. Set `AUDIBLEZ_THREADS=N` to use more or fewer.
- `AUDIBLEZ_SAFE_CPU=1` keeps the math on AVX2 instead of AVX-512, for CPUs that crash under
  AVX-512 load. It is slower and off by default.
- `qwen-tts`, listed upstream but not imported anywhere, is left out.

## Building

`packaging/appimage/build.sh` builds `dist/Audiblez-<version>-x86_64.AppImage` (set `VERSION=` to
override). It needs only bash, curl and about 8 GB of disk.

## Releasing

Releases are automatic. To publish a new one:

1. Bump `__version__` in `audiblez/__init__.py` (for example `0.4.9-voices.3`).
2. Add the release notes as `packaging/release-notes/v<version>.md`.
3. Merge to `main`.

The `AppImage` workflow sees a version with no tag yet, builds the AppImage, and publishes release
`v<version>` with it, marked as latest, so the in-app update check finds it. A push that keeps the
same version does nothing. Pull requests only build the AppImage.
