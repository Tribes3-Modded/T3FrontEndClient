"""The board the game draws for the Starter (#1391): the real Lua view and the real Starter side on one folder."""
import hidden_windows  # noqa: F401
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from lupa.lua54 import LuaRuntime
import phoenix_menu_panels as panels

ROOT = Path(__file__).resolve().parent
BOARD = (ROOT / 'lua/phoenix_retail_board.lua').read_text(encoding='utf-8')
MENU = (ROOT / 'lua/phoenix_retail_menu.lua').read_text(encoding='utf-8')
CLIENT = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
with patch.object(sys, 'path', [str(ROOT / 'experimental/direct-hosting/src'), *sys.path]):
    from direct_client import PublicCTFPanel

# A small UMG: every widget has a name, can die, and raises when it is used after that.
UMG = """
local made, number = {}, 0
local function noop() end
function FText(text) return text end
function StaticFindObject(path) return {kind=path:match('([^.]*)$'), IsValid=function() return true end} end
function widget(kind)
    number = number + 1
    local w = {kind=kind, name=kind .. '_' .. number, children={}, visibility=0, checked=false, Font={Size=0}}
    local function use() assert(not w.dead, 'used after it was gone: ' .. w.name) end
    function w:IsValid() return not w.dead end
    function w:GetFullName() use() return w.name end
    function w:GetClass() return {GetFullName=function() return 'Class ' .. kind end} end
    function w:IsA(class) use() return class.kind == kind end
    function w:GetParent() use() return w.parent end
    local function add(child)
        use() child.parent = w; w.children[#w.children+1] = child
        local slot = {IsValid=function() return true end}
        for _, name in ipairs({'SetAnchors','SetAlignment','SetZOrder','SetHorizontalAlignment','SetVerticalAlignment'}) do
            slot[name] = noop
        end
        function slot:SetOffsets(o) child.box = o end
        return slot
    end
    function w:AddChild(child) return add(child) end
    function w:AddChildToCanvas(child) assert(kind == 'CanvasPanel') return add(child) end
    function w:RemoveFromParent()
        use()
        for i, child in ipairs(w.parent and w.parent.children or {}) do
            if child == w then table.remove(w.parent.children, i) break end
        end
        w.parent = nil
    end
    function w:SetText(text) use() w.text = text end
    function w:SetVisibility(v) use() w.visibility = v end
    function w:IsChecked() use() return w.checked end
    function w:SetIsChecked(v) use() w.checked = v end
    function w:IsHovered() use() return false end
    function w:SetBrushColor(c) use() w.colour = c end
    for _, name in ipairs({'SetFont','SetColorAndOpacity','SetJustification','SetAutoWrapText','SetRenderOpacity',
                           'SetHorizontalAlignment','SetVerticalAlignment'}) do w[name] = noop end
    made[#made+1] = w
    return w
end
function StaticConstructObject(class) return widget(class.kind) end
function valid(o) return o ~= nil and o.IsValid ~= nil and o:IsValid() end
function screen(kind)
    return {RootWidget=widget(kind or 'CanvasPanel'), IsValid=function() return true end}
end
function texts(w, out)
    out = out or {}
    if w.text then out[#out+1] = w.text end
    for _, child in ipairs(w.children) do texts(child, out) end
    return out
end
function press(w, index)
    local hits = {}
    local function walk(item)
        if item.kind == 'CheckBox' then hits[#hits+1] = item end
        for _, child in ipairs(item.children) do walk(child) end
    end
    walk(w)
    assert(hits[index] and hits[index].visibility == 0, 'no button ' .. index)
    hits[index].checked = true
end
function kill_all() for _, w in ipairs(made) do w.dead = true end end
"""


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.now, self.log = 1000, []
        self.board = panels.GameBoard(self.root / 'panel-page.txt', clock=lambda: self.now, emit=self.log.append)
        self.lua = LuaRuntime()
        self.lua.execute(UMG)
        self.lua.globals().os.time = lambda: self.now
        self.events = []
        self.lua.globals().report = self.events.append
        self.view = self.lua.execute('return (function(...)\n' + BOARD + '\nend)()')(
            self.lua.table_from({'valid': self.lua.globals().valid, 'report': self.events.append,
                                 'folder': self.root.as_posix()}))
        self.screen = self.lua.globals().screen()

    def frame(self, screen=None):
        return self.view.poll(lambda: screen or self.screen)

    def texts(self, screen=None):
        return list(self.lua.globals().texts((screen or self.screen).RootWidget).values())

    def press(self, index):
        self.lua.globals().press(self.screen.RootWidget, index)


