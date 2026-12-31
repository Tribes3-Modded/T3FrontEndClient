"""The optional player view effect uses post-process pixels only."""
import hidden_windows  # noqa: F401  Hide any Tk windows before loading the launcher.
from pathlib import Path
import math
import re
import unittest

from lupa.lua54 import LuaRuntime
from phoenix_retail_start import _roll_template


ROOT = Path(__file__).resolve().parent
CLIENT = (ROOT / 'lua/client.lua').read_text(encoding='utf8')
FILES = ('PhoenixMenu/M_PhoenixRoll.uasset', 'PhoenixMenu/M_PhoenixRoll.uexp')
BLOCK = CLIENT[CLIENT.index('-- FIX(player-camera-roll)'):CLIENT.index('-- Restore the ski pose')]
OBJECTS = CLIENT[CLIENT.index('local function same_object('):CLIENT.index('local function reconcile_score_bar(')]
FAKES = """
local SPECTATOR_ROLE='player'
joined=true; stopped=false; reports={}; now=0; keys={}; loads=0
function valid(o) return o and not o.dead end
function report(s) table.insert(reports,s) end
function FName(s) return s end
function ExecuteInGameThreadWithDelay(_,fn) nextPoll=fn;return 1 end
function tick() local f=nextPoll;nextPoll=nil;now=now+.05;f() end
function obj(name)
 local o={name=name}
 function o:GetFullName() return self.name end
 function o:GetAddress() return self end
 function o:GetWorld() return world end
 return o
end
function load_community_asset(path) loads=loads+1;if not missing then return obj('Material '..path) end end
library=obj('library')
function library:CreateDynamicMaterialInstance(eye,parent)
 mid=obj('dynamic')
 function mid:SetScalarParameterValue(k,v) assert(k=='PhoenixRollDegrees');self.degrees=v end
 function mid:K2_GetScalarParameterValue(k) return self.degrees end
 return mid
end
function library:GetTimeSeconds(w) assert(w==world);return now end
function StaticFindObject(path) return library end
world=obj('world');pc=obj('controller');pawn=obj('pawn');ps=obj('state');lens=obj('eye')
ps.r_bDead=false;pc.PlayerState=ps;pc.Pawn=pawn;pawn.Controller=pc;pawn.PlayerState=ps
pc.bShowMouseCursor=false;pawn.bInitialized=true;pawn.FirstPersonCameraComponent=lens
function pc:IsLocalPlayerController() return true end
function pc:HasAuthority() return false end
function pc:IsThirdPerson() return false end
function pc:GetViewTarget() return pawn end
function pc:IsInputKeyDown(k) return keys[k.KeyName] end
function pawn:IsAlive() return true end
function pawn:GetAttachParentActor() end
function lens:GetOwner() return pawn end
lens.PostProcessBlendWeight=1
items={GetArrayNum=function(t)return #t end,Empty=function(t)t[1]=nil end}
lens.PostProcessSettings={WeightedBlendables=setmetatable({},{
 __index=function(_,k)assert(k=='Array');return items end,
 __newindex=function(_,k,v)assert(k=='Array' and #items==0);items[1]=v[1] end
})}
function hold() keys={LeftControl=true,LeftShift=true,Right=true} end
"""


class PlayerRollTests(unittest.TestCase):
    def play(self, body):
        lua = LuaRuntime()
        lua.execute(FAKES + OBJECTS + _roll_template(BLOCK, FILES) + body)

    def test_off_without_pack_or_chord(self):
        for files in ((), FILES[:1], FILES[1:]):
            self.assertEqual(_roll_template(CLIENT, files), CLIENT)
        LuaRuntime().compile(re.sub(r'@@[A-Z0-9_]+@@', 'nil', _roll_template(CLIENT, FILES)))
        self.play("""
          playerRoll(pc,world);keys.Right=true;tick();keys.LeftControl=true;tick()
          assert(loads==0 and #items==0)
          missing=true;hold();tick();assert(#items==0 and #reports==1 and not nextPoll)
        """)
        self.play("items[1]={};hold();playerRoll(pc,world);assert(loads==0 and #items==1)")

    def test_chord_and_reset(self):
        self.play("""
          hold();playerRoll(pc,world);tick();tick()
          assert(items[1].Object==mid and mid.degrees==9)
          keys.Right=false;keys.Left=true;tick();assert(mid.degrees==4.5)
          pc.bShowMouseCursor=true;tick();assert(mid.degrees==4.5)
          pc.bShowMouseCursor=false;keys.Down=true;tick()
          assert(mid.degrees==0 and #items==0 and not nextPoll and #reports==0)
        """)

    def test_change_or_shutdown(self):
        for change in ('pc.Pawn=obj("new")', 'pawn.name="new"', 'ps.r_bDead=true', 'stopped=true',
                       'pc.PlayerState=nil', 'pawn.Controller=nil', 'pawn.FirstPersonCameraComponent=nil',
                       'function pc:GetViewTarget()return obj("foreign")end', 'playerRoll(nil)'):
            with self.subTest(change=change):
                self.play('hold();playerRoll(pc,world);tick();assert(mid.degrees==4.5);' + change +
                          ';tick();assert(#items==0 and mid.degrees==0 and not nextPoll and #reports==0)')
        self.play("""
          hold();playerRoll(pc,world);tick();local other=obj('other')
          items[1]={Object=other};tick();assert(items[1].Object==other and mid.degrees==0)
        """)

    def test_center_and_aspect(self):
        source = (ROOT / 'tools/phoenix_menu_authoring/Source/PhoenixWidgetTools/'
                  'PhoenixMenuBuildCommandlet.cpp').read_text()
        self.assertIn('float2 p = (GetViewportUV(Parameters) - 0.5) * size;', source)
        self.assertIn('float2 uv = 0.5 + float2(c*p.x-s*p.y, s*p.x+c*p.y) / size;', source)
        self.assertIn('BL_AfterTonemapping', source)
        for width, height in ((800, 600), (1920, 1080), (3440, 1440), (5120, 1440), (1081, 1921)):
            for angle in range(-180, 181, 5):
                c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
                for u, v in ((.5, .5), (.55, .52)):
                    x, y = (u - .5) * width, (v - .5) * height
                    a, b = .5 + (c*x - s*y)/width, .5 + (s*x + c*y)/height
                    if u == .5:
                        self.assertEqual((a, b), (.5, .5))
                    self.assertAlmostEqual(math.hypot((a - .5)*width, (b - .5)*height), math.hypot(x, y))
