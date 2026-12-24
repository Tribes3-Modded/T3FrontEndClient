"""T3BackEndServer#1120, #820: a player's pawn while driving is the hull, a plain Character with no GetTeamId.

The minimap and score-bar player refresh called GetTeamId on it and stopped for the whole ride (the arrow stayed where
the player boarded, CTF_SCORE_BAR_ERROR|players). These guards run the real pawn_team from lua/client.lua.
"""
from pathlib import Path
import re
import unittest

from lupa.lua54 import LuaRuntime

ROOT = Path(__file__).parent
CLIENT = ROOT / 'lua/client.lua'

PRELUDE = """
local valclass={IsValid=function() return true end}
function StaticFindObject(path) assert(path=='/Script/Valhalla.ValCharacter') return valclass end
local function thing(t) t.IsValid=function() return true end return t end
local state=thing({r_TeamId=2})
local body=thing({PlayerState=state,IsA=function(_,c) return c==valclass end,GetTeamId=function() return 2 end})
-- The hull: no GetTeamId (UE4SS gives a TrivialObject, which can't be called), not a ValCharacter.
local hull=thing({PlayerState=state,IsA=function() return false end,GetTeamId=setmetatable({},{})})
local empty=thing({IsA=function() return false end,GetTeamId=setmetatable({},{})})
"""


def helper():
    source = CLIENT.read_text(encoding='utf-8')
    valid = re.search(r'\nlocal function valid\(o\) .*?\n', source).group()
    team = re.search(r'\nlocal valCharacterClass\nlocal function pawn_team\(pawn\)\n.*?\nend\n', source, re.S)
    return valid + PRELUDE + team.group()


class PawnTeamTest(unittest.TestCase):
    def run_lua(self, expression):
        return LuaRuntime().execute(helper() + '\nreturn ' + expression)

    def test_a_hull_answers_with_its_drivers_team(self):
        # FIX(vehicle-pawn-team) guard: the body by its own team, the hull by the PlayerState that possesses it, an
        # empty hull with none; never a call to the hull's missing GetTeamId.
        self.assertEqual(self.run_lua('pawn_team(body)'), 2)
        self.assertEqual(self.run_lua('pawn_team(hull)'), 2)
        self.assertIsNone(self.run_lua('pawn_team(empty)'))
        self.assertIsNone(self.run_lua('pawn_team(nil)'))
        # Proof: the old call on the hull is the error DMW's log shows.
        with self.assertRaises(Exception):
            self.run_lua('hull:GetTeamId()')

    def test_every_player_pawn_team_read_goes_through_pawn_team(self):
        # FIX(vehicle-pawn-team) guard: the roster snapshot, the viewer check and force-field access read the team of
        # a player's pawn only through pawn_team.
        source = CLIENT.read_text(encoding='utf-8')
        self.assertIn('or pawn_team(pawn)~=team then settled=false;return end', source)
        self.assertIn('or not same_object(pawn.PlayerState,state) or pawn_team(pawn)~=viewer then return end', source)
        self.assertIn('   local team=pawn_team(pawn)\n', source)
        self.assertNotRegex(source, r'pawn:GetTeamId\(\)~=(team|viewer)')
        self.assertNotIn('valid(pawn) and pawn:GetTeamId() or nil', source)


if __name__ == '__main__':
    unittest.main()
