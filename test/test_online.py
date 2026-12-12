"""Online character lookup: parsing and merging, with canned wiki pages (no network)."""
import unittest
from unittest import mock

from audiblez import online
from audiblez.characters import Casting, Character

SANSA = """{{Infobox character
| image = [[File:Sansa.jpg|250px]]
| name = Sansa Stark
| gender = Female
| alias = Little bird<br>
Alayne Stone<br>
Jonquil
| father = [[Eddard Stark]]
}}
'''Sansa Stark''', also known as '''Alayne Stone''', is the eldest daughter and second child of
Lord [[Eddard Stark]] and his wife Lady [[Catelyn Stark|Catelyn]].<ref>AGOT</ref> She has three brothers.
She is eleven years old when ''A Game of Thrones'' begins."""

BRIENNE = """{{Infobox character
| name = Brienne Tarth
| alias = Brienne of [[Tarth]]<br>The Maid of Tarth
| father = [[Selwyn Tarth]]
}}
'''Brienne Tarth''', commonly known as Brienne of Tarth, is the eldest surviving child and heir of Lord
[[Selwyn Tarth]]. She serves as a member of the Rainbow Guard under King [[Renly Baratheon]]."""

TOMMEN = """{{Infobox character|name=Tommen}}
'''Tommen Baratheon''' is a young boy, the second son of Queen Cersei. He is eight years old."""


class ParseTest(unittest.TestCase):
    def test_infobox_and_lead(self):
        fields, rest = online.parse_infobox(SANSA)
        self.assertEqual(fields['gender'], 'Female')
        self.assertIn('Alayne Stone', online.clean_wikitext(fields['alias']))
        self.assertTrue(rest.strip().startswith("'''Sansa"))

    def page(self, text, title):
        data = {'parse': {'title': title, 'wikitext': text}}
        with mock.patch.object(online, '_get_json', return_value=data):
            return online.read_character_page('https://x.fandom.com/api.php', title)

    def test_read_sansa(self):
        e = self.page(SANSA, 'Sansa Stark')
        self.assertEqual(e['sex'], 'female')
        self.assertIn('Alayne Stone', e['aliases'])
        self.assertEqual(e['age'], 'young adult')     # 11 "when the first book begins" -> older later
        self.assertTrue(e['description'].startswith('Sansa Stark, also known as Alayne Stone'))
        self.assertNotIn('<ref>', e['description'])
        self.assertEqual(e['url'], 'https://x.fandom.com/wiki/Sansa_Stark')

    def test_sex_from_pronouns_when_no_gender_field(self):
        e = self.page(BRIENNE, 'Brienne Tarth')
        self.assertEqual(e['sex'], 'female')           # "She serves", despite "Lord" and "King"
        self.assertEqual(e['age'], 'unknown')          # "eldest surviving child" is not an age

    def test_child(self):
        e = self.page(TOMMEN, 'Tommen Baratheon')
        self.assertEqual((e['sex'], e['age']), ('male', 'child'))

    def test_slugs(self):
        self.assertIn('iceandfire', online._slug_candidates('A Song of Ice and Fire'))
        self.assertEqual(online.api_url('iceandfire.fandom.com'), 'https://iceandfire.fandom.com/api.php')
        self.assertEqual(online.api_url('https://en.wikipedia.org/wiki/X'), 'https://en.wikipedia.org/w/api.php')

    def test_alias_beats_wrong_search_hit(self):
        sansa = dict(title='Sansa Stark', aliases=['Little bird', 'Alayne Stone'])
        entries = {'Sansa': sansa, 'Alayne': dict(title='Alayne Royce', aliases=[])}
        online._prefer_alias_matches(entries)
        self.assertIs(entries['Alayne'], sansa)


PP_SECTION = """
* '''[[Elizabeth Bennet]]'''&nbsp;– The protagonist, the second of the Bennet daughters. She is twenty years old.
* '''[[Mr Fitzwilliam Darcy]]'''&nbsp;– Mr Bingley's friend and owner of Pemberley. He is handsome and proud.
* '''[[Mr Bennet]]'''&nbsp;– A logical and reasonable middle-aged gentleman.
* '''Lady Catherine de Bourgh''' – Darcy's wealthy aunt.
"""


