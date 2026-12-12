#!/bin/bash
# Builds dist/Audiblez-<version>-x86_64.AppImage from this checkout.
# Everything comes from conda-forge, PyPI and GitHub, so it runs the same on a
# laptop or in GitHub Actions. Needs bash, curl, and about 8 GB of free disk.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="${WORK:-$REPO/build/appimage}"
APPDIR="$WORK/AppDir"
PREFIX="$APPDIR/usr/conda"
VERSION="${VERSION:-$(sed -n 's/^__version__ = "\(.*\)".*/\1/p' "$REPO/audiblez/__init__.py" | head -n1)}"
OUT="$REPO/dist/Audiblez-$VERSION-x86_64.AppImage"

mkdir -p "$WORK" "$REPO/dist"
cd "$WORK"
rm -rf "$APPDIR"

[ -x micromamba ] || { curl -fsSL -o micromamba https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-linux-64; chmod +x micromamba; }
[ -x appimagetool ] || { curl -fsSL -o appimagetool https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage; chmod +x appimagetool; }

# Python, CPU-only PyTorch (OpenBLAS, no MKL or CUDA, to stay under GitHub's 2 GB asset limit),
# wxPython with its GTK3 runtime, and ffmpeg/ffplay.
export MAMBA_ROOT_PREFIX="$WORK/mamba"
./micromamba create -y -p "$PREFIX" -c conda-forge --override-channels \
  "python=3.12" "pytorch=*=cpu_generic*" "wxpython>=4.2" "ffmpeg" pip

PY="$PREFIX/bin/python3"
# audiblez's dependencies, minus qwen-tts (listed upstream but never imported; it pulls in gradio,
# torchaudio and onnxruntime). The spaCy models are bundled because the image is read-only at runtime.
"$PY" -m pip install --no-cache-dir \
  "ebooklib>=0.18,<0.19" "soundfile>=0.13.1,<0.14" "pick>=2.4,<3" "bs4>=0.0.2,<0.0.3" \
  "spacy>=3.8.3,<4" "kokoro==0.9.4" "misaki[zh]>=0.9.2" "transformers<5" \
  "tabulate>=0.9,<0.10" "epub-toc>=1,<2" \
  https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl \
  https://github.com/explosion/spacy-models/releases/download/xx_ent_wiki_sm-3.8.0/xx_ent_wiki_sm-3.8.0-py3-none-any.whl
"$PY" -m pip install --no-cache-dir --no-deps "$REPO"
if "$PY" -m pip check | grep -v "requires qwen-tts"; then echo "pip check found broken requirements" >&2; exit 1; fi

# Trim what is only needed to build software.
rm -rf "$PREFIX/include" "$PREFIX/share/doc" "$PREFIX/share/man" "$PREFIX/share/info" \
       "$PREFIX/share/gtk-doc" "$PREFIX/conda-meta"/*.json.bak "$PREFIX/pkgs"
find "$PREFIX/lib" -maxdepth 1 -name '*.a' -delete
rm -rf "$PREFIX"/lib/python3.12/site-packages/torch/include \
       "$PREFIX"/lib/python3.12/site-packages/torch/share/cmake

cp "$REPO/packaging/appimage/AppRun" "$APPDIR/AppRun"
cp "$REPO/packaging/appimage/audiblez.desktop" "$APPDIR/audiblez.desktop"
cp "$REPO/packaging/appimage/audiblez.svg" "$APPDIR/audiblez.svg"
chmod +x "$APPDIR/AppRun"

# Quick self-test before packing.
"$APPDIR/AppRun" --help > /dev/null
"$PY" -c "import wx, torch, kokoro, spacy; spacy.load('xx_ent_wiki_sm'); spacy.load('en_core_web_sm')"

rm -f "$OUT"
ARCH=x86_64 ./appimagetool --appimage-extract-and-run --no-appstream --comp zstd "$APPDIR" "$OUT"
ls -lh "$OUT"
