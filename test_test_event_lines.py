"""FIX(test-log-times), FIX(test-event-lines) and FIX(test-hit-counts) T3BackEndServer#1512: on the test channel, every
events line also goes to UE4SS.log (which stamps it); flag events, deaths and respawns get one line each, with team and
slot only; and once a second a HITS count line comes from one shared OnProjectileStopped registration."""
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from lupa.lua54 import LuaError, LuaRuntime

import client_entry
from release_contract import release_file

ROOT = Path(__file__).resolve().parent
START = '\nlocal testLogging='
END = '    end)()\nend\n'
PRINT = "        pcall(print,(tostring(text):gsub('[\\r\\n]',' '):sub(1,2048))..'\\n')\n"
FIRST_SIGHT = "            if before==nil or flagLines>=MAX_FLAG then return end  -- the first sight of a flag is no event\n"
BOTH = "                    events[id]=both\n"
LIFE_CAP = "                        if was==nil or was==dead or lifeLines>=MAX_LIFE then return end\n"
ROUND = ('    -- test-event-lines, test-hit-counts: every round in a match, alive, dead or driving, so each line keeps its time\n'
         '    if testEvents then testEvents.round(gs,pc) end\n')
COPY = '            if shot.bIsClientProjectile==true then return end  -- the predicted copy: its replicated twin counts\n'
BODY_ONLY = " and target:GetClass():GetFullName()~=VEHICLE then\n"
WINDOW = "|seen=%d|s=%s'"
SEEN = '            seen=seen+1\n'
ENEMY = '            if (team==1 or team==2) and team~=ownTeam and target:'
LOST = '                    lost=lost+(health-now)\n'
ZERO = '                if (given>0 or seen>0 or lost>0) and hitLines<MAX_HITS then\n'
CHANNEL = 'if testLogging then\n    local to_file=report\n'
SHARED = '      shot_stops=testEvents and testEvents.on_stop,\n'
STOP_PATH = '/Script/Valhalla.ValProjectile:OnProjectileStopped'
SHOT_LOG = ROOT / 'runtime-fixes' / 'vehicle_shot_log.lua'
STAND = '                if valid(flag) then testEvents.flag(flag,flagStandEvents,on_flag_event) end\n'
LINE = re.compile(r'^(FLAG_EVENT\|(grab|pickup|catch|throw|drop|return|capture)\|flag=[12]\|slot=(\d+|-)'
                  r'|PLAYER_(DIED|RESPAWNED)\|team=[12]\|slot=(\d+|-))$')

PRELUDE = r'''
lines,printed={},{}
hooks,hookCount={},0
function RegisterHook(path,pre,post) hookCount=hookCount+1;hooks[path]=pre;return 1,2 end
function signature() end
clockNow=0
os.clock=function() return clockNow end
function body(address,team,hp,class)
 local b={address=address,hp=hp or 100,PlayerState={r_TeamId=team},class=class or 'BlueprintGeneratedClass /Game/BP_Light.BP_Light_C',
  bInitialized=true}
 function b:GetAddress() return self.address end
 function b:GetClass() local c=self.class return {GetFullName=function() return c end} end
 function b:GetHealth()
  -- test-lines-null-reads: the engine's health on a body not set up yet is a fault, pcall or not.
  if self.bInitialized~=true then
   if nullReads then nullReads[#nullReads+1]='body not set up.GetHealth' end
   error('GetHealth on a body not set up',0)
  end
  return self.hp
 end
 return b
end
function controller(b) return {Pawn=b,PlayerState=b.PlayerState} end
function stop(shooter,target,predicted)
 local part=target and {GetOwner=function() return target end}
 hooks['/Script/Valhalla.ValProjectile:OnProjectileStopped']({get=function() return {Instigator=shooter,bIsClientProjectile=predicted} end},
  {get=function() return {Component={Get=function() return part end}} end})
end
function valid(o) return type(o)=='table' and not o.gone end
local function report(text) lines[#lines+1]=text end
function print(text) printed[#printed+1]=text end
function pawn(slot,alive)
 local p={bInitialized=true,alive=alive~=false,PlayerState={PlayerId=slot,r_bDead=alive==false}}
 function p:IsAlive() return self.alive end
 return p
end
function flag(address,team)
 local f={address=address,r_TeamId=team,held={bReturned=true}}
 function f:GetAddress() return self.address end
 function f:GetHeldBy() return self.held end
 return f
end
function home(f) f.held={bReturned=true} end
function carry(f,p) f.held={bReturned=false,Holder=p} end
function loose(f) f.held={bReturned=false} end
function state(address,name)
 local g={address=address,name=name or 'GameState Match',players={}}
 function g:GetAddress() return self.address end
 function g:GetFullName() return self.name end
 g.PlayerArray={ForEach=function(_,fn)
  for i,ps in ipairs(g.players) do fn(i,{get=function() return ps end}) end
 end}
 return g
end
function player(address,team,slot)
 local ps={address=address,r_TeamId=team,PlayerId=slot,r_bDead=false}
 function ps:GetAddress() return self.address end
 return ps
end
'''


