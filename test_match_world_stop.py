"""Leaving a match stops all of its code before the engine tears its world down (#833).

The retail home (phoenix_retail_menu.lua) closes a match runtime's gate as soon as the current world is not the
match's world: the gate reads it from the game viewport before each callback (the shipped UE4SS runtime never calls
the map-load hook). After that no timer, hook, frame call, key handler or begin-play handler of that match runs, and
the clean-up at home only forgets what the match held. Each test runs the real bridge code with fake UE4SS calls.
"""
from pathlib import Path
import re
import tempfile
import unittest

from lupa.lua54 import LuaRuntime

from test_retail_match_callbacks import FAKES, MENU, bridge

ROOT = Path(__file__).parent

# The UE4SS schedulers the bridge also wraps. Each fake keeps the callback, returns a known value and records what
# the wrapped callback returned, so the tests can check both the gate and that the wrapper passes values through.
MORE_FAKES = r'''
loops, notified, delayed, asyncs, returned = {}, {}, {}, {}, {}
local nativeNotify = NotifyOnNewObject
function NotifyOnNewObject(class, fn)
    if class=="/Script/Valhalla.ValProjectile" then return nativeNotify(class,fn) end
    notified[#notified+1] = fn; return "notify-handle" end
function LoopAsync(ms, fn) loops[#loops+1] = fn; return "loop-handle" end
function ExecuteWithDelay(ms, fn) delayed[#delayed+1] = fn; return "delay-handle" end
function ExecuteAsync(fn) asyncs[#asyncs+1] = fn; return "async-handle" end
function IsInGameThread() return true end
function ExecuteInGameThreadWithDelay(_, fn) timers[#timers+1] = fn; return 4242 end
function RegisterHook(path, pre, post) nativeHooks[path] = {pre=pre, post=post}; return 7, 8 end
function fire_everything()
    run_frames(1); run_timers()
    for path, hook in pairs(nativeHooks) do
        if hook.pre then returned[#returned+1] = tostring(hook.pre("context")) end
        if hook.post then hook.post("context") end
    end
    press("Escape")
    new_projectile({id="after"})
    for _, fn in ipairs(notified) do returned[#returned+1] = tostring(fn("object")) end
    for _, fn in ipairs(loops) do returned[#returned+1] = tostring(fn()) end
    local once = delayed; delayed = {}
    for _, fn in ipairs(once) do fn() end
    once = asyncs; asyncs = {}
    for _, fn in ipairs(once) do fn() end
end
'''

# A match runtime that registers one callback of every kind. Each one counts its runs in ran[kind].
EVERY_KIND = r'''
local function bump(kind) return function() ran[kind] = (ran[kind] or 0) + 1; return kind end end
local handles = {}
HANDLES[MATCH_ID] = handles
local saved = ExecuteInGameThreadWithDelay  -- saved at load, as a module might: still the gated one
handles.timer = ExecuteInGameThreadWithDelay(1000, bump("timer"))
handles.saved = saved(1000, bump("saved_timer"))
ExecuteInGameThreadAfterFrames(1, bump("frame"))
handles.hook = {RegisterHook("/Script/Fixture.Fixture:Tick", bump("hook_pre"), bump("hook_post"))}
WatchKey(PC, Key.ESCAPE, bump("key"))
NotifyOnNewObject("/Script/Valhalla.ValProjectile",bump("new_projectile"))
handles.notify = NotifyOnNewObject("/Script/Engine.Actor", bump("new_object"))
for _, name in ipairs({"RegisterKeyBind", "RegisterKeyBindAsync", "LoopAsync", "ExecuteAsync", "ExecuteWithDelay"}) do
    local ok, why = pcall(_ENV[name], 100, bump(name))
    refused[name] = not ok and tostring(why)
end
PhoenixStopPlayerRoll = function() cleanup_calls[#cleanup_calls+1] = MATCH_ID .. ":roll" end
PhoenixStopVehicleExit = function() cleanup_calls[#cleanup_calls+1] = MATCH_ID .. ":exit" end
loads[MATCH_ID] = (loads[MATCH_ID] or 0) + 1
'''

KINDS = ['timer', 'saved_timer', 'frame', 'hook_pre', 'hook_post', 'key', 'new_projectile', 'new_object']


def registration():
    """The bottom of the menu that registers the map-load stop, as the game loads it."""
    start = MENU.index('-- FIX(match-world-stop) #833: the map-load stop is registered')
    return MENU[start:MENU.index('report("BRIDGE_LOADED")', start)]


