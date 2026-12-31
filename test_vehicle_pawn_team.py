"""T3BackEndServer#1120, #820: a player's pawn while driving is the hull, a plain Character with no GetTeamId.

The minimap and score-bar player refresh called GetTeamId on it and stopped for the whole ride (the arrow stayed where
the player boarded, CTF_SCORE_BAR_ERROR|players). These guards run the real pawn_team from lua/client.lua.
"""
from pathlib import Path
import re
import shutil
import tempfile
import unittest

from lupa.lua54 import LuaRuntime

ROOT = Path(__file__).parent
CLIENT = ROOT / 'lua/client.lua'

PRELUDE = """
local valclass={IsValid=function() return true end}
local hullclass={IsValid=function() return true end,GetAddress=function() return 'Character' end}
local otherclass={IsValid=function() return true end,GetAddress=function() return 'SpectatorPawn' end}
function StaticFindObject(path)
  if path=='/Script/Engine.Character' then return hullclass end
  assert(path=='/Script/Valhalla.ValCharacter') return valclass
end
local function thing(t) t.IsValid=function() return true end t.GetClass=t.GetClass or function() return hullclass end return t end
local state=thing({r_TeamId=2})
local body=thing({PlayerState=state,IsA=function(_,c) return c==valclass end,GetTeamId=function() return 2 end})
-- The hull: no GetTeamId (UE4SS gives a TrivialObject, which can't be called), not a ValCharacter.
local hull=thing({PlayerState=state,IsA=function() return false end,GetTeamId=setmetatable({},{})})
local empty=thing({IsA=function() return false end,GetTeamId=setmetatable({},{})})
local spectator=thing({PlayerState=thing({r_TeamId=255}),IsA=function() return false end,GetClass=function() return otherclass end})
local function both(a,b) return tostring(a)..','..tostring(b) end
"""


def helper():
    source = CLIENT.read_text(encoding='utf-8')
    # valid() and keep() are the shared kept-object check (kept-object-identity), from keptNames to keep's end.
    valid = re.search(r'\nlocal keptNames=.*?\nlocal function keep\(o\)\n.*?\nend\n', source, re.S).group()
    team = re.search(r'\nlocal pawn_team=\(function\(\)\n.*?\nend\)\(\)\(.*?\n', source, re.S).group()
    return valid + PRELUDE + team


class PawnTeamTest(unittest.TestCase):
    def run_lua(self, expression):
        return LuaRuntime().execute(helper() + '\nreturn ' + expression)

    def test_a_hull_answers_with_its_drivers_team(self):
        # FIX(vehicle-pawn-team) guard: the body by its own team, the hull by the PlayerState that possesses it, an
        # empty hull with none; never a call to the hull's missing GetTeamId.
        # FIX(pawn-team-shared) guard: the same answers now come from the shared runtime-fixes/pawn_team.lua, with
        # what the pawn is: the body itself, the hull (exactly Character) by its rider, any other pawn by its state.
        self.assertEqual(self.run_lua('both(pawn_team(body))'), '2,body')
        self.assertEqual(self.run_lua('both(pawn_team(hull))'), '2,hull')
        self.assertEqual(self.run_lua('both(pawn_team(spectator))'), '255,other')
        self.assertEqual(self.run_lua('both(pawn_team(empty))'), 'nil,nil')
        self.assertEqual(self.run_lua('both(pawn_team(nil))'), 'nil,nil')
        # Proof: the old call on the hull is the error DMW's log shows.
        with self.assertRaises(Exception):
            self.run_lua('hull:GetTeamId()')

    def test_every_player_pawn_team_read_goes_through_pawn_team(self):
        # FIX(vehicle-pawn-team) guard: the roster snapshot, the viewer check and force-field access read the team of
        # a player's pawn only through pawn_team.
        source = CLIENT.read_text(encoding='utf-8')
        # Both read pawn_team once and keep its kind for the team lines (T3BackEndServer#1138).
        snapshot = source.split('local function player_snapshot', 1)[1].split('\n    end\n', 1)[0]
        self.assertIn('local pawnTeam,kind=pawn_team(pawn)', snapshot)
        self.assertIn('or pawnTeam~=team then', snapshot)
        viewer = source.split('function runtime.players', 1)[1].split('local roster=', 1)[0]
        self.assertIn('local pawnTeam,kind=pawn_team(pawn)', viewer)
        self.assertIn("or not same_object(pawn.PlayerState,state) and 'pawn_state' or pawnTeam~=viewer and 'pawn_team'", viewer)
        self.assertIn('   local team=pawn_team(pawn)\n', source)
        self.assertNotRegex(source, r'pawn:GetTeamId\(\)~=(team|viewer)')
        self.assertNotIn('valid(pawn) and pawn:GetTeamId() or nil', source)

    def test_one_shared_copy_for_host_and_starter(self):
        # FIX(pawn-team-shared) guard: client.lua has no copy of its own; it embeds the shared module byte for byte
        # (no new package path, which older Starters would refuse), and check_source fails when the two differ.
        source = CLIENT.read_text(encoding='utf-8')
        self.assertNotIn('local function pawn_team(', source)
        shared = (ROOT / 'runtime-fixes/pawn_team.lua').read_text(encoding='utf-8')
        self.assertIn('local pawn_team=(function()\n-- BEGIN SHARED pawn_team.lua\n' + shared + '-- END SHARED pawn_team.lua\nend)()(', source)
        self.assertFalse((ROOT / 'lua/pawn_team.lua').exists())
        from tools import check_source
        check_source.verify_runtime_copies(ROOT)
        # Proof: a copy (never the checkout) whose embedded rule drifts from the shared file fails the check.
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder)
            for name in ('lua', 'runtime-fixes'):
                shutil.copytree(ROOT / name, copy / name, copy_function=shutil.copyfile)
            client = copy / 'lua/client.lua'
            text = client.read_text(encoding='utf-8')
            drifted = text.replace("return state.r_TeamId,hull and 'hull' or 'other'", "return state.r_TeamId,'hull'", 1)
            self.assertNotEqual(drifted, text)
            client.write_bytes(drifted.encode('utf-8'))
            with self.assertRaisesRegex(ValueError, 'pawn_team'):
                check_source.verify_runtime_copies(copy)


if __name__ == '__main__':
    unittest.main()
