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
- The build is CPU-only, so `--cuda` has no effect. A CUDA PyTorch would push the file past
  GitHub's 2 GB release limit; for GPU use, install from source with pip.
- Synthesis uses half your CPU cores by default. Set `AUDIBLEZ_THREADS=N` to use more or fewer.
- `AUDIBLEZ_SAFE_CPU=1` keeps the math on AVX2 instead of AVX-512, for CPUs that crash under
  AVX-512 load. It is slower and off by default.
- `qwen-tts`, listed upstream but not imported anywhere, is left out.

## Building

`packaging/appimage/build.sh` builds `dist/Audiblez-<version>-x86_64.AppImage` (set `VERSION=` to
override). It needs only bash, curl and about 8 GB of disk. The `AppImage` GitHub Actions workflow
runs the same script on a `v*` tag push, or by hand from the Actions tab, and attaches the result
to the release.
