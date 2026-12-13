"""All-caps softening, smoothing of cast audio and the M4B progress runner."""
import unittest
from unittest import mock

import numpy as np

from audiblez import core


class CapsTest(unittest.TestCase):
    def test_titles_and_shouting(self):
        s = core.soften_caps
        self.assertEqual(s('CHAPTER ONE'), 'Chapter One')
        self.assertEqual(s('CHAPTER IV: THE RED WEDDING'), 'Chapter IV: The Red Wedding')
        self.assertEqual(s('I AM THE KING!'), 'I Am The King!')
        self.assertEqual(s('PROLOGUE'), 'Prologue')
        self.assertEqual(s('He was FURIOUS.'), 'He was Furious.')

    def test_acronyms_kept(self):
        s = core.soften_caps
        self.assertEqual(s('The FBI agent met NASA.'), 'The FBI agent met NASA.')
        self.assertEqual(s('JFK said OK.'), 'JFK said OK.')
        self.assertEqual(s('Book I'), 'Book I')
        self.assertEqual(s('Nothing to change here.'), 'Nothing to change here.')


class SmoothTest(unittest.TestCase):
    def test_trims_silence_and_fades(self):
        sr = core.sample_rate
        tone = np.sin(np.arange(sr // 2) * 0.3).astype(np.float32)
        audio = np.concatenate([np.zeros(sr), tone, np.zeros(sr)])
        out = core.smooth_edges([audio])[0]
        self.assertLess(len(out), len(tone) + int(0.26 * sr))     # ~0.05 s before, ~0.2 s after
        self.assertGreater(len(out), len(tone))
        self.assertEqual(out[0], 0.0)
        self.assertLess(abs(out[-1]), 1e-6)

    def test_empty(self):
        self.assertEqual(core.smooth_edges([]), [])
        self.assertEqual(core.smooth_edges([None]), [])


class ProgressTest(unittest.TestCase):
    def test_parses_ffmpeg_progress(self):
        lines = ['frame=0\n', 'out_time_us=5000000\n', 'progress=continue\n',
                 'out_time_us=10000000\n', 'progress=end\n']
        proc = mock.Mock(stdout=iter(lines))
        proc.wait.return_value = 0
        seen = []
        with mock.patch.object(core.subprocess, 'Popen', return_value=proc) as popen:
            code = core.run_ffmpeg_with_progress(['ffmpeg', '-i', 'x'], 10.0, lambda p, left: seen.append(p))
        self.assertEqual(code, 0)
        self.assertEqual(seen, [50, 100])
        self.assertIn('-progress', popen.call_args[0][0])


class ChapterFolderTest(unittest.TestCase):
    def test_folder_and_legacy_move(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            folder = core.chapter_folder(d, '/books/A Feast for Crows.epub')
            self.assertEqual(folder, Path(d) / 'A Feast for Crows chapters')
            folder.mkdir()
            old = Path(d) / 'x_chapter_1.wav'
            old.write_bytes(b'data')
            (Path(d) / 'x_chapter_1.parts').mkdir()
            core._adopt_legacy_files(old, folder / old.name)
            self.assertTrue((folder / 'x_chapter_1.wav').exists())
            self.assertTrue((folder / 'x_chapter_1.parts').is_dir())
            self.assertFalse(old.exists())


if __name__ == '__main__':
    unittest.main()
