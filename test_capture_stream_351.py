"""Retail lobby capture. Run the actual Lua view and the Starter poll against one private folder."""
import hidden_windows  # noqa: F401
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from lupa.lua54 import LuaRuntime
import phoenix_menu_panels as panels


def renderer(folder):
    source = (Path(__file__).parent / 'lua/phoenix_retail_menu.lua').read_text(encoding='utf8')
    view = source[source.index('local pendingPage'):source.index('local function load_menu_class')]
    return LuaRuntime().execute("""
        local STARTER_PANELS, activePage = ..., nil
        local function report() end
        local function style_navigation() end
        local function valid(o) return type(o) == "table" end
        local function string_value(value) return tostring(value) end
        local function StaticFindObject(name) return {kind=name} end
        local function FText(text) return text end
        local function noop() end
        local function widget(class)
            local w = {class=class, checked=false}
            function w:AddChildToCanvas(child)
                local slot = {SetOffsets=noop, SetZOrder=noop}
                function slot:SetAnchors(a) child.layout=a end
                return slot
            end
            function w:SetVisibility(v) self.visibility=v end
            function w:SetText(value) self.text=value end
            function w:GetText() return self.text end
            function w:IsChecked() return self.checked end
            function w:SetIsChecked(v) self.checked=v end
            function w:SetIsPassword(v) self.masked=v end
            function w:SetKeyboardFocus() self.focused=true end
            function w:SetHintText(t) self.hint=t end
            w.SetBrushColor, w.SetColorAndOpacity, w.SetRenderOpacity = noop, noop, noop
            w.IsHovered, w.HasKeyboardFocus = noop, noop
            w.SetHorizontalAlignment, w.SetVerticalAlignment, w.AddChild = noop, noop, noop
            return w
        end
        local menu = {WidgetTree={RootWidget=widget()}, LineupLabels=widget()}
        local function StaticConstructObject(class) return widget(class.kind) end
    """ + view + """
        local function frame(now, active)
            os.time=function() return now end
            refresh_stream(active)
        end
        local function click(text)
            for _, b in ipairs(streamView.buttons) do
                if b.label == text and b.hit.visibility == 0 then b.hit.checked=true; return true end
            end
            if streamView.switch.label == text and streamView.switch.hit.visibility == 0 then
                streamView.switch.hit.checked=true; return true
            end
            return false
        end
        select_page("home")
        return {frame=frame, click=click, page=select_page, view=function() return streamView end,
                visible=function() return activePage end, read=read_stream}
    """, folder.as_posix())


