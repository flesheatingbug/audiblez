# -*- coding: utf-8 -*-
import argparse
import sys

from audiblez.voices import voices, available_voices_str


def cli_main():
    voices_str = ', '.join(voices)
    epilog = ('example:\n' +
              '  audiblez book.epub -l en-us -v af_sky\n\n' +
              'character voices:\n' +
              '  audiblez book.epub --scan                 # list characters, write book.cast.json, exit\n' +
              '  audiblez book.epub --scan --single-voice  # same, but one voice pitch-shifted per character\n' +
              '  (edit book.cast.json: voices, pitch, sex/age, pronunciations)\n' +
              '  audiblez book.epub --cast book.cast.json  # synthesize with the cast\n' +
              '  audiblez book.epub --cast auto              # scan and cast in one go\n' +
              '  audiblez book.epub --scan --lookup        # also look characters up online (fan wiki, Wikipedia)\n\n' +
              'to run GUI just run:\n'
              '  audiblez-ui\n\n' +
              'available voices:\n' +
              available_voices_str)
    default_voice = 'af_sky'
    parser = argparse.ArgumentParser(epilog=epilog, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('epub_file_path', help='Path to the epub file')
    parser.add_argument('-v', '--voice', default=default_voice, help=f'Choose narrating voice: {voices_str}')
    parser.add_argument('-p', '--pick', default=False, help=f'Interactively select which chapters to read in the audiobook', action='store_true')
    parser.add_argument('-s', '--speed', default=1.0, help=f'Set speed from 0.5 to 2.0', type=float)
    parser.add_argument('-c', '--cuda', default=False, help=f'Use GPU via Cuda in Torch if available', action='store_true')
    parser.add_argument('-n', '--pronunciations', default=None, metavar='FILE',
                        help='Pronunciation list, one "Name = sounds like" per line '
                             '(default: <book>.pronunciations.txt next to the epub, if present)')
    parser.add_argument('-o', '--output', default=None, metavar='FOLDER',
                        help='Output folder for the audiobook and temporary files (default: the folder the epub is in)')
    parser.add_argument('--scan', default=False, action='store_true',
                        help='Scan the book for characters, guess sex and age, auto-assign voices, '
                             'write <book>.cast.json and exit')
    parser.add_argument('--single-voice', default=False, action='store_true',
                        help='With --scan or --cast auto: use the narrator voice for everyone, pitch-shifted per character')
    parser.add_argument('--lookup', nargs='?', const='auto', default=None, metavar='WIKI',
                        help='With --scan or --cast auto: look the characters up online (a fan wiki and '
                             'Wikipedia) to fix sex/age, merge aliases and add descriptions. Optionally name '
                             'the wiki, e.g. --lookup iceandfire.fandom.com. Results are saved next to the book.')
    parser.add_argument('--lookup-refresh', default=False, action='store_true',
                        help='With --lookup: ignore saved lookup results and fetch again')
    parser.add_argument('--cast', metavar='FILE',
                        help='Use per-character voices from a cast file made by --scan, or "auto" to scan and cast now')

    if len(sys.argv) == 1:
        parser.print_help(sys.stderr)
        sys.exit(1)
    args = parser.parse_args()
    if args.output is None:
        import os
        folder = os.path.dirname(os.path.abspath(args.epub_file_path))
        args.output = folder if os.access(folder, os.W_OK) else '.'

    mode = 'pitch' if args.single_voice else 'voices'

    if args.scan:
        from audiblez.characters import scan_book, default_cast_path
        from audiblez.core import print_casting
        casting = scan_book(args.epub_file_path, narrator_voice=args.voice, mode=mode)
        run_lookup(args, casting)
        out = default_cast_path(args.epub_file_path, args.output)
        casting.save(out)
        print_casting(casting)
        print(f'\nSex and age marked with "?" are guesses. Edit {out} and run:\n'
              f'  audiblez "{args.epub_file_path}" -v {args.voice} --cast "{out}"')
        return

    if args.cuda:
        import torch.cuda
        if torch.cuda.is_available():
            print('CUDA GPU available')
            torch.set_default_device('cuda')
        else:
            print('CUDA GPU not available. Defaulting to CPU')

    casting = None
    if args.cast:
        from audiblez.characters import Casting, scan_book
        if args.cast == 'auto':
            casting = scan_book(args.epub_file_path, narrator_voice=args.voice, mode=mode)
            run_lookup(args, casting)
        else:
            casting = Casting.load(args.cast)
            if args.single_voice and casting.mode != 'pitch':
                from audiblez.characters import auto_cast
                casting.mode = 'pitch'
                auto_cast(casting)  # fill in pitch offsets for characters still marked as guesses

    from audiblez.core import main
    main(args.epub_file_path, args.voice, args.pick, args.speed, args.output,
         pronunciations_file=args.pronunciations, casting=casting)


def run_lookup(args, casting):
    if not args.lookup:
        return
    from audiblez.online import enrich_book_casting, LookupError_
    try:
        enrich_book_casting(args.epub_file_path, casting, wiki=None if args.lookup == 'auto' else args.lookup,
                            refresh=args.lookup_refresh)
    except LookupError_ as e:
        print(f'Online lookup failed, using the scan only: {e}')


if __name__ == '__main__':
    cli_main()
