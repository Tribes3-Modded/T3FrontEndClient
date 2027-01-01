"""#981: escape route, current roster and the in-match vote transport."""
import hidden_windows
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import Mock

from lupa.lua54 import LuaRuntime
from phoenix_menu_panels import PanelWindow

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'experimental/direct-hosting/src'))
from direct_client import DirectClient, PublicCTFPanel


class ModeVoteTests(unittest.TestCase):
    def setUp(self):
        panel = self.panel = PublicCTFPanel.__new__(PublicCTFPanel)
        panel.state = dict(id='server', round=3, team='red', phase='playing',
                           modeVote=dict(id='offer', options=[dict(id='Wall:ctf', label='Wall (CTF)')]))
        game = SimpleNamespace(role='public', public_round=('server', 3))
        panel.desktop = SimpleNamespace(game=game, room=None, lobby_start=None, watch_id=None,
                                        closing=False, game_status='playing')
        panel.pending = set()
        panel.lobby = DirectClient.__new__(DirectClient)
        panel.lobby._request = Mock(return_value={'public': panel.state})
        panel.submit = lambda kind, work: work()

    def test_proposal_and_answers_use_the_live_route_only(self):
        p = self.panel
        key, message, buttons = p.mode_controls()
        self.assertIn('30s', message)
        self.assertEqual(buttons, (('Wall:ctf', 'Propose Wall (CTF)'),))
        p.send_mode_vote(key, buttons[0][0])
        request = p.lobby._request
        request.assert_called_once_with('public-mode-vote', dict(matchId='server', round=3, proposal='offer',
                                                               choice='Wall:ctf'), use_lobby_token=False)
        request.reset_mock()
        p.state['modeVote'] = dict(id='poll', label='Wall (CTF)', yes=1, no=0, needed=2, seconds=17)
        answer, text, buttons = p.mode_controls()
        self.assertIn('17s', text)
        self.assertEqual(buttons, (('yes', 'Yes'), ('no', 'No')))
        p.send_mode_vote(key, 'Wall:ctf')
        p.send_mode_vote(answer, 'maybe')
        request.assert_not_called()
        p.send_mode_vote(answer, 'no')
        request.assert_called_once_with('public-mode-vote', dict(matchId='server', round=3, proposal='poll',
                                                               choice='no'), use_lobby_token=False)
        p.state['modeVote'].update(answer='no')
        p.send_mode_vote(answer, 'yes')
        p.state['modeVote'].update(passed=True)
        self.assertIn('Vote passed', p.mode_controls()[1])
        self.assertEqual(request.call_count, 1)

    def test_old_host_offers_and_stale_rounds_never_send(self):
        p = self.panel
        key = p.mode_controls()[0]
        for changed in (dict(modeVote=None), dict(phase='voting'), dict(id='other'), dict(round=4),
                        dict(team=None), dict(queue={'state': 'offered'})):
            original = p.state
            p.state = dict(original, **changed)
            p.send_mode_vote(key, 'Wall:ctf')
            p.state = original
        p.pending.add('mode')
        p.send_mode_vote(key, 'Wall:ctf')
        p.pending.clear()
        p.desktop.game.role = 'spectator'
        p.send_mode_vote(key, 'Wall:ctf')
        p.lobby._request.assert_not_called()

    def test_panel_only_while_seated_and_in_foreground(self):
        panels = PanelWindow.__new__(PanelWindow)
        panels.retail_session, panels.user, panels.position = object(), Mock(), Mock()
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        panels.request = folder / 'panel-page.txt'
        panels.status_file = folder / 'status'
        panels.page, panels.stopped = 'match', Mock()
        panels.stopped.is_set.return_value = False
        panels.request.write_bytes(b'roster\n')
        panels.game_pid = 2
        panels.hwnd = 3
        panels.refresh_owner, panels.in_foreground = Mock(return_value=True), Mock(return_value=True)
        panels.hide_surface = Mock()
        desktop, navigate = Mock(public_panel=self.panel), Mock()
        panels.start(desktop, navigate, 1)
        tick = desktop.schedule_ui.call_args.args[1]
        navigate.assert_called_once_with(desktop, 'public')
        panels.position.assert_called_once_with(desktop, 1, 'roster')
        panels.in_foreground.return_value = False
        tick()
        panels.in_foreground.return_value = True
        self.panel.state['team'] = None
        tick()
        self.panel.state['team'] = 'red'
        panels.request.write_bytes(b'match\n')
        tick()
        self.assertEqual(panels.hide_surface.call_count, 3)
        self.assertEqual(panels.position.call_count, 1)

    # FIX(switch-team-in-match) guard (#1184).
    def test_guard_the_pause_menu_of_a_lobby_match_shows_the_team_switch(self):
        panels = PanelWindow.__new__(PanelWindow)
        panels.retail_session, panels.user, panels.position = object(), Mock(), Mock()
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        panels.request, panels.status_file = folder / 'panel-page.txt', folder / 'status'
        panels.page, panels.stopped = 'match', Mock()
        panels.stopped.is_set.return_value = False
        panels.request.write_bytes(b'roster\n')
        panels.game_pid, panels.hwnd = 2, 3
        panels.refresh_owner, panels.in_foreground = Mock(return_value=True), Mock(return_value=True)
        panels.hide_surface = Mock()
        desktop, navigate = Mock(public_panel=None), Mock()
        desktop.offers_team_switch.return_value = True
        panels.start(desktop, navigate, 1)
        tick = desktop.schedule_ui.call_args.args[1]
        tick()
        desktop.show_team_switch.assert_called_once_with()
        navigate.assert_not_called()
        panels.position.assert_called_with(desktop, 1, 'team')
        panels.hide_surface.assert_not_called()
        desktop.offers_team_switch.return_value = False
        tick()
        panels.hide_surface.assert_called_once_with()
        desktop.offers_team_switch.return_value = True
        tick()
        self.assertEqual(desktop.show_team_switch.call_count, 2)
        # A public match keeps its own roster page.
        desktop.public_panel, panels.page = self.panel, 'match'
        tick()
        navigate.assert_called_once_with(desktop, 'public')
        panels.request.write_bytes(b'match\n')
        tick()
        self.assertEqual(panels.hide_surface.call_count, 2)

    def test_in_match_hint_is_timed_and_belongs_to_one_local_round(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        nonce = 'a' * 32
        session = SimpleNamespace(exchange=root, travelling=True, artifacts=root / nonce)
        panel = self.panel
        panel.desktop.embedded = SimpleNamespace(retail_session=session)
        source = (ROOT / 'lua/phoenix_retail_menu.lua').read_text(encoding='utf-8')
        lua = LuaRuntime()
        start = source.index('local function hint_label')
        end = source.index('local function check_retail_match', start)
        lua.execute("""
            local pc, overlay, canvas, child, world, label, slot = {}, {}, {}, {}, {}, {}, {}
            local match={id=string.rep('a',32)}
            local function menu_step() end  -- the callback record; not part of this test
            local function valid(o)return o~=nil end
            local function read()return wire end
            local os={time=function()return now end}
            function StaticFindObject()return canvas end
            function FindAllOf()return {overlay}end
            function StaticConstructObject()return label end
            function FText(t)return t end
            function label:GetFullName()return 'TextBlock /Engine/Transient.Overlay.TextBlock_0' end
            function overlay:GetWorld()return world end
            function overlay:GetFullName()return '/Engine/Transient.Overlay' end
            function overlay:GetOwningPlayer()return foreign and world or pc end
            overlay.Players=child
            function pc:GetAddress()return self end
            function pc:GetWorld()return world end
            world.GetAddress=pc.GetAddress
            canvas.GetAddress=pc.GetAddress
            function canvas:IsA(c)return self==c end
            function canvas:AddChildToCanvas(o)assert(o==label);return slot end
            function child:GetParent()return canvas end
            label.GetParent=child.GetParent
            function label:SetText(t)visible=t end
            function label:SetVisibility(n)assert(n==4)end
            function label:RemoveFromParent()visible=nil end
            local noop=function()end
            label.SetShadowColorAndOpacity, label.SetShadowOffset=noop,noop
            slot.SetAnchors,slot.SetAlignment,slot.SetAutoSize,slot.SetPosition=noop,noop,noop,noop
        """ + source[start:end] + """
            function tick(data, clock, other)
                wire, now, foreign=data, clock, other
                mode_hint(pc,match)
                return visible
            end
        """)
        from unittest.mock import patch
        with patch('direct_client.time.time', return_value=100):
            panel.publish_vote_hint()
            file = root / 'mode-hint.txt'
            self.assertEqual(file.read_bytes(), f'{nonce}|ready|106\n'.encode())
            panel.state['modeVote'] = dict(id='poll', label='Name', seconds=28, answer=None)
            panel.publish_vote_hint()
            wire = file.read_text(encoding='ascii')
            tick = lua.globals().tick
            self.assertIn('Press Esc', tick(wire, 100, False))
            self.assertIsNone(tick(wire, 101, True))
            self.assertIsNone(tick(wire.replace(nonce, 'b' * 32), 102, False))
            self.assertIn('Press Esc', tick(wire, 127, False))
            self.assertIsNone(tick(wire, 128, False))
            panel.state['modeVote']['answer'] = 'no'
            panel.publish_vote_hint()
            self.assertEqual(file.read_bytes(), f'{nonce}|clear|100\n'.encode())

    def test_only_local_pause_requests_the_roster(self):
        source = (ROOT / 'lua/phoenix_retail_menu.lua').read_text(encoding='utf-8')
        lua = LuaRuntime()
        start = source.index('local function open_pause_roster')
        end = source.index('local function check_retail_match', start)
        lua.execute("""
            local STARTER_PANELS, pendingPage = true, nil
            local pages = {}
            local function publish_panel_page() table.insert(pages, pendingPage) end
            local function menu_step() end  -- the callback record; not part of this test
            local pc, menu, world = {bShowMouseCursor=true}, {}, {}
            local owner, current = pc, world
            local function valid(obj) return obj ~= nil end
            function pc:GetAddress()return self end
            function world:GetAddress()return self end
            function pc:GetWorld()return world end
            function menu:GetOwningPlayer()return owner end
            function menu:GetWorld()return current end
            function menu:GetClass()return self end
            function menu:GetFullName()
                return "WidgetBlueprintGeneratedClass /Game/UI/RallyHereUpdates/Shared/Scenes/UI_Scene_Menu_RH_v2.UI_Scene_Menu_RH_v2_C"
            end
            function menu:IsVisible()return true end
            function menu:IsTopViewRoute()return true end
            function FindAllOf()return {menu} end
        """ + source[start:end] + """
            local match={}
            local function check() update_pause_page(pc, match) end
            check();check();pc.bShowMouseCursor=false;check();pc.bShowMouseCursor=true
            owner=world;check();owner=pc;current=pc;check();current=world;check()
            function menu:IsTopViewRoute()error('travel')end
            check()
            assert(table.concat(pages, ',')=='roster,match,roster,match')
        """)
