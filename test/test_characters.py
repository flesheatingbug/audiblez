import unittest
from pathlib import Path

import numpy as np

from audiblez.characters import (Casting, Character, build_casting, split_dialogue, auto_cast,
                                 synth_pitched, scan_characters, parse_voice, blend_spec,
                                 prepare_voice, describe_spec)

STORY = (Path(__file__).parent / 'sample_story.txt').read_text(encoding='utf-8')


class FakePipeline:
    """Kokoro stand-in: a sine tone whose length depends on text length and speed."""
    lang_code = 'a'

    def __call__(self, text, voice='af_sky', speed=1.0, split_pattern=None):
        t = np.arange(int(24000 * 0.05 * len(text) / speed)) / 24000
        yield text, '', np.sin(2 * np.pi * 200 * t).astype(np.float32)


def dominant_freq(audio):
    return np.argmax(np.abs(np.fft.rfft(audio))) * 24000 / len(audio)


class ScanTest(unittest.TestCase):
    def setUp(self):
        self.casting = build_casting([STORY], narrator_voice='af_sky')
        self.chars = self.casting.characters

    def test_finds_the_cast(self):
        self.assertEqual(set(self.chars), {'Mr. Hartley', 'Clara', 'Toby', 'Mrs. Abernathy'})
        self.assertIn('Miss Clara', self.chars['Clara'].aliases)

    def test_guesses_sex_and_age(self):
        self.assertEqual(self.chars['Mr. Hartley'].sex, 'male')
        self.assertEqual(self.chars['Mr. Hartley'].age, 'elderly')
        self.assertEqual(self.chars['Clara'].sex, 'female')
        self.assertEqual(self.chars['Toby'].sex, 'male')
        self.assertEqual(self.chars['Toby'].age, 'child')
        self.assertEqual(self.chars['Mrs. Abernathy'].sex, 'female')
        self.assertTrue(all(c.guessed for c in self.chars.values()))

    def test_ignores_non_names(self):
        self.assertFalse({'Tuesdays', 'Chapter', 'Edmund One'} & set(self.chars))

    def test_attributes_dialogue(self):
        lines = [(s.speaker, s.text) for s in split_dialogue(STORY, self.casting) if s.is_dialogue]
        expect = {
            'You are late again,': 'Mr. Hartley',
            'The road was flooded,': 'Clara',          # Name verb
            'Flooded,': 'Mr. Hartley',                 # "he repeated"
            'Only on Tuesdays.': 'Clara',              # name in narration
            'I have seen a thousand buttons,': 'Mr. Hartley',  # "the old man muttered"
            'Is there any blue thread left?': 'Mrs. Abernathy',  # verb Name
            'Which is not much,': 'Toby',
            'Are you well?': 'Clara',                  # "she asked"
        }
        got = dict((t, s) for s, t in lines)
        for text, speaker in expect.items():
            self.assertEqual(got.get(text), speaker, text)

    def test_auto_cast_voices_and_pitch(self):
        voices = {c.name: c.voice for c in self.chars.values()}
        self.assertTrue(voices['Mr. Hartley'].startswith('am_'))
        self.assertTrue(voices['Clara'].startswith('af_'))
        self.assertEqual(len(set(voices.values())), len(voices))  # everyone sounds different
        self.casting.mode = 'pitch'
        auto_cast(self.casting)
        self.assertLess(self.chars['Mr. Hartley'].pitch, 0)
        self.assertGreater(self.chars['Clara'].pitch, 0)
        self.assertEqual(self.casting.voice_for(self.chars['Clara'])[0], 'af_sky')

    def test_user_edits_survive_recast(self):
        c = self.chars['Toby']
        c.voice, c.guessed = 'am_adam', False
        auto_cast(self.casting)
        self.assertEqual(c.voice, 'am_adam')

    def test_json_round_trip(self):
        self.casting.mode = 'pitch'
        again = Casting.from_json(self.casting.to_json())
        self.assertEqual(again.mode, 'pitch')
        self.assertEqual(again.characters['Toby'].age, 'child')

    def test_descriptor_without_adjective(self):
        # "the man said" has no adjective; this used to crash the scan
        text = 'Mr. Hartley sat down. He was tired.\n"Leave me be," the man said.\n"Fine," said Clara.'
        casting = build_casting([STORY, text])
        lines = {s.text: s.speaker for s in split_dialogue(text, casting) if s.is_dialogue}
        self.assertEqual(lines['Leave me be,'], 'Mr. Hartley')

    def test_empty_text(self):
        self.assertEqual(scan_characters(['']), [])


class BlendTest(unittest.TestCase):
    def test_spec_round_trip(self):
        spec = blend_spec('bm_george', 'bm_lewis', 60)
        self.assertEqual(spec, 'bm_george:60+bm_lewis:40')
        self.assertEqual(parse_voice(spec), [('bm_george', 0.6), ('bm_lewis', 0.4)])
        self.assertEqual(parse_voice('bm_george'), [('bm_george', 1.0)])
        self.assertEqual(blend_spec('bm_george', None, 60), 'bm_george')
        self.assertEqual(describe_spec(spec), 'bm_george 60% + bm_lewis 40%')

    def test_prepare_voice_caches_weighted_mix(self):
        class Pipe:
            voices = {}
            def load_single_voice(self, v):
                return np.array({'a': 1.0, 'b': 3.0}[v])
        p = Pipe()
        self.assertEqual(prepare_voice(p, 'a'), 'a')
        spec = prepare_voice(p, 'a:75+b:25')
        self.assertAlmostEqual(float(p.voices[spec]), 1.5)

    def test_big_cast_gets_distinct_voices(self):
        casting = Casting(narrator_voice='bf_emma')
        for i in range(12):
            casting.characters[f'Man{i}'] = Character(name=f'Man{i}', mentions=100 - i, sex='male', age='adult')
        auto_cast(casting)
        voices = [c.voice for c in casting.characters.values()]
        self.assertEqual(len(set(voices)), 12)          # only 4 British male voices exist
        self.assertTrue(all(v.startswith('bm_') for v in voices))
        self.assertEqual(casting.characters['Man0'].voice.count('+'), 0)  # main characters get plain voices


class PitchTest(unittest.TestCase):
    def test_pitch_moves_and_duration_stays(self):
        base = np.concatenate([a for _, _, a in FakePipeline()('Hello there, friend.')])
        for st in (-5, 4):
            out = np.concatenate(synth_pitched(FakePipeline(), 'Hello there, friend.', 'af_sky', 1.0, st))
            self.assertAlmostEqual(len(out) / len(base), 1.0, delta=0.02)
            self.assertAlmostEqual(dominant_freq(out), 200 * 2 ** (st / 12), delta=6)


if __name__ == '__main__':
    unittest.main()