class BoardTests(Case):
    def show(self, key=('the vote', 1), note='20 seconds left', actions=(None, None)):
        return self.board.show(key, 'Title', note, [(f'Map {i}', i == 0, action) for i, action in enumerate(actions)])

    # FIX(game-drawn-board) guard.
    def test_guard_the_game_draws_it_and_one_click_comes_back_once(self):
        first, second = Mock(), Mock()
        self.assertTrue(self.show(actions=(first, second)))
        self.assertTrue(self.frame())
        self.assertEqual(self.texts(), ['Title', '20 seconds left', 'Map 0', 'Map 1'])
        self.board.poll()
        self.assertTrue(self.board.drawn())
        self.press(2)
        self.frame()
        # A new second keeps the board and the click that is under way.
        self.assertTrue(self.show(note='19 seconds left', actions=(first, second)))
        self.board.poll()
        self.frame()
        self.board.poll()
        first.assert_not_called()
        second.assert_called_once_with()
        self.assertIn('19 seconds left', self.texts())
        self.assertEqual(self.events, ['BOARD_DRAWN|buttons=2'])
        self.assertEqual(self.log, [])

    def test_guard_a_click_for_an_earlier_board_does_nothing(self):
        old, new = Mock(), Mock()
        self.show(actions=(old,))
        self.frame()
        self.press(1)
        self.frame()
        packet = self.board.click.read_bytes()
        self.show(key=('the vote', 2), actions=(new,))
        self.board.click.write_bytes(packet)
        self.board.poll()
        # The box was ticked on the old board and is still ticked when the new one comes.
        self.press(1)
        self.frame()
        self.board.poll()
        old.assert_not_called()
        new.assert_not_called()

    def test_guard_a_game_that_cannot_draw_says_why_once(self):
        self.show()
        self.frame(self.lua.globals().screen('SizeBox'))
        self.board.poll()
        self.assertFalse(self.show())
        self.assertFalse(self.show())
        self.assertEqual(len(self.log), 1)
        self.assertIn("the screen's root is Class SizeBox", self.log[0])
        self.assertFalse(self.frame())  # it doesn't try again for this board

    def test_guard_no_answer_gives_the_window_back_and_a_late_one_takes_it_again(self):
        self.assertTrue(self.show())
        self.now += self.board.WAIT + 1
        self.assertFalse(self.show())
        self.assertIn('no answer from the game', self.log[0])
        self.frame()
        self.board.poll()
        self.assertTrue(self.show())
        self.now += self.board.LOST  # the way home from a match
        self.assertTrue(self.show())
        self.now += 1
        self.assertFalse(self.show())
        self.assertEqual(len(self.log), 2)

    def test_guard_it_goes_away_with_the_starter_or_when_closed(self):
        self.show()
        self.frame()
        self.now += self.board.LIFE
        self.assertFalse(self.frame())
        self.assertEqual(self.texts(), [])
        self.show()
        self.frame()
        self.board.close()
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertFalse(self.frame())
        self.assertEqual(self.texts(), [])

    def test_guard_widgets_of_a_world_that_is_gone_are_never_used(self):
        self.show()
        self.frame()
        self.lua.globals().kill_all()
        self.screen = self.lua.globals().screen()
        self.assertTrue(self.frame())  # held() sees they are gone and draws anew
        self.assertIn('Map 1', self.texts())
        self.lua.globals().kill_all()
        self.view.forget()
        self.screen = self.lua.globals().screen()
        self.assertTrue(self.frame())
        self.assertNotIn('BOARD_ERROR', ' '.join(self.events))

    def test_text_cannot_add_a_line_and_long_names_are_cut(self):
        self.board.show(('the vote', 1), 'One\nB|1|extra', 'x\x00y', [('M' * 500 + '|é', False, None)])
        self.frame()
        title, note, label = self.texts()
        self.assertEqual((title, note, len(label)), ('One B|1|extra', 'x y', self.board.TEXT))

    def test_a_board_that_is_not_ours_is_not_drawn(self):
        self.show()
        good = self.board.state.read_bytes()
        for bad in (good.replace(b'PRBOARD1', b'PRBOARD2'), good.replace(b'1007|', b'1008|'), good[:-1],
                    good.replace(b'T|', b'X|'), good.replace(b'B|1|', b'B|7|'), good + b'B|0|m\n' * 9, b'\xff' * 20000, b''):
            self.board.state.write_bytes(bad)
            self.assertFalse(self.frame(), bad[:60])
        self.assertEqual(self.texts(), [])

    def test_guard_the_panel_steps_aside_only_while_the_game_draws(self):
        panel = panels.PanelWindow.__new__(panels.PanelWindow)
        panel.request, panel.status_file, panel.stopped = self.root / 'panel-page.txt', self.root / 'status', Mock()
        panel.hwnd, panel.page, panel.game_pid, panel.keeps_focus = 1, 'play', 42, False
        panel.user, panel.position, panel.hide_surface, panel.publish_focus = Mock(), Mock(), Mock(), Mock()
        panel.stopped.is_set.return_value = False
        panel.refresh_owner = panel.in_foreground = Mock(return_value=True)
        panel.retail_session = SimpleNamespace(travelling=False)
        panel.request.write_bytes(b'play\n')
        desktop = SimpleNamespace(schedule_ui=Mock(), build_fullscreen_status=Mock(), room=None, closing=False,
                                  public_panel=None)
        panel.start(desktop, Mock(), 2)
        tick = desktop.schedule_ui.call_args.args[1]
        self.assertEqual((panel.position.call_count, panel.hide_surface.call_count), (1, 0))
        panel.board = self.board
        self.show()
        tick()
        self.assertEqual((panel.position.call_count, panel.hide_surface.call_count), (2, 0))
        self.frame()
        tick()
        self.assertEqual((panel.position.call_count, panel.hide_surface.call_count), (2, 1))
        self.board.close()
        tick()
        self.assertEqual((panel.position.call_count, panel.hide_surface.call_count), (3, 1))