def client():
    return (ROOT / 'lua/client.lua').read_text(encoding='utf-8')


def rendered(channel, source=None):
    with TemporaryDirectory() as folder:
        root = Path(folder)
        (root / 'RELEASE.json').write_bytes(release_file(channel, '2027.01.01.008'))
        return client_entry.render_test_logging(source or client(), root)


class TestEventLinesTests(unittest.TestCase):
    source = None  # the undo proofs run the guards on a changed client.lua

    def runtime(self, channel='test'):
        text = rendered(channel, self.source)
        start = text.index(START) + 1
        block = text[start:text.index(END, start) + len(END)]
        lua = LuaRuntime()
        lua.execute(PRELUDE + block + 'function send(text) report(text) end\n')
        return lua, lua.globals()

    def lines(self, g):
        return list(g.lines.values())

    def test_guard_each_line_also_goes_to_the_stamped_log_on_test_only(self):
        lua, g = self.runtime('test')
        g.send('FLAG_STAND_OFFSET|used')
        self.assertEqual(self.lines(g), ['FLAG_STAND_OFFSET|used'])
        self.assertEqual(list(g.printed.values()), ['FLAG_STAND_OFFSET|used\n'])
        lua, g = self.runtime('stable')
        g.send('FLAG_STAND_OFFSET|used')
        self.assertEqual(self.lines(g), ['FLAG_STAND_OFFSET|used'])
        self.assertEqual(len(g.printed), 0)
        self.assertIsNone(g.testEvents)

    def flag_story(self):
        lua, g = self.runtime()
        events = lua.eval('{}')
        f = g.flag(41, 1)
        g.testEvents.flag(f, events, None)  # first sight, at home: no event
        fire = lambda: events[41](41)  # noqa: E731
        g.carry(f, g.pawn(7));  fire()                  # grab
        g.loose(f); fire()                              # the carrier is alive: throw
        catcher = g.pawn(9)
        g.carry(f, catcher); fire()                     # catch
        fire()                                          # a movement update, no change: no line
        catcher.alive = False; g.loose(f); fire()       # the carrier is dead: drop
        g.carry(f, g.pawn(4)); fire()                   # pickup
        g.home(f); fire()                               # capture
        g.carry(f, g.pawn(3)); fire()                   # grab
        g.loose(f); fire()                              # throw (carrier 3 alive)
        g.home(f); fire()                               # return
        return g

    def test_guard_flag_events_are_named_with_team_and_slot(self):
        g = self.flag_story()
        self.assertEqual(self.lines(g), [
            'FLAG_EVENT|grab|flag=1|slot=7', 'FLAG_EVENT|throw|flag=1|slot=7', 'FLAG_EVENT|catch|flag=1|slot=9',
            'FLAG_EVENT|drop|flag=1|slot=9', 'FLAG_EVENT|pickup|flag=1|slot=4', 'FLAG_EVENT|capture|flag=1|slot=4',
            'FLAG_EVENT|grab|flag=1|slot=3', 'FLAG_EVENT|throw|flag=1|slot=3', 'FLAG_EVENT|return|flag=1|slot=-'])
        self.assertTrue(all(LINE.match(line) for line in self.lines(g)))

    def test_guard_the_stand_handler_still_runs(self):
        lua, g = self.runtime()
        events, calls = lua.eval('{}'), lua.eval('{}')
        stand = lua.execute('local calls=... return function(address) calls[#calls+1]=address end', calls)
        events[41] = stand
        f = g.flag(41, 2)
        g.testEvents.flag(f, events, stand)
        g.carry(f, g.pawn(5))
        events[41](41)
        self.assertEqual(list(calls.values()), [41])
        self.assertEqual(self.lines(g), ['FLAG_EVENT|grab|flag=2|slot=5'])

    def test_guard_deaths_and_respawns_are_named_with_team_and_slot(self):
        lua, g = self.runtime()
        gs = g.state(1)
        a, b = g.player(101, 1, 5), g.player(102, 2, 6)
        gs.players[1], gs.players[2] = a, b
        g.testEvents.round(gs)  # first sight: no event
        b.r_bDead = True
        g.testEvents.round(gs)
        g.testEvents.round(gs)  # no change: no line
        b.r_bDead = False
        g.testEvents.round(gs)
        self.assertEqual(self.lines(g), ['PLAYER_DIED|team=2|slot=6', 'PLAYER_RESPAWNED|team=2|slot=6'])
        g.testEvents.round(g.state(2))  # the next match: everyone is seen again first
        self.assertEqual(len(g.lines), 2)

    def test_guard_the_lines_are_capped_per_match(self):
        lua, g = self.runtime()
        gs = g.state(1)
        p = g.player(101, 1, 5)
        gs.players[1] = p
        g.testEvents.round(gs)
        for _ in range(1100):
            p.r_bDead = not p.r_bDead
            g.testEvents.round(gs)
        self.assertEqual(len(g.lines), 1000)
        events = lua.eval('{}')
        f = g.flag(41, 1)
        g.testEvents.flag(f, events, None)
        for i in range(200):
            g.carry(f, g.pawn(i)); events[41](41)
            g.home(f); events[41](41)
        self.assertEqual(len(g.lines), 1300)

    def test_guard_the_round_and_the_stand_pass_call_it(self):
        source = self.source or client()
        tick = source[source.index('local function client_tick(sys)'):]
        self.assertIn('    if sessionReady and testLogging then lateLoadMatch=gs end\n' + ROUND, tick)
        # Not only when the session is ready: dead or driving, other players' deaths and the counts keep their time.
        self.assertNotIn('sessionReady and testEvents', tick)
        stand_pass = source[source.index('    local function lift_pass(pc)'):]
        stand_pass = stand_pass[:stand_pass.index('\n    end\n')]
        self.assertIn(STAND, stand_pass)
        # The stand code's own registration comes first and is left as it was.
        self.assertLess(stand_pass.index('flagStandEvents[id]=on_flag_event'), stand_pass.index(STAND))

    def hit_match(self):
        lua, g = self.runtime()
        gs = g.state(1)
        me, mate, enemy = g.body(11, 1, 100), g.body(12, 1), g.body(21, 2)
        pc = g.controller(me)
        g.testEvents.round(gs, pc)  # sets the player's body and health
        return lua, g, gs, pc, me, mate, enemy

    def test_guard_hits_are_counted_and_written_once_a_second(self):
        lua, g, gs, pc, me, mate, enemy = self.hit_match()
        g.stop(me, enemy)    # own shot on an enemy: given
        g.stop(me, mate)     # own shot on a teammate: seen only
        g.stop(me, None)     # own shot on the ground: seen only
        g.stop(enemy, me)    # an enemy's shot on this player: seen only
        me.hp = 70
        g.clockNow = 1.25
        g.testEvents.round(gs, pc)
        self.assertEqual(self.lines(g), ['HITS|given=1|health_lost=30|seen=4|s=1.25'])
        g.testEvents.round(gs, pc)  # a quiet second: no line
        me.hp = 100                 # healed: no loss
        g.testEvents.round(gs, pc)
        self.assertEqual(len(g.lines), 1)

    def test_guard_a_shot_counts_once_and_never_on_a_driven_vehicle(self):
        lua, g, gs, pc, me, mate, enemy = self.hit_match()
        calls = lua.eval('{}')
        g.testEvents.on_stop(lua.execute('local calls=... return function() calls[#calls+1]=true end', calls))
        g.stop(me, enemy, True)   # the predicted copy: not counted
        g.stop(me, enemy, False)  # its replicated twin: given
        ride = g.body(22, 2, 100, 'Class /Script/Engine.Character')
        g.stop(me, ride)          # an enemy's driven vehicle: seen, not given
        g.clockNow = 1
        g.testEvents.round(gs, pc)
        self.assertEqual(self.lines(g), ['HITS|given=1|health_lost=0|seen=2|s=1.00'])
        self.assertEqual(len(calls), 3)  # the shot log still gets every stop, both copies

    def test_guard_driving_counts_own_shots_not_the_vehicles_health(self):
        lua, g, gs, pc, me, mate, enemy = self.hit_match()
        car = g.body(13, 1, 900, 'Class /Script/Engine.Character')
        pc.Pawn = car
        g.testEvents.round(gs, pc)  # the player got in
        g.stop(car, enemy)          # a shot from the vehicle on an enemy body: given
        car.hp = 500
        g.clockNow = 2
        g.testEvents.round(gs, pc)
        self.assertEqual(self.lines(g), ['HITS|given=1|health_lost=0|seen=1|s=2.00'])

    def test_guard_one_registration_serves_the_shot_log_and_the_counts(self):
        lua, g, gs, pc, me, mate, enemy = self.hit_match()
        calls = lua.eval('{}')
        handler = lua.execute('local calls=... return function(c,h) calls[#calls+1]=c:get().Instigator end', calls)
        off = g.testEvents.on_stop(handler)
        g.testEvents.round(gs, pc)
        self.assertEqual(g.hookCount, 1)
        g.stop(me, enemy)
        self.assertEqual(len(calls), 1)
        off()
        g.stop(me, enemy)
        self.assertEqual(len(calls), 1)
        g.testEvents.round(gs, pc)
        self.assertEqual(self.lines(g), ['HITS|given=2|health_lost=0|seen=2|s=0.00'])
        log = (self.source_shot_log or SHOT_LOG.read_text(encoding='utf-8'))
        self.assertNotIn('RegisterHook', log)
        self.assertIn('env.shot_stops(function(context,hit)', log)
        self.assertIn(SHARED, self.source or client())

    source_shot_log = None

    def test_guard_a_stable_starter_registers_no_hook(self):
        lua, g = self.runtime('stable')
        self.assertIsNone(g.testEvents)
        self.assertEqual(g.hookCount, 0)
        source = self.source or client()
        self.assertEqual(source.count(STOP_PATH), 1)  # only the test block names it
        start = source.index(START)
        self.assertGreater(source.index(STOP_PATH), start)
        self.assertLess(source.index(STOP_PATH), source.index(END, start))

    def test_guard_the_hit_lines_are_capped_per_match(self):
        lua, g, gs, pc, me, mate, enemy = self.hit_match()
        for _ in range(1900):
            g.stop(enemy, None)
            g.testEvents.round(gs, pc)
        self.assertEqual(len(g.lines), 1800)

    def test_undo_proof_the_guards_fail_without_the_fix(self):
        original = client()
        for name, old, new, guard in (
            ('stamped log', PRINT, '', self.test_guard_each_line_also_goes_to_the_stamped_log_on_test_only),
            ('first sight', FIRST_SIGHT, FIRST_SIGHT.replace('before==nil or ', ''),
             self.test_guard_flag_events_are_named_with_team_and_slot),
            ('stand kept', BOTH, '                    events[id]=flag_seen\n',
             self.test_guard_the_stand_handler_still_runs),
            ('life cap', LIFE_CAP, LIFE_CAP.replace(' or lifeLines>=MAX_LIFE', ''),
             self.test_guard_the_lines_are_capped_per_match),
            ('round', ROUND, '', self.test_guard_the_round_and_the_stand_pass_call_it),
            ('stand pass', STAND, '', self.test_guard_the_round_and_the_stand_pass_call_it),
            ('seen', SEEN, '', self.test_guard_hits_are_counted_and_written_once_a_second),
            ('enemy', ENEMY, '            if (team==1 or team==2) and target:', self.test_guard_hits_are_counted_and_written_once_a_second),
            ('lost', LOST, '', self.test_guard_hits_are_counted_and_written_once_a_second),
            ('quiet', ZERO, '                if hitLines<MAX_HITS then\n',
             self.test_guard_hits_are_counted_and_written_once_a_second),
            ('hit cap', ZERO, ZERO.replace(' and hitLines<MAX_HITS', ''),
             self.test_guard_the_hit_lines_are_capped_per_match),
            ('stable', CHANNEL, 'do\n    local to_file=report\n', self.test_guard_a_stable_starter_registers_no_hook),
            ('shared', SHARED, '', self.test_guard_one_registration_serves_the_shot_log_and_the_counts),
            ('once', COPY, '', self.test_guard_a_shot_counts_once_and_never_on_a_driven_vehicle),
            ('driven vehicle', BODY_ONLY, ' then\n', self.test_guard_a_shot_counts_once_and_never_on_a_driven_vehicle),
            ('window', WINDOW, "|seen=%d'", self.test_guard_hits_are_counted_and_written_once_a_second),
            ('every round', ROUND, ROUND.replace('if testEvents', 'if sessionReady and testEvents'),
             self.test_guard_the_round_and_the_stand_pass_call_it),
        ):
            self.assertEqual(original.count(old), 1, name)
            self.source = original.replace(old, new)
            try:
                with self.subTest(name), self.assertRaises(AssertionError):
                    guard()
            finally:
                self.source = None
        log = SHOT_LOG.read_text(encoding='utf-8')
        own = log.replace(" local off=env.shot_stops(function(context,hit)",
                          " local off=RegisterHook('x',function(context,hit)")
        self.assertNotEqual(log, own)
        self.source_shot_log = own
        try:
            with self.assertRaises(AssertionError):
                self.test_guard_one_registration_serves_the_shot_log_and_the_counts()
        finally:
            self.source_shot_log = None


