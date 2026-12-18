"""Exercise the actual player-side movement loop without starting a game."""
import json
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import client_entry


CAPS = {'light': 180, 'medium': 0, 'heavy': 90}
SOURCE = (Path(__file__).parent / 'lua/client.lua').read_text(encoding='utf-8')
PREDICT = SOURCE[SOURCE.index('local predictSpeedCap='):SOURCE.index('local function configure_enemy_ping(')]


class SpeedCapPredictionTest(unittest.TestCase):
    def run_prediction(self, body, caps=CAPS, role='player'):
        code = PREDICT
        if caps is not None:
            code = code.replace('local speedCaps=nil', 'local speedCaps=' + client_entry.pack_lua(caps))
        LuaRuntime().execute("""
local SPECTATOR_ROLE=...
local function scope() end
local function valid(o) return o~=nil and not o.invalid end
local function same_object(a,b) return valid(a) and a==b end
local function signature() end
local function report(message) error(message) end
local world={}
local pc={localPlayer=true}
local ps={r_bDead=false}
local gs={phase='GamePhase.GameplayStartPhase'}
gs.r_GameplayPhaseInfo={Phase={TagName={ToString=function() return gs.phase end}}}
function gs:HasMatchEnded() return self.ended end
function gs:GetWorld() return world end
function pc:GetWorld() return self.newWorld or world end
function ps:GetWorld() return world end
function pc:IsLocalPlayerController() return self.localPlayer end
function pc:HasAuthority() return self.host end
pc.PlayerState=ps
local function spawn(armor)
    local pawn={PlayerState=ps,Controller=pc,bInitialized=true,alive=true}
    pc.Pawn=pawn
    function pawn:GetWorld() return world end
    function pawn:GetClass() return self end
    function pawn:GetFullName() return 'Class /Game/Test.BP_TopazCharacter_'..armor..'_C' end
    function pawn:IsAlive() return self.alive end
    function pawn:GetAttachParentActor() return self.parent end
    local movement={Velocity={X=-6000,Y=0,Z=8000},owner=pawn}
    function movement:GetOwner() return self.owner end
    pawn.CharacterMovement=movement
    return movement
end
local pending
local function ExecuteInGameThreadWithDelay(delay,fn)
    assert(delay==25 and not pending)
    pending=fn
    return 1
end
local function tick()
    local fn=assert(pending)
    pending=nil
    fn()
end
""" + code + body, role)

    def test_local_velocity_caps_follow_respawns_and_class_changes(self):
        self.assertIn('if predictSpeedCap then predictSpeedCap(pc,world,gs) end', SOURCE)
        self.run_prediction("""
local first=spawn('Light')
predictSpeedCap(pc,world,gs)
predictSpeedCap(pc,world,gs)
assert(math.abs(first.Velocity.X+3000)<0.001 and math.abs(first.Velocity.Z-4000)<0.001)
local slow={X=20,Y=0,Z=150}
first.Velocity=slow
tick()
assert(first.Velocity==slow)
pc.Pawn=nil
tick()
local medium=spawn('Medium')
tick()
assert(medium.Velocity.X==-6000)
local heavy=spawn('Heavy')
gs.phase='GamePhase.OvertimePhase'
tick()
assert(math.abs(heavy.Velocity.X+1500)<0.001 and math.abs(heavy.Velocity.Z-2000)<0.001)
assert(first.Velocity==slow)
gs.phase='GamePhase.SuddenDeath'
heavy.Velocity={X=0,Y=6000,Z=0}
tick()
assert(math.abs(heavy.Velocity.Y-2500)<0.001)
""")

    def test_only_own_active_character_can_change(self):
        self.run_prediction("""
local movement=spawn('Heavy')
gs.phase='GamePhase.PreMatch'
predictSpeedCap(pc,world,gs)
assert(movement.Velocity.X==-6000)
gs.phase='GamePhase.GameplayStartPhase'
for _,edit in ipairs({
    function(p) p.bInitialized=false end,
    function(p) p.alive=false end,
    function(p) p.Controller={} end,
    function(p) p.PlayerState={} end,
    function(p) p.parent={} end,
    function(p) p.CharacterMovement.owner={} end,
    function(p) ps.r_bDead=true end,
}) do
    local m=spawn('Heavy')
    edit(pc.Pawn)
    tick()
    assert(m.Velocity.X==-6000)
end
ps.r_bDead=false
local unknown=spawn('Vehicle')
tick()
assert(unknown.Velocity.X==-6000)
local nextPawn=spawn('Light')
pc.newWorld={}
tick()
assert(not pending and nextPawn.Velocity.X==-6000)
pc.newWorld=nil
pc.host=true
predictSpeedCap(pc,world,gs)
assert(not pending and nextPawn.Velocity.X==-6000)
pc.host=false
pc.localPlayer=false
predictSpeedCap(pc,world,gs)
assert(not pending and nextPawn.Velocity.X==-6000)
pc.localPlayer=true
gs.ended=true
predictSpeedCap(pc,world,gs)
assert(not pending and nextPawn.Velocity.X==-6000)
""")

    def test_no_prediction_for_uncapped_matches_or_spectators(self):
        for caps, role in ((None, 'player'), (dict.fromkeys(CAPS, 0), 'player'), (CAPS, 'spectator')):
            with self.subTest(caps=caps, role=role):
                self.run_prediction('assert(not predictSpeedCap and not pending)', caps, role)

    def test_reject_unverified_or_invalid_client_caps_before_launch(self):
        args = ['--expected-map', 'Stonehenge', '--expected-content-hash', 'a'*64]
        for option in (['--spectate'], ['--prepare-only'], ['--check'], ['--public-session'], []):
            with self.subTest(option=option), self.assertRaisesRegex(ValueError, 'verified private player match'):
                client_entry.main(['--speed-caps', json.dumps(CAPS)] + (args + option if option else []))
        with self.assertRaisesRegex(ValueError, 'whole speed'):
            client_entry.main(args + ['--speed-caps', json.dumps(dict(CAPS, light=True))])