class VoteTests(Case):
    def setUp(self):
        super().setUp()
        panel = self.panel = PublicCTFPanel.__new__(PublicCTFPanel)
        self.embedded = SimpleNamespace(board=self.board, streaming=False, retail_session=Mock(),
                                        in_foreground=Mock(return_value=True))
        panel.desktop = SimpleNamespace(embedded=self.embedded)
        panel.tk, panel.root, panel.center_ballot, panel.lobby = Mock(), Mock(), Mock(), Mock()
        panel.tk.Toplevel.return_value.winfo_screenwidth.return_value = 1280
        panel.ballot = panel.ballot_key = None
        panel.submit = Mock(side_effect=lambda action, work: work())
        self.state = dict(id='lobby', phase='voting', team='blue', round=2, seconds=20, selected=None,
                          options=[dict(id='a', label='Katabatic', votes=1), dict(id='b', label='Arx Novena', votes=0)])

    def tick(self, active=True):
        self.panel.refresh_ballot(self.state, active)
        self.frame()
        self.board.poll()

    # FIX(game-drawn-board) guard.
    def test_guard_the_vote_is_drawn_in_the_game_and_opens_no_window(self):
        self.tick()
        self.assertEqual(self.texts(), ['Vote for the next round', '20 seconds left', 'Katabatic (1)', 'Arx Novena (0)',
                                        'Close'])
        self.press(2)
        self.tick()
        self.panel.lobby.public_vote.assert_called_once_with(2, 'b')
        self.state.update(selected='b', seconds=18)
        self.state['options'][1]['votes'] = 1
        self.tick()
        self.assertIn('✓ Arx Novena (1)', self.texts())
        self.embedded.in_foreground.return_value = False  # it is part of the game's picture, so it stays
        self.tick()
        self.assertIn('✓ Arx Novena (1)', self.texts())
        self.state['phase'] = 'traveling'
        self.tick()
        self.assertEqual(self.texts(), [])
        self.panel.tk.Toplevel.assert_not_called()

    def test_guard_closing_lasts_for_this_vote_only(self):
        self.tick()
        self.press(3)
        self.tick()
        self.tick()
        self.assertEqual(self.texts(), [])
        self.tick(active=False)
        self.tick()
        self.assertEqual(self.texts(), [])
        self.state['round'] = 3
        self.tick()
        self.assertIn('Katabatic (1)', self.texts())
        self.panel.tk.Toplevel.assert_not_called()

    def test_guard_the_window_opens_when_the_game_does_not_answer(self):
        self.panel.refresh_ballot(self.state, True)
        self.panel.tk.Toplevel.assert_not_called()
        self.now += self.board.WAIT + 1
        self.panel.refresh_ballot(self.state, True)
        self.panel.tk.Toplevel.assert_called_once()
        window = self.panel.ballot
        self.tick()  # the results screen came late: one vote, not two
        self.tick()
        window.destroy.assert_called_once()
        self.assertIsNone(self.panel.ballot)

    def test_guard_who_may_vote_is_unchanged(self):
        self.state.pop('team')
        self.tick()
        self.assertEqual(self.texts(), [])
        self.state[__import__('direct_client').PUBLIC_QUEUE_FIELD] = {'vote': True}
        self.tick()
        self.assertIn('Close', self.texts())
        self.embedded.streaming = True  # Stream Play lists the same choices itself
        self.tick()
        self.assertEqual(self.texts(), [])