# FIX(test-lines-null-reads) T3BackEndServer#1656: engine-like fakes. A read of any field or method on an invalid
# object is recorded (the game would crash there, pcall or not), so the test fails on it even when a pcall in the
# code swallows the error that follows. valid() asks only whether the object is there.
NULL = r'''
nullReads={}
local NULLMT,names={},setmetatable({},{__mode='k'})
NULLMT.__index=function(o,k)
 nullReads[#nullReads+1]=tostring(names[o])..'.'..tostring(k)
 error('read on a null object: '..tostring(names[o])..'.'..tostring(k),0)
end
function null(name) local o=setmetatable({},NULLMT);names[o]=name;return o end
function valid(o) return type(o)=='table' and getmetatable(o)~=NULLMT and not rawget(o,'gone') end
'''

# Each guard, and the code before it, for the undo proofs.
NULL_GUARDS = {
    'round: no pawn or PlayerState': (
        "                    if not (valid(pawn) and valid(ps)) then return end\n", ""),
    'round: health from a body not set up': (
        "                    local set_up=body and pawn.bInitialized==true\n",
        "                    local set_up=body\n"),
    'round: the controller': ("                    if not valid(pc) then return end\n", ""),
    'round: the match state': ("                if not valid(gs) then return end  -- test-lines-null-reads\n", ""),
    'slot: the PlayerState': ("            if not valid(ps) then return '-' end\n", ""),
    'dead: the PlayerState': ("                return valid(ps) and ps.r_bDead==true\n", "                return ps.r_bDead==true\n"),
    'count: the projectile': ("            if not valid(shot) then return end  -- test-lines-null-reads\n", ""),
    'count: the target PlayerState': ("            local team=valid(ps) and ps.r_TeamId\n", "            local team=ps and ps.r_TeamId\n"),
}


