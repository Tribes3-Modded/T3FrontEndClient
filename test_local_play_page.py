"""The Local Play page (#1085): last choices, the host's own maps and team size, one Start into the match."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'experimental/direct-hosting/src'))
from community_transport import CommunityError  # noqa: E402
from direct_client import (LOCAL_PLAY_FILE, check_local_play_request, local_play_steps, map_choices,  # noqa: E402
                           read_local_play, save_local_play)
from test_local_play_options import CAPS, MAPS, FakeLocalClient, request  # noqa: E402

SOURCE = (HERE / 'experimental/direct-hosting/src/direct_client.py').read_text(encoding='utf-8')


class SavedStateTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.path = self.dir / LOCAL_PLAY_FILE

    def test_first_open_has_safe_defaults(self):
        saved = read_local_play(self.path)
        self.assertEqual(saved['choices'], {'map': None, 'mode': 'ctf', 'bots': 0, 'score': None, 'start': True})
        self.assertEqual(saved['host'], {'teamSize': None, 'maps': {}, 'units': 'Fill to (per team)'})

    def test_last_choices_come_back(self):
        """Guard for local-play-page: Start keeps the choices, and the page opens with them."""
        save_local_play(self.path, choices=request(map='Drydock', mode='tdm', bots=5, score=3))
        self.assertEqual(read_local_play(self.path)['choices'],
                         {'map': 'Drydock', 'mode': 'tdm', 'bots': 5, 'score': 3, 'start': True})

    def test_what_the_host_offered_is_kept_per_mode(self):
        save_local_play(self.path, choices=request(bots=4))
        save_local_play(self.path, caps={**CAPS, 'lobbyTeamSize': 7, 'lobbyBotFill': True}, maps=MAPS)
        saved = read_local_play(self.path)
        self.assertEqual(saved['host'], {'teamSize': 7, 'units': 'Fill to (per team)',
                                         'maps': {'ctf': [['Drydock', 'Drydock'], ['DMW_Katabatic_TA', 'Katabatic']],
                                                  'ta_arena': [['DMW_Arena1_TA', 'Arena One']]}})
        self.assertEqual(saved['choices']['bots'], 4)  # facts never overwrite the choices

    def test_a_broken_file_opens_with_defaults(self):
        self.path.write_text('{not json')
        self.assertEqual(read_local_play(self.path)['choices']['mode'], 'ctf')
        self.path.write_text('{"choices": {"bots": 99, "mode": "duel", "score": -1}, "host": {"teamSize": 0}}')
        saved = read_local_play(self.path)
        self.assertEqual((saved['choices']['bots'], saved['choices']['mode'], saved['choices']['score']),
                         (0, 'ctf', None))
        self.assertIsNone(saved['host']['teamSize'])


class SameNameTest(unittest.TestCase):
    def test_maps_sharing_a_name_keep_their_ids(self):
        """Guard for local-play-page: two maps called the same are both offered, and each sends its own id."""
        path = Path(tempfile.mkdtemp()) / LOCAL_PLAY_FILE
        self.addCleanup(shutil.rmtree, path.parent, ignore_errors=True)
        maps = {**MAPS, 'KEY_Katabatic_T2': 'Katabatic'}
        caps = {**CAPS, 'lobbyModes': {'ctf': ['DMW_Katabatic_TA', 'KEY_Katabatic_T2', 'Drydock']}}
        save_local_play(path, caps=caps, maps=maps)
        shown = map_choices(read_local_play(path)['host']['maps']['ctf'])
        self.assertEqual(shown, {'Drydock': 'Drydock', 'Katabatic (DMW_Katabatic_TA)': 'DMW_Katabatic_TA',
                                 'Katabatic (KEY_Katabatic_T2)': 'KEY_Katabatic_T2'})
        for name in shown.values():  # each id is a request the path accepts
            self.assertEqual(check_local_play_request(request(map=name), maps, caps), (name, 'ctf'))

    def test_a_failing_save_never_stops_the_match(self):
        lines = []
        def learn(caps, maps):
            raise TypeError('odd host list')
        local_play_steps(FakeLocalClient(team='blue'), 'Tester', request(), log=lambda line, **_: lines.append(line),
                         learn=learn)
        self.assertTrue(lines[0].startswith('LOCAL_PLAY|facts not saved|odd host list'), lines)
        self.assertTrue(lines[-1].startswith('LOCAL_PLAY|ready|'), lines)


class TeamSizeTest(unittest.TestCase):
    def test_more_bots_than_the_host_takes_stop_before_any_lobby(self):
        """Guard for lobby-team-size: the host's reported team size caps the bots before a lobby is made."""
        caps = {**CAPS, 'lobbyTeamSize': 7}
        with self.assertRaises(CommunityError) as caught:
            check_local_play_request(request(bots=12), MAPS, caps)
        self.assertIn('This PC takes up to 7 bots per team', str(caught.exception))
        self.assertEqual(check_local_play_request(request(bots=7), MAPS, caps), (None, 'ctf'))
        self.assertEqual(check_local_play_request(request(bots=12), MAPS, CAPS), (None, 'ctf'))  # older host

    def test_the_path_saves_what_the_host_offered(self):
        learned = []
        client = FakeLocalClient(team='blue')
        local_play_steps(client, 'Tester', request(), log=lambda *a, **k: None,
                         learn=lambda caps, maps: learned.append((caps, maps)))
        self.assertEqual(len(learned), 1)
        self.assertEqual(learned[0][1], MAPS)


