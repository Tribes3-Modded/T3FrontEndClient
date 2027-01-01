"""Leave a retail match and join again in one game process: only the current match's callbacks run (#833, #848).

Each join loads a fresh match runtime through the real retail home bridge (phoenix_retail_menu.lua). The second
match must still get its own frame chains, projectile creation handlers and hooks: the flag marker placement hook, the flag
release handoff and lead frames, and the shot launch picture.
"""
from pathlib import Path
import re
import tempfile
import unittest

from lupa.lua54 import LuaRuntime

import test_flag_marker_projection as marker_test
import test_flag_release_handoff as handoff_test
import test_projectile_launch_visual as shot_test


ROOT = Path(__file__).parent
MENU = (ROOT / 'lua/phoenix_retail_menu.lua').read_text(encoding='utf-8')
CLIENT = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
HANDOFF = (ROOT / 'runtime-fixes/flag_release_handoff.lua').read_text(encoding='utf-8')
SHOT = (ROOT / 'runtime-fixes/projectile_launch_visual.lua').read_text(encoding='utf-8')

# The native UE4SS calls the bridge wraps. Hooks are kept by path; frames run when run_frames is called.
FAKES = r'''
seen, frames, ticks, reports, results = {}, {}, {}, {}, {}
nativeProjectile, nativeHooks, queued, timers, unregistered = {}, {}, {}, {}, 0
SYS = {LineTraceSingleForObjects=function() return false end}
function RegisterHook(path, pre, post) nativeHooks[path] = {pre=pre, post=post}; return 1, 2 end
function UnregisterHook(path) nativeHooks[path] = nil; unregistered = unregistered + 1 end
nativeKeys = {}
function RegisterKeyBind(_, fn) nativeKeys[#nativeKeys+1] = fn end
RegisterKeyBindAsync = RegisterKeyBind
Key = {ESCAPE=27, LEFT_MOUSE_BUTTON=1, RIGHT_MOUSE_BUTTON=2, MIDDLE_MOUSE_BUTTON=4, F7=118, F8=119}
function FName(name) return name end
PC = {down={}}
function PC:IsInputKeyDown(key) return self.down[key.KeyName] == true end
function press(name) PC.down[name] = true; run_frames(1); PC.down[name] = false end
function ExecuteInGameThread(fn) fn() end
function ExecuteInGameThreadWithDelay(_, fn) timers[#timers+1] = fn end
function ExecuteInGameThreadAfterFrames(_, fn) queued[#queued+1] = fn end
function NotifyOnNewObject(class,fn) assert(class=='/Script/Valhalla.ValProjectile') nativeProjectile[#nativeProjectile+1] = fn end
function run_frames(n)
    for _ = 1, n do
        local now = queued; queued = {}
        for _, fn in ipairs(now) do fn() end
    end
end
function run_timers()
    local now = timers; timers = {}
    for _, fn in ipairs(now) do fn() end
end
function new_projectile(actor) for _, fn in ipairs(nativeProjectile) do fn(actor) end end
'''

# A match runtime written like client.lua: a projectile creation hook added once per runtime, a frame chain that runs
# until the world it holds is gone, and a timer. Each records which match it belongs to.
SIMPLE = r'''
local id = MATCH_ID
local world = {id=id}
NotifyOnNewObject("/Script/Valhalla.ValProjectile",function(actor)
    if actor.id == 'boom' then error('handler failed') end
    seen[#seen+1] = id .. ':' .. actor.id .. ':' .. world.id
end)
NotifyOnNewObject("/Script/Valhalla.ValProjectile",function(actor) if actor.id == 'boom' then seen[#seen+1] = id .. ':after-boom' end end)
local function frame()
    frames[id] = (frames[id] or 0) + 1
    ExecuteInGameThreadAfterFrames(1, frame)
end
ExecuteInGameThreadAfterFrames(1, frame)
ExecuteInGameThreadWithDelay(1000, function() ticks[id] = (ticks[id] or 0) + 1 end)
'''


