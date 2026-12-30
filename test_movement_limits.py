"""T3BackEndServer#1494: the Starter sets the lobby's jet and fall limits on its own pawn, from the host's rules."""
from pathlib import Path
import re
import unittest

from lupa.lua54 import LuaRuntime

from community_transport import CLIENT_RULES

ROOT = Path(__file__).parent
CLIENT = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
ENTRY = (ROOT / 'client_entry.py').read_text(encoding='utf-8')


def observer():
    start = CLIENT.index('local observe_movement_limits=(function()')
    return CLIENT[start:CLIENT.index('end)()', start) + len('end)()')]


class StarterMovementLimits(unittest.TestCase):
    def test_guard_the_starter_knows_both_limits(self):
        # A lobby that changes a limit refuses a Starter without it, so a player is never corrected back.
        self.assertIn('player.jet_speed_limit_kmh', CLIENT_RULES)
        self.assertIn('player.fall_speed_limit_kmh', CLIENT_RULES)
        self.assertEqual(CLIENT_RULES['player.jet_brake'], ('on', 'off'))
        self.assertEqual(CLIENT.count('local playerRules=nil'), 1)
        self.assertLess(CLIENT.index('local playerRules=nil'), CLIENT.index('local observe_movement_limits='))
        self.assertIn("template.replace(marker, 'local playerRules=' + pack_lua(args.client_rules['player']))", ENTRY)
        self.assertIn("template.replace('@@MOVEMENT_LIMITS@@'", ENTRY)
        self.assertEqual(CLIENT.count('@@MOVEMENT_LIMITS@@'), 1)

    def test_it_follows_the_local_controller_like_the_launchers(self):
        self.assertEqual(len(re.findall(r'observe_launchers\(pc,gs\)\n\s*observe_movement_limits\(pc,gs\)', CLIENT)), 1)
        self.assertEqual(CLIENT.count('observe_launchers(nil,nil)'),
                         len(re.findall(r'observe_launchers\(nil,nil\)\n\s*observe_movement_limits\(nil,nil\)', CLIENT)))

    def test_guard_only_the_players_own_pawn_with_the_hosts_rules(self):
        lua = LuaRuntime()
        lua.execute('''
            reports,started={},nil
            stopped=false
            function valid(o) return o~=nil and not o.invalid end
            function same_object(a,b) return a~=nil and a==b end
            function scope() end
            function report(t) reports[#reports+1]=t end
            function loadfile(path) assert(path=='limits.lua')
             return function() return function(env) seen=env
              return {start=function(pawns,live) started={pawns=pawns,live=live} end} end end end
            playerRules=nil
        ''')
        lua.execute(observer().replace('local playerRules=nil\n', '', 1).replace('@@MOVEMENT_LIMITS@@', "'limits.lua'").replace('local observe_movement_limits',
                                                                                     'observe_movement_limits', 1))
        lua.execute('''
            local gs={HasAuthority=function() return false end}
            local pc={IsLocalPlayerController=function() return true end,HasAuthority=function() return false end}
            local pawn={Controller=pc,HasAuthority=function() return false end};pc.Pawn=pawn
            observe_movement_limits(pc,gs);assert(started==nil) -- a lobby on the game's own values
            playerRules={jet_speed_limit_kmh=0,fall_speed_limit_kmh=-1,jet_brake='off'}
            observe_movement_limits(pc,gs)
            assert(seen.rules==playerRules and started)
            local list=started.pawns();assert(#list==1 and list[1]==pawn)
            pawn.HasAuthority=function() return true end;assert(#started.pawns()==0) -- a listen host moves it itself
            pawn.HasAuthority=function() return false end
            observe_movement_limits(nil,nil);assert(#started.pawns()==0)
            observe_movement_limits(pc,gs);assert(#started.pawns()==1) -- one service, the new owner
            assert(started.live());stopped=true;assert(not started.live())
        ''')

    def test_guard_the_default_writes_nothing_in_the_starter(self):
        # The shared module with the match's default rules (T3) is inactive and never polls.
        from lupa.lua54 import LuaRuntime
        lua = LuaRuntime()
        factory = lua.execute((Path(__file__).parent / 'runtime-fixes/movement_limits.lua').read_text(encoding='utf-8'))
        lua.execute('function ExecuteInGameThreadWithDelay() error("polled") end')
        for rules in ('{}', "{jet_speed_limit_kmh=-1,fall_speed_limit_kmh=-1,jet_brake='on'}"):
            service = factory(lua.eval('{valid=function(o) return o~=nil end,report=function() error("reported") end,rules=%s}' % rules))
            self.assertFalse(service.active)
            service.start(lua.eval('function() error("asked for pawns") end'), lua.eval('function() return true end'))

    def test_the_module_is_packaged(self):
        from starter_update import TA_MOVEMENT_FILES
        from tools.build_client_release import RELEASE_FILES
        self.assertIn('runtime-fixes/movement_limits.lua', TA_MOVEMENT_FILES)
        self.assertIn('runtime-fixes/movement_limits.lua', RELEASE_FILES)


if __name__ == '__main__':
    unittest.main()