class PageWiringTest(unittest.TestCase):
    def test_the_entry_opens_the_page_and_start_runs_the_one_path(self):
        """Guard for local-play-page: Local Play opens the page; Start saves the choices and plays at once."""
        self.assertIn("gui.local_play_page = LocalPlayPage(tk, gui, local / LOCAL_PLAY_FILE)", SOURCE)
        self.assertIn("gui.button(gui.sidebar, 'Local Play', lambda: gui.show_panel('localplay')", SOURCE)
        page = SOURCE[SOURCE.index('class LocalPlayPage:'):]
        start = page[page.index('    def start(self):'):][:700]
        self.assertLess(start.index('save_local_play(self.path, choices=choices)'),
                        start.index('self.desktop.play_local(request)'))
        self.assertIn("'start': True}", page[page.index('    def request(self):'):][:500])

    def test_the_bots_stop_at_the_team_size(self):
        page = SOURCE[SOURCE.index('class LocalPlayPage:'):]
        opened = page[page.index('    def open(self):'):][:900]
        self.assertIn('self.bots_box.configure(to=size or 12)', opened)
        self.assertIn('min(choices[\'bots\'], size or 12)', opened)

    def test_arena_keeps_the_last_score_for_the_other_modes(self):
        page = SOURCE[SOURCE.index('class LocalPlayPage:'):]
        offer = page[page.index('    def offer_maps(self, keep=None):'):][:1400]
        self.assertIn("self.score.set('Map default' if arena else self.kept_score)", offer)
        start = page[page.index('    def start(self):'):][:700]
        self.assertIn('kept = self.kept_score', start)

    def test_every_page_switch_hides_the_page(self):
        show = SOURCE[SOURCE.index('        def show_panel(self, name):'):][:1500]
        hide = show.index('self.local_play_page.panel.pack_forget()')
        self.assertLess(hide, show.index("if name in ('pug', 'stats'):"))  # before pages that return early

    def test_runs_save_what_the_host_offered(self):
        runner = SOURCE[SOURCE.index('                def run_local_play(self, request):'):][:1100]
        self.assertIn('save_local_play(local / LOCAL_PLAY_FILE, caps=caps, maps=maps)', runner)
        self.assertIn('learn=learn', runner)


if __name__ == '__main__':
    unittest.main()