class ResultTests(Case):
    """FIX(game-drawn-results) guards (#1179)."""

    def setUp(self):
        super().setUp()
        import desktop_launcher
        from community_transport import RESULT_STATS

        self.key = 0
        self.board.escape = lambda: self.key
        (self.root / 'panel-page.txt').write_bytes(b'play\n')
        app = self.app = desktop_launcher.Desktop.__new__(desktop_launcher.Desktop)
        app.embedded = SimpleNamespace(board=self.board, request=self.root / 'panel-page.txt')
        app.lobby = SimpleNamespace(map_label=lambda _: 'Katabatic')
        app.drawn_result, app.open_result_window = None, Mock()
        self.later = []
        app.schedule_ui = lambda delay, work: self.later.append(work)
        stats = dict.fromkeys(RESULT_STATS, 0) | dict(kills=4, flagHeldSeconds=65.9)
        self.result = {'matchId': '1' * 32, 'map': 'K', 'scores': {'blue': 3, 'red': 2}, 'players': [
            {'name': f'Player {n:02}', 'team': 'blue' if n < 8 else 'red', 'stats': stats} for n in range(14)]}

    def tick(self):
        work, self.later = self.later, []
        for item in work:
            item()
        self.frame()
        self.board.poll()

    def test_guard_every_line_is_drawn_in_the_game_page_by_page(self):
        self.app.show_match_result(self.result)
        self.tick()
        shown = self.texts()
        self.assertEqual(shown[0], 'Katabatic')
        self.assertIn('Phoenix 3 – 2 Diamond Sword', shown[1])  # the names of #1133, never Blue and Red
        self.assertIn('Phoenix', shown[2:])
        self.assertFalse({'Blue', 'Red'} & set(shown))
        self.assertIn('Page 1 of 2', shown[1])
        self.assertIn('1:05', shown)
        self.assertEqual(sum(text.startswith('Player ') for text in shown), 12)
        self.assertNotIn('Player 12', shown)
        self.press(2)
        self.tick()
        self.tick()
        shown = self.texts()
        self.assertIn('Player 13', shown)
        self.assertEqual(sum(text.startswith('Player ') for text in shown), 2)
        self.assertEqual(sum(event.startswith('BOARD_DRAWN') for event in self.events), 1)  # no rebuild to turn a page
        self.assertTrue(self.board.drawn())  # so the panel doesn't flash up between two pages
        self.press(3)
        self.tick()
        self.tick()
        self.assertEqual(self.texts(), [])
        self.app.open_result_window.assert_not_called()

    def test_guard_escape_closes_the_results_once_it_is_pressed_anew(self):
        self.key = 0x8001  # still held from something before
        self.app.show_match_result(self.result)
        self.tick()
        self.tick()
        self.key = 0x8000
        self.tick()
        self.assertIn('Katabatic', self.texts())
        self.key = 0
        self.tick()
        self.key = 1  # pressed and let go between two polls
        self.tick()
        self.tick()
        self.assertEqual(self.texts(), [])

    def test_guard_the_vote_comes_first_and_never_reads_escape(self):
        self.app.show_match_result(self.result)
        self.tick()
        self.board.escape = Mock(side_effect=AssertionError('the vote leaves Escape to the game'))
        self.board.show(('the vote', 1), 'Vote', '9 seconds left', [('Map', False, None)])
        self.tick()
        self.tick()
        self.assertEqual(self.texts(), ['Vote', '9 seconds left', 'Map'])
        self.board.escape = lambda: 0
        self.board.close()
        self.tick()
        self.tick()
        self.assertIn('Katabatic', self.texts())

    def test_guard_the_window_opens_only_when_the_game_never_drew_them(self):
        self.app.show_match_result(self.result)
        self.now += self.board.WAIT + 1
        self.later.pop()()
        self.app.open_result_window.assert_called_once_with(self.result)
        self.assertEqual(self.later, [])
        self.app.open_result_window.reset_mock()
        self.app.show_match_result(self.result)
        self.tick()
        self.now += self.board.LOST + 1
        self.later.pop()()
        self.app.open_result_window.assert_not_called()  # a busy game: no second window to wait for it
        self.assertIsNone(self.board.key)

    def test_guard_another_page_or_a_match_closes_them(self):
        self.app.show_match_result(self.result)
        self.tick()
        self.app.embedded.request.write_bytes(b'armor\n')
        self.tick()
        self.tick()
        self.assertEqual(self.texts(), [])
        self.app.embedded.request.write_bytes(b'match\n')
        self.app.show_match_result(self.result)
        self.app.open_result_window.assert_called_once_with(self.result)

    def test_guard_the_roster_page_of_a_match_draws_them_too(self):
        self.app.embedded.request.write_bytes(b'roster\n')
        self.app.show_match_result(self.result)
        self.tick()
        self.assertIn('Katabatic', self.texts())
        self.app.embedded.request.write_bytes(b'match\n')  # the pause menu closed
        self.tick()
        self.tick()
        self.assertEqual(self.texts(), [])
        self.app.open_result_window.assert_not_called()

    def test_guard_the_classic_starter_keeps_its_window(self):
        self.app.embedded = False
        self.app.show_match_result(self.result)
        self.app.open_result_window.assert_called_once_with(self.result)

    def test_a_match_without_lines_shows_its_score(self):
        self.app.show_match_result(dict(self.result, players=[]))
        self.tick()
        self.assertEqual(len(self.texts()), 3)

    def test_a_table_that_does_not_add_up_is_not_drawn(self):
        self.app.show_match_result(self.result)
        good = self.board.state.read_bytes()
        for bad in (good.replace(b'R|b|', b'R|x|'), good.replace(b'1:05\n', b'1:05\tmore\n', 1), good.replace(b'H|165', b'H|000')):
            self.assertNotEqual(bad, good)
            self.board.state.write_bytes(bad)
            self.assertFalse(self.frame())


