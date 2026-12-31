"""T3BackEndServer#1494: the Starter sets the lobby's jet and fall limits on its own pawn, from the host's rules."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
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
        self.assertIn('player.ski_speed_limit_kmh', CLIENT_RULES)
        self.assertIn('player.flag_speed_limit_kmh', CLIENT_RULES)
        self.assertEqual(CLIENT_RULES['player.flag_air_drag'], ('on', 'off'))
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
        for rules in ('{}', "{jet_speed_limit_kmh=-1,fall_speed_limit_kmh=-1,jet_brake='on',ski_speed_limit_kmh=-1,"
                            "flag_speed_limit_kmh=-1,flag_air_drag='on'}"):
            service = factory(lua.eval('{valid=function(o) return o~=nil end,report=function() error("reported") end,rules=%s}' % rules))
            self.assertFalse(service.active)
            service.start(lua.eval('function() error("asked for pawns") end'), lua.eval('function() return true end'))

    def test_guard_retired_components_are_released_during_the_match(self):
        # T3BackEndServer#1536. Only the service can hold a retired component alive here.
        lua = LuaRuntime()
        lua.globals().factory = lua.execute((ROOT / 'runtime-fixes/movement_limits.lua').read_text(encoding='utf-8'))
        lua.execute("""
            local live,queued=true,nil
            function ExecuteInGameThreadWithDelay(ms,f) assert(ms==25 and not queued);queued=f end
            local function tick() local f=assert(queued);queued=nil;f() end
            local function address(self) return self.id end
            local function body(id,speed)
             local p={id=-id,bInitialized=true,GetAddress=address,GetClass=function()
              return {GetFullName=function() return 'Class.BP_TopazCharacter_Light_C' end}
             end}
             p.CharacterMovement={id=id,GetAddress=address,GetOwner=function() return p end,
               MaxJetpackSpeed=speed,MaxSkiSpeed=6200}
             return p
            end
            local function valid(o)
             if o and o.fault then o.fault=nil;error('temporary read failure') end
             return o and not o.invalid
            end
            local service=factory({valid=valid,report=function() end,
                                   rules={jet_speed_limit_kmh=0,ski_speed_limit_kmh=0}})
            local retired=setmetatable({},{__mode='k'})
            local current=body(1,8960)
            local parked=current.CharacterMovement
            service.start(function() return {current} end,function() return live end)
            for i=2,102 do
             current=body(i,8900+i);tick()
             local m=current.CharacterMovement
             assert(m.MaxJetpackSpeed==1e9 and m.MaxSkiSpeed==1e9)
             retired[m]=true;m.invalid=true
            end
            -- A reused address has its own original. A missing but valid body still needs restoring.
            current=body(102,8000);tick()
            parked.fault=true
            for _=1,40 do tick() end
            collectgarbage('collect')
            assert(next(retired)==nil,'retired components still held')
            assert(not parked.fault and parked.MaxJetpackSpeed==1e9)
            current.CharacterMovement.MaxSkiSpeed=7000
            live=false;tick()
            assert(not queued and parked.MaxJetpackSpeed==8960 and parked.MaxSkiSpeed==6200)
            assert(current.CharacterMovement.MaxJetpackSpeed==8000 and current.CharacterMovement.MaxSkiSpeed==7000)
        """)

    def test_guard_a_32_bit_field_is_written_once_and_restored_in_the_starter(self):
        # The game's fields are 32-bit floats: 400 km/h is stored as 11111.111328125, not 400/0.036.
        lua = LuaRuntime()
        factory = lua.execute((ROOT / 'runtime-fixes/movement_limits.lua').read_text(encoding='utf-8'))
        lua.globals().factory = factory
        lua.execute("""
            local queued
            function ExecuteInGameThreadWithDelay(_,step) queued=step end
            local function float(v) return string.unpack('f',string.pack('f',v)) end
            local raw={MaxJetpackSpeed=8960,FallingZTerminalVelocity=-8000,TerminalVelocityOverride=18000}
            local writes,live=0,true
            local p={bInitialized=true,GetAddress=function() return 1 end,
              GetClass=function() return {GetFullName=function()
                return 'BlueprintGeneratedClass /Game/X/BP_TopazCharacter_Light.BP_TopazCharacter_Light_C' end} end}
            local m=setmetatable({GetAddress=function() return 2 end,GetOwner=function() return p end,Velocity={X=0,Y=0,Z=0}},
              {__index=raw,__newindex=function(_,k,v) writes=writes+1;raw[k]=float(v) end})
            p.CharacterMovement=m
            local s=factory({valid=function(o) return o~=nil end,report=function() end,
                             rules={jet_speed_limit_kmh=400,fall_speed_limit_kmh=400}})
            s.start(function() return {p} end,function() return live end)
            assert(m.MaxJetpackSpeed==float(400/0.036))
            local first=writes
            for _=1,10 do local f=queued;queued=nil;f() end
            assert(writes==first,'rewritten every poll')
            live=false;local f=queued;queued=nil;f()
            assert(m.MaxJetpackSpeed==8960 and m.FallingZTerminalVelocity==-8000 and m.TerminalVelocityOverride==18000)
        """)

    def test_the_module_is_packaged(self):
        from starter_update import TA_MOVEMENT_FILES
        from tools.build_client_release import RELEASE_FILES
        self.assertIn('runtime-fixes/movement_limits.lua', TA_MOVEMENT_FILES)
        self.assertIn('runtime-fixes/movement_limits.lua', RELEASE_FILES)



# FIX(speed-caps-lift) T3BackEndServer#1494: the Speed caps field lifts T3's own limits for its armor on the Starter too.
class StarterSpeedCapsLift(unittest.TestCase):
    def test_guard_the_field_reads_t3_a_number_or_no_limit(self):
        from boundary_controls import SPEED_CAP_CHOICES, choice_text, parse_speed_cap, speed_cap_text
        self.assertEqual(SPEED_CAP_CHOICES[:3], ('T3', 'No limit', '50'))
        self.assertNotIn('1000', SPEED_CAP_CHOICES)
        for text, value in (('T3', 0), ('t3', 0), ('Off', 0), ('No limit', 1000), ('no limit', 1000), ('1000', 1000),
                            ('300', 300), (' 0 ', 0)):
            self.assertEqual(parse_speed_cap(text), value, text)
        for text in ('', '1001', '-5', 'fast', '3.5', '20 km/h'):
            self.assertIsNone(parse_speed_cap(text), text)
        self.assertEqual([speed_cap_text(v) for v in (0, 300, 1000)], ['T3', '300', 'No limit'])
        self.assertEqual(choice_text('speedCaps', {'light': 1000, 'medium': 300, 'heavy': 0}),
                         'Light No limit, Medium 300 km/h, Heavy T3')

    def test_guard_the_caps_start_the_module_without_rules(self):
        self.assertEqual(CLIENT.count('local playerSpeedCaps=nil'), 1)
        self.assertLess(CLIENT.index('local playerSpeedCaps=nil'), CLIENT.index('local observe_movement_limits='))
        self.assertIn("template.replace(marker, 'local playerSpeedCaps=' + pack_lua(args.speed_caps))", ENTRY)
        lua = LuaRuntime()
        lua.execute('''
            started=nil;stopped=false
            function valid(o) return o~=nil and not o.invalid end
            function same_object(a,b) return a~=nil and a==b end
            function scope() end
            function report() end
            function loadfile() return function() return function(env) seen=env
              return {start=function() started=true end} end end end
            playerRules,playerSpeedCaps=nil,nil
        ''')
        lua.execute(observer().replace('@@MOVEMENT_LIMITS@@', "'limits.lua'")
                    .replace('local observe_movement_limits', 'observe_movement_limits', 1))
        lua.execute('''
            local gs={HasAuthority=function() return false end}
            local pc={IsLocalPlayerController=function() return true end,HasAuthority=function() return false end}
            observe_movement_limits(pc,gs);assert(started==nil)
            playerSpeedCaps={light=1000,medium=0,heavy=0}
            observe_movement_limits(pc,gs)
            assert(started and seen.caps==playerSpeedCaps and next(seen.rules)==nil)
        ''')

    def test_guard_no_limit_is_not_clamped_on_the_starter(self):
        start = CLIENT.index('local predictSpeedCap=(function()')
        self.assertIn('if speed>0 and speed<1000 then limits[armor]=speed/0.036 end', CLIENT[start:start + 600])

    def test_the_starter_says_it_can_lift(self):
        self.assertEqual(CLIENT_RULES['player.speed_caps_lift'], ('on',))


if __name__ == '__main__':
    unittest.main()
