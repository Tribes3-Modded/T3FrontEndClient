"""Shared read-only lobby caption. No game, network or recording device required."""
import hidden_windows  # noqa: F401  Hide any Tk windows before loading the launcher.
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from lupa.lua54 import LuaRuntime
import phoenix_menu_panels as panels


class LobbyCaptionTests(unittest.TestCase):
    def test_private_room_fields_never_cross_the_boundary(self):
        room = dict(phase="setup", players=["PRIVATE"], code="SECRET", endpoint="hidden")
        desktop = SimpleNamespace(room=room)
        panel = SimpleNamespace(request=Path("example/panel-page.txt"))
        with patch.object(panels, "atomic_bytes") as write:
            write.side_effect = [OSError(), None, None, None]
            for now in [99, 100, 102, 103]:
                panels.publish_lobby_caption(panel, desktop, "home", now)
            panels.publish_lobby_caption(panel, desktop, "match", 104)
            self.assertEqual([c.args[1] for c in write.call_args_list],
                             [b"106|Lobby  /  1 player", b"107|Lobby  /  1 player", b"110|Lobby  /  1 player", b""])
            self.assertTrue(all(c.args[0].name == "lobby-view-v1.txt" for c in write.call_args_list))
        for phase in ["PRIVATE", [], None]:
            self.assertEqual(panels.lobby_caption(dict(room, phase=phase)), "")

    def test_retail_caption_expires_and_rejects_injected_text(self):
        source = Path("lua/phoenix_retail_menu.lua").read_text(encoding="utf8")
        code = source[source.index("-- FIX(lobby-view-summary)"):source.index("local function load_menu_class")]
        run = LuaRuntime().execute("""
            local STARTER_PANELS, count, shown = "dir", 0, ""
            local function valid(o) return o ~= nil end
            local function FText(s) return s end
            local function StaticFindObject() return {} end
            local function noop() end
            local slot = {SetAnchors=noop, SetAlignment=noop, SetAutoSize=noop, SetPosition=noop}
            local menu = {WidgetTree={RootWidget={AddChildToCanvas=function() return slot end}}}
            local function StaticConstructObject()
              count = count + 1
              return {SetVisibility=noop, SetShadowColorAndOpacity=noop, SetShadowOffset=noop,
                      SetText=function(_, text) shown=text end}
            end
        """ + code + """
            return function(now, raw)
              os.time=function() return now end
              io.open=function() return {read=function(_,n) return raw:sub(1,n) end, close=noop} end
              refresh_caption()
              return shown .. "#" .. count
            end
        """)
        self.assertEqual(run(1, "8|Lobby  /  1 player"), "Lobby  /  1 player#1")
        self.assertEqual(run(2, "9|Ready  /  2 players"), "Ready  /  2 players#1")
        for i, bad in enumerate(["9|SECRET 123", "9|Ready  /  0 players", "9|Lobby  /  1 players",
                                 "60|Lobby  /  1 player", "7|Ready  /  2 players", "9|" + "a"*80], 3):
            self.assertEqual(run(i, bad), "#1")

    def test_preview_uses_only_the_versioned_caption(self):
        code = Path("experimental/unreal-lobby/Source/TribesRecovered/Private/RecoveredFrontEndWidget.cpp").read_text(encoding="utf8")
        for guard in ["PhoenixLobbyView=", "lobby-view-v1.txt", "Until <= Now + 7", "N <= 999",
                      "Size <= 64", "LobbyCaption->SetVisibility(ESlateVisibility::HitTestInvisible)"]:
            self.assertIn(guard, code)