class GameSideTests(Case):
    # FIX(game-drawn-board) guard: nothing is read in a match before its results, and nothing after them.
    def test_guard_a_match_polls_only_from_results_to_the_end_of_them(self):
        body = MENU[MENU.index('    match.pause_menu = '):MENU.index('    env.ExecuteInGameThread = function')]
        start = self.lua.execute('''
            local env, match, polls, timers, closed, boardOpen = {}, {}, 0, {}, 0, false
            local function valid(w) return w ~= nil end
            local expected = 'tree'
            local gameBoard = {poll=function(tree) assert(tree() == expected); polls = polls + 1 end,
                               close=function() closed = closed + 1 end}
            local function owned(callback, kind) assert(kind == 'timer') return callback end
            local function ExecuteInGameThreadWithDelay(delay, callback)
                assert(delay >= 100) timers[#timers+1] = callback
            end
            ''' + body + '''
            return {open=env.PostMatchBoard, polls=function() return polls end, closed=function() return closed end,
                    timers=function() return #timers end,
                    pause=function(widget) match.pauseMenu = widget; match.pauseName = 'Pause'
                                           expected = widget and 'pause tree' or 'tree' end, run=function() table.remove(timers, 1)() end}
        ''')
        self.assertEqual((start.polls(), start.timers()), (0, 0))
        result, alive = self.lua.table_from({'WidgetTree': 'tree'}), [True]
        start.open(result, lambda: alive[0])
        start.open(result, lambda: alive[0])
        self.assertEqual((start.polls(), start.timers()), (1, 1))
        start.run()
        self.assertEqual((start.polls(), start.timers()), (2, 1))
        # The pause menu covers the results screen: the board is drawn there, and here again after it.
        start.pause(self.lua.eval("{WidgetTree='pause tree', GetFullName=function() return 'Pause' end}"))
        start.run()
        start.pause(None)
        start.run()
        alive[0] = False
        start.run()
        self.assertEqual((start.polls(), start.timers(), start.closed()), (4, 0, 1))

    # FIX(game-drawn-results) guard (#1179).
    def test_guard_play_reads_no_board_unless_the_pause_menu_is_open(self):
        refresh = MENU[MENU.index('local boardOpen, boardWait'):MENU.index('local function load_menu_class')]
        pause = MENU[MENU.index('local function pause_board(match)'):MENU.index('-- The fixed, non-interactive label')]
        run = self.lua.execute('''
            local polls, closed, shown, open, menu, STARTER_PANELS, pendingPage = 0, 0, nil, false, {}, 'x', nil
            local tree, match = nil, {}
            local gameBoard = {poll=function(get) polls = polls + 1; tree = get() return open end,
                               close=function() closed = closed + 1 end}
            local function publish_panel_page() end
            local function pause_roster() return shown ~= nil, shown end
            match.pause_menu = function() return match.pauseMenu end
            ''' + refresh + pause + '''
            for _ = 1, 200 do update_pause_page({}, match) end
            assert(polls == 0 and closed == 0, 'play looked for a board')
            shown, open = {WidgetTree='pause tree', GetFullName=function() return 'Pause' end}, true
            for _ = 1, 20 do update_pause_page({}, match) end
            assert(polls >= 17 and tree == 'pause tree' and match.pausePage == 'roster')
            shown, polls = nil, 0
            for _ = 1, 20 do update_pause_page({}, match) end
            assert(polls == 0 and closed == 1, 'the board stayed after the pause menu')
            shown, match.boardResult = {WidgetTree='t', GetFullName=function() return 'Pause' end}, {}
            for _ = 1, 20 do update_pause_page({}, match) end
            return polls
        ''')
        self.assertEqual(run, 0)  # after the match only the results screen's chain polls

    def test_guard_the_results_widget_is_checked_before_every_use(self):
        block = CLIENT[CLIENT.index(' local boardFor\n'):CLIENT.index(' local function on_escape()')]
        run = self.lua.execute('''
            local world, result, other, owned = {IsValid=function() return true end}, widget('Result'), widget('Result'), true
            local phase, active, alive, opened, polls = true, nil, nil, 0, 0
            for address, w in ipairs({result, other}) do function w:GetAddress() return address end end
            local returning = false
            local function results_world() return phase and world or nil end
            local function owns_widget(w, where) return where == world and owned end
            local function active_result() polls = polls + 1 return active end
            local function ExecuteInGameThreadWithDelay() end
            local function scope() end
            local observe_post_match_result
            function PostMatchBoard(w, check) opened = opened + 1; alive = check end
            ''' + block + '''
            observe_post_match_result()
            assert(opened == 0, 'no board before the results screen')
            active = result
            observe_post_match_result() observe_post_match_result()
            assert(opened == 1 and polls == 2 and alive())
            owned = false; assert(not alive()); owned = true
            observe_post_match_result(); assert(opened == 2 and alive())
            phase = false; assert(not alive()); phase = true
            observe_post_match_result(); assert(opened == 3)
            result.name = 'another object in the same slot'; assert(not alive())
            result.dead = true; active = other
            observe_post_match_result(); assert(opened == 4 and alive())
            PostMatchBoard = nil
            polls = 0
            observe_post_match_result()
            return polls
        ''')
        self.assertEqual(run, 0)  # the Classic Starter's match does no extra search
        self.assertIn('POST_MATCH_SCOREBOARD_VISIBLE', self.events)

    def test_guard_home_looks_rarely_until_a_board_is_open(self):
        block = MENU[MENU.index('local boardOpen, boardWait'):MENU.index('local function load_menu_class')]
        reads = self.lua.execute('''
            local polls, open, menu = 0, false, {}
            local gameBoard = {poll=function() polls = polls + 1 return open end}
            ''' + block + '''
            for _ = 1, 40 do refresh_board() end
            local idle = polls
            open, polls = true, 0
            for _ = 1, 43 do refresh_board() end
            return {idle=idle, open=polls}
        ''')
        self.assertEqual(reads.idle, 10)
        self.assertGreaterEqual(reads.open, 40)

    def test_guard_the_menu_forgets_the_board_with_its_world(self):
        tick = MENU[MENU.index('local function tick()'):]
        change = tick[tick.index('if key ~= worldKey then'):tick.index('report("WORLD|"')]
        self.assertIn('gameBoard.forget()', change)
        # Home's look comes after both ways out of the tick: a requested or running match, and a network world.
        for way_out in ('if retailMatch then return end', 'if not standalone then'):
            self.assertLess(tick.index(way_out), tick.index('pcall(refresh_board'))
        self.assertEqual(MENU.count('pcall(refresh_board'), 2)

    def test_the_board_ships_and_is_handed_to_the_menu(self):
        sys.path.insert(0, str(ROOT / 'tools'))
        self.addCleanup(sys.path.remove, str(ROOT / 'tools'))
        import build_client_release
        self.assertIn('lua/phoenix_retail_board.lua', build_client_release.RETAIL_MENU_SOURCE)
        self.assertIn("'BOARD':", (ROOT / 'phoenix_retail_start.py').read_text(encoding='utf-8'))
        for name in ('RegisterKeyBind', 'LoopAsync', 'ExecuteAsync', 'ExecuteWithDelay', 'IsInputKeyDown'):
            self.assertNotIn(name, BOARD)


if __name__ == '__main__':
    unittest.main()