class TestLinesNullReadTests(unittest.TestCase):
    """FIX(test-lines-null-reads) T3BackEndServer#1656 [MUST STAY ACTIVE]: the test-channel lines read nothing from a
    pawn, a PlayerState, a projectile or a hit part's owner that is not there: joining without a pawn, dead without a
    pawn, no PlayerState, a shot with no projectile, and the match's end."""
    source = None

    def runtime(self):
        lua, g = TestEventLinesTests.runtime(self)
        lua.execute(NULL)
        return lua, g

    STORY = r'''
    local gs=state(1)
    gs.players[1]=player(101,1,5)
    -- Joining: no pawn and no PlayerState yet, round after round.
    local pc={Pawn=null('pawn'),PlayerState=null('PlayerState')}
    testEvents.round(gs,pc);testEvents.round(gs,pc)
    -- Joining: the body is there but not set up yet.
    local early=body(10,1,100);early.bInitialized=false
    testEvents.round(gs,{Pawn=early,PlayerState=early.PlayerState})
    -- Dead: the PlayerState is there, the pawn is not.
    pc.PlayerState=player(102,1,6);testEvents.round(gs,pc)
    -- A body with no PlayerState.
    local me=body(11,1,100);me.PlayerState=null('own PlayerState')
    pc.Pawn,pc.PlayerState=me,null('PlayerState');testEvents.round(gs,pc)
    -- Shots: a stop with no projectile, and on a body that has no PlayerState.
    hooks['/Script/Valhalla.ValProjectile:OnProjectileStopped']({get=function() return null('projectile') end},
     {get=function() return {Component={Get=function() return nil end}} end})
    pc.PlayerState=player(102,1,6);me.PlayerState=pc.PlayerState;testEvents.round(gs,pc)
    local other=body(21,2,100);other.PlayerState=null('target PlayerState')
    stop(me,other)
    -- A flag carried by a body with no PlayerState, then dropped.
    local events={}
    local f=flag(41,1)
    testEvents.flag(f,events,nil)
    local carrier=pawn(7);carrier.PlayerState=null('carrier PlayerState')
    carry(f,carrier);events[41](41)
    loose(f);events[41](41)
    -- The match ends: the controller and the match state go.
    testEvents.round(gs,null('controller'))
    testEvents.round(null('match state'),pc)
    '''

    def reads(self):
        lua, g = self.runtime()
        lua.execute(self.STORY)
        return list(g.nullReads.values())

    def test_guard_nothing_is_read_from_a_missing_pawn_playerstate_projectile_or_match(self):
        self.assertEqual(self.reads(), [])

    def test_guard_a_body_not_set_up_gives_no_health_but_still_counts(self):
        lua, g = self.runtime()
        gs = g.state(1)
        me, enemy = g.body(11, 1, 100), g.body(21, 2)
        me.bInitialized = False
        pc = g.controller(me)
        g.testEvents.round(gs, pc)   # no health read; the body and the team are still taken
        g.stop(me, enemy)            # so an own shot on an enemy counts as given
        me.hp = 60
        me.bInitialized = True       # set up now: health is read from here on, nothing counted as lost
        g.clockNow = 1
        g.testEvents.round(gs, pc)
        self.assertEqual(list(g.lines.values()), ['HITS|given=1|health_lost=0|seen=1|s=1.00'])
        self.assertEqual(list(g.nullReads.values()), [])

    def test_undo_proof_each_null_guard_fails_without_it(self):
        text = client()
        for name, (old, new) in NULL_GUARDS.items():
            with self.subTest(name):
                self.assertEqual(text.count(old), 1, name)
                self.source = text.replace(old, new, 1)
                try:
                    # A recorded read, or the error of one that no pcall caught: both are the crash.
                    try:
                        read = self.reads()
                    except LuaError as e:
                        read = [str(e)]
                    self.assertNotEqual(read, [], name)
                    self.assertTrue(any('null' in r or '.' in r for r in read), read)
                finally:
                    self.source = None


if __name__ == '__main__':
    unittest.main()