class StreamPlaybackTests(unittest.TestCase):
    # FIX(lobby-unassigned-when-used) guard (#1086): an unlisted row makes the game refuse every row.
    def test_guard_the_menu_accepts_the_team_line_with_and_without_waiting(self):
        for line, accepted in (('Phoenix 12 / Diamond Sword 12', True), ('Phoenix 1 / Diamond Sword 0 / Waiting 1', True),
                               ('Phoenix 1 / Diamond Sword', False)):
            rows = ['S|Setup - Leader', 'S|' + line, 'A|Join Phoenix', 'A|Start match', 'A|Exit lobby']
            (self.root / 'stream-v1.txt').write_bytes(('105|' + 'a' * 24 + '\n' + '\n'.join(rows) + '\n').encode())
            self.assertEqual(self.render.read(100) is not None, accepted, line)

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.render = renderer(self.root)
        self.request = self.root / 'panel-page.txt'
        self.stream = panels.StreamPlay(self.request)
        self.ui = SimpleNamespace(lobby=SimpleNamespace(public_only=False), public_panel=None,
                                  room=None, closing=False, set_play_entry_mode=Mock(),
                                  show_panel=Mock(), show_fullscreen_scene=Mock())
        self.join = Mock()
        self.controls = self.enterContext(patch.object(panels, 'capture_private', return_value=[
            ('Mode - CTF', None), ('Lock after start - Off', Mock()), ('Create lobby', Mock()),
            ('Join by code', self.join)]))
        self.render.frame(100, True)
        self.assertTrue(self.render.click('Stream Play'))
        self.render.frame(100, True)
        self.assertEqual(panels.requested_page(self.request), 'stream')

    def show(self, now=100):
        self.stream.poll(self.ui, now)
        self.render.frame(now, True)

    def press(self, text):
        self.assertTrue(self.render.click(text), text)
        self.render.frame(100, True)

    def test_masked_entry_is_consumed_once_and_cleared(self):
        self.show()
        self.press('Join by code')
        view = self.render.view()
        self.assertTrue(view.code.masked and view.code.focused)
        self.assertGreater(view.code.layout.Minimum.Y, view.buttons[8].hit.layout.Maximum.Y)
        view.code.SetText(view.code, 'ABC2345')
        self.press('Join by code')
        self.assertFalse(self.stream.click.exists())
        view.code.SetText(view.code, 'ABC234')
        self.press('Join by code')
        self.assertEqual(view.code.text, '')
        self.assertEqual(view.code.visibility, 1)
        packet = self.stream.click.read_bytes()
        self.show()
        self.join.assert_called_once_with('ABC234')
        self.assertFalse(self.stream.click.exists())
        self.assertNotIn('ABC234', self.stream.state.read_text(encoding='ascii'))
        self.stream.click.write_bytes(packet)
        self.show()
        self.assertEqual(self.join.call_count, 1)
        self.press('Back home')
        self.assertEqual(panels.requested_page(self.request), 'home')

    def test_expired_malformed_and_unrecognized_rows_are_not_rendered(self):
        self.show()
        original = self.stream.state.read_bytes()
        self.assertTrue(self.render.read(100))
        for value in (original.replace(b'Mode - CTF', b'Hidden message'),
                      original.replace(b'Join by code', b'Mode - Arena'),
                      original.replace(b'107|', b'108|'), original[:-1],
                      original + b'\n', original + b'S|Ready\n' * 20, b'\xff' * 900):
            self.stream.state.write_bytes(value)
            self.render.frame(100, True)
            self.assertFalse(self.render.click('Create lobby'))
        self.stream.state.write_bytes(original)
        self.render.frame(107, True)
        self.assertFalse(self.render.click('Create lobby'))
        self.assertEqual(self.render.view().hint.label, 'Connecting to Starter')

    def test_identity_change_focus_loss_and_expiration_retire_actions(self):
        for action in ('identity', 'expired', 'background'):
            with self.subTest(action=action):
                self.show()
                self.assertTrue(self.render.click('Create lobby'))
                self.render.frame(100, action != 'background')
                if action == 'identity':
                    self.ui.room = {'code': 'ABC234', 'match': {'id': 'private'}}
                self.stream.poll(self.ui, 108 if action == 'expired' else 100)
                self.controls.return_value[2][1].assert_not_called()
                self.ui.room = None
                self.stream.suspend()

    def test_paged_lists_use_the_current_choice_only(self):
        self.ui.live_targets = {}
        rows = lambda desktop, page: [('Next matches', None)] if not page else [('Previous matches', None)]
        with patch.object(panels, 'capture_matches', side_effect=rows):
            self.show()
            self.press('Lobbies')
            self.show()
            self.ui.show_panel.assert_called_with('live')
            self.press('Next matches')
            self.show()
            self.assertEqual(self.stream.offset, 1)
            self.press('Previous matches')
            self.show()
            self.assertEqual(self.stream.offset, 0)
            self.press('Servers')
            self.show()
            self.ui.show_fullscreen_scene.assert_called_once()
            self.assertEqual(self.render.view().buttons[5].label, 'Server selection unavailable')

    def test_panel_stays_hidden_through_join_and_return(self):
        panel = panels.PanelWindow.__new__(panels.PanelWindow)
        panel.request, panel.status_file, panel.stopped = self.request, self.root / 'status', Mock()
        panel.hwnd, panel.page, panel.game_pid = 1, 'home', 42
        panel.user, panel.position, panel.hide_surface = Mock(), Mock(), Mock()
        panel.stopped.is_set.return_value = False
        panel.refresh_owner = panel.in_foreground = Mock(return_value=True)
        panel.retail_session = SimpleNamespace(travelling=False)
        self.ui.schedule_ui, self.ui.build_fullscreen_status = Mock(), Mock()
        navigate = Mock()
        with patch.object(panels.time, 'time', return_value=100):
            panel.start(self.ui, navigate, 2)
            tick = self.ui.schedule_ui.call_args.args[1]
            self.render.frame(100, True)
            self.press('Create lobby')
            tick()
            self.controls.return_value[2][1].assert_called_once()
            self.assertTrue(panel.streaming)
            panel.retail_session.travelling = True
            self.render.page('match')
            tick()
            self.assertFalse(panel.streaming)
            self.assertFalse(self.stream.state.exists())
            panel.retail_session.travelling = False
            self.render.page('stream')
            tick()
            self.assertTrue(self.stream.state.exists())
            self.assertEqual(panel.hide_surface.call_count, 4)
            panel.position.assert_not_called()
            navigate.assert_not_called()
            self.render.page('play')
            tick()
            panel.position.assert_called_once_with(self.ui, 2, 'play')
            self.assertFalse(self.stream.state.exists())