def marker_runtime():
    """client.lua's flag marker service with the test fixture, registering through the runtime's RegisterHook."""
    source = CLIENT
    start = source.index('local function flag_marker_placement(env)')
    adapter = source[start:source.index('local shockLanceVisualFailed', start)]
    helper = source.index('local function flag_hud_holder(flag,info,previousAttachment)')
    adapter = source[helper:source.index('\nlocal ', helper + 10)] + '\n' + adapter
    adapter = adapter.replace('local markerScale=1.0', 'local markerScale=0.5', 1)
    setup = r'''
f.reports={}
local observe=flag_marker_policy({enabled=true,placement='hook',scope=function()end,valid=valid,signature=function() end,
    flag_holder=flag_hud_holder,report=function(line) f.reports[#f.reports+1]=line end})
local function tick(now) f.now=now; observe(pc,ps,gs) end
'''
    case = r'''
f.overlay();tick(1)
local flag,target=home({X=4200,Y=0,Z=0})
local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
results[MATCH_ID..':marker']=function()
    native_write(widget,target)
    local native=nativeHooks[root..'UpdatePosition_Vector']
    if not native then return 'no hook' end
    native.post({get=function() return widget end},{},{get=function() return target end})
    return drawn(widget)==0.5 and position(widget).Y<ui(target).Y and 'placed' or 'not placed'
end
'''
    return 'do\n' + marker_test.FIXTURE + adapter + setup + marker_test.PLACEMENT + case + '\nend\n'


def marker_state_runtime():
    """client.lua's flag marker service on its flag event path (#1072), with the runtime's frames."""
    source = CLIENT
    start = source.index('local function flag_marker_placement(env)')
    adapter = source[start:source.index('local shockLanceVisualFailed', start)]
    helper = source.index('local function flag_hud_holder(flag,info,previousAttachment)')
    adapter = source[helper:source.index('\nlocal ', helper + 10)] + '\n' + adapter
    adapter = adapter.replace('local markerScale=1.0', 'local markerScale=0.5', 1)
    setup = r'''
f.reports={}
local observe=flag_marker_policy({enabled=true,scope=function()end,valid=valid,signature=function() end,
    flag_holder=flag_hud_holder,clock=function() return f.now end,
    report=function(line) f.reports[#f.reports+1]=line end})
local function tick(now) f.now=now; observe(pc,ps,gs) end
'''
    case = r'''
f.overlay();tick(1)
local flag=world_flag({X=2000,Y=0,Z=-200})
local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
local stand={at={X=2000,Y=0,Z=-200}}
function stand:K2_GetActorLocation() return {X=self.at.X,Y=self.at.Y,Z=self.at.Z} end
function stand:GetAddress() return self end
rawset(widget,'CachedTopFlagStandActor',stand)
local overlay=f.overlays[#f.overlays]
overlay.FlagStands.items[#overlay.FlagStands.items+1]=widget
tick(2)
-- The flag handoff's replication hooks reach this match's stands through this runtime's table, and the frame step
-- runs on this runtime's frames.
results[MATCH_ID..':flag_event']=function()
    local event=flagStandEvents[flag:GetAddress()]
    if not event then return 'no handler' end
    flag.heldBy={bReturned=false}
    event(flag:GetAddress())
    local away=widget.Container.RenderTransform.Translation.Y==0
    flag.heldBy={bReturned=true}
    event(flag:GetAddress())
    return away and widget.Container.RenderTransform.Translation.Y<0 and 'set' or 'not set'
end
results[MATCH_ID..':edge']=function()
    rawset(widget,'bIsOffScreen',true)
    run_frames(1)
    local held=widget.Container.RenderTransform.Translation.Y==0
    rawset(widget,'bIsOffScreen',false)
    run_frames(1)
    return held and widget.Container.RenderTransform.Translation.Y<0 and 'followed' or 'not followed'
end
'''
    return 'do\n' + marker_test.FIXTURE + adapter + setup + marker_test.PLACEMENT + case + '\nend\n'


