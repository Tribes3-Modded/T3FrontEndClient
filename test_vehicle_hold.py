"""The Starter's copy of the shared vehicle_hold.lua (backend #1036, #1043, #1044), guarded where it runs here."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

SOURCE = (Path(__file__).resolve().parent / 'runtime-fixes/vehicle_hold.lua').read_text('utf-8')
FIXTURE = r"""
local function object(t) t=t or {};function t:GetAddress()return self end;return t end
function body(armor,recorded,state,x,y)
 local b=object({recorded=recorded,at={X=x or 0,Y=y or 0,Z=0},PlayerState=object(),CapsuleComponent=object()})
 function b.PlayerState:GetPlayerLoadoutId()return state end
 function b:GetClass()return {GetFullName=function()return 'X /Game/P.BP_TopazCharacter_'..armor..'_C' end} end
 function b:K2_GetActorLocation()return self.at end
 function b.CapsuleComponent:GetScaledCapsuleRadius()return 40 end
 function b.CapsuleComponent:GetScaledCapsuleHalfHeight()return 90 end
 return b
end
car=object()
function car:K2_GetActorLocation()return {X=0,Y=0,Z=0} end
local c=object()
function c:K2_GetComponentLocation()return {X=0,Y=0,Z=0} end
function c:K2_GetComponentRotation()return {Pitch=0,Yaw=0,Roll=0} end
boxes={{component=c,extent={X=100,Y=50,Z=40}}}
broken={{component=object(),extent={X=100,Y=50,Z=40}}}
"""
HEALTH = ('{victim_health_pathfinder=1000,victim_health_sentinel=800,victim_health_raider=1200,'
          'victim_health_technician=1200,victim_health_doombringer=2300,victim_health_juggernaut=2600}')


def rules(source=SOURCE):
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.execute(FIXTURE)
    lua.globals().source = source
    lua.execute(f"hold=load(source)()({{valid=function(o)return type(o)=='table' end,vehicle_rules={HEALTH},"
                "rows={cm_per_unit=1.92},body_loadout=function(b)return b.recorded end})")
    return lua


def check_class(source=SOURCE):
    lua = rules(source)
    # A Pathfinder (527) who picked a Sentinel (528) while alive is a Pathfinder until the next body.
    assert lua.eval("hold.class(body('Light',527,528))") == 'pathfinder'
    # Nothing recorded (a bot): its player state tells.
    assert lua.eval("hold.class(body('Light',nil,528))") == 'sentinel'


def check_side(source=SOURCE):
    lua = rules(source)
    lua.execute("into=hold.sides(car,boxes)")
    assert lua.eval("select(3,into(body('Medium',nil,nil,140,0)))") == 'side'
    lua.execute("into=hold.sides(car,broken)")
    assert lua.eval("select(3,into(body('Medium',nil,nil,400,0)))") == 'centre'
    # Nothing to read the side from: the six ways come with no word, and explain no stop.
    assert lua.eval("select(3,into(body('Medium',nil,nil,0,0)))") is None


class VehicleHoldTests(unittest.TestCase):
    def test_guard_a_player_keeps_the_class_their_body_was_made_with(self):
        """vehicle-victim-class (must stay active): the recorded class, never the player state's new pick."""
        check_class()

    def test_guard_only_a_body_with_no_record_is_read_from_its_player_state(self):
        lua = rules()
        self.assertEqual(lua.eval("hold.class(body('Heavy',nil,532))"), 'juggernaut')
        self.assertEqual(lua.eval("hold.class(body('Heavy',531,532))"), 'doombringer')
        # Another armor's id, or none at all: the least health of the body's own armor.
        self.assertEqual(lua.eval("hold.class(body('Heavy',527,527))"), 'doombringer')

    def test_guard_fails_when_a_player_is_read_from_the_player_state(self):
        broken = SOURCE.replace("if id==nil then ok,id=pcall(", "if true then ok,id=pcall(", 1)
        self.assertNotEqual(broken, SOURCE)
        with self.assertRaises(AssertionError):
            check_class(broken)

    def test_guard_a_side_read_from_the_boxes_says_so(self):
        """vehicle-held-stop (must stay active): only a side that was read explains a stop."""
        check_side()

    def test_guard_unread_ways_say_nothing(self):
        lua = rules()
        lua.execute("into=hold.sides(car,broken)")
        ways, _, word = lua.execute("return into(body('Medium',nil,nil,0,0))")
        self.assertEqual((len(ways), word), (6, None))

    def test_guard_fails_when_unread_ways_claim_a_side(self):
        for old, new in (("if ok then return ways,met,'side' end", "if ok then return ways,met,'centre' end"),
                         ("function() return false end,n and 'centre' or nil", "function() return false end,'centre'")):
            broken = SOURCE.replace(old, new, 1)
            self.assertNotEqual(broken, SOURCE, old)
            with self.subTest(old=old), self.assertRaises(AssertionError):
                check_side(broken)

    def test_the_way_into_a_body_ahead_or_beside_is_its_own_side(self):
        """vehicle-held-body: a move along a body's side is no move into it."""
        lua = rules()
        lua.execute("into=hold.sides(car,boxes)")
        ahead = lua.execute("local w=into(body('Medium',nil,nil,140,0));return w[1].X,w[1].Y")
        beside = lua.execute("local w=into(body('Medium',nil,nil,0,90));return w[1].X,w[1].Y")
        self.assertAlmostEqual(ahead[0], 1, places=3)
        self.assertAlmostEqual(beside[1], 1, places=3)
        along = lua.execute("local g=hold.within({X=500,Y=0,Z=0},(into(body('Medium',nil,nil,0,90))));return g.X,g.Y")
        self.assertEqual(along, (500, 0))
        into = lua.execute("local g=hold.within({X=500,Y=0,Z=0},(into(body('Medium',nil,nil,140,0))));return g.X,g.Y")
        self.assertEqual(into, (0, 0))


def check_armored(source=SOURCE):
    """vehicle-object-blocks-hull: only a body wearing one of the classes' armor is a player's or bot's, with the host's
    healths and with none."""
    for health in (HEALTH, '{}'):
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(FIXTURE)
        lua.globals().source = source
        lua.execute(f"hold=load(source)()({{valid=function(o)return type(o)=='table' end,vehicle_rules={health}}})")
        for armor in ('Light', 'Medium', 'Heavy'):
            assert lua.eval(f"hold.armored(body('{armor}'))") is True, armor
        for name in ('X /Game/Topaz/Game/AI/BotPawns/BP_Topaz_BaseTurret.BP_Topaz_BaseTurret_C',
                     'X /Game/AI/BotPawns/BP_Turret_Deployable.BP_Turret_Deployable_C', 'X /Game/P.BP_TopazCharacter_C'):
            assert lua.execute("local b=body('Light');local n=...;"
                               "function b:GetClass() return {GetFullName=function() return n end} end;"
                               "return hold.armored(b)", name) is False, name
        assert lua.eval("hold.armored({GetClass=function() error('no class') end})") is False


class VehicleObjectBlocksHullTests(unittest.TestCase):
    """FIX(vehicle-object-blocks-hull) T3BackEndServer#1180 [MUST STAY ACTIVE]: the shared armor answer."""

    def test_guard_only_a_players_armor_makes_a_walking_body(self):
        check_armored()

    def test_guard_fails_when_any_class_counts(self):
        old = '    if c.armor==armor then return true end\n'
        self.assertEqual(SOURCE.count(old), 1)
        with self.assertRaises(AssertionError):
            check_armored(SOURCE.replace(old, '    do return true end\n'))


if __name__ == '__main__':
    unittest.main()
