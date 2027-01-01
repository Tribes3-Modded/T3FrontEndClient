"""The Local Play page (#1085): last choices, the host's own maps and team size, one Start into the match."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'experimental/direct-hosting/src'))
from community_transport import CommunityError  # noqa: E402
from direct_client import (LOCAL_PLAY_FACTS_CODE, LOCAL_PLAY_FILE, LocalPlayPage, check_local_play_request, local_play_steps,  # noqa: E402
                           local_play_ready_text, map_choices, read_local_play, save_local_play)
from test_local_play_options import CAPS, MAPS, FakeLocalClient, request  # noqa: E402

SOURCE = (HERE / 'experimental/direct-hosting/src/direct_client.py').read_text(encoding='utf-8')


class SavedStateTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.path = self.dir / LOCAL_PLAY_FILE

    def test_first_open_has_safe_defaults(self):
        saved = read_local_play(self.path)
        self.assertEqual(saved['choices'], {'map': None, 'mode': 'ctf', 'bots': None, 'score': None, 'start': True})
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
                         (None, 'ctf', None))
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


class Var:
    def __init__(self, value=''):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class Box:
    def __init__(self):
        self.options = {'state': 'readonly'}

    def configure(self, **options):
        self.options.update(options)

    def cget(self, name):
        return self.options[name]


class ScoreChoiceTest(unittest.TestCase):
    """The page's own methods on stand-in widgets: the player's score pick is what Start keeps (#1085 review)."""

    def page(self, path):
        page = LocalPlayPage.__new__(LocalPlayPage)
        page.path, page.desktop = path, SimpleNamespace(play_local=lambda request: page.sent.append(request))
        page.sent, page.map_ids, page.kept_score = [], {}, 'Map default'
        page.map_name, page.mode_label, page.bots, page.score = Var(), Var(), Var('4'), Var()
        page.map_box, page.score_box = Box(), Box()
        page.host = {'maps': {}, 'teamSize': 7, 'units': 'Fill to (per team)'}
        return page

    def choose(self, page, mode):
        page.mode_label.set(LocalPlayPage.MODE_LABELS[mode])
        page.offer_maps()

    def test_a_pick_survives_mode_changes_and_arena_and_is_saved(self):
        """Guard for local-play-page: CTF pick 25 stays through TDM and Arena, and Start saves it."""
        path = Path(tempfile.mkdtemp()) / LOCAL_PLAY_FILE
        self.addCleanup(shutil.rmtree, path.parent, ignore_errors=True)
        page = self.page(path)
        self.choose(page, 'ctf')
        page.score.set('25')
        self.choose(page, 'tdm')
        self.assertEqual(page.score.get(), '25')
        self.choose(page, 'ta_arena')
        self.assertEqual((page.score.get(), page.score_box.cget('state')), ('Map default', 'disabled'))
        page.start()
        self.assertIsNone(page.sent[-1]['score'])  # Arena sends no score
        self.assertEqual(read_local_play(path)['choices']['score'], 25)  # but keeps the pick
        self.choose(page, 'ctf')
        self.assertEqual(page.score.get(), '25')
        page.score.set('3')
        page.start()
        self.assertEqual((page.sent[-1]['score'], read_local_play(path)['choices']['score']), (3, 3))


class TeamSizeTest(unittest.TestCase):
    def test_more_bots_than_the_host_takes_play_at_the_host_limit(self):
        """Guard for lobby-team-size: more bots than the host's team size start at that size, and the player is told."""
        lines = []
        client = FakeLocalClient(team='blue', caps={**CAPS, 'lobbyTeamSize': 7})
        room = local_play_steps(client, 'Tester', request(bots=12, start=True), log=lambda line, **_: lines.append(line))
        self.assertIn(('rules', {'botCount': 7}), client.calls)
        self.assertEqual(room['match']['status'], 'starting')
        self.assertIn('LOCAL_PLAY|bots lowered|asked=12|host=7', lines)
        self.assertIn('Bots: 7 per team, the most this PC takes (you chose 12).',
                      local_play_ready_text(room, request(bots=12, start=True)))
        client = FakeLocalClient(team='blue', caps={**CAPS, 'lobbyTeamSize': 7})
        local_play_steps(client, 'Tester', request(bots=7), log=lambda *a, **k: None)
        self.assertIn(('rules', {'botCount': 7}), client.calls)
        client = FakeLocalClient(team='blue')  # an older host without lobbyTeamSize: its own refusal names the step
        with self.assertRaises(CommunityError) as caught:
            local_play_steps(client, 'Tester', request(bots=12), log=lambda *a, **k: None)
        self.assertIn('the host refused --bots 12', str(caught.exception))

    def test_a_failed_page_check_still_starts_with_bots(self):
        """Guard for lobby-team-size: the page's fallback of 12 on a 7-per-team PC still starts with 7 bots."""
        client = FakeLocalClient(team='blue', caps={**CAPS, 'lobbyTeamSize': 7})
        room = local_play_steps(client, 'Tester', request(bots=12, start=True), log=lambda *a, **k: None)
        self.assertEqual((room['rules']['botCount'], room['match']['status']), (7, 'starting'))


class StartWaitTest(unittest.TestCase):
    """Match 2 of the Dec 31 kit run: bots and score accepted, then the start refused while the host closed its
    prepared match, so the path stopped before the match (replayed on that build's own LobbyController)."""

    def test_the_start_waits_for_the_old_preparation_to_close(self):
        """Guard for local-play-start-wait: bots and score close the prepared match; the path waits, then starts."""
        lines, waits = [], []
        client = FakeLocalClient(team='blue')
        client.close_polls = 3
        room = local_play_steps(client, 'Tester', request(bots=5, score=3, start=True),
                                log=lambda line, **_: lines.append(line), wait=waits.append)
        self.assertEqual(room['match']['status'], 'starting')
        self.assertEqual(room['rules']['botCount'], 5)
        self.assertEqual([call[0] for call in client.calls[-4:]], ['state', 'state', 'state', 'start'])
        self.assertEqual(lines.count('LOCAL_PLAY|waiting|previous preparation closing'), 1)
        self.assertTrue(lines[-1].startswith('LOCAL_PLAY|ready|') and lines[-1].endswith('|start=True'), lines)

    def test_the_stand_in_refuses_an_early_start_like_the_host(self):
        """Guard for local-play-start-wait: the stand-in refuses a start during the close, as the host does."""
        client = FakeLocalClient(team='blue')
        client.close_polls = 1
        client.action('rules', botCount=5)
        with self.assertRaisesRegex(CommunityError, 'still closing'):
            client.action('start')

    def test_a_close_that_never_ends_says_what_to_do(self):
        now = [0.0]
        client = FakeLocalClient(team='blue')
        client.close_polls = 10 ** 6
        with self.assertRaises(CommunityError) as caught:
            local_play_steps(client, 'Tester', request(bots=5, start=True), log=lambda *a, **k: None,
                             wait=lambda seconds: now.__setitem__(0, now[0] + seconds), clock=lambda: now[0])
        self.assertIn('Local Play stopped while starting the match: the previous server preparation is still closing',
                      str(caught.exception))
        self.assertNotIn('start', [call[0] for call in client.calls])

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
        self.assertIn("gui.local_play_page = LocalPlayPage(tk, gui, local / LOCAL_PLAY_FILE, facts)", SOURCE)
        self.assertIn("gui.button(gui.sidebar, 'Local Play', lambda: gui.show_panel('localplay')", SOURCE)
        page = SOURCE[SOURCE.index('class LocalPlayPage:'):]
        start = page[page.index('    def start(self):'):][:700]
        self.assertLess(start.index('save_local_play(self.path, choices=choices)'),
                        start.index('self.desktop.play_local(request)'))
        self.assertIn("'start': True}", page[page.index('    def request(self):'):][:500])

    def test_the_bots_stop_at_the_team_size(self):
        page = SOURCE[SOURCE.index('class LocalPlayPage:'):]
        shown = page[page.index('    def show_host(self, keep=None):'):][:1200]
        self.assertIn('self.bots_box.configure(to=size or 12)', shown)
        self.assertIn('min(int(self.bots.get() or 0), size or 12)', shown)


    def test_every_page_switch_hides_the_page(self):
        show = SOURCE[SOURCE.index('        def show_panel(self, name):'):][:1500]
        hide = show.index('self.local_play_page.panel.pack_forget()')
        self.assertLess(hide, show.index("if name in ('pug', 'stats'):"))  # before pages that return early

    def test_the_path_never_brings_back_old_lobby_settings(self):
        """The page's or start options' bots are never replaced by the owner's saved lobby settings: the path sets them
        through the host directly, and nothing in it schedules the lobby window's restore (want_lobby_choices)."""
        runner = SOURCE[SOURCE.index('                def run_local_play(self, request):'):]
        runner = runner[:runner.index('                def render(self, room):')]
        self.assertIn('local_play_steps(', runner)
        self.assertNotIn('want_lobby_choices', runner)
        steps = SOURCE[SOURCE.index('def local_play_steps('):SOURCE.index('def local_play_ready_text(')]
        self.assertNotIn('want_lobby_choices', steps)
        self.assertNotIn('choices_due', steps)

    def test_runs_save_what_the_host_offered(self):
        runner = SOURCE[SOURCE.index('                def run_local_play(self, request):'):]
        runner = runner[:runner.index('\n                def ', 1)]  # the whole method
        self.assertIn('save_local_play(local / LOCAL_PLAY_FILE, caps=caps, maps=maps)', runner)
        self.assertIn('learn=learn', runner)


FACTS = {'teamSize': 12, 'maps': {'ctf': [['Torment', 'Torment (T3)'], ['Drydock', 'Drydock (T3)']],
                                  'tdm': [['Torment', 'Torment (T3)']]}}


class FirstVisitTest(unittest.TestCase):
    """The page's own open, show_host and facts_arrived on stand-in widgets: a fresh install opens ready to play."""

    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / LOCAL_PLAY_FILE
        self.addCleanup(shutil.rmtree, self.path.parent, ignore_errors=True)

    def page(self, facts=lambda: FACTS):
        page = LocalPlayPage.__new__(LocalPlayPage)
        page.sent = []

        def after(_ms, then):
            if page.checking is not None:
                page.checking.join(5)
            then()
        page.path, page.facts, page.checking, page.filled_bots = self.path, facts, None, None
        page.desktop = SimpleNamespace(play_local=page.sent.append, root=SimpleNamespace(after=after))
        page.map_ids, page.kept_score, page.host = {}, 'Map default', {}
        page.map_name, page.mode_label, page.bots, page.score = Var(), Var(), Var(), Var()
        page.units_text, page.limit_text = Var(), Var()
        page.map_box, page.score_box, page.bots_box = Box(), Box(), Box()
        return page

    def test_a_fresh_install_opens_with_bots_maps_and_the_limit(self):
        """Guard for local-play-first-visit: nothing saved, no match yet; the page fills all three and Start sends them."""
        page = self.page()
        page.open()
        self.assertEqual(page.bots.get(), '12')
        self.assertEqual(page.limit_text.get(), 'This PC takes up to 12 per team.')
        self.assertEqual(page.map_box.options['values'], ['Drydock (T3)', 'Torment (T3)'])
        self.assertEqual(page.bots_box.options['to'], 12)
        page.start()
        self.assertEqual((page.sent[-1]['bots'], page.sent[-1]['map']), (12, 'Drydock'))
        self.assertEqual(read_local_play(self.path)['host']['teamSize'], 12)  # kept for the next visit

    def test_a_saved_zero_stays_zero(self):
        """Guard for local-play-first-visit: the fill is only for an unsaved choice; a saved 0 bots stays 0."""
        save_local_play(self.path, choices=request(bots=0))
        page = self.page()
        page.open()
        self.assertEqual(page.bots.get(), '0')
        save_local_play(self.path, choices=request(bots=5))
        page.open()
        self.assertEqual(page.bots.get(), '5')

    def test_a_pick_made_while_checking_stays(self):
        page = self.page()
        page.facts = None  # open without a check, then the check reports
        page.open()
        page.bots.set('3')
        page.facts_arrived(FACTS)
        self.assertEqual(page.bots.get(), '3')

    def test_a_failed_check_keeps_the_page_working(self):
        def broken():
            raise CommunityError('no host files')
        page = self.page(broken)
        page.open()
        self.assertEqual(page.limit_text.get(), "This PC's limit shows after the first Local Play match.")
        self.assertEqual(page.bots.get(), '12')  # the box's own top, never 0 bots by accident

    def test_the_check_runs_the_hosts_own_code(self):
        """Guard for local-play-first-visit: the code runs the installed host's host_capacity and portable_maps, as
        direct_service sizes a Local Play lobby (this_host(None, slots=1), team = private_slots // 2)."""
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / 'operator').mkdir()
        (root / 'host').mkdir()
        (root / 'operator/host_capacity.py').write_text(
            'def this_host(configured=None, *, slots=1):\n'
            '    assert configured is None and slots == 1\n'
            '    return {"max_players": 15}\n'
            'def private_slots(players):\n'
            '    return min(24, players - players % 2)\n')
        (root / 'operator/portable_maps.py').write_text(
            'from types import SimpleNamespace\n'
            'def read_host_manifest(bundle):\n'
            '    assert bundle.name == "host"\n'
            '    return bundle, {"modes": {"Torment": ("ctf", "tdm"), "Drydock": ("ctf",)}}\n'
            'def host_definitions(manifest):\n'
            '    return {name: SimpleNamespace(label=name + " (T3)") for name in manifest["modes"]}\n'
            'def map_modes(manifest, name):\n'
            '    return manifest["modes"][name]\n')
        done = subprocess.run([sys.executable, '-I', '-B', '-c', LOCAL_PLAY_FACTS_CODE, str(root)],
                              capture_output=True, timeout=60, cwd=str(root / 'operator'))
        self.assertEqual(done.returncode, 0, done.stderr)
        import json
        self.assertEqual(json.loads(done.stdout), {'teamSize': 7, 'maps': {
            'ctf': [['Torment', 'Torment (T3)'], ['Drydock', 'Drydock (T3)']], 'tdm': [['Torment', 'Torment (T3)']]}})
        session = SOURCE[SOURCE.index('    def local_play_facts(self):'):][:700]
        self.assertIn("[str(self.package/'python/python.exe'), '-I', '-B', '-c', LOCAL_PLAY_FACTS_CODE, str(self.runtime)]",
                      session)
        self.assertIn('CREATE_NO_WINDOW', session)
        self.assertIn("LocalPlayPage(tk, gui, local / LOCAL_PLAY_FILE, facts)", SOURCE)
        self.assertIn("LocalHostSession(root, source, workspace).local_play_facts()) if local_available else None",
                      SOURCE)


if __name__ == '__main__':
    unittest.main()