def handoff_runtime():
    """The shared flag release handoff, with the throw fixture's frames and hooks going through the runtime."""
    fixture = handoff_test.THROW_FIXTURE
    swaps = [
        ('    ExecuteInGameThreadAfterFrames = function(n, fn) assert(n == 1 and not frame); frame = fn end\n',
         '    ExecuteInGameThreadAfterFrames = function(n, fn) assert(n == 1 and not frame); frame = true;'
         ' return GATED_FRAMES(n, fn) end\n'),
        ('        if path:find(\'AttachmentReplication\', 1, true) then attachment = before else movementUpdate = after end\n',
         '        GATED_HOOK(path, before, after)\n'
         '        if path:find(\'AttachmentReplication\', 1, true) then attachment = nativeHooks[path].pre\n'
         '        else movementUpdate = nativeHooks[path].post end\n'),
        ('        callback()\n', '        run_frames(1)\n'),
    ]
    for old, new in swaps:
        assert fixture.count(old) == 1, old
        fixture = fixture.replace(old, new)
    return ('GATED_FRAMES, GATED_HOOK = ExecuteInGameThreadAfterFrames, RegisterHook\n'
            f'local handoff = load({HANDOFF!r}, "handoff", "t", _ENV)()\n'
            f'local run_case = load({fixture!r}, "throw", "t", _ENV)(handoff)\n'
            'ExecuteInGameThreadAfterFrames, RegisterHook = GATED_FRAMES, GATED_HOOK\n'
            'results[MATCH_ID..":throw"] = function(case)\n'
            '    local result = run_case(case)\n'
            '    ExecuteInGameThreadAfterFrames, RegisterHook = GATED_FRAMES, GATED_HOOK\n'
            '    return result\n'
            'end\n')


def shot_runtime():
    """client.lua's shot launch installer and the shared module, fed by the runtime's projectile creation hook and frames."""
    fixture = shot_test.FIXTURE
    swaps = [
        ("function ExecuteInGameThreadAfterFrames(n, fn) assert(n==1 and not queued, 'one pump per frame'); queued=fn end\n",
         ''),
        ('  s.service.launch(p)\n', '  new_projectile(p)\n'),
    ]
    for old, new in swaps:
        assert fixture.count(old) == 1, old
        fixture = fixture.replace(old, new)
    start = CLIENT.index('local projectileLaunchService,projectileLaunchWorld')
    installer = CLIENT[start:CLIENT.index('\nend\n', start) + len('\nend\n')]
    return (f'local S = load({fixture!r}, "shot", "t", _ENV)(load({SHOT!r}, "module", "t", _ENV)())\n'
            'local function valid(o) return o ~= nil end\n'
            'local function noop() end\n'
            'local signature, scope, report = noop, noop, noop\n'
            'local s\n'
            'local projectileLaunchVisualFactory = function(env)\n'
            '    s = S.new(SHOT_OPTIONS)\n'
            '    return s.service\n'
            'end\n'
            + installer +
            'local launchWorld = {GetAddress=function(self) return self end,'
            ' GetFullName=function() return "World /Game/Fixture.Fixture" end}\n'
            'ensure_projectile_launch_visual({GetWorld=function() return launchWorld end}, "pc")\n'
            'results[MATCH_ID..":shot"] = function(start, velocity)\n'
            '    local p = S.shot(s, start, velocity, {authority=false, launch=13500})\n'
            '    assert(p.mesh.writes==0)\n'
            '    run_frames(1)\n'
            '    local shown = S.visual(p)\n'
            '    local gap = S.len(S.sub(shown, p.RootComponent.loc))\n'
            '    local pumped = #queued\n'
            '    run_frames(1)\n'
            '    return gap, pumped, p.mesh.writes\n'
            'end\n')


def bridge(exchange):
    first = MENU.index('-- One native projectile creation hook per game process')
    keys = MENU[first:MENU.index('\n\n', first)]
    start = MENU.index('-- FIX(match-world-stop) #833: what outlives')
    runtime = MENU[start:MENU.index('local function tick()', MENU.index('local function check_retail_match'))]
    return (f'local EXCHANGE = {exchange!r}\n'
            'local retailMatch, networkWorld, departure\n'
            'local function report(line) reports[#reports+1] = line end\n'
            'local function write_match_state(_, state) if match_states then match_states[#match_states+1] = state end end\n'
            + keys + '\n' + runtime + r'''
function join(id)
    retailMatch = {id=id, started=0}
    install_match_runtime(retailMatch)
    retailMatch.connected = true
end
function leave() finish_retail_match("RETURNED") end
function poll(standalone, pc, key) check_retail_match(pc or {}, standalone, key) end
function stop(reason) stop_match_world(reason) end
''')