class MatchWorldStopTests(unittest.TestCase):
    FIRST, SECOND = 'a' * 32, 'b' * 32

    def lua(self, script=EVERY_KIND, *, hook=True, clock=None, menu_tick=False):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for match in (self.FIRST, self.SECOND):
            (Path(folder.name) / f'match-{match}.lua').write_text(
                f'local MATCH_ID = {match!r}\n' + script, encoding='utf-8')
        lua = LuaRuntime()
        lua.execute(FAKES)
        lua.execute(MORE_FAKES)
        lua.execute('ran, loads, cleanup_calls, stopHooks, HANDLES, refused = {}, {}, {}, {}, {}, {}\n'
                    'function read() end\nfunction open_menu() end\nfunction valid(o) return o ~= nil end\n')
        if hook:
            lua.execute('function RegisterLoadMapPreHook(fn) stopHooks[#stopHooks+1] = fn end')
        if clock:
            lua.execute(clock)  # before the bridge, which keeps os.clock as it finds it
        tick = ''
        if menu_tick:
            tick = MENU[MENU.index('local function tick()'):MENU.index('local function schedule()')]
            tick = tick.replace('@@HOME_SCENE@@', 'nil') + '\nmenu_tick = tick\n'
        lua.execute(bridge(Path(folder.name).as_posix()) + '\n' + tick + registration() + r'''
function start_match(id)
    retailMatch = {id=id, started=0}
    install_match_runtime(retailMatch)
end
function join_world(id, key)
    start_match(id)
    check_retail_match({}, false, key)
end
function current() return retailMatch end
function close_trail() if trail then trail:close(); trail = nil end end
function request_match(id, homeKey)
    retailMatch = {id=id, started=0, homeKey=homeKey}
    install_match_runtime(retailMatch)
end
function world_loaded() note_world_loaded() end
function load_map()
    local results = {}
    for _, fn in ipairs(stopHooks) do results[#results+1] = select("#", fn("engine", "context", "url")) end
    return table.unpack(results)
end
''')
        self.addCleanup(lua.globals().close_trail)  # Release the Windows handle even on a failed assertion.
        return lua

    @staticmethod
    def lines(lua):
        reports = lua.globals().reports
        return [reports[i] for i in range(1, len(reports) + 1)]

    @staticmethod
    def ran(lua):
        return dict(lua.globals().ran)

    def test_map_load_stops_every_kind_of_match_callback_before_teardown(self):
        lua = self.lua()
        lua.execute(f'join_world("{self.FIRST}", "world-1")')
        # One callback runs while the match is in its world: the stop line names it.
        lua.execute('nativeHooks["/Script/Fixture.Fixture:Tick"].pre("context")')
        self.assertEqual(self.ran(lua), {'hook_pre': 1})
        lua.execute('ran = {}; returned = {}')
        # The engine starts loading home: the stop runs before the world is torn down.
        lua.execute('load_map(); fire_everything()')
        self.assertEqual(self.ran(lua), {})
        g = lua.globals()
        # A dropped new-object notification asks UE4SS to stop calling it.
        self.assertEqual(list(g.returned.values()).count('true'), 1)
        lines = self.lines(lua)
        stop = [line for line in lines if line.startswith('RETAIL_MATCH_WORLD_STOP|')]
        self.assertEqual(len(stop), 2)
        self.assertTrue(stop[0].startswith('RETAIL_MATCH_WORLD_STOP|before|reason=load_map|last=client.lua:'))
        self.assertTrue(stop[0].endswith('|thread=game'))
        self.assertEqual(stop[1], 'RETAIL_MATCH_WORLD_STOP|after|reason=load_map')
        dropped = [line for line in lines if line.startswith('RETAIL_MATCH_CALLBACK_DROPPED|')]
        # Logged once per part: where the callback was written and what kind it is.
        kinds = sorted(re.search(r'part=(.*?)\|', line)[1].rsplit(' ', 1)[-1] for line in dropped)
        # The key watch closes with the match without running a callback, so it drops none.
        self.assertEqual(kinds, sorted(['timer', 'frame', 'hook', 'new_projectile', 'new_object']))
        self.assertTrue(all(line.endswith('|reason=load_map') for line in dropped))
        self.assertTrue(all(re.search(r'part=(client\.lua:\d+ \w+|new_projectile)\|', line) for line in dropped))
        lua.execute('fire_everything()')
        self.assertEqual(len([line for line in self.lines(lua) if 'CALLBACK_DROPPED' in line]), len(dropped))

    def test_wrappers_keep_handles_return_values_and_both_hook_callbacks(self):
        lua = self.lua()
        lua.execute(f'join_world("{self.FIRST}", "world-1"); fire_everything()')
        g = lua.globals()
        self.assertEqual(set(self.ran(lua)), set(KINDS))
        h = g.HANDLES[self.FIRST]
        self.assertEqual((h.timer, h.saved, h.notify), (4242, 4242, 'notify-handle'))
        self.assertEqual((h.hook[1], h.hook[2]), (7, 8))
        # A running callback's own return value reaches UE4SS unchanged.
        self.assertIn('hook_pre', list(g.returned.values()))
        self.assertIn('new_object', list(g.returned.values()))

    def test_the_map_load_hook_is_registered_once_and_returns_nothing(self):
        lua = self.lua()
        g = lua.globals()
        self.assertEqual(len(g.stopHooks), 1)
        self.assertIn('RETAIL_MATCH_WORLD_STOP_READY', self.lines(lua))
        lua.execute(f'join_world("{self.FIRST}", "world-1")')
        # A value returned from the hook would replace the engine's own map load.
        self.assertEqual(lua.execute('return load_map()'), 0)
        # An error inside the stop never reaches the map load either.
        lua.execute(f'poll(true, {{}}, "home"); join_world("{self.SECOND}", "world-2")')
        self.assertEqual(lua.execute(
            'local real = tostring; tostring = function() error("boom") end\n'
            'local n = select("#", stopHooks[1]("engine")); tostring = real; return n'), 0)

    def test_without_the_map_load_hook_the_menu_says_so_and_stops_late(self):
        lua = self.lua(hook=False)
        self.assertIn('RETAIL_MATCH_WORLD_STOP_UNAVAILABLE|missing', self.lines(lua))
        lua.execute(f'join_world("{self.FIRST}", "world-1"); fire_everything(); ran = {{}}')
        lua.execute('poll(true, {}, "home")')
        self.assertIn('RETAIL_MATCH_WORLD_STOP|after|reason=world_changed', self.lines(lua))
        self.assertIn('RETAIL_MATCH_RETURNED', self.lines(lua))
        lua.execute('fire_everything()')
        self.assertEqual(self.ran(lua), {})

    def test_loading_into_the_match_keeps_the_new_match_running(self):
        lua = self.lua()
        # Joined from home, not yet in the match world: the load that takes it there must not stop it.
        lua.execute(f'start_match("{self.FIRST}")')
        lua.execute('load_map(); fire_everything()')
        self.assertEqual(set(self.ran(lua)), set(KINDS))
        self.assertFalse(any(line.startswith('RETAIL_MATCH_WORLD_STOP|') for line in self.lines(lua)))

    def test_home_timers_live_through_every_map_load(self):
        # The menu schedules with the real UE4SS call, not through a match's env: the stop never drops it.
        lua = self.lua()
        lua.execute(r'''
            home = 0
            local function tick() home = home + 1; ExecuteInGameThreadWithDelay(80, tick) end
            ExecuteInGameThreadWithDelay(80, tick)
        ''')
        lua.execute(f'run_timers(); join_world("{self.FIRST}", "world-1"); run_timers()')
        lua.execute('load_map(); run_timers(); poll(true, {}, "home"); run_timers(); load_map(); run_timers()')
        self.assertEqual(lua.globals().home, 5)  # one run per run_timers()

    def test_clean_up_after_the_world_is_gone_only_forgets(self):
        lua = self.lua()
        lua.execute(f'join_world("{self.FIRST}", "world-1"); load_map(); poll(true, {{}}, "home")')
        g = lua.globals()
        # No camera roll clean-up on the gone world; the exit key row in the default input settings is removed.
        self.assertEqual(list(g.cleanup_calls.values()), [f'{self.FIRST}:exit'])
        self.assertEqual(g.unregistered, 1)
        lines = self.lines(lua)
        self.assertIn('RETAIL_MATCH_RETURNED', lines)
        self.assertEqual(len([line for line in lines if line.startswith('RETAIL_MATCH_CALLBACKS_DROPPED|')]), 0)
        # A match left while its world is still there (cancel before travel) still cleans up as before.
        lua.execute(f'''
            cleanup_calls = {{}}
            join_world("{self.SECOND}", "world-2")
            fire_everything(); load_map(); fire_everything(); poll(true, {{}}, "home")
        ''')
        self.assertEqual(list(g.cleanup_calls.values()), [f'{self.SECOND}:exit'])
        summary = [line for line in self.lines(lua) if line.startswith('RETAIL_MATCH_CALLBACKS_DROPPED|')]
        self.assertEqual(len(summary), 1)
        self.assertIn(' hook=2', summary[0])

    def test_cancelled_match_with_its_world_alive_keeps_its_clean_up(self):
        lua = self.lua()
        lua.execute(f'''
            join_world("{self.FIRST}", "world-1")
            function read(name) if name == "match-cancel.txt" then return "{self.FIRST}\\n" end end
            poll(false, {{}}, "world-1")
        ''')
        g = lua.globals()
        self.assertEqual(list(g.cleanup_calls.values()), [f'{self.FIRST}:roll', f'{self.FIRST}:exit'])

    def test_rejoin_and_match_to_match_bring_every_service_back_once(self):
        lua = self.lua()
        first, second = self.FIRST, self.SECOND
        # Join, leave, rejoin the same map in one game process.
        lua.execute(f'''
            join_world("{first}", "world-1"); fire_everything()
            load_map(); poll(true, {{}}, "home"); fire_everything()
            lastRetailMatch = nil
            join_world("{second}", "world-1b"); ran = {{}}; fire_everything()
        ''')
        g = lua.globals()
        self.assertEqual(self.ran(lua), {kind: 1 for kind in KINDS})
        self.assertEqual(dict(g.loads), {first: 1, second: 1})
        self.assertEqual(len(g.nativeProjectile), 1)
        # The match loads another match world without going home: one fresh runtime there, the old one silent.
        lua.execute('ran = {}; load_map(); poll(false, {}, "world-2"); fire_everything()')
        self.assertEqual(self.ran(lua), {kind: 1 for kind in KINDS})
        self.assertEqual(dict(g.loads), {first: 1, second: 2})
        self.assertIn('RETAIL_MATCH_WORLD_CHANGED', self.lines(lua))
        self.assertEqual(lua.execute('return current().worldKey'), 'world-2')
        # The next tick in the same world changes nothing.
        lua.execute('ran = {}; poll(false, {}, "world-2"); fire_everything()')
        self.assertEqual(dict(g.loads), {first: 1, second: 2})
        self.assertEqual(self.ran(lua), {kind: 1 for kind in KINDS if kind not in ('timer', 'saved_timer',
                                                                                  'frame', 'delay', 'async')})
        self.assertFalse(any(line.startswith('RETAIL_MATCH_RETURNED') for line in self.lines(lua)[-3:]))

    # The game viewport outlives every map; its World follows the engine's current world. A player controller
    # reports the world it is in.
    VIEWPORT = r'''
VIEWPORT = {}
function FindFirstOf(name) if name == "GameViewportClient" then return VIEWPORT end end
function world(address, name, driver)
    name = name or ("World /Game/Maps/Map" .. address)
    driver = driver or ("IpNetDriver /Engine/Transient.IpNetDriver_" .. address)
    return {GetAddress=function() return address end, GetFullName=function() return name end,
            NetDriver={GetFullName=function() return driver end}}
end
function player(w) return {GetWorld=function() return w end} end
'''

    # Each read of the clock is a new millisecond, so every callback reads the viewport.
    TICKING = 'local t = 0; os.clock = function() t = t + 1; return t end'

    def viewport_lua(self, clock=TICKING):
        lua = self.lua(hook=False, clock=clock)  # as shipped: the UE4SS runtime never calls the map-load hook
        lua.execute(self.VIEWPORT)
        return lua

    def test_world_check_reads_the_viewport_once_a_millisecond_and_never_keeps_left(self):
        lua = self.viewport_lua(clock='CLOCK = 1; os.clock = function() return CLOCK end')
        lua.execute(f'''
            reads = 0
            VIEWPORT.World = world(1)
            request_match("{self.FIRST}", "home@1")
            MATCH = world(2); VIEWPORT.World = MATCH
            poll(false, player(MATCH), "match@2")
            setmetatable(VIEWPORT, {{__index=function(_, key) if key == "World" then reads = reads + 1; return CURRENT end end}})
            CURRENT = MATCH; VIEWPORT.World = nil
            for _ = 1, 50 do nativeHooks["/Script/Fixture.Fixture:Tick"].pre("context") end
        ''')
        g = lua.globals()
        self.assertEqual(self.ran(lua), {'hook_pre': 50})
        self.assertEqual(g.reads, 1)
        # The next millisecond reads again and sees the leave; a "left" answer is never reused.
        lua.execute('CURRENT = world(3); CLOCK = 2; nativeHooks["/Script/Fixture.Fixture:Tick"].pre("context")')
        self.assertEqual(self.ran(lua), {'hook_pre': 50})
        self.assertEqual(g.reads, 2)
        self.assertTrue(any(line.startswith('RETAIL_MATCH_WORLD_STOP|before|reason=world_left')
                            for line in self.lines(lua)))

    def test_a_new_world_made_at_the_match_worlds_freed_address_counts_as_left(self):
        # The engine frees the match world before it makes home, and home can be made at the same address.
        lua = self.viewport_lua()
        lua.execute(f'''
            VIEWPORT.World = world(1)
            request_match("{self.FIRST}", "home@1")
            MATCH = world(2, "World /Game/Maps/Community/Match/Match_P.Match_P"); VIEWPORT.World = MATCH
            poll(false, player(MATCH), "match@2")
            nativeHooks["/Script/Fixture.Fixture:Tick"].pre("context")
        ''')
        self.assertEqual(self.ran(lua), {'hook_pre': 1})
        lua.execute('ran = {}; VIEWPORT.World = world(2, "World /Game/Maps/Community/Home/Home_P.Home_P"); '
                    'fire_everything()')
        self.assertEqual(self.ran(lua), {})
        self.assertTrue(any(line.startswith('RETAIL_MATCH_WORLD_STOP|before|reason=world_left')
                            for line in self.lines(lua)))
        self.assertEqual(lua.execute('return current().worldName'),
                         'World /Game/Maps/Community/Match/Match_P.Match_P|IpNetDriver /Engine/Transient.IpNetDriver_2')

    def test_the_same_map_again_at_the_same_address_or_a_shut_net_driver_counts_as_left(self):
        name = 'World /Game/Maps/Community/Match/Match_P.Match_P'
        for leave in (f'VIEWPORT.World = world(2, "{name}", "IpNetDriver /Engine/Transient.IpNetDriver_9")',
                      'MATCH.NetDriver = nil'):  # the teardown shuts the driver down before the actors go
            with self.subTest(leave=leave):
                lua = self.viewport_lua()
                lua.execute(f'''
                    VIEWPORT.World = world(1)
                    request_match("{self.FIRST}", "home@1")
                    MATCH = world(2, "{name}"); VIEWPORT.World = MATCH
                    poll(false, player(MATCH), "match@2")
                    {leave}
                    fire_everything()
                ''')
                self.assertEqual(self.ran(lua), {})
        # With its net driver shut, the world is not the next match world: no fresh runtime in it.
        lua.execute('poll(false, player(VIEWPORT.World), "match@2"); fire_everything()')
        self.assertNotIn('RETAIL_MATCH_WORLD_CHANGED', self.lines(lua))

    def test_following_the_host_to_its_next_map_restarts_the_match_once_in_the_new_world(self):
        # The engine shuts the old world's net driver down when it starts connecting to the host's next map and
        # keeps the old world running for that second. The match stops there and restarts only in the next world.
        lua = self.viewport_lua()
        lua.execute(f'''
            VIEWPORT.World = world(1)
            request_match("{self.FIRST}", "home@1")
            FIRST_MAP = world(2); VIEWPORT.World = FIRST_MAP
            poll(false, player(FIRST_MAP), "map1@2")
            FIRST_MAP.NetDriver = nil
            ran = {{}}; fire_everything()
            for _ = 1, 3 do poll(false, player(FIRST_MAP), "map1@2"); fire_everything() end
        ''')
        g = lua.globals()
        self.assertEqual(self.ran(lua), {})
        self.assertEqual(dict(g.loads), {self.FIRST: 1})
        lines = self.lines(lua)
        self.assertNotIn('RETAIL_MATCH_WORLD_CHANGED', lines)
        self.assertNotIn('RETAIL_MATCH_WORLD_KEPT', lines)
        lua.execute('SECOND_MAP = world(4); VIEWPORT.World = SECOND_MAP; poll(false, player(SECOND_MAP), "map2@4")\n'
                    'ran = {}; fire_everything(); poll(false, player(SECOND_MAP), "map2@4")')
        self.assertEqual(dict(g.loads), {self.FIRST: 2})
        self.assertEqual(self.ran(lua), {kind: 1 for kind in KINDS})
        self.assertEqual(self.lines(lua).count('RETAIL_MATCH_WORLD_CHANGED'), 1)
        self.assertNotIn('RETAIL_MATCH_WORLD_KEPT', self.lines(lua))
        # Between worlds (no world at all), the menu waits too.
        lua.execute('VIEWPORT.World = nil; fire_everything(); poll(false, player(SECOND_MAP), "map2@4")')
        self.assertEqual(dict(g.loads), {self.FIRST: 2})

    def test_rotation_waits_for_the_player_before_restarting_the_match(self):
        for address in (4, 2):  # A new net driver can accompany reuse of the same map and address.
            with self.subTest(address=address):
                lua = self.viewport_lua()
                lua.execute(f'''
                    A = world(2); VIEWPORT.World = A; world_loaded()
                    request_match("{self.FIRST}", "home@1"); poll(false, player(A), "map@2")
                    B = world({address}, nil, "next driver")
                    -- Model wrappers that compare equal by address even after a change of driver.
                    local mt = {{__eq=function(a,b) return a:GetAddress() == b:GetAddress() end}}
                    setmetatable(A, mt); setmetatable(B, mt)
                    VIEWPORT.World = B; world_loaded()
                    ran = {{}}; fire_everything()
                    for _ = 1, 4 do poll(false, player(A), "map@2"); fire_everything() end
                ''')
                g = lua.globals()
                self.assertEqual(dict(g.loads), {self.FIRST: 1})
                self.assertEqual(self.ran(lua), {})
                self.assertEqual((len(g.timers), len(g.queued)), (0, 0))
                self.assertEqual(lua.execute('return current().worldGone'), 'world_left')
                lua.execute(f'poll(false, player(B), "map@{address}"); fire_everything(); '
                            f'poll(false, player(B), "map@{address}")')
                self.assertEqual(self.ran(lua), {kind: 1 for kind in KINDS})
                self.assertEqual(dict(g.loads), {self.FIRST: 2})
                self.assertEqual(g.unregistered, 1)
                self.assertEqual(lua.execute('return current().worldAddress'), address)
                self.assertEqual(self.lines(lua).count('RETAIL_MATCH_WORLD_CHANGED'), 1)
                self.assertNotIn('RETAIL_MATCH_WORLD_CHECK_UNAVAILABLE', self.lines(lua))

    def rotating_menu(self, clock=TICKING):
        lua = self.lua(hook=False, clock=clock, menu_tick=True)
        lua.execute(self.VIEWPORT + r'''
            savedGraphics, gameplay, widgets, MENU_WORLD = {}, {}, {}, "Map1"
            layout = {GetViewportSize=function() return {X=0,Y=0} end}
            system = {IsStandalone=function(_, pc) return pc == home end}
            function publish_panel_page() end
            function expire_display(pc) used[#used+1] = pc.name end
            function FindAllOf(name) if name == "PlayerController" then return players end end
            function local_player(name, w)
                local pc = player(w)
                pc.name, pc.IsLocalPlayerController = name, function() return true end
                return pc
            end
            A, B, HOME = world(2), world(4), world(1)
            old, fresh, home = local_player("A", A), local_player("B", B), local_player("home", HOME)
            VIEWPORT.World, players, used = A, {old}, {}
        ''')
        lua.execute(f'request_match("{self.FIRST}", "home@1"); menu_tick(); menu_tick()')
        self.assertEqual(list(lua.globals().used.values()), ['A', 'A'])
        self.assertEqual(dict(lua.globals().loads), {self.FIRST: 1})
        return lua

    def test_menu_picks_the_new_local_player_in_either_order(self):
        for players in ('{old, fresh}', '{fresh, old}'):
            with self.subTest(players=players):
                lua = self.rotating_menu()
                lua.execute('used = {}; VIEWPORT.World = B; menu_tick(); fire_everything()')
                self.assertEqual(list(lua.globals().used.values()), [])
                self.assertEqual(self.ran(lua), {})
                lua.execute('players = ' + players + '; menu_tick(); menu_tick(); fire_everything()')
                self.assertEqual(list(lua.globals().used.values()), ['B', 'B'])
                self.assertEqual(lua.execute('return current().worldAddress'), 4)
                self.assertEqual(self.lines(lua).count('RETAIL_MATCH_WORLD_CHANGED'), 1)
                self.assertNotIn('RETAIL_MATCH_WORLD_KEPT', self.lines(lua))
                self.assertEqual(self.ran(lua), {kind: 1 for kind in KINDS})

    def test_menu_waits_through_travel_then_returns_home_without_loading_the_old_match(self):
        lua = self.rotating_menu()
        lua.execute('''
            used = {}; VIEWPORT.World = nil; menu_tick(); fire_everything()
            VIEWPORT.World = HOME
            for _ = 1, 10 do menu_tick() end
            players = {old, home}; menu_tick(); fire_everything()
        ''')
        g = lua.globals()
        self.assertEqual(list(g.used.values()), ['home'])
        self.assertEqual(dict(g.loads), {self.FIRST: 1})
        self.assertEqual(self.ran(lua), {})
        self.assertEqual(list(g.cleanup_calls.values()), [self.FIRST + ':exit'])
        self.assertEqual(self.lines(lua).count('RETAIL_MATCH_RETURNED'), 1)
        self.assertNotIn('RETAIL_MATCH_WORLD_CHANGED', self.lines(lua))

    def test_menu_world_change_supersedes_a_cached_answer_in_the_same_tick(self):
        lua = self.rotating_menu(clock='os.clock = function() return 1 end')
        lua.execute('''
            nativeHooks["/Script/Fixture.Fixture:Tick"].pre("context")
            ran = {}; VIEWPORT.World = B; menu_tick(); fire_everything()
        ''')
        self.assertEqual(self.ran(lua), {})
        lua.execute('''
            function old:GetWorld() error("retired") end
            players = {old, fresh}; menu_tick(); fire_everything()
        ''')
        self.assertEqual(self.ran(lua), {kind: 1 for kind in KINDS})
        self.assertEqual(lua.execute('return current().worldAddress'), 4)

    LOST_VIEWPORT = '''
        local alive = valid
        function valid(o) return o ~= VIEWPORT and alive(o) end
        function FindFirstOf() end
        function restore_viewport()
            valid = alive
            function FindFirstOf(name) if name == "GameViewportClient" then return VIEWPORT end end
        end
    '''

    def test_menu_cannot_revive_the_departing_player_when_the_viewport_disappears(self):
        for players in ('{old, fresh}', '{fresh, old}'):
            for reuse in (False, True):
                with self.subTest(players=players, reuse=reuse):
                    lua = self.rotating_menu()
                    if reuse:
                        lua.execute('B = world(2, nil, "next driver"); fresh = local_player("B", B)')
                    lua.execute('used = {}; VIEWPORT.World = B; menu_tick(); fire_everything()')
                    lua.execute(self.LOST_VIEWPORT + 'for _=1,5 do menu_tick(); fire_everything() end')
                    g = lua.globals()
                    self.assertEqual(dict(g.loads), {self.FIRST: 1})
                    self.assertEqual(list(g.used.values()), [])
                    self.assertEqual(self.ran(lua), {})
                    lua.execute('players = ' + players + '; for _=1,5 do menu_tick() end; fire_everything()')
                    self.assertEqual(list(g.used.values()), ['B'] * 5)
                    self.assertEqual(dict(g.loads), {self.FIRST: 2})
                    self.assertEqual(self.ran(lua), {kind: 1 for kind in KINDS})
                    lua.execute('restore_viewport(); menu_tick(); menu_tick()')
                    self.assertEqual(self.lines(lua).count('RETAIL_MATCH_WORLD_CHANGED'), 1)

    def test_menu_trusts_a_returned_viewport_including_the_previous_map(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                lua = self.rotating_menu()
                lua.execute('used = {}; VIEWPORT.World = B; menu_tick(); fire_everything()')
                lua.execute(self.LOST_VIEWPORT + 'menu_tick()')
                if restart:
                    lua.execute('players = {fresh}; menu_tick()')
                lua.execute('restore_viewport(); VIEWPORT.World = A; players = {fresh, old}; '
                            'menu_tick(); menu_tick(); fire_everything()')
                self.assertEqual(list(lua.globals().used.values()), (['B'] if restart else []) + ['A', 'A'])
                self.assertEqual(self.lines(lua).count('RETAIL_MATCH_WORLD_CHANGED'), 1 + int(restart))
                self.assertEqual(self.ran(lua), {kind: 1 for kind in KINDS})

    def test_menu_returns_home_when_old_driver_shuts_down_without_a_viewport(self):
        lua = self.rotating_menu()
        lua.execute('used = {}; VIEWPORT.World = B; menu_tick(); fire_everything()')
        lua.execute(self.LOST_VIEWPORT + '''
            A.NetDriver = nil; menu_tick()
            HOME = world(2, "World /Game/Maps/Map1"); HOME.NetDriver = nil
            home = local_player("home", HOME); players = {old, home}; menu_tick(); fire_everything()
        ''')
        self.assertEqual(list(lua.globals().used.values()), ['home'])
        self.assertEqual(dict(lua.globals().loads), {self.FIRST: 1})
        self.assertIn('RETAIL_MATCH_RETURNED', self.lines(lua))
        self.assertEqual(self.ran(lua), {})

    def test_menu_rechecks_a_returned_viewport_even_at_the_same_address(self):
        lua = self.rotating_menu()
        lua.execute('''
            B = world(2, nil, "new driver"); fresh = local_player("B", B)
            VIEWPORT.World = B; menu_tick(); fire_everything()
        ''')
        lua.execute(self.LOST_VIEWPORT + '''
            players = {fresh}; menu_tick()
            restore_viewport(); VIEWPORT.World = A; players = {fresh, old}
            menu_tick(); menu_tick(); fire_everything()
        ''')
        self.assertEqual(self.lines(lua).count('RETAIL_MATCH_WORLD_CHANGED'), 2)
        self.assertEqual(self.ran(lua), {kind: 1 for kind in KINDS})
        self.assertIsNone(lua.eval('current().worldGone'))

    def test_menu_keeps_the_player_world_fallback_without_a_viewport(self):
        lua = self.rotating_menu()
        lua.execute('''
            local alive = valid
            function valid(o) return o ~= VIEWPORT and alive(o) end
            function FindFirstOf() end
            used = {}; players = {fresh}; menu_tick(); fire_everything()
        ''')
        self.assertEqual(list(lua.globals().used.values()), ['B'])
        self.assertEqual(self.ran(lua), {kind: 1 for kind in KINDS})
        self.assertIn('RETAIL_MATCH_WORLD_CHECK_UNAVAILABLE', self.lines(lua))
        self.assertEqual(self.lines(lua).count('RETAIL_MATCH_WORLD_CHANGED'), 1)

    def test_home_says_once_that_it_is_connecting_before_the_match_world(self):
        lua = self.viewport_lua()
        lua.execute(f'''
            match_states = {{}}
            HOME = world(1); VIEWPORT.World = HOME
            request_match("{self.FIRST}", "home@1")
            poll(false, player(HOME), "home@1"); poll(false, player(HOME), "home@1")
            MATCH = world(2); VIEWPORT.World = MATCH
            poll(false, player(MATCH), "match@2"); poll(false, player(MATCH), "match@2")
        ''')
        lines = self.lines(lua)
        self.assertEqual(lines.count('RETAIL_MATCH_CONNECTING'), 1)
        self.assertLess(lines.index('RETAIL_MATCH_CONNECTING'), lines.index('RETAIL_MATCH_ENTERED'))
        states = lua.globals().match_states
        self.assertEqual([states[i] for i in range(1, len(states) + 1)], ['CONNECTING', 'PLAYING'])

    def test_an_unreadable_viewport_or_a_half_loaded_world_counts_as_left(self):
        for leave in (# the viewport is gone and none can be found
                      'function FindFirstOf() end; local real = valid; valid = function(o) return o ~= VIEWPORT and real(o) end',
                      'VIEWPORT.World = nil', 'VIEWPORT.World = world(7)',
                      'MATCH.GetFullName = function() error("unreadable") end'):  # its identity cannot be read
            with self.subTest(leave=leave):
                lua = self.viewport_lua()
                lua.execute(f'''
                    VIEWPORT.World = world(1)
                    request_match("{self.FIRST}", "home@1")
                    MATCH = world(2); VIEWPORT.World = MATCH
                    poll(false, player(MATCH), "match@2")
                    {leave}
                    fire_everything()
                ''')
                self.assertEqual(self.ran(lua), {})

    def test_leaving_stops_the_match_from_the_world_check_without_the_map_load_hook(self):
        # The order of the crash: join from home, leave, the engine loads home and runs queued match callbacks in
        # the same frame, before the menu ticks there.
        lua = self.viewport_lua()
        lua.execute(f'''
            HOME = world(1); VIEWPORT.World = HOME
            request_match("{self.FIRST}", "home@1")
            -- Connecting: the home world already reports a client net mode. This is not the match world.
            poll(false, player(HOME), "home@1")
        ''')
        self.assertNotIn('RETAIL_MATCH_ENTERED', self.lines(lua))
        tick = 'nativeHooks["/Script/Fixture.Fixture:Tick"].pre("context")'
        lua.execute('MATCH = world(2); VIEWPORT.World = MATCH; ' + tick)
        self.assertEqual(self.ran(lua), {'hook_pre': 1})
        lua.execute('poll(false, player(MATCH), "match@2"); ' + tick)
        self.assertIn('RETAIL_MATCH_ENTERED', self.lines(lua))
        self.assertEqual(self.ran(lua), {'hook_pre': 2})
        self.assertEqual(lua.execute('return current().worldAddress'), 2)
        self.assertFalse(any(line.startswith(('RETAIL_MATCH_WORLD_STOP|', 'RETAIL_MATCH_WORLD_CHANGED',
                                              'RETAIL_MATCH_WORLD_CHECK_UNAVAILABLE', 'RETAIL_MATCH_CALLBACK_DROPPED'))
                             for line in self.lines(lua)))
        # Leave: between worlds, then home is up and the queued timers run in that frame. No menu tick yet.
        lua.execute('ran = {}; VIEWPORT.World = nil; ' + tick + '; VIEWPORT.World = world(3); fire_everything()')
        self.assertEqual(self.ran(lua), {})
        lines = self.lines(lua)
        stop = [line for line in lines if line.startswith('RETAIL_MATCH_WORLD_STOP|')]
        self.assertEqual(len(stop), 2)
        self.assertTrue(stop[0].startswith('RETAIL_MATCH_WORLD_STOP|before|reason=world_left|last=client.lua:'))
        dropped = [line for line in lines if line.startswith('RETAIL_MATCH_CALLBACK_DROPPED|')]
        self.assertTrue(dropped and all(line.endswith('|reason=world_left') for line in dropped))
        lua.execute('poll(true, player(VIEWPORT.World), "home@3")')
        self.assertIn('RETAIL_MATCH_RETURNED', self.lines(lua))
        self.assertNotIn('RETAIL_MATCH_WORLD_CHANGED', self.lines(lua))

    def test_world_check_left_off_when_the_viewport_cannot_say(self):
        for setup in ('function FindFirstOf() end',                       # no viewport
                      'VIEWPORT.World = world(9)'):                       # not the player\'s world
            with self.subTest(setup=setup):
                lua = self.viewport_lua()
                lua.execute(f'''
                    HOME = world(1); VIEWPORT.World = HOME
                    request_match("{self.FIRST}", "home@1")
                    MATCH = world(2); VIEWPORT.World = MATCH
                    {setup}
                    poll(false, player(MATCH), "match@2")
                    VIEWPORT.World = world(5); fire_everything()
                ''')
                self.assertIn('RETAIL_MATCH_WORLD_CHECK_UNAVAILABLE', self.lines(lua))
                # The match keeps running; the menu tick's world change check is then the stop.
                self.assertEqual(set(self.ran(lua)), set(KINDS))

    def test_first_line_in_a_new_world_comes_before_any_menu_call_and_stops_the_match(self):
        lua = self.viewport_lua()
        lua.execute(f'''
            HOME = world(1); VIEWPORT.World = HOME; world_loaded()
            request_match("{self.FIRST}", "home@1")
            MATCH = world(2); VIEWPORT.World = MATCH; world_loaded()
            poll(false, player(MATCH), "match@2"); world_loaded()
        ''')
        self.assertEqual([line for line in self.lines(lua) if line.startswith('WORLD_LOADED')], ['WORLD_LOADED'] * 2)
        lua.execute('VIEWPORT.World = nil; world_loaded()')
        lines = self.lines(lua)
        self.assertEqual(lines[-3], 'WORLD_LOADED|none')
        self.assertTrue(lines[-2].startswith('RETAIL_MATCH_WORLD_STOP|before|reason=world_left'))
        lua.execute('VIEWPORT.World = world(3); world_loaded()')
        self.assertEqual(self.lines(lua)[-1], 'WORLD_LOADED')
        lua.execute('fire_everything()')
        self.assertEqual(self.ran(lua), {})

    def test_rotation_found_by_the_world_check_brings_one_fresh_runtime(self):
        lua = self.viewport_lua()
        lua.execute(f'''
            VIEWPORT.World = world(1)
            request_match("{self.FIRST}", "home@1")
            FIRST_MAP = world(2); VIEWPORT.World = FIRST_MAP
            poll(false, player(FIRST_MAP), "map1@2")
            SECOND_MAP = world(4); VIEWPORT.World = SECOND_MAP; ran = {{}}; fire_everything()
        ''')
        self.assertEqual(self.ran(lua), {})
        lua.execute('poll(false, player(SECOND_MAP), "map2@4"); ran = {}; fire_everything()')
        self.assertIn('RETAIL_MATCH_WORLD_CHANGED', self.lines(lua))
        self.assertEqual(self.ran(lua), {kind: 1 for kind in KINDS})
        self.assertEqual(dict(lua.globals().loads), {self.FIRST: 2})
        self.assertEqual(lua.execute('return current().worldAddress'), 4)

    def test_match_code_reaches_callbacks_only_through_the_gated_env(self):
        # A match runtime and every module it loads resolve these names in the env the bridge gives them. Reaching
        # the real ones another way (_G, rawget, require, dofile, an env-less load) would bypass the gate.
        gated = {'RegisterHook', 'UnregisterHook', 'RegisterKeyBind', 'ExecuteInGameThread',
                 'ExecuteInGameThreadWithDelay', 'ExecuteInGameThreadAfterFrames', 'RegisterBeginPlayPostHook',
                 'NotifyOnNewObject', 'LoopAsync', 'ExecuteWithDelay', 'ExecuteAsync'}
        schedulers = re.compile(r'\b(Register\w*Hook|Register\w*Callback|NotifyOnNewObject|LoopAsync|ExecuteWithDelay|'
                                r'ExecuteAsync|ExecuteInGameThread\w*|RegisterKeyBind\w*|RegisterCustomEvent|'
                                r'RegisterConsoleCommand\w*)\b')
        bypass = re.compile(r'\b_G\b|rawget\(\s*_G|\brequire\s*\(|\bdofile\s*\(|\bsetfenv\b|getfenv\b')
        files = [ROOT / 'lua/client.lua', *sorted((ROOT / 'runtime-fixes').glob('*.lua')),
                 *(path for path in sorted((ROOT / 'lua').glob('*.lua'))
                   if path.name not in ('client.lua', 'phoenix_retail_menu.lua'))]
        for path in files:
            text = path.read_text(encoding='utf-8')
            code = '\n'.join(line.split('--', 1)[0] for line in text.splitlines())
            self.assertIsNone(bypass.search(code), path.name)
            used = set(schedulers.findall(code)) - {'UnregisterHook'}
            self.assertLessEqual(used, gated, path.name)
        # The bridge loads every module of a match into that match's env.
        self.assertIn('env.loadfile = function(path, mode, scope) return loadfile(path, mode or "t", scope or env) end',
                      MENU)


if __name__ == '__main__':
    unittest.main()
