import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from audiblez import pronunciation as pr
from audiblez.pronunciation import Pronunciation as P


class PronunciationTest(unittest.TestCase):
    def test_parse_ignores_comments_and_bad_lines(self):
        entries = pr.parse('# hi\n\nHermione = her-MY-oh-nee\nbroken line\nKokoro=/kˈOkəɹO/\n')
        self.assertEqual(entries, [P('Hermione', 'her-MY-oh-nee'), P('Kokoro', '/kˈOkəɹO/')])

    def test_respelling_whole_word_case_insensitive(self):
        e = [P('Ron', 'Rahn')]
        self.assertEqual(pr.apply("Ron and RON's friend, not Ronald.", e), "Rahn and Rahn's friend, not Ronald.")

    def test_longest_name_first(self):
        e = [P('Mary', 'MAIR-ee'), P('Mary Jane', 'mary-JAYN')]
        self.assertEqual(pr.apply('Mary Jane met Mary.', e), 'mary-JAYN met MAIR-ee.')

    def test_phonemes_english_only(self):
        e = [P('Kokoro', '/kˈOkəɹO/')]
        self.assertEqual(pr.apply('Hi Kokoro.', e, 'a'), 'Hi [Kokoro](/kˈOkəɹO/).')
        self.assertEqual(pr.apply('Hola Kokoro.', e, 'e'), 'Hola Kokoro.')

    def test_special_characters_in_names(self):
        e = [P("D'Artagnan", 'dar-TAN-yan'), P('Zoë', 'ZOH-ee')]
        self.assertEqual(pr.apply("D'Artagnan saw Zoë.", e), 'dar-TAN-yan saw ZOH-ee.')

    def test_save_load_roundtrip_and_book_default(self):
        with TemporaryDirectory() as d:
            book = Path(d) / 'my book.epub'
            self.assertEqual(pr.load_for_book(book), [])
            entries = [P('Siobhan', 'shi-VAWN')]
            pr.save(pr.default_path_for(book), entries)
            self.assertEqual(pr.default_path_for(book).name, 'my book.pronunciations.txt')
            self.assertEqual(pr.load_for_book(book), entries)
            with self.assertRaises(FileNotFoundError):
                pr.load_for_book(book, Path(d) / 'missing.txt')


if __name__ == '__main__':
    unittest.main()
