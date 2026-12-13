# Audiblez with character voices

This is a fork of [**audiblez** by Claudio Santini](https://github.com/santinic/audiblez), which turns
`.epub` e-books into `.m4b` audiobooks with the [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M)
voices. The original program and most of its code are his. It is MIT licensed, and so is this fork.
Upstream's own documentation follows below the fork notes.

## What this fork adds

- **Character scan.** Finds the people in a book, guesses each one's sex and age, and shows the
  guesses for you to correct ([details](#character-voices)).
- **Voice casting.** Every character can read their own dialogue in a different Kokoro voice, or
  everyone can share the narrator's voice with a per-character **pitch shift**. Casts are saved as
  `.cast.json`. In the GUI it's the **🎭 Characters & Voices…** dialog; on the command line,
  `--scan`, `--cast FILE|auto` and `--single-voice`.
- **Online character lookup (optional).** **🌐 Look up online** in the cast dialog (or `--lookup`
  on the command line) checks the book's fan wiki and Wikipedia to fix sex and age guesses, merge
  names that are the same person, add a short description of each character and find characters
  the scan missed ([details](#online-character-lookup)).
- **Voice blending.** A character's voice can be a mix of two Kokoro voices (for example 60%
  `bm_george` + 40% `bm_lewis`), set with **Blend with** and a slider in the GUI or as
  `"bm_george:60+bm_lewis:40"` in the cast file. Auto-casting uses blends once the plain voices run
  out, so large casts still sound distinct.
- **Pause and resume.** Long jobs can be paused and picked up later, even after closing the app,
  without redoing finished work.
- **Name pronunciations.** A per-book list (`Name = sounds like`) fixes how names are said, editable
  in the GUI with a 🔊 button to hear each one in that character's voice
  ([details](#custom-name-pronunciations)).
- **Saved next to the book.** The `.m4b` goes in the folder the epub was opened from, unless you
  pick another folder (GUI) or pass `-o` (command line). The chapter `.wav` files and resume data
  go in a `<book> chapters` subfolder there, which you can delete once the `.m4b` is made.
- **UK English by default.** The GUI starts with a British narrator (`bf_emma`).
- **Linux AppImage.** One download with everything bundled, see below.
- **Updates.** **Help → Check for updates** looks at this fork's releases, and the GUI also checks
  once a day (you can turn that off in the same menu). The AppImage downloads the new version, replaces
  itself and restarts; other installs are shown the `uv`/`pip` upgrade command.
- **Fixes:**
  - M4B export works with distro ffmpeg builds that lack `libfdk_aac` (Arch, Ubuntu) by falling
    back to ffmpeg's own AAC encoder. It also handles relative output folders and apostrophes in
    paths, and keeps the chapter files if joining fails.
  - espeak-ng is found on Arch (`/usr/lib`) and Fedora (`/usr/lib64`), with a fallback to the copy
    that ships with Kokoro.
  - spaCy models install correctly in `uv` virtual environments.
  - Chapters left empty by an interrupted run are synthesized again.

## Linux AppImage

Download `Audiblez-*-x86_64.AppImage` from the
[Releases page](https://github.com/flesheatingbug/audiblez/releases). It bundles Python, PyTorch
(CPU), Kokoro, the spaCy models, wxPython/GTK, ffmpeg and espeak-ng, so nothing else needs installing.

```bash
chmod +x Audiblez-*-x86_64.AppImage
./Audiblez-*-x86_64.AppImage                                   # graphical interface
./Audiblez-*-x86_64.AppImage book.epub -v bf_emma --cast auto  # command line, same flags as audiblez
```

- The Kokoro model (about 330 MB) downloads on first use.
- It needs FUSE 2 (`sudo pacman -S fuse2` on Arch), or run it with `APPIMAGE_EXTRACT_AND_RUN=1`.
- It runs on the CPU by default, using half your cores (`AUDIBLEZ_THREADS=N` changes that).
- **NVIDIA GPU:** click **Enable GPU…** (or the **GPU** menu) once. It downloads CUDA PyTorch (about
  3 GB, 5 GB installed) into `~/.local/share/audiblez/gpu-torch`, and from the next start the GPU is
  used whenever an NVIDIA driver is loaded, falling back to the CPU otherwise. From a terminal:
  `./Audiblez-*.AppImage gpu install` (also `gpu status` and `gpu remove`). `AUDIBLEZ_GPU=0` forces
  the CPU. Drivers older than 580 get the CUDA 12.6 build.
- If your PC crashes or reboots during synthesis, your CPU may be unstable under AVX-512 load
  (often from PBO/Curve Optimizer or undervolt tuning). `AUDIBLEZ_SAFE_CPU=1` uses AVX2 instead.
- Build it yourself with `packaging/appimage/build.sh`. See [packaging/appimage](packaging/appimage/README.md).

To install from source instead: `pip install git+https://github.com/flesheatingbug/audiblez`, plus
`ffmpeg` and `espeak-ng` from your package manager, and `wxpython` for the GUI.

---

# Upstream: Audiblez, generate audiobooks from e-books

[![Installing via pip and running](https://github.com/santinic/audiblez/actions/workflows/pip-install.yaml/badge.svg)](https://github.com/santinic/audiblez/actions/workflows/pip-install.yaml)
[![Git clone and run](https://github.com/santinic/audiblez/actions/workflows/git-clone-and-run.yml/badge.svg)](https://github.com/santinic/audiblez/actions/workflows/git-clone-and-run.yml)
![PyPI - Python Version](https://img.shields.io/pypi/pyversions/audiblez)
![PyPI - Version](https://img.shields.io/pypi/v/audiblez)

### v4 Now with Graphical interface, CUDA support, and many languages!

![Audiblez GUI on MacOSX](./imgs/mac.png)

Audiblez generates `.m4b` audiobooks from regular `.epub` e-books,
using Kokoro's high-quality speech synthesis.

[Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) is a recently published text-to-speech model with just 82M params and very natural sounding output.
It's released under Apache licence and it was trained on < 100 hours of audio.
It currently supports these languages: 🇺🇸 🇬🇧 🇪🇸 🇫🇷 🇮🇳 🇮🇹 🇯🇵 🇧🇷 🇨🇳

On a Google Colab's T4 GPU via Cuda, **it takes about 5 minutes to convert "Animal's Farm" by Orwell** (which is about 160,000 characters) to audiobook, at a rate of about 600 characters per second.

On my M2 MacBook Pro, on CPU, it takes about 1 hour, at a rate of about 60 characters per second.


## How to install the Command Line tool

If you have Python 3 on your computer, you can install it with pip.
You also need `espeak-ng` and `ffmpeg` installed on your machine:

```bash
sudo apt install ffmpeg espeak-ng                   # on Ubuntu/Debian 🐧
pip install audiblez
```

```bash
brew install ffmpeg espeak-ng                       # on Mac 🍏
pip install audiblez
```

Then you can convert an .epub directly with:

```
audiblez book.epub -v af_sky
```

It will first create a bunch of `book_chapter_1.wav`, `book_chapter_2.wav`, etc. files in the same directory,
and at the end it will produce a `book.m4b` file with the whole book you can listen with VLC or any
audiobook player.
It will only produce the `.m4b` file if you have `ffmpeg` installed on your machine.

## How to run the GUI

The GUI is a simple graphical interface to use audiblez.
You need some extra dependencies to run the GUI:

```
sudo apt install ffmpeg espeak-ng 
sudo apt install libgtk-3-dev        # just for Ubuntu/Debian 🐧, Windows/Mac don't need this
  
pip install audiblez pillow wxpython
```

Then you can run the GUI with:
```
audiblez-ui
```

## How to run on Windows

After many trials, on Windows we recommend to install audiblez in a Python venv:

1. Open a Windows terminal
2. Create anew folder: `mkdir audiblez`
3. Enter the folder: `cd audiblez`
4. Create a venv: `python -m venv venv`
5. Activate the venv: `.\venv\Scripts\Activate.ps1`
6. Install the dependencies: `pip install audiblez pillow wxpython`
7. Now you can run `audiblez` or `audiblez-ui`
8. For Cuda support, you need to install Pytorch accordingly: https://pytorch.org/get-started/locally/


## Speed

By default the audio is generated using a normal speed, but you can make it up to twice slower or faster by specifying a speed argument between 0.5 to 2.0:

```
audiblez book.epub -v af_sky -s 1.5
```

## Supported Voices

Use `-v` option to specify the voice to use. Available voices are listed here.
The first letter is the language code and the second is the gender of the speaker e.g. `im_nicola` is an italian male voice.

[For hearing samples of Kokoro-82M voices, go here](https://claudio.uk/posts/audiblez-v4.html)

| Language                  | Voices                                                                                                                                                                                                                                     |
|---------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| 🇺🇸 American English     | `af_alloy`, `af_aoede`, `af_bella`, `af_heart`, `af_jessica`, `af_kore`, `af_nicole`, `af_nova`, `af_river`, `af_sarah`, `af_sky`, `am_adam`, `am_echo`, `am_eric`, `am_fenrir`, `am_liam`, `am_michael`, `am_onyx`, `am_puck`, `am_santa` |
| 🇬🇧 British English      | `bf_alice`, `bf_emma`, `bf_isabella`, `bf_lily`, `bm_daniel`, `bm_fable`, `bm_george`, `bm_lewis`                                                                                                                                          |
| 🇪🇸 Spanish              | `ef_dora`, `em_alex`, `em_santa`                                                                                                                                                                                                           |
| 🇫🇷 French               | `ff_siwis`                                                                                                                                                                                                                                 |
| 🇮🇳 Hindi                | `hf_alpha`, `hf_beta`, `hm_omega`, `hm_psi`                                                                                                                                                                                                |
| 🇮🇹 Italian              | `if_sara`, `im_nicola`                                                                                                                                                                                                                     |
| 🇯🇵 Japanese             | `jf_alpha`, `jf_gongitsune`, `jf_nezumi`, `jf_tebukuro`, `jm_kumo`                                                                                                                                                                         |
| 🇧🇷 Brazilian Portuguese | `pf_dora`, `pm_alex`, `pm_santa`                                                                                                                                                                                                           |
| 🇨🇳 Mandarin Chinese     | `zf_xiaobei`, `zf_xiaoni`, `zf_xiaoxiao`, `zf_xiaoyi`, `zm_yunjian`, `zm_yunxi`, `zm_yunxia`, `zm_yunyang`                                                                                                                                 |

For more detaila about voice quality, check this document: [Kokoro-82M voices](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md)

## How to run on GPU

By default, audiblez runs on CPU. If you pass the option `--cuda` it will try to use the Cuda device via Torch.

Check out this example: [Audiblez running on a Google Colab Notebook with Cuda ](https://colab.research.google.com/drive/164PQLowogprWQpRjKk33e-8IORAvqXKI?usp=sharing]).

We don't currently support Apple Silicon, as there is not yet a Kokoro implementation in MLX. As soon as it will be available, we will support it.

## Custom name pronunciations

Kokoro sometimes mispronounces character and place names. You can tell it how to say them with a
pronunciation list: a text file with one `Name = sounds like` per line.

```
# my book.pronunciations.txt
Hermione = her-MY-oh-nee
Siobhan  = shi-vawn
Kokoro   = /kˈOkəɹO/
```

- A respelling (`her-MY-oh-nee`) works with every voice. Hyphens between syllables help.
- Phonemes between slashes (`/kˈOkəɹO/`) use Kokoro's own phoneme set and only work with English voices (`a*`, `b*`).
- Matching is whole-word and ignores case; possessives like `Hermione's` work too. Longer names win, so `Mary Jane` beats `Mary`.

If a file named `<book>.pronunciations.txt` sits next to the epub it is used automatically. Otherwise pass one:

```bash
audiblez book.epub -v af_sky --pronunciations names.txt
```

In the GUI, click **🗣️ Edit names** under Audiobook Parameters to edit the list, test how a name sounds with the
current voice, and import or export lists. It is saved next to the book.

## Manually pick chapters to convert

Sometimes you want to manually select which chapters/sections in the e-book to read out loud.
To do so, you can use `--pick` to interactively choose the chapters to convert (without running the GUI).


## Help page

For all the options available, you can check the help page `audiblez --help`:

```
usage: audiblez [-h] [-v VOICE] [-p] [-s SPEED] [-c] [-n FILE] [-o FOLDER]
                [--scan] [--single-voice] [--cast FILE]
                epub_file_path

options:
  -v VOICE, --voice VOICE   Choose narrating voice: a, b, e, f, h, i, j, p, z
  -p, --pick                Interactively select which chapters to read
  -s SPEED, --speed SPEED   Set speed from 0.5 to 2.0
  -c, --cuda                Use GPU via Cuda in Torch if available
  -n FILE, --pronunciations FILE
                            Pronunciation list, one "Name = sounds like" per line
                            (default: <book>.pronunciations.txt next to the epub)
  -o FOLDER, --output FOLDER
                            Output folder for the audiobook and temporary files
                            (default: the folder the epub is in)
  --scan                    Scan the book for characters, guess sex and age,
                            auto-assign voices, write <book>.cast.json and exit
  --single-voice            With --scan or --cast auto: use the narrator voice for
                            everyone, pitch-shifted per character
  --cast FILE               Use per-character voices from a cast file made by
                            --scan, or "auto" to scan and cast now

to use the GUI, run:
  audiblez-ui
```

## Author

by [Claudio Santini](https://claudio.uk) in 2025, distributed under MIT licence.

Related Article: [Audiblez v4: Generate Audiobooks from E-books](https://claudio.uk/posts/audiblez-v4.html)

## Character voices

Audiblez can scan a book for its characters, guess each one's sex and age, and read their dialogue
with a different voice, or with the narrator's voice pitch-shifted per character. It works together
with the name pronunciation list above (pronunciations are applied to every voice).

**GUI:** open a book, select chapters, then click **🎭 Characters & Voices…** under *Audiobook Parameters*.
Press **Scan book for characters**, review the list (values ending in `?` are guesses), change any
sex/age/voice/pitch, preview, and press **Use this cast**. Casts can be saved and
loaded as `.cast.json` files.

**CLI:**
```bash
audiblez book.epub -v af_sky --scan                  # writes book.cast.json and prints the cast
audiblez book.epub -v af_sky --scan --single-voice   # one voice, pitch-shifted per character
audiblez book.epub -v af_sky --cast book.cast.json   # synthesize using the (edited) cast
audiblez book.epub -v af_sky --cast auto            # scan and cast in one go
```

Pause and resume: in the GUI, **⏸ Pause** stops after the current sentence and keeps
everything made so far (finished chapters, plus the chapter in progress in a `.parts` folder).
Press **▶ Resume** to carry on, or reopen the book later and accept the offer to restore its
voice, speed, chapters, output folder and cast. Closing the window while it runs pauses first.
On the command line, Ctrl+C pauses the same way; run the same command again to resume.

Voice blends: a character's `voice` in the cast file can mix two Kokoro voices, e.g.
`"voice": "bm_george:60+bm_lewis:40"` (percentages). In the GUI use **Blend with** and the
**% first voice** slider. Auto-casting gives the main characters plain voices and, once those
run out, 65/35 blends, so a big cast stays distinct even with only 8 British voices.

How it works: names are found next to speech verbs ("said Darcy", "Elizabeth replied") and from
capitalised mentions; sex from titles, common first names and nearby pronouns; age from words like
"old", "the boy", "aged ten". Each quote is attributed by its speech tag, a "he said"/"she said"
pronoun, "the old man said", or the back-and-forth of a conversation. Unattributed lines are read
by the narrator. Pitch shifting asks Kokoro to speak slower and then resamples the audio, so the
length stays the same with no extra dependencies.

### Online character lookup

The scan only knows what the text says, so it can get a character's sex or age wrong, and it can't
tell that a false name belongs to someone else (Sansa Stark goes by "Alayne" in *A Feast for
Crows*). If you want, audiblez can check the internet:

- **GUI:** scan first, then press **🌐 Look up online** in **Characters & Voices**. Check the title,
  series and author it will search for. If it doesn't find the right wiki by itself, type one in
  the **Wiki** field (for example `iceandfire.fandom.com`).
- **Command line:** add `--lookup` to `--scan` or `--cast auto`, or `--lookup iceandfire.fandom.com`
  to name the wiki. `--lookup-refresh` ignores saved results.

It searches a Fandom wiki for the book or series, found from the title and series name, and
Wikipedia's "List of … characters" page or the novel's own "Characters" section. It uses their
public APIs, so you don't need an account or a key. Only the title, series, author and character
names are sent. What it does with the results:

- It corrects sex and age where the scan only guessed. Anything you set yourself is never changed.
- It merges two scanned names that the wiki says are one person, and adds other names the wiki
  lists when they appear in the book.
- It shows a short description of each character under **About**, with a link to the wiki page.
- It adds characters the scan missed if they are mentioned at least 5 times.
- It picks voices again for characters whose sex or age changed.

The results are saved next to the book as `<book>.characters-online.json`, so the next lookup is
instant and works offline. Nothing goes online unless you press the button or pass `--lookup`.
