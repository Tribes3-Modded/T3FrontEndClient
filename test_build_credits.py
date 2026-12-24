import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import csv
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('build_credits', Path(__file__).parent / 'tools' / 'build_credits.py')
build_credits = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_credits)


class AboutMapCredits(unittest.TestCase):
    def test_directory_preserves_the_archive_and_includes_valid_current_credits(self):
        from desktop_launcher import map_credit_directory

        archive = Path(__file__).parent / 'CREDITS.md'
        catalog = [
            {'id': 'NewMap', 'label': 'New Map'},
            {'id': 'OldArena', 'label': 'Old Arena'},
            {'id': 'Bad', 'label': 'Invalid Map'},
        ]
        caps = {'mapInfo': {
            'NewMap': {'kind': 'community', 'author': 'Original, edited by Editor',
                       'credit': 'Original map by Original, edited by Editor'},
            'OldArena': {'kind': 'studio', 'author': 'Hi-Rez Studios (Tribes: Vengeance)',
                         'credit': 'Original map by Hi-Rez Studios (Tribes: Vengeance)'},
            'Bad': {'kind': 'community', 'author': 'Invalid', 'credit': 'Invalid', 'extra': True},
        }}
        offline = map_credit_directory(archive, catalog, {})
        self.assertEqual(len(offline), 667)
        self.assertIn(('CanyonCrusade', '|MX3| DOX', 'Tribes · opencall'), offline)
        self.assertIn(('Acrophobia', build_credits.UNKNOWN, 'Tribes · balanced'), offline)
        current = map_credit_directory(archive, catalog, caps)
        self.assertEqual(current[:667], offline)
        self.assertEqual(current[667:], [
            ('New Map', 'Original, edited by Editor', 'Current server'),
            ('Old Arena', 'Irrational Games (Tribes: Vengeance)', 'Current server'),
        ])
        self.assertEqual(map_credit_directory(archive.with_name('missing-credits.md'), catalog, caps),
                         current[667:])


class BuildCredits(unittest.TestCase):
    def rows(self, *rows):
        folder = Path(tempfile.mkdtemp())
        path = folder / 'notices.csv'
        with open(path, 'w', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, ['map_name', 'game', 'pack_or_source', 'author', 'duplicate_of'])
            writer.writeheader()
            writer.writerows(rows)
        return list(build_credits.rows(path))

    def test_duplicates_are_skipped_and_only_the_pack_name_is_published(self):
        maps = self.rows(
            {'map_name': 'Air Support 2', 'game': 'T2', 'author': 'NecroBones',
             'pack_or_source': 'extracted:/workspace/downloads/airsupport2.vl2', 'duplicate_of': ''},
            {'map_name': 'Air Support 2', 'game': 'T2', 'author': 'NecroBones',
             'pack_or_source': 't2-mapper/z_mappacks/other.vl2', 'duplicate_of': '/workspace/x.mis'})
        self.assertEqual(maps, [{'map': 'Air Support 2', 'game': 'T2', 'pack': 'airsupport2', 'author': 'NecroBones'}])

    def test_a_map_without_an_author_is_marked_unknown_never_a_studio(self):
        maps = self.rows({'map_name': 'Acro|phobia', 'game': 'T1', 'author': '', 'pack_or_source': 't1_scan/balanced',
                          'duplicate_of': ''})
        text = build_credits.render(maps, '# Credits')
        self.assertIn(r'| Acro\|phobia | Author unknown, contact us to claim credit. | balanced |', text)
        self.assertNotIn('Dynamix', text)
        self.assertNotIn('Tribes 2 community maps', text)


    def test_author_strings_are_cleaned_for_reading(self):
        clean = build_credits.clean_author
        self.assertEqual(clean('Dynamix (Editing: z0dd)'), 'Dynamix, edited by z0dd')
        self.assertEqual(clean('Nefilim (Editing: Unamed, z0dd)'), 'Nefilim, edited by Unamed and z0dd')
        self.assertEqual(clean('Doja (Editing: The Driver, DeeVee and Celios) | ChocoTaco'),
                         'Doja, edited by The Driver, DeeVee and Celios; ChocoTaco')
        self.assertEqual(clean('uthr (Tower: Akira, Editing: Celios)'), 'uthr (Tower: Akira), edited by Celios')
        self.assertEqual(clean('|MX3| DOX - 15/9/99'), '|MX3| DOX')  # clan tag kept, date dropped
        self.assertEqual(clean('Bloodhype (bloodhype@awacs.net) of AWACS'), 'Bloodhype of AWACS')
        self.assertEqual(clean('Matt \\"Zombee\\" Wheeler'), 'Matt "Zombee" Wheeler')
        self.assertEqual(clean('Nefilim (assisted: z0dd)'), 'Nefilim (assisted: z0dd)')

    def test_the_starter_about_page_shows_the_same_statement(self):
        from desktop_launcher import CREDITS_STATEMENT, MAP_CREDIT_FORM_URL
        statement = (Path(__file__).parent / 'tools' / 'credits_statement.md').read_text(encoding='utf-8')
        markdown = statement.replace('**', '').replace(f'[the map credit form]({MAP_CREDIT_FORM_URL})',
                                                       'the map credit form')
        paragraphs = [part for part in markdown.split('\n\n')[1:] if part.strip()]
        self.assertEqual([part.strip() for part in paragraphs], list(CREDITS_STATEMENT))
        self.assertTrue((Path(__file__).parent / '.github' / 'ISSUE_TEMPLATE' / 'map-credit.yml').is_file())


if __name__ == '__main__':
    unittest.main()