class ListTest(unittest.TestCase):
    def test_bullets(self):
        entries = {e['title']: e for e in online.parse_list_wikitext(PP_SECTION, 'u')}
        self.assertEqual(list(entries), ['Elizabeth Bennet', 'Mr Fitzwilliam Darcy', 'Mr Bennet',
                                         'Lady Catherine de Bourgh'])
        self.assertEqual(entries['Elizabeth Bennet']['sex'], 'female')
        self.assertEqual(entries['Elizabeth Bennet']['age'], 'young adult')
        self.assertEqual(entries['Mr Bennet']['sex'], 'male')            # from "Mr"
        self.assertEqual(entries['Lady Catherine de Bourgh']['sex'], 'female')
        self.assertTrue(entries['Mr Fitzwilliam Darcy']['description'].startswith("Mr Bingley's friend"))

    def test_list_page_must_be_about_the_book(self):
        self.assertFalse(online._about_book('List of Bones characters', 'Persuasion', ''))
        self.assertTrue(online._about_book('List of A Song of Ice and Fire characters', 'A Feast for Crows',
                                           'A Song of Ice and Fire'))


class ApplyTest(unittest.TestCase):
    def test_merge_fix_describe_add(self):
        casting = Casting(narrator_voice='bf_emma')
        casting.characters = {
            'Sansa': Character('Sansa', mentions=40, lines=12, sex='female', sex_confidence=0.6, age='adult'),
            'Alayne': Character('Alayne', mentions=30, lines=20, sex='female', sex_confidence=0.6, age='adult'),
            'Brienne': Character('Brienne', mentions=50, lines=30, sex='male', sex_confidence=0.55),
            'Jaime': Character('Jaime', mentions=50, lines=30, sex='female', sex_confidence=0.9, guessed=False),
        }
        sansa = dict(title='Sansa Stark', aliases=['Alayne Stone'], sex='female', sex_confidence=0.98,
                     age='young adult', age_confidence=0.8, description='Eldest daughter of Eddard.',
                     url='https://w/Sansa_Stark')
        result = dict(wiki='https://iceandfire.fandom.com/api.php', entries={
            'Sansa': sansa, 'Alayne': sansa,
            'Brienne': dict(title='Brienne Tarth', aliases=['The Maid of Tarth'], sex='female',
                            sex_confidence=0.9, age='unknown', age_confidence=0, description='A knight.',
                            url='https://w/Brienne'),
            'Jaime': dict(title='Jaime Lannister', aliases=[], sex='male', sex_confidence=0.98, age='adult',
                          age_confidence=0.6, description='The Kingslayer.', url='https://w/Jaime'),
        }, extra=[dict(title='Pod Payne', sex='male', sex_confidence=0.9, age='young adult', age_confidence=0.6,
                       description='A squire.', url='https://w/list'),
                  dict(title='Ghost Person', sex='male', sex_confidence=0.9, age='adult', age_confidence=0.6)])
        text = ('Alayne Stone smiled. ' + 'Pod said hello. ' * 6 + 'The Maid of Tarth rode on.')
        summary = online.apply_lookup(casting, result, text=text)
        chars = casting.characters
        self.assertNotIn('Sansa', chars)                       # merged into the one with more lines
        self.assertIn('Sansa', chars['Alayne'].aliases)
        self.assertEqual(chars['Alayne'].lines, 32)
        self.assertEqual(summary['merged'], [('Sansa', 'Alayne')])
        self.assertEqual(chars['Brienne'].sex, 'female')       # guess corrected
        self.assertIn('The Maid of Tarth', chars['Brienne'].aliases)
        self.assertEqual(chars['Brienne'].display_sex(), 'female')   # wiki-sure: no "?"
        self.assertEqual(chars['Jaime'].sex, 'female')         # user's choice is kept
        self.assertEqual(chars['Jaime'].description, 'The Kingslayer.')
        self.assertIn('Pod Payne', chars)                      # missed by the scan, 6 mentions
        self.assertNotIn('Ghost Person', chars)                # not in the book
        self.assertIn('Pod Payne', online.summary_text(summary, result))

    def test_cache_roundtrip(self):
        import tempfile, pathlib
        with tempfile.TemporaryDirectory() as d:
            book = pathlib.Path(d) / 'Book.epub'
            online.save_cache(book, {'wiki': 'w', 'entries': {}, 'extra': []})
            self.assertTrue((pathlib.Path(d) / 'Book.characters-online.json').exists())
            self.assertEqual(online.load_cache(book)['wiki'], 'w')


if __name__ == '__main__':
    unittest.main()