class RetailMatchCallbackTests(unittest.TestCase):
    FIRST, SECOND = 'a' * 32, 'b' * 32

    def lua_with_matches(self, script):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for match in (self.FIRST, self.SECOND):
            (Path(folder.name) / f'match-{match}.lua').write_text(
                f'local MATCH_ID = {match!r}\n' + script, encoding='utf-8')
        lua = LuaRuntime()
        lua.execute(FAKES)
        lua.execute(bridge(Path(folder.name).as_posix()))
        return lua

    def test_projectile_notifications_skip_background_and_unknown_threads(self):
        lua = self.lua_with_matches(SIMPLE)
        lua.execute(f'join("{self.FIRST}")')
        lua.execute("""
            IsInGameThread = function() return false end
            new_projectile({id="loading"})
            IsInGameThread = function() error("thread unavailable") end
            new_projectile({id="unknown"})
            IsInGameThread = function() return true end
            new_projectile({id="playing"})
            run_timers()
        """)
        self.assertEqual(list(lua.globals().seen.values()), [f'{self.FIRST}:playing:{self.FIRST}'])

    def test_second_join_runs_only_the_current_match_callbacks(self):
        first, second = self.FIRST, self.SECOND
        lua = self.lua_with_matches(SIMPLE)
        lua.execute(f'''
            join("{first}"); run_frames(3); new_projectile({{id="one"}}); run_timers()
            leave(); run_frames(3); new_projectile({{id="menu"}}); run_timers()
            join("{second}"); run_frames(3); new_projectile({{id="two"}}); run_timers()
        ''')
        g = lua.globals()
        seen = [g.seen[i] for i in range(1, len(g.seen) + 1)]
        # The finished match's projectile creation handler never sees the menu's or the next match's actors.
        self.assertEqual(seen, [f'{first}:one:{first}', f'{second}:two:{second}'])
        # Its frame chain stops when the match ends instead of running on into the next match.
        self.assertEqual(dict(g.frames), {first: 3, second: 3})
        self.assertEqual(dict(g.ticks), {first: 1, second: 1})
        # The projectile creation hook can't be removed: the game process gets exactly one.
        self.assertEqual(len(g.nativeProjectile), 1)

    def test_cancel_stops_callbacks_before_home_travel_and_rejoin_starts_fresh(self):
        lua = self.lua_with_matches(SIMPLE + r'''
            local function bump() hits[MATCH_ID] = (hits[MATCH_ID] or 0) + 1 end
            WatchKey(PC, Key.ESCAPE, bump)
            RegisterHook("fixture", bump, bump)
            ExecuteInGameThread(bump)
        ''')
        lua.execute(r'''
            function valid(obj) return obj ~= nil end
            hits, jobs, opened = {}, {}, 0
            function ExecuteInGameThread(f) jobs[#jobs+1] = f end
            function dispatch()
                nativeHooks.fixture.pre(); nativeHooks.fixture.post()
                for _, fn in ipairs(jobs) do fn() end
                jobs = {}
                press("Escape"); run_timers()
            end
            function read(name) if name == "match-cancel.txt" then return cancel end end
            function open_menu()
                opened = opened + 1
                new_projectile({id="home"})
                dispatch()
            end
        ''')
        first, second = self.FIRST, self.SECOND
        lua.execute(f'''
            join("{first}")
            run_frames(25); new_projectile({{id="playing"}})
            cancel = "{second}\\n"; poll(false)  -- another match cannot cancel this one
            press("Escape")
            cancel = "{first}\\n"; poll(false)
            dispatch(); new_projectile({{id="loading"}}); poll(false)
            poll(true)
            join("{second}"); poll(false); dispatch(); new_projectile({{id="playing"}})
        ''')
        g = lua.globals()
        self.assertEqual(g.opened, 1)
        # The second match's Escape was already down on its watch's first frame: no press.
        self.assertEqual(dict(g.hits), {first: 1, second: 3})
        self.assertEqual(dict(g.frames), {first: 26, second: 1})
        self.assertEqual(dict(g.ticks), {second: 1})
        self.assertEqual(list(g.seen.values()), [f'{id}:playing:{id}' for id in (first, second)])

    def test_cancel_skips_roster_and_hint_until_the_next_join(self):
        lua = self.lua_with_matches('')
        lua.execute(r'''
            STARTER_PANELS, pc = true, {bShowMouseCursor=true}
            now, scans, hints, opened = 0, 0, 0, 0
            os.time = function() return now end
            function valid(obj) return obj ~= nil end
            function FindAllOf() scans = scans + 1; return {} end
            function read(name)
                if name == "match-cancel.txt" then return cancel end
                if name == "mode-hint.txt" then hints = hints + 1 end
            end
            function open_menu() opened = opened + 1 end
            function step() now = now + 1; poll(false, pc) end
        ''')
        first, second = self.FIRST, self.SECOND
        g = lua.globals()
        lua.execute(f'join("{first}"); step()')
        self.assertEqual((g.scans, g.hints), (1, 1))
        g.cancel = first + '\n'
        lua.execute('step(); step(); step()')
        self.assertEqual((g.opened, g.scans, g.hints), (1, 1, 1))
        lua.execute(f'poll(true); join("{second}"); step()')
        self.assertEqual((g.opened, g.scans, g.hints), (1, 2, 2))

    def test_cancel_inside_begin_play_stops_the_rest_of_the_handlers(self):
        lua = self.lua_with_matches(r'''
            NotifyOnNewObject("/Script/Valhalla.ValProjectile",function()
                cancel_match(MATCH_ID)
            end)
            NotifyOnNewObject("/Script/Valhalla.ValProjectile",function() seen[1] = 'stale' end)
        ''')
        lua.execute(r'''
            function read(name) if name == "match-cancel.txt" then return cancel end end
            function cancel_match(id) cancel = id .. "\n"; poll(false) end
            function open_menu() end
        ''')
        lua.execute(f'join("{self.FIRST}"); new_projectile({{}})')
        self.assertEqual(len(lua.globals().seen), 0)

    def test_process_key_binding_releases_the_old_match_between_joins(self):
        # The key watch (WatchKey) keeps a match's controller only while that match runs.
        lua = self.lua_with_matches(r'''
            local pc = setmetatable({down={}}, {__index=PC})
            watched[MATCH_ID] = pc
            WatchKey(pc, Key.ESCAPE, function() end)
        ''')
        lua.execute('watched = setmetatable({}, {__mode="v"}); function valid(obj) return obj ~= nil end')
        lua.execute(f'''
            join("{self.FIRST}"); run_frames(1); leave(); run_frames(1)
            join("{self.SECOND}"); run_frames(1); collectgarbage("collect")
        ''')
        self.assertIsNone(lua.globals().watched[self.FIRST])
        self.assertIsNotNone(lua.globals().watched[self.SECOND])

    def test_finish_only_unregisters_hooks_still_owned_after_service_retirement(self):
        lua = self.lua_with_matches(r'''
            local pre, post = RegisterHook("fixture", function() end)
            UnregisterHook("fixture", pre, post)
            RegisterHook("fixture", function() end)
        ''')
        lua.execute(f'join("{self.FIRST}"); leave(); join("{self.SECOND}"); leave()')
        self.assertEqual(lua.globals().unregistered, 4)

    def test_failed_service_retirement_still_gets_cleanup(self):
        lua = self.lua_with_matches(r'''
            local pre, post = RegisterHook("fixture", function() end)
            assert(not pcall(UnregisterHook, "fixture", pre, post))
        ''')
        lua.execute(r'''
            local unregister = UnregisterHook
            function UnregisterHook(...)
                UnregisterHook = unregister
                error("transient")
            end
        ''')
        lua.execute(f'join("{self.FIRST}"); leave()')
        self.assertEqual(lua.globals().unregistered, 1)

    def test_a_failing_begin_play_handler_does_not_stop_the_next_and_is_reported_once(self):
        lua = self.lua_with_matches(SIMPLE)
        lua.execute(f'join("{self.SECOND}"); new_projectile({{id="boom"}}); new_projectile({{id="boom"}})')
        g = lua.globals()
        seen = [g.seen[i] for i in range(1, len(g.seen) + 1)]
        self.assertEqual(seen, [f'{self.SECOND}:after-boom'] * 2)
        reports = [g.reports[i] for i in range(1, len(g.reports) + 1)]
        errors = [line for line in reports if line.startswith('RETAIL_MATCH_PROJECTILE_ERROR|detail=')]
        self.assertEqual(len(errors), 1, reports)
        self.assertLessEqual(len(errors[0]), len('RETAIL_MATCH_PROJECTILE_ERROR|detail=') + 200)

    def test_flag_marker_hook_is_registered_again_and_places_in_the_second_match(self):
        first, second = self.FIRST, self.SECOND
        lua = self.lua_with_matches(marker_runtime())
        lua.execute(f'join("{first}")')
        g = lua.globals()
        self.assertEqual(g.results[f'{first}:marker'](), 'placed')
        lua.execute('leave()')
        self.assertGreaterEqual(g.unregistered, 1)
        lua.execute(f'join("{second}")')
        # #848: a process-wide "hooked" flag left the second match without the hook it needs.
        self.assertEqual(g.results[f'{second}:marker'](), 'placed')

    def test_flag_stand_events_and_the_frame_step_belong_to_each_match(self):
        # flag-marker-hook-per-match for #1072's stand lift: each match's runtime has its own flag events table and
        # frame step, with no native hook of its own.
        first, second = self.FIRST, self.SECOND
        lua = self.lua_with_matches(marker_state_runtime())
        lua.execute(f'join("{first}")')
        g = lua.globals()
        self.assertEqual(g.results[f'{first}:flag_event'](), 'set')
        self.assertEqual(g.results[f'{first}:edge'](), 'followed')
        lua.execute('leave()')
        lua.execute(f'join("{second}")')
        self.assertEqual(g.results[f'{second}:flag_event'](), 'set')
        self.assertEqual(g.results[f'{second}:edge'](), 'followed')
        self.assertIsNone(g.nativeHooks['/Script/Topaz.TopFlagStand:OnFlagHeldByChanged'])

    def test_second_match_runs_the_flag_handoff_and_lead_frames(self):
        first, second = self.FIRST, self.SECOND
        lua = self.lua_with_matches(handoff_runtime())
        case = lua.table_from({'speed': 1000, 'to': lua.table_from({'X': -20, 'Y': 0, 'Z': 0}),
                               'aim': lua.table_from({'X': 1, 'Y': 0, 'Z': 0}), 'age': 0.02, 'pingMs': 100})
        g = lua.globals()
        lua.execute(f'join("{first}")')
        one = g.results[f'{first}:throw'](case)
        self.assertGreater(one.frames, 0)
        lua.execute(f'leave(); join("{second}")')
        two = g.results[f'{second}:throw'](case)
        self.assertGreater(two.frames, 0, 'the second match ran no handoff frames')
        self.assertEqual((two.frames, two.writes), (one.frames, one.writes))
        self.assertLess(two.endGap, 0.01)
        # The first match's runtime runs nothing once it has ended.
        stale = g.results[f'{first}:throw'](case)
        self.assertEqual((stale.frames, stale.writes), (0, 0))

    def test_second_match_blends_a_shot_from_its_begin_play_hook(self):
        first, second = self.FIRST, self.SECOND
        options = ('local SHOT_OPTIONS = {own=false, shooter={X=0,Y=0,Z=0}, shooterVel={X=1500,Y=0,Z=0},'
                   ' aimRot={Pitch=0,Yaw=0,Roll=0}, ping=0.05}\n')
        lua = self.lua_with_matches(options + shot_runtime())
        g = lua.globals()
        g.RETAIL_SIGNATURE = shot_test.retail_signature  # refuses paths the retail build lacks (#740)
        start = lua.table_from({'X': 13500 / 30 + 1500 * 0.025, 'Y': 0, 'Z': 60})
        velocity = lua.table_from({'X': 13500 + 1500, 'Y': 0, 'Z': 0})
        lua.execute(f'join("{first}")')
        gap1, pumped1, _ = g.results[f'{first}:shot'](start, velocity)
        self.assertGreater(gap1, 1)
        self.assertEqual(pumped1, 1)
        lua.execute(f'leave(); join("{second}")')
        gap2, pumped2, writes2 = g.results[f'{second}:shot'](start, velocity)
        # The shot is drawn at the shooter on its first frame and the pump keeps blending it in the second match.
        self.assertAlmostEqual(gap2, gap1, places=3)
        self.assertEqual(pumped2, 1, 'no blend frame queued in the second match')
        self.assertGreater(writes2, 1)
        self.assertEqual(len(g.nativeProjectile), 1)

    def test_client_runtime_reaches_the_gated_names(self):
        # client.lua runs in the match env; a _G. prefix, rawget or package.loaded would bypass the gate.
        self.assertIn('NotifyOnNewObject("/Script/Valhalla.ValProjectile",function(projectile)', CLIENT)
        self.assertIn('ExecuteInGameThreadAfterFrames', CLIENT)
        self.assertIsNone(re.search(r'_G\s*[.\[]|rawget\s*\(\s*_G|_ENV|package\.loaded', CLIENT))
        self.assertIn('FIX(retail-match-frame-callbacks)', MENU)
        self.assertIn('FIX(flag-marker-hook-per-match)', CLIENT)


if __name__ == '__main__':
    unittest.main()
