import contextlib
import math
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from lupa.lua54 import LuaRuntime


class FlagReleaseHandoffTests(unittest.TestCase):
    def test_match_tick_installs_release_hooks_and_updates_radar_across_travel(self):
        client = Path(__file__).with_name('lua').joinpath('client.lua').read_text(encoding='utf-8')
        start = client.index('local flagReleaseFactory=(function()')
        factory = client[start:client.index('\nend)()\n', start) + len('\nend)()\n')]
        start = client.index('local flagReleaseService,flagReleaseWorld')
        installer = client[start:client.index('\nend\n', start) + len('\nend\n')]
        tick = client[client.index('local function client_tick('):client.index('\nlocal schedule\n')]
        tick = re.sub(r'@@[A-Z0-9_]+@@', '"fixture"', tick)
        # Exercise the packaged factory from the player tick, including a change of
        # world and controller. The other HUD, sound and map services are stubs.
        LuaRuntime().execute("""
            local function noop() end
            local assetPacks={reset=noop,vehicles=function()return false end} -- non-vehicle map
            local function valid(o) return o ~= nil end
            local function same_object(a,b) return a == b end
            local function report(value) assert(not value:find('HANDOFF_UNAVAILABLE'),value) end
            local signature, scope, StaticFindObject = noop, noop, function() return {} end
            local joined, externalTravel, SPECTATOR_ROLE = true, true, 'player'
            local observe_lift_zones, observe_launchers, observe_movement_limits = noop, noop, noop
            local lightning_client={observe=noop}
            local configure_geometry, configure_community_lighting, configure_stock_clouds = noop, noop, noop
            local keep_view_settings = noop
            local configure_weather, configure_base_lighting, configure_water = noop, noop, noop
            local configure_draft_interior_lighting, configure_force_field_colors = noop, noop
            local apply_saved_sound_settings, update_match_music, configure_shield_wall_preview = noop, noop, noop
            local configurePerimeter, thirdPersonSki, configure_enemy_ping = noop, noop, noop
            local inheritanceSetting, bind_post_match_escape, configure_shock_lance = noop, noop, noop
            local ensure_projectile_launch_visual = noop
            local function player_record() return {} end
            local world, pc
            local gs = {GetWorld=function() return world end, HasAuthority=function() return false end,
                        GetFullName=function() return 'match' end, GetServerWorldTimeSeconds=function() return 12 end}
            local function travel()
                world = {GetAddress=function(self) return self end}
                pc = {GetWorld=gs.GetWorld, HasAuthority=gs.HasAuthority, IsLocalPlayerController=function() return true end,
                      Pawn={bInitialized=true}, PlayerState={r_TeamId=1}}
            end
            local function state() return gs end
            local function FindAllOf(name) assert(name=='ValPlayerController'); return {pc} end
            local scoreBars, markers, radarUpdates = {}, {}, 0
            local function reconcile_score_bar(name,fn)
                if name=='flags' or name=='minimap_flags' then fn() end
            end
            local ctfFlagHud = {
                prepare=function() return {}, markers end,
                minimap=function(controller,level,seen,now,complete)
                    assert(controller==pc and level==world and seen==markers and now==12 and complete)
                    radarUpdates=radarUpdates+1
                end,
            }
            local hooks, installs = {}, 0
            local function RegisterHook(path,before,after)
                assert(not hooks[path] and before and after, 'duplicate or incomplete hook')
                hooks[path]={before,after}
                return before,after
            end
            local function UnregisterHook(path,before,after)
                assert(hooks[path][1]==before and hooks[path][2]==after)
                hooks[path]=nil
            end
        """ + factory + """
            local install = flagReleaseFactory
            flagReleaseFactory = function(env)
                assert(env.controller==pc and env.world==world and not next(hooks))
                installs=installs+1
                return install(env)
            end
        """ + installer + tick + """
            for match=1,2 do
                travel()
                for update=1,2 do
                    client_tick({})
                    assert(installs==match, 'expected one handoff per world')
                    assert(hooks['/Script/Engine.Actor:OnRep_AttachmentReplication'])
                    assert(hooks['/Script/Engine.Actor:OnRep_ReplicatedMovement'])
                    assert(radarUpdates==(match-1)*2+update, 'lost flag radar update')
                end
            end
        """)

    def test_release_seeds_only_the_detached_network_flag(self):
        root = Path(__file__).resolve().parent
        module = (root / 'runtime-fixes/flag_release_handoff.lua').read_text()
        client = (root / 'lua/client.lua').read_text()
        self.assertIn('local flagReleaseFactory=(function()\n' + module + 'end)()', client)
        lua = LuaRuntime()
        lua.compile(re.sub(r'@@[A-Z0-9_]+@@', '"fixture"', client))
        exercise = lua.execute("""
            local function object()
                return {GetAddress = function(self) return self end}
            end
            local world, carrier, flag, parent, root = object(), object(), object(), object(), object()
            local wanted = {X = 94, Y = 0, Z = 30}
            local original = {X = 0, Y = 0, Z = 0}
            local movement = {Location = wanted}
            flag.ReplicatedMovement, flag.RootComponent, flag.r_HeldBy = movement, root, carrier
            flag.GetClass = function()
                return {GetFullName = function()
                    return 'BlueprintGeneratedClass /Game/Topaz/Pickups/BP_TopazPickup_Flag.BP_TopazPickup_Flag_C'
                end}
            end
            flag.GetWorld = function(self) return self.world end
            flag.HasAuthority = function(self) return self.authority end
            flag.GetOwner = function(self) return self.owner end
            flag.K2_GetActorLocation = function() return original end
            flag.world = world
            carrier.GetWorld = function() return nil end
            parent.GetOwner = function() return carrier end
            root.GetOwner = function() return flag end
            root.GetAttachParent = function(self) return self.parent end
            local writes = 0
            flag.K2_SetActorLocation = function(self, point, sweep, hit, teleport)
                assert(self == flag and point.X == wanted.X and point.Y == wanted.Y
                    and point.Z == wanted.Z and not sweep and teleport)
                writes = writes + 1
                return true
            end
            local time = 0
            function StaticFindObject()
                return {
                    GetTimeSeconds = function() return time end,
                    RebaseZeroOriginOntoLocal = function(_, actor, point)
                        assert(actor == flag)
                        return point
                    end,
                }
            end
            local attachment, attached, movementUpdate
            function RegisterHook(path, before, after)
                if path:find('AttachmentReplication', 1, true) then attachment, attached = before, after
                else movementUpdate = after end
                return 1, 2
            end
            function UnregisterHook() end
            local env = {
                world = world, valid = function(value) return value ~= nil end,
                scope = function() end, signature = function() end, report = function() end,
            }
            local context = {get = function() return flag end}
            local function receive(detach, delay)
                root.parent = parent
                attachment(context)
                if detach then root.parent = nil end
                time = time + (delay or 0)
                movementUpdate(context)
            end
            return function(factory)
                local service = factory(env)
                flag.owner = carrier; receive(true); flag.owner = nil
                flag.authority = true; receive(true); flag.authority = false
                flag.world = object(); receive(true); flag.world = world
                flag.r_HeldBy = nil; receive(true); flag.r_HeldBy = carrier
                receive(false)
                receive(true, 1)
                movement.Location = {X = 4000, Y = 0, Z = 0}
                receive(true)
                movement.Location = wanted
                assert(writes == 0)
                receive(true)
                movementUpdate(context)
                assert(writes == 1)
                -- Moving carrier, four release directions. Movement can replicate
                -- before the old owner clears, then repeat later in flight.
                local down = math.rad(12)
                for i, direction in ipairs({{0,0,1},{1,0,0},{0,1,0},{-math.cos(down),0,-math.sin(down)}}) do
                    local before = writes
                    local x,y,z = table.unpack(direction)
                    local function flight(t)
                        return {X=83*x+t*(600+2150*x),Y=(83+2150*t)*y,Z=62+(83+2150*t)*z-490*t*t}
                    end
                    wanted = flight(0.04)
                    movement.Location = wanted
                    flag.owner = carrier
                    receive(true, 0.01)
                    assert(writes == before)
                    flag.owner = nil
                    time = time + 0.03
                    movementUpdate(context)
                    assert(writes == before+1, 'lost release after owner cleared: '..i)
                    for step=1,10 do
                        time = time + 0.1
                        movement.Location = flight(0.04 + 0.1*step)
                        movementUpdate(context)
                    end
                    assert(writes == before+1, 'late correction during flight')
                end
                local before = writes
                movement.Location = wanted
                flag.owner = carrier; receive(true); flag.owner = nil
                time = time + 0.5; movementUpdate(context)
                assert(writes == before, 'expired release')
                flag.owner = object(); receive(true); flag.owner = nil; movementUpdate(context)
                assert(writes == before, 'different owner')
                flag.owner = carrier; receive(true); flag.owner = nil
                root.parent = nil; attachment(context); movementUpdate(context)
                assert(writes == before, 'reattachment invalidates pending release')
                assert(service.retire())

                -- Model a moving root, an offset visual mesh and a colliding sibling.
                -- The same-tick view must not jump even though collision moves immediately.
                local frame, position, mesh, solid = nil, original, object(), object()
                function ExecuteInGameThreadAfterFrames(n, fn)
                    assert(n == 1 and not frame)
                    frame = fn
                end
                local function tick(seconds)
                    time = time + seconds
                    local callback = assert(frame)
                    frame = nil
                    callback()
                end
                local home = {X=5,Y=2,Z=-40}
                local function plus(a,b,k)
                    return {X=a.X+k*b.X,Y=a.Y+k*b.Y,Z=a.Z+k*b.Z}
                end
                function mesh:GetOwner() return flag end
                function mesh:GetAttachParent() return root end
                function mesh:GetCollisionEnabled() return 0 end
                function mesh:K2_GetComponentLocation() return plus(position,self.RelativeLocation,1) end
                function mesh:K2_SetWorldLocation(v) self.RelativeLocation=plus(v,position,-1) end
                function mesh:K2_SetRelativeLocation(v) self.RelativeLocation=v end
                solid.GetOwner,solid.GetAttachParent=mesh.GetOwner,mesh.GetAttachParent
                function solid:GetCollisionEnabled() return 1 end
                function flag:K2_GetComponentsByClass()
                    return {{get=function() return mesh end},{get=function() return solid end}}
                end
                function flag:K2_GetActorLocation() return position end
                function flag:K2_SetActorLocation(v)
                    position=v
                    writes=writes+1
                    return true
                end
                env.controller={Pawn=carrier}
                service=factory(env)
                local function toss(x,y,z)
                    position=original
                    mesh.RelativeLocation=home
                    movement.Location={X=x,Y=y,Z=z}
                    local count=writes
                    receive(true)
                    assert(writes==count+1 and position.X==x and position.Y==y and position.Z==z)
                    local shown=mesh:K2_GetComponentLocation()
                    assert(shown.X==home.X and shown.Y==home.Y and shown.Z==home.Z,'instant visual snap')
                    return count+1
                end
                for _,rate in ipairs({30,60,120}) do
                    for _,v in ipairs({{0,0,22},{94,0,30},{0,130,0},{-210,0,-35}}) do
                        local count=toss(table.unpack(v))
                        attachment(context); attached(context) -- repeated detached notification
                        local last=-1
                        for i=1,16 do
                            position=plus(position,{X=1500,Y=0,Z=0},1/rate)
                            movementUpdate(context)
                            tick(1/rate)
                            local shown=mesh:K2_GetComponentLocation()
                            local delta=plus(plus(shown,position,-1),home,-1)
                            local progress=1+(delta.X*v[1]+delta.Y*v[2]+delta.Z*v[3])/(v[1]^2+v[2]^2+v[3]^2)
                            assert(progress>last and progress<=1.000001)
                            assert(i~=1 or progress<.25,'first frame correction too large')
                            last=progress
                            if not frame then break end
                        end
                        assert(not frame and writes==count and last==1)
                    end
                end
                -- The attachment owner and replicated holder differed on
                -- the recorded 84 cm release. Keep the collision correction.
                flag.r_HeldBy=object()
                toss(59.44,57.98,-13.60)
                tick(.13)
                flag.r_HeldBy=carrier
                toss(150,0,0)
                tick(.02)
                root.parent=parent; attached(context)
                assert(mesh.RelativeLocation.X==home.X,'offset leaked across catch')
                tick(.01); assert(not frame)
                toss(150,0,0)
                mesh.RelativeLocation={X=100,Y=42,Z=0}
                tick(.01)
                assert(not frame and mesh.RelativeLocation.X==100,'native pose overwritten')
                toss(100,0,0)
                flag.owner=object()
                tick(.01)
                assert(not frame and mesh.RelativeLocation.X==home.X)
                flag.owner=nil
                env.controller.Pawn=object()
                receive(true)
                assert(not frame,'smoothed another carrier')
                env.controller.Pawn=carrier
                toss(100,0,0)
                assert(service.retire())
                assert(mesh.RelativeLocation.X==home.X)
                tick(.01)
                assert(not frame)
                before=writes
                receive(true)
                assert(writes == before)
            end
        """)
        exercise(lua.execute(module))


# Throw fixture for the speed- and delay-based limits (T3BackEndServer#1171).
# The carrier moves along +X; the host's first detached position trails the
# thrower's own view by speed x delay, plus a short step along the aim.
HANDOFF_SOURCE = (Path(__file__).resolve().parent / 'runtime-fixes/flag_release_handoff.lua').read_text(encoding='utf-8')

THROW_FIXTURE = """
local module = ...
local function object() return {GetAddress = function(self) return self end} end
local FLAG = 'BlueprintGeneratedClass /Game/Topaz/Pickups/BP_TopazPickup_Flag.BP_TopazPickup_Flag_C'
return function(case)
    local world, carrier, flag, parent, root, mesh = object(), object(), object(), object(), object(), object()
    local time, frame, writes, logs = 0, nil, 0, {}
    local home = {X = 5, Y = 2, Z = -40}
    local position = {X = 0, Y = 0, Z = 0}
    local function plus(a, b, k) return {X = a.X + k*b.X, Y = a.Y + k*b.Y, Z = a.Z + k*b.Z} end
    local velocity = {X = case.speed, Y = 0, Z = 0}
    local movement = {Location = case.to}
    flag.ReplicatedMovement, flag.RootComponent, flag.r_HeldBy = movement, root, carrier
    flag.GetClass = function() return {GetFullName = function() return FLAG end} end
    flag.GetWorld = function() return world end
    flag.HasAuthority = function() return false end
    flag.GetOwner = function(self) return self.owner end
    flag.K2_GetActorLocation = function() return position end
    flag.K2_SetActorLocation = function(_, v) position = v; writes = writes + 1; return true end
    flag.K2_GetComponentsByClass = function() return {{get = function() return mesh end}} end
    carrier.GetVelocity = function() return velocity end
    parent.GetOwner = function() return carrier end
    root.GetOwner = function() return flag end
    root.GetAttachParent = function(self) return self.parent end
    mesh.RelativeLocation = home
    function mesh:GetOwner() return flag end
    function mesh:GetAttachParent() return root end
    function mesh:GetCollisionEnabled() return 0 end
    function mesh:K2_GetComponentLocation() return plus(position, self.RelativeLocation, 1) end
    function mesh:K2_SetWorldLocation(v) self.RelativeLocation = plus(v, position, -1) end
    function mesh:K2_SetRelativeLocation(v) self.RelativeLocation = v end
    StaticFindObject = function()
        return {GetTimeSeconds = function() return time end,
                RebaseZeroOriginOntoLocal = function(_, _, p) return p end}
    end
    ExecuteInGameThreadAfterFrames = function(n, fn) assert(n == 1 and not frame); frame = fn end
    local attachment, movementUpdate
    RegisterHook = function(path, before, after)
        if path:find('AttachmentReplication', 1, true) then attachment = before else movementUpdate = after end
        return 1, 2
    end
    UnregisterHook = function() end
    local ps = object()
    ps.ExactPing = case.pingMs
    local controller = {Pawn = case.remote and object() or carrier, PlayerState = ps}
    local service = module({world = world, controller = controller, valid = function(v) return v ~= nil end,
        scope = function() end, signature = function() end,
        report = function(line) logs[#logs + 1] = line end})
    local context = {get = function() return flag end}
    for _ = 1, case.repeats or 1 do
        frame, position, mesh.RelativeLocation = nil, {X = 0, Y = 0, Z = 0}, home
        root.parent = parent
        attachment(context)
        root.parent = nil
        if case.owner == 'other' then flag.owner = object() end
        if case.reattach then root.parent = parent end
        time = time + case.age
        movementUpdate(context)
    end
    local hand = plus({X = 0, Y = 0, Z = 0}, home, 1)
    local shown = mesh:K2_GetComponentLocation()
    local result = {writes = writes, logs = logs, frames = 0,
        firstGap = math.sqrt((shown.X-hand.X)^2 + (shown.Y-hand.Y)^2 + (shown.Z-hand.Z)^2)}
    local flight = plus(velocity, case.aim, 2000)
    while frame and result.frames < 200 do
        local callback = frame
        frame = nil
        time = time + 1/60
        position = plus(position, flight, 1/60)
        callback()
        result.frames = result.frames + 1
        if case.pickupAt == result.frames then flag.owner = object() end
    end
    local r = mesh.RelativeLocation
    result.endGap = math.sqrt((r.X-home.X)^2 + (r.Y-home.Y)^2 + (r.Z-home.Z)^2)
    result.blending = frame ~= nil
    service.retire()
    return result
end
"""

DIRECTIONS = {
    'forward': (1, 0, 0), 'left': (0, 1, 0), 'right': (0, -1, 0),
    'backward': (-1, 0, 0), 'down': (0.2, 0, -0.98),
}


def log_fields(line):
    head, *parts = line.split('|')
    return head, dict(part.split('=', 1) for part in parts)


class FlagStandEventTests(unittest.TestCase):
    """flag-stand-lift-on-state (#1072): the handoff's replication hooks pass each stand flag's address on."""

    HARNESS = r"""
local src, fail = ...
local hooks, seen, logs = {}, {}, {}
RegisterHook = function(path, pre, post) hooks[path] = {pre = pre, post = post}; return 1, 2 end
UnregisterHook = function() end
ExecuteInGameThreadAfterFrames = function() end
StaticFindObject = function()
    return {GetTimeSeconds = function() return 0 end, RebaseZeroOriginOntoLocal = function(_, _, p) return p end}
end
local function object() return {GetAddress = function(self) return self end} end
local world = object()
local FLAG = 'BlueprintGeneratedClass /Game/Topaz/Pickups/BP_TopazPickup_Flag.BP_TopazPickup_Flag_C'
local function actor(class)
    local a, root = object(), object()
    a.RootComponent = root
    root.GetOwner = function() return a end
    root.GetAttachParent = function() return nil end
    a.GetClass = function() return {GetFullName = function() return class end} end
    a.GetWorld = function() return world end
    a.HasAuthority = function() return false end
    return a
end
local flag, other = actor(FLAG), actor('BlueprintGeneratedClass /Game/Other.Other_C')
local events = {[flag] = function(id) seen[#seen + 1] = id; if fail then error('handler failed') end end}
local service = load(src, 'handoff', 't', _ENV)()({world = world, controller = {Pawn = object()},
    valid = function(v) return v ~= nil end, scope = function() end, signature = function() end,
    report = function(line) logs[#logs + 1] = line end, flag_events = events})
local attach = hooks['/Script/Engine.Actor:OnRep_AttachmentReplication']
local move = hooks['/Script/Engine.Actor:OnRep_ReplicatedMovement']
for _, a in ipairs({flag, other}) do
    local context = {get = function() return a end}
    attach.pre(context); attach.post(context); move.post(context)
end
service.retire()
local same = 0
for _, id in ipairs(seen) do if id == flag then same = same + 1 end end
return #seen, same, #logs
"""

    def events(self, source, fail=False):
        return LuaRuntime(unpack_returned_tuples=True).execute(self.HARNESS, source, fail)

    def test_guard_the_attachment_and_the_move_of_a_stand_flag_reach_its_handler(self):
        count, same, logs = self.events(HANDOFF_SOURCE)
        self.assertEqual((count, same, logs), (2, 2, 0), 'one call for the attachment and one for the move, no error')

    def test_undo_proof_without_the_lookup_no_event_reaches_the_stand(self):
        source = HANDOFF_SOURCE.replace('  local event=standEvents[id]\n  if event then pcall(event,id) end\n', '')
        self.assertNotEqual(source, HANDOFF_SOURCE)
        count, _, _ = self.events(source)
        self.assertEqual(count, 0)

    def test_guard_a_failing_handler_does_not_stop_the_handoff(self):
        count, same, logs = self.events(HANDOFF_SOURCE, fail=True)
        self.assertEqual((count, same, logs), (2, 2, 0), 'a failing stand handler switched the handoff off')

    def test_undo_proof_without_pcall_a_failing_handler_stops_the_handoff(self):
        source = HANDOFF_SOURCE.replace('if event then pcall(event,id) end', 'if event then event(id) end')
        self.assertNotEqual(source, HANDOFF_SOURCE)
        _, _, logs = self.events(source, fail=True)
        self.assertEqual(logs, 1)


class FlagReleaseLimitsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parent
        module = (root / 'runtime-fixes/flag_release_handoff.lua').read_text(encoding='utf-8')
        lua = LuaRuntime()
        cls.run_case = staticmethod(lua.execute(THROW_FIXTURE, lua.execute(module)))
        cls.lua = lua

    def throw(self, speed_ms, delay, aim=(1, 0, 0), age=0.02, ping_ms=None, **extra):
        speed = speed_ms * 100.0
        to = {'X': -speed * delay + aim[0] * 80, 'Y': aim[1] * 80, 'Z': aim[2] * 80}
        case = {'speed': speed, 'to': self.lua.table_from(to), 'aim': self.lua.table_from(
            {'X': aim[0], 'Y': aim[1], 'Z': aim[2]}), 'age': age,
            'pingMs': delay * 1000 if ping_ms is None else ping_ms}
        case.update(extra)
        result = self.run_case(self.lua.table_from(case))
        logs = [result.logs[i + 1] for i in range(len(result.logs))]
        distance = sum(v * v for v in to.values()) ** 0.5
        return result, logs, distance

    def test_throws_blend_in_every_direction_speed_and_delay(self):
        for name, aim in DIRECTIONS.items():
            for speed in (15, 30, 50):
                for delay in (0.05, 0.14, 0.30):
                    for age in (0.02, delay):
                        with self.subTest(direction=name, speed=speed, delay=delay, age=age):
                            result, logs, distance = self.throw(speed, delay, aim, age)
                            self.assertEqual(result.writes, 1, logs)
                            self.assertEqual(len(logs), 2, logs)
                            self.assertTrue(logs[1].startswith('FLAG_RELEASE_LEAD|'), logs)
                            head, fields = log_fields(logs[0])
                            self.assertEqual(head, 'FLAG_RELEASE_HANDOFF', logs)
                            self.assertEqual(fields['mode'], 'blend')
                            # The picture starts at the thrower's hands and ends on the host's path.
                            self.assertLess(result.firstGap, 0.01)
                            self.assertLess(result.endGap, 0.01)
                            self.assertFalse(result.blending)
                            ease = min(0.6, max(0.12, distance / 2500))
                            self.assertAlmostEqual(int(fields['easeMs']), round(ease * 1000), delta=1)
                            self.assertLessEqual(abs(result.frames - ease * 60), 1.5)

    def test_ease_time_grows_with_distance(self):
        eases = []
        for speed in (5, 15, 30, 50):
            result, logs, _ = self.throw(speed, 0.30, (0, 1, 0))
            eases.append((int(log_fields(logs[0])[1]['easeMs']), result.frames))
        self.assertEqual(eases, sorted(eases))
        self.assertEqual(eases[0][0], 120)
        self.assertGreater(eases[-1][0], 500)
        self.assertGreater(eases[-1][1], eases[0][1] * 3)

    def test_teleports_pickups_and_returns_are_never_blended(self):
        # Over the 40 m sanity bound even with a fast carrier and a slow link.
        result, logs, _ = self.throw(100, 0.45, (0, 1, 0), age=0.3)
        self.assertEqual((result.writes, result.frames), (0, 0))
        self.assertEqual(log_fields(logs[0])[1]['reason'], 'teleport')
        self.assertEqual(log_fields(logs[0])[1]['allowedCm'], '4000')
        # Over the speed-and-delay bound, still under the sanity bound.
        result, logs, _ = self.throw(30, 0.50, (0, 1, 0), ping_ms=50)
        self.assertEqual((result.writes, result.frames), (0, 0))
        self.assertEqual(log_fields(logs[0])[1]['reason'], 'too_far')
        result, logs, _ = self.throw(30, 0.14, (0, 1, 0), owner='other')
        self.assertEqual((result.writes, result.frames), (0, 0))
        self.assertEqual(log_fields(logs[0])[1]['reason'], 'picked_up')
        result, logs, _ = self.throw(30, 0.14, (0, 1, 0), reattach=True)
        self.assertEqual((result.writes, result.frames), (0, 0))
        self.assertEqual(log_fields(logs[0])[1]['reason'], 'reattached')
        result, logs, _ = self.throw(30, 0.14, (0, 1, 0), age=1.2, ping_ms=900)
        self.assertEqual((result.writes, result.frames), (0, 0))
        self.assertEqual(log_fields(logs[0])[1]['reason'], 'too_old')
        # A pickup during the blend puts the art straight back on the flag.
        result, logs, _ = self.throw(50, 0.30, (0, 1, 0), pickupAt=3)
        self.assertEqual(result.frames, 4)
        self.assertLess(result.endGap, 0.01)
        # Another player's throw is seeded once; only its art eases, with no lead (#853).
        result, logs, _ = self.throw(30, 0.14, (0, 1, 0), remote=True)
        self.assertEqual(result.writes, 1)
        self.assertGreater(result.frames, 0)
        self.assertLess(result.firstGap, 0.01)
        self.assertLess(result.endGap, 0.01)
        self.assertEqual(log_fields(logs[0])[1]['mode'], 'watch')
        self.assertFalse(any(line.startswith('FLAG_RELEASE_LEAD') for line in logs))

    def test_log_lines_carry_the_fields(self):
        result, logs, distance = self.throw(30, 0.14, (0, 1, 0), age=0.05)
        head, fields = log_fields(logs[0])
        self.assertEqual(head, 'FLAG_RELEASE_HANDOFF')
        self.assertEqual(set(fields), {'distanceCm', 'ageMs', 'pingMs', 'speed', 'allowedCm', 'easeMs', 'mode'})
        self.assertAlmostEqual(float(fields['distanceCm']), distance, delta=0.1)
        self.assertEqual((fields['ageMs'], fields['pingMs'], fields['speed']), ('50', '140', '3000'))
        self.assertEqual(fields['allowedCm'], str(round(3000 * (0.05 + 0.14) + 400)))
        result, logs, _ = self.throw(30, 0.14, (0, 1, 0), owner='other')
        head, fields = log_fields(logs[0])
        self.assertEqual(head, 'FLAG_RELEASE_HANDOFF_SKIPPED')
        self.assertEqual(set(fields), {'reason', 'distanceCm', 'ageMs', 'pingMs', 'speed', 'allowedCm', 'seeded'})
        # Without a readable ping the limit follows the age alone.
        result, logs, _ = self.throw(30, 0.30, (0, 1, 0), ping_ms=0)
        fields = log_fields(logs[0])[1]
        self.assertEqual((fields['pingMs'], fields['reason']), ('none', 'too_far'))
        # At most 200 lines per match.
        result, logs, _ = self.throw(30, 0.14, (0, 1, 0), repeats=205)
        self.assertEqual((len(logs), result.writes), (200, 205))


# Flight fixture for the thrower's lead (T3BackEndServer#1171, #1174). Python
# drives the server path; the fixture exposes the flag art the thrower sees and
# answers line traces against planes.
FLIGHT_FIXTURE = """
local module, arcModule = ...
local function object() return {GetAddress = function(self) return self end} end
local FLAG = 'BlueprintGeneratedClass /Game/Topaz/Pickups/BP_TopazPickup_Flag.BP_TopazPickup_Flag_C'
return function(pingMs, carrierSpeed, remote, planes, traceMode)
    local api = {time = 0, logs = {}, writes = 0, traces = 0, segments = {}, traceMode = traceMode,
                 worldGravity = -980}
    local world, carrier, flag, parent, root, mesh = object(), object(), object(), object(), object(), object()
    local frame
    local home = {X = 5, Y = 2, Z = -40}
    api.position = {X = 0, Y = 0, Z = 0}
    local movement = {Location = {X = 0, Y = 0, Z = 0}, LinearVelocity = {X = 0, Y = 0, Z = 0}}
    flag.ReplicatedMovement, flag.RootComponent, flag.r_HeldBy = movement, root, carrier
    flag.GetClass = function() return {GetFullName = function() return FLAG end} end
    flag.GetWorld = function() return world end
    flag.HasAuthority = function() return false end
    flag.GetOwner = function(self) return self.owner end
    flag.K2_GetActorLocation = function() return api.position end
    flag.K2_SetActorLocation = function(_, v) api.position = v; api.writes = api.writes + 1; return true end
    flag.K2_GetComponentsByClass = function() return {{get = function() return mesh end}} end
    carrier.GetVelocity = function() return {X = carrierSpeed, Y = 0, Z = 0} end
    parent.GetOwner = function() return carrier end
    root.GetOwner = function() return flag end
    root.GetAttachParent = function(self) return self.parent end
    mesh.RelativeLocation = home
    local function plus(a, b, k) return {X = a.X + k*b.X, Y = a.Y + k*b.Y, Z = a.Z + k*b.Z} end
    function mesh:GetOwner() return flag end
    function mesh:GetAttachParent() return root end
    function mesh:GetCollisionEnabled() return 0 end
    function mesh:K2_GetComponentLocation() return plus(api.position, self.RelativeLocation, 1) end
    function mesh:K2_SetWorldLocation(v) self.RelativeLocation = plus(v, api.position, -1) end
    function mesh:K2_SetRelativeLocation(v) self.RelativeLocation = v end
    local ps = object()
    ps.ExactPing = pingMs
    local controller = {Pawn = remote and object() or carrier, PlayerState = ps}
    -- Each plane {X, Y, Z, d} blocks a segment that crosses from n.p > d to n.p <= d.
    local system = {
        GetTimeSeconds = function() return api.time end,
        RebaseZeroOriginOntoLocal = function(_, _, p) return p end,
        LineTraceSingleForObjects = function(_, context, a, b, objects, complex, ignore, draw, hit, selfIgnore)
            api.traces = api.traces + 1
            api.segments[#api.segments + 1] = {a = a, b = b}
            assert(context == controller and #objects == 2 and complex and selfIgnore and draw == 0)
            assert(ignore[1] == flag and ignore[2] == controller.Pawn)
            local traceMode = api.traceMode
            if traceMode == 'error' then error('trace refused') end
            local best
            for _, p in ipairs(planes or {}) do
                local da = p.X*a.X + p.Y*a.Y + p.Z*a.Z - p.d
                local db = p.X*b.X + p.Y*b.Y + p.Z*b.Z - p.d
                if da > 0 and db <= 0 then
                    local f = da / (da - db)
                    if not best or f < best then best = f end
                end
            end
            if not best then return false end
            local point = plus(a, plus(b, a, -1), best)
            if traceMode == 'nested' then hit.OutHit = {ImpactPoint = point}
            elseif traceMode == 'location' then hit.Location = point
            elseif traceMode ~= 'unreadable' then hit.ImpactPoint = point end
            return true
        end,
    }
    -- World settings report the world's gravity (unset: the physics default).
    local settings = {bGlobalGravitySet = false}
    local library = {GetWorldSettings = function(_, context)
        assert(context == world)
        if not api.worldGravity then error('settings unreadable') end
        settings.bGlobalGravitySet = api.globalGravity ~= nil
        settings.GlobalGravityZ = api.globalGravity
        return settings
    end}
    StaticFindObject = function(path)
        if path:find('UILibrary', 1, true) then return library end
        if path:find('PhysicsSettings', 1, true) then return {DefaultGravityZ = api.worldGravity} end
        return system
    end
    ExecuteInGameThreadAfterFrames = function(n, fn) assert(n == 1 and not frame); frame = fn end
    local attachment, attached, movementUpdate
    RegisterHook = function(path, before, after)
        if path:find('AttachmentReplication', 1, true) then attachment, attached = before, after
        else movementUpdate = after end
        return 1, 2
    end
    UnregisterHook = function() end
    local valid = function(v) return v ~= nil end
    api.service = module({world = world, controller = controller, valid = valid,
        scope = function() end, signature = function() end,
        report = function(line) api.logs[#api.logs + 1] = line end,
        arcTrace = arcModule and arcModule({valid = valid})})
    local context = {get = function() return flag end}
    api.carrier, api.flag, api.controller = carrier, flag, controller
    api.root, api.mesh, api.movement = root, mesh, movement
    function api.detach(hands, location, velocity, native, age)
        api.position = hands
        root.parent = parent
        attachment(context)
        root.parent = nil
        api.time = api.time + (age or 0)
        if native then api.position = location end
        movement.Location, movement.LinearVelocity = location, velocity
        movementUpdate(context)
    end
    -- One rendered frame; on an update native replication has applied the server state.
    function api.step(dt, location, velocity, update)
        api.time = api.time + dt
        if update then
            api.position, movement.Location, movement.LinearVelocity = location, location, velocity
            movementUpdate(context)
        end
        local callback = frame
        frame = nil
        if callback then callback() end
        return frame ~= nil
    end
    function api.shown()
        local w = mesh:K2_GetComponentLocation()
        return w.X - home.X, w.Y - home.Y, w.Z - home.Z
    end
    function api.pickup() flag.owner = object() end
    function api.reattach() root.parent = parent; attached(context) end
    function api.blending() return frame ~= nil end
    return api
end
"""

THROW_SPEED = 2000.0  # cm/s along the aim, added to the carrier's velocity
GRAVITY = 980.0       # cm/s^2
FLOOR = -200.0        # the floor under the hands, cm
SLIDE = 0.25          # seconds a landed flag slides to rest


def ballistic(p0, v0, tau, floor):
    """Flight under gravity, then a straight slide to rest on the floor."""
    land = float('inf')
    if floor is not None:
        vz, h = v0[2], p0[2] - floor
        land = (vz + (vz * vz + 2 * GRAVITY * h) ** 0.5) / GRAVITY
    if tau <= land:
        p = (p0[0] + v0[0] * tau, p0[1] + v0[1] * tau, p0[2] + v0[2] * tau - 0.5 * GRAVITY * tau * tau)
        return p, (v0[0], v0[1], v0[2] - GRAVITY * tau), land
    u = min(tau - land, SLIDE)
    k = u - u * u / (2 * SLIDE)
    scale = 1 - u / SLIDE
    return ((p0[0] + v0[0] * (land + k), p0[1] + v0[1] * (land + k), floor),
            (v0[0] * scale, v0[1] * scale, 0.0), land)


BACKWARD_TOLERANCE = 10  # cm: a sparse-update stop estimate may settle back this much


def throw_horizontal(speed_ms, aim):
    """Horizontal speed of the perfect throw, cm/s."""
    norm = sum(a * a for a in aim) ** 0.5
    vx = speed_ms * 100.0 + aim[0] / norm * THROW_SPEED
    vy = aim[1] / norm * THROW_SPEED
    return (vx * vx + vy * vy) ** 0.5


def largest_backward_step(rows, after):
    """Largest one-frame move of the picture against the server flag's horizontal travel."""
    worst = 0.0
    for before, row in zip(rows, rows[1:]):
        if row['t'] <= after:
            continue
        travel = (row['server'][0] - before['server'][0], row['server'][1] - before['server'][1])
        size = (travel[0] ** 2 + travel[1] ** 2) ** 0.5
        if size < 1e-6:
            continue
        step = ((row['shown'][0] - before['shown'][0]) * travel[0]
                + (row['shown'][1] - before['shown'][1]) * travel[1]) / size
        worst = max(worst, -step)
    return worst


def simulate(lua, factory, speed_ms, delay, aim, ping_ms=None, remote=False, event=None,
             dt=1 / 60, update_every=None, floor=FLOOR, wall_at=None, bounce_at=None,
             trace_mode=None, duration=None, fail_at=None, world_gravity=True, api=None, retire=True,
             floor_bounce=None, deliveries=None):
    """Fly one throw. The server path trails the perfect throw by the delay."""
    norm = sum(a * a for a in aim) ** 0.5
    aim = tuple(a / norm for a in aim)
    carrier = speed_ms * 100.0
    vf = tuple((carrier if i == 0 else 0.0) + aim[i] * THROW_SPEED for i in range(3))
    start = tuple(a * 80 for a in aim)

    def flight(tau):
        if floor_bounce is not None:
            # The flag bounces off the floor once, keeping floor_bounce of its fall speed.
            first = ballistic(start, vf, 0.0, floor)[2]
            if tau <= first:
                return ballistic(start, vf, tau, floor)[:2]
            p, v, _ = ballistic(start, vf, first, floor)
            return ballistic(p, (v[0], v[1], -v[2] * floor_bounce), tau - first, floor)[:2]
        if bounce_at is None or tau <= bounce_at:
            return ballistic(start, vf, tau, floor)[:2]
        p, v, _ = ballistic(start, vf, bounce_at, floor)
        return ballistic(p, (-v[0], -v[1], v[2]), tau - bounce_at, floor)[:2]

    planes = []
    if floor is not None:
        planes.append({'X': 0, 'Y': 0, 'Z': 1, 'd': floor})
    horizontal = (vf[0] ** 2 + vf[1] ** 2) ** 0.5
    if wall_at is not None:
        # A wall across the flight where the perfect throw is wall_at seconds out.
        n = (-vf[0] / horizontal, -vf[1] / horizontal)
        p, _ = flight(wall_at)
        planes.append({'X': n[0], 'Y': n[1], 'Z': 0, 'd': n[0] * p[0] + n[1] * p[1]})
    if api is None:
        api = factory(delay * 1000 if ping_ms is None else ping_ms, carrier, remote,
                      lua.table_from([lua.table_from(p) for p in planes]), None)
    api.traceMode = None if fail_at else trace_mode
    if world_gravity is not True:
        api.worldGravity = world_gravity or False

    def vec(v):
        return lua.table_from({'X': v[0], 'Y': v[1], 'Z': v[2]})

    api.time = delay
    hands = (carrier * delay, 0.0, 0.0)
    location, velocity = flight(0.0)
    api.detach(vec(hands), vec(location), vec(velocity))
    offset = sum(v * v for v in vf) ** 0.5 * delay
    land = ballistic(start, vf, 0.0, floor)[2]
    if duration is None:
        duration = min(land + SLIDE + 1.0 + (bounce_at or 0), 12.0)
    path = flight
    rows, t, next_update = [], delay, delay
    latest = 0
    while t < delay + duration:
        t += dt
        update = update_every is None or t >= next_update - 1e-9
        sample = t - delay
        if deliveries is not None:
            # Arrival frame -> source frame. Ignore a late packet that a
            # newer one overtook, but allow explicit repeats of the last one.
            stamp = deliveries.get(len(rows) + 1, -1)
            update = stamp >= latest
            if update:
                latest = stamp
                sample = stamp * dt
        if update:
            location, velocity = path(sample)
            next_update = t + (update_every or 0)
        if fail_at is not None and fail_at <= t - delay:
            api.traceMode = trace_mode
        if event and event[0] <= t - delay:
            if event[1] == 'returned':
                location, velocity = (5000.0, 5000.0, floor or 0.0), (0.0, 0.0, 0.0)
                path = lambda tau: ((5000.0, 5000.0, floor or 0.0), (0.0, 0.0, 0.0))  # noqa: E731
            elif event[1] == 'pickup':
                api.pickup()
            elif event[1] == 'reattach':
                api.reattach()
            event, update = None, True
        api.step(dt, vec(location), vec(velocity), update)
        shown = api.shown()
        perfect, _ = path(t)
        error = tuple(shown[i] - perfect[i] for i in range(3))
        along = sum(error[i] * aim[i] for i in range(3))
        side = sum((error[i] - along * aim[i]) ** 2 for i in range(3)) ** 0.5
        ahead = (error[0] * vf[0] + error[1] * vf[1]) / horizontal if horizontal else 0.0
        rows.append({'t': t - delay, 'side': side, 'back': max(0.0, -along), 'ahead': ahead,
                     'error': sum(v * v for v in error) ** 0.5, 'shown': shown, 'server': location,
                     'lead': tuple(shown[i] - location[i] for i in range(3)),
                     'trail': sum((shown[i] - location[i]) ** 2 for i in range(3)) ** 0.5,
                     'blending': api.blending(), 'landed': t >= land,
                     'speed': sum(v * v for v in velocity) ** 0.5, 'traces': api.traces})
    if retire:
        api.service.retire()
    logs = [api.logs[i + 1] for i in range(len(api.logs))]
    return rows, logs, offset, planes, api


def largest_step(rows, start, end):
    """The largest one-frame change of the lead (the picture against the server flag) in a
    window, and the largest lead in it."""
    change, size = 0.0, 0.0
    for before, after in zip(rows, rows[1:]):
        if start <= after['t'] <= end:
            change = max(change, sum((after['lead'][i] - before['lead'][i]) ** 2 for i in range(3)) ** 0.5)
            size = max(size, sum(v * v for v in after['lead']) ** 0.5)
    return change, size


class ArcTraceTests(unittest.TestCase):
    """The shared arc sweep (runtime-fixes/arc_trace.lua)."""

    def sweep(self, blocked_below=None, mode=None):
        lua = LuaRuntime()
        arc = lua.execute((Path(__file__).resolve().parent / 'runtime-fixes/arc_trace.lua').read_text(encoding='utf-8'))
        segments = []

        def trace(_self, context, a, b, objects, complex_, ignore, draw, hit, self_ignore, c1, c2, t):
            segments.append(((a['X'], a['Z']), (b['X'], b['Z'])))
            if mode == 'error':
                raise RuntimeError('trace refused')
            if blocked_below is None or b['Z'] > blocked_below:
                return None if mode == 'unconfirmed' else False
            if mode != 'unreadable':
                f = (a['Z'] - blocked_below) / (a['Z'] - b['Z'])
                point = lua.table_from({'X': a['X'] + (b['X'] - a['X']) * f, 'Y': 0, 'Z': blocked_below})
                if mode == 'nested':
                    hit['OutHit'] = lua.table_from({'ImpactPoint': point})
                elif mode == 'location':
                    hit['Location'] = point
                else:
                    hit['ImpactPoint'] = point
            return True
        system = lua.table_from({'LineTraceSingleForObjects': trace})
        lua.globals().StaticFindObject = lambda path: system
        helper = arc(lua.table_from({'valid': lambda v: v is not None}))
        result = helper.sweep('ctx', lua.table_from({'X': 0, 'Y': 0, 'Z': 0}),
                              lua.table_from({'X': 1000, 'Y': 0, 'Z': 0}), -1000, 1.2,
                              lua.table_from(['flag']))
        result = result if isinstance(result, tuple) else (result,)
        clear, point = (tuple(result) + (None, None))[:2]
        return clear, point, segments

    def test_sweep_follows_the_arc_in_three_segments(self):
        clear, point, segments = self.sweep()
        self.assertEqual(clear, 1.2)
        self.assertEqual(len(segments), 3)
        # Each segment ends on the falling arc: z = -500 t^2.
        for (_, (x, z)), t in zip(segments, (0.4, 0.8, 1.2)):
            self.assertAlmostEqual(x, 1000 * t)
            self.assertAlmostEqual(z, -500 * t * t)

    def test_sweep_stops_at_the_first_surface_under_a_falling_arc(self):
        clear, point, segments = self.sweep(blocked_below=-200)
        # z = -200 at t = 0.632 s, in the second segment; the third is never traced.
        self.assertEqual(len(segments), 2)
        self.assertEqual(point['Z'], -200)
        # The chord of a falling arc meets the floor first: the stop is never late.
        self.assertTrue(0.55 < clear <= 0.633, clear)

    def test_hit_is_read_in_either_shape(self):
        # UE4SS may fill the OutHit table itself or nest the struct under its name;
        # ImpactPoint first, else Location.
        for mode in (None, 'nested', 'location'):
            with self.subTest(mode=mode):
                clear, point, _ = self.sweep(blocked_below=-200, mode=mode)
                self.assertTrue(0.55 < clear <= 0.633, clear)
                self.assertEqual(point['Z'], -200)

    def test_failed_or_unreadable_sweep_returns_nothing(self):
        # nil and why: 'unreadable' = the call said blocked but no finite point came back;
        # 'refused' = the call failed or returned something other than a bool.
        for mode, kind in (('error', 'refused'), ('unreadable', 'unreadable'), ('unconfirmed', 'refused')):
            with self.subTest(mode=mode):
                clear, why, _ = self.sweep(blocked_below=-200 if mode == 'unreadable' else None, mode=mode)
                self.assertIsNone(clear)
                self.assertEqual(why, kind)


class FlagThrowLeadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parent
        module = (root / 'runtime-fixes/flag_release_handoff.lua').read_text(encoding='utf-8')
        arc = (root / 'runtime-fixes/arc_trace.lua').read_text(encoding='utf-8')
        cls.lua = LuaRuntime()
        cls.factory = staticmethod(cls.lua.execute(FLIGHT_FIXTURE, cls.lua.execute(module), cls.lua.execute(arc)))

    def fly(self, *args, **kwargs):
        return simulate(self.lua, self.factory, *args, **kwargs)[:3]

    def backward_sample(self, *, native=True, remote=False, age=0, ping=270, carrier=5000,
                        velocity=(2850, 0, -49), hands=(1850, 0, 152), prepare=None):
        # #1165. 320 ms transit, 270 ms measured RTT, first 20 Hz packet lost.
        # Both host drivers release at (-83,0,152) with velocity (2850,0,0).
        def vec(v):
            return self.lua.table_from(dict(zip('XYZ', v)))
        api = self.factory(ping, carrier, remote, self.lua.table(), None)
        if prepare:
            self.lua.execute('local api=...; ' + prepare, api)
        api.detach(vec(hands), vec((59.5, 0, 150.775)), vec(velocity) if velocity else None, native, age)
        return api

    def test_backward_sample_moves_only_native_art_on_both_views(self):
        for remote in (False, True):
            for native in (False, True):
                with self.subTest(remote=remote, native=native):
                    api = self.backward_sample(remote=remote, native=native)
                    if not native:
                        self.assertEqual(api.writes, 0)
                        self.assertIsNone(api.logs[1])
                        api.position = api.movement.Location
                        api.step(.016, None, None, False)
                    mode = 'watch' if remote else 'blend'
                    self.assertEqual(api.logs[1], 'FLAG_RELEASE_HANDOFF|distanceCm=1790.5|ageMs=0|pingMs=270|'
                                     f'speed=5000|allowedCm=1858|easeMs=600|nativeBackCmPerS=2150.0|mode={mode}')
                    self.assertEqual(api.position.X, 59.5)
                    self.assertLess(math.dist(api.shown(), (1850, 0, 152)), .01)
                    api.pickup()
                    self.assertFalse(api.step(.016, None, None, False))
                    self.assertLess(math.dist(api.shown(), (59.5, 0, 150.775)), .01)
                    self.assertEqual(api.writes, 0)

    def test_catch_interrupts_a_backward_throw_during_component_discovery(self):
        for remote in (False, True):
            for native in (False, True):
                with self.subTest(remote=remote, native=native):
                    api = self.backward_sample(remote=remote, native=native, prepare="""
                        local components=api.flag.K2_GetComponentsByClass
                        function api.flag:K2_GetComponentsByClass(...)
                            self.K2_GetComponentsByClass=components
                            local previous=self.r_HeldBy
                            self.r_HeldBy=api.mesh
                            api.step(0,api.position,api.movement.LinearVelocity,true)
                            self.r_HeldBy=previous
                            api.interrupted=true
                            return components(self,...)
                        end
                    """)
                    if not native:
                        api.position = api.movement.Location
                        api.step(.016, None, None, False)
                    self.assertTrue(api.interrupted)
                    self.assertEqual(api.writes, 0)
                    self.assertEqual(api.shown()[0], api.position.X)
                    self.assertFalse(api.blending())
                    self.assertFalse(api.step(.016, None, None, False))
                    self.assertNotIn('UNAVAILABLE', str(api.logs[1]))

    def test_backward_sample_cannot_seed_or_survive_a_changed_release(self):
        # A final owner read can invalidate the mesh or the identity checked at detach.
        for change in ('api.mesh.GetCollisionEnabled=function() return 1 end',
                       'api.controller.Pawn=nil', 'api.flag.RootComponent=nil',
                       'api.flag.r_HeldBy=api.mesh', 'api.service.retire()', 'api.time=.06',
                       'api.carrier.PlayerState={r_bDead=true}'):
            with self.subTest(during_owner_read=change):
                api = self.backward_sample(native=False)
                api.position = api.movement.Location
                self.lua.execute('local api=...; local n=0; api.flag.GetOwner=function() '
                                 'n=n+1; if n==2 then ' + change + ' end; return nil end', api)
                self.assertFalse(api.step(.016, None, None, False))
                self.assertEqual(api.writes, 0)
                self.assertEqual(api.shown()[0], api.position.X)
                self.assertNotIn('mode=', api.logs[1] or '')
        for event in ('', 'api.pickup()', 'api.reattach()', 'api.service.retire()',
                      'api.controller.Pawn=nil', 'api.carrier.PlayerState={r_bDead=true}',
                      'api.flag.GetHeldBy=function() return {bReturned=true} end', 'api.flag.r_HeldBy=api.mesh',
                      'api.flag.GetHeldBy=function() return {bReturned=false,Holder={GetAddress=function()return 7 end}} end',
                      'api.flag.RootComponent=nil', 'api.root.GetOwner=function() return nil end',
                      'api.movement.Location={X=12,Y=0,Z=0}', 'api.movement.LinearVelocity.Z=99',
                      'api.movement.LinearVelocity.X=5000', 'api.flag.HasAuthority=function()return true end',
                      'api.flag.GetHeldBy=function() error("unreadable") end',
                      'api.mesh.GetCollisionEnabled=function() return 1 end', 'api.time=.05', 'api.time=-.02'):
            with self.subTest(event=event):
                api = self.backward_sample(native=False)
                if event:
                    api.position = api.movement.Location
                    self.lua.execute('local api=...; ' + event, api)
                self.assertFalse(api.step(.016, None, None, False))
                self.assertEqual(api.writes, 0)
                self.assertEqual(api.shown()[0], api.position.X)
                self.assertNotIn('mode=', api.logs[1] or '')

    def test_backward_sample_duplicate_and_adjacent_limits(self):
        for same in (False, True):
            api = self.backward_sample(native=False)
            point = api.movement.Location
            if not same:
                point = self.lua.table(X=62.5, Y=0, Z=150.775)
            api.step(.016, point, api.movement.LinearVelocity, True)
            self.assertEqual(api.writes, 0)
            self.assertEqual(api.blending(), same)
            self.assertEqual(api.shown()[0], 1850 if same else 62.5)
        # 311.89 vs 311.90 ms transit. Identical rounded offsets straddle the exact cap.
        for transit, exceptional in ((311.89, False), (311.90, True)):
            api = self.backward_sample(hands=(5 * (transit + 50), 0, 152))
            self.assertIn('distanceCm=1750.0', api.logs[1])
            self.assertEqual('nativeBackCmPerS=' in api.logs[1], exceptional)
            self.assertEqual(api.writes, 0)

    def test_backward_sample_accepts_both_five_degree_edges_only(self):
        for yaw, expected in ((175, True), (185, True), (174.99, False), (185.01, False)):
            with self.subTest(yaw=yaw):
                angle = math.radians(yaw)
                v = (5000 + 2150 * math.cos(angle), 2150 * math.sin(angle), -49)
                api = self.backward_sample(velocity=v)
                self.assertEqual('nativeBackCmPerS=2141.8' in api.logs[1], expected)
                self.assertEqual(api.blending(), expected)
                self.assertEqual(api.writes, 0)

    def test_backward_sample_handles_a_late_tail_without_loosening_near_or_weak_motion(self):
        # 240.883 ms median RTT, first delivery at 361.006 ms including a lost 50 ms step.
        for remote in (False, True):
            for native in (False, True):
                with self.subTest(remote=remote, native=native):
                    api = self.backward_sample(ping=240.883, hands=(1805.03, 0, 152), remote=remote, native=native)
                    if not native:
                        self.assertIsNone(api.logs[1])
                        api.position = api.movement.Location
                        api.step(.016, None, None, False)
                    mode = 'watch' if remote else 'blend'
                    self.assertEqual(api.logs[1], 'FLAG_RELEASE_HANDOFF|distanceCm=1745.5|ageMs=0|pingMs=241|'
                                     f'speed=5000|allowedCm=1962|easeMs=600|nativeBackCmPerS=2150.0|mode={mode}')
                    self.assertLess(math.dist(api.shown(), (1805.03, 0, 152)), .01)
                    self.assertEqual(api.position.X, 59.5)
                    self.assertEqual(api.writes, 0)
        late = self.backward_sample(native=False, hands=(1918, 0, 152))
        late.position = late.movement.Location
        late.pickup()
        self.assertFalse(late.step(.016, None, None, False))
        self.assertEqual(late.shown()[0], 59.5)
        self.assertEqual(late.writes, 0)
        # The former 1918 cm hands case is just beyond the single relative-motion sample.
        # Mixed motion must still stop there. Clear level travel may extend only to 2107.5 cm.
        for x in (1918, 2166.99):
            api = self.backward_sample(hands=(x, 0, 152))
            self.assertTrue(api.blending())
            self.assertIn('allowedCm=2108', api.logs[1])
            self.assertEqual(api.writes, 0)
        for args in (dict(ping=20, hands=(710, 0, 152)), dict(hands=(2167, 0, 152)),
                     dict(hands=(1918, 0, 152), velocity=(2850, 0, -200)),
                     dict(hands=(1918, 0, 152), velocity=(4800, 0, 0)),
                     dict(hands=(1918, 0, 340)), dict(hands=(1918, 180, 152)),
                     dict(hands=(1940, 0, 152), velocity=(2850, 0, 451),
                          prepare='api.carrier.GetVelocity=function()return {X=5000,Y=0,Z=500}end'),
                     dict(hands=(2160, 0, 152), age=.01),
                     dict(hands=(2620, 0, 152), carrier=6500, velocity=(4350, 0, -49))):
            with self.subTest(args=args):
                api = self.backward_sample(**args)
                self.assertIn('reason=too_far', api.logs[1])
                self.assertFalse(api.blending())
                self.assertEqual(api.writes, 0)

    def test_backward_sample_bounds_and_ordinary_handoffs(self):
        # The evidence format rounds age to whole milliseconds. The additional
        # allowance must never produce a handoff reported at or past 50 ms.
        for age, x, accepted in ((.04949, 2057.9, True), (.04951, 2057.9, False),
                                 (.04960, 2057.9, False), (.04990, 2059.1, False)):
            with self.subTest(age=age):
                api = self.backward_sample(age=age, hands=(x, 0, 152))
                self.assertEqual(api.blending(), accepted)
                self.assertEqual('nativeBackCmPerS=' in api.logs[1], accepted)
                self.assertIn('ageMs=49|' if accepted else 'ageMs=50|', api.logs[1])
                self.assertEqual(api.writes, 0)
        ordinary = self.backward_sample(age=.0496)
        self.assertTrue(ordinary.blending())
        self.assertNotIn('nativeBackCmPerS=', ordinary.logs[1])
        for args in (dict(ping=None), dict(velocity=None), dict(velocity=(0, 0, 0)),
                     dict(velocity=(7150, 0, 0)), dict(velocity=(2850, 500, 0)), dict(velocity=(-20, 0, 0)),
                     dict(hands=(-1731, 0, 152)), dict(hands=(59.5, 1790, 152)),
                     dict(hands=(1910, 0, 152), age=.001, velocity=(4800, 0, 0)),
                     dict(carrier=12000, ping=200, hands=(3260, 0, 152)),
                     dict(carrier=8000, ping=300, hands=(3312, 0, 152), age=.04),
                     dict(carrier=12000, ping=280, hands=(4070, 0, 152)),
                     dict(age=.05, hands=(2080, 0, 152))):
            with self.subTest(args=args):
                api = self.backward_sample(**args)
                self.assertIn('SKIPPED', api.logs[1])
                self.assertEqual(api.writes, 0)
                self.assertFalse(api.blending())
        for native in (False, True):
            api = self.backward_sample(native=native, age=.009)
            self.assertEqual(api.logs[1], 'FLAG_RELEASE_HANDOFF|distanceCm=1790.5|ageMs=9|pingMs=270|'
                             'speed=5000|allowedCm=1795|easeMs=600|mode=blend')
            self.assertEqual(api.writes, int(not native))

    def test_native_placement_preserves_the_throwers_first_frame_and_lead(self):
        # At 50 m/s a side throw can already be over 12 m away when movement
        # arrives. Compare both orders, including a lost first 20 Hz sample.
        def vec(v):
            return self.lua.table_from(dict(zip('XYZ', v)))

        for ping, delay, first in ((20, .020, 0), (250, .250, 0), (250, .225, .05), (250, .275, .05)):
            for name, aim in DIRECTIONS.items():
                with self.subTest(delay=delay, first=first, direction=name):
                    start = tuple(a * 80 for a in aim)
                    speed = (5000 + aim[0] * THROW_SPEED, aim[1] * THROW_SPEED, aim[2] * THROW_SPEED)
                    hands = (5000 * (delay + first), 0, 0)
                    paths = []
                    for native in (False, True):
                        api = self.factory(ping, 5000, False, self.lua.table(), None)
                        p, v, _ = ballistic(start, speed, first, None)
                        api.detach(vec(hands), vec(p), vec(v), native)
                        self.assertEqual(api.writes, int(not native))
                        self.assertLess(math.dist(api.shown(), hands), .01)
                        self.assertIn('mode=blend', api.logs[1])
                        shown = []
                        for frame in range(1, 43):
                            p, v, _ = ballistic(start, speed, first + frame / 60, None)
                            api.step(1 / 60, vec(p), vec(v), frame % 3 == 0)
                            shown.append(api.shown())
                        paths.append(shown)
                        self.assertGreater(shown[-1][0], p[0])
                        self.assertTrue(api.service.retire())
                        self.assertLess(math.dist(api.shown(), p), .01)
                        self.assertEqual(api.writes, int(not native))
                    self.assertEqual(*paths)

    def test_lead_keeps_every_throw_on_the_perfect_path(self):
        for name, aim in DIRECTIONS.items():
            for speed in (15, 30, 50):
                for delay in (0.05, 0.14, 0.30):
                    with self.subTest(direction=name, speed=speed, delay=delay):
                        rows, logs, offset = self.fly(speed, delay, aim)
                        bound = 100 + 0.1 * offset
                        # In flight the picture stays on the perfect throw across the view,
                        # and is behind it only while the release ease runs.
                        flight = [r for r in rows if not r['landed']]
                        self.assertLess(max([r['side'] for r in flight] or [0]), bound)
                        self.assertLess(max([r['back'] for r in flight if r['t'] > 0.6] or [0]), bound)
                        # After the ease it never runs past the landing (during the ease the hands
                        # can be past it: the flag stays in them until the server's detach), and it
                        # never goes through the floor.
                        self.assertLess(max([r['ahead'] for r in rows if r['landed'] and r['t'] > 0.6] or [0]),
                                        bound)
                        self.assertGreater(min(r['shown'][2] for r in rows), FLOOR - 0.01)
                        # Known limit: until the server's flag touches down, nothing says how it
                        # will slide, so the picture waits at the landing point while the perfect
                        # throw slides on. That lag is allowed up to one round trip of slide at the
                        # touchdown speed; from the frame after the server's flag is on the floor
                        # it is back within the bound.
                        slide = throw_horizontal(speed, aim) * delay
                        landed = [r for r in rows if r['landed'] and r['t'] > 0.6]
                        self.assertLess(max([-r['ahead'] for r in landed] or [0]), bound + slide)
                        down = next(r['t'] for r in rows if r['server'][2] <= FLOOR + 0.5)
                        self.assertLess(max([-r['ahead'] for r in landed if r['t'] > down + 0.02] or [0]),
                                        bound)
                        # At rest it sits exactly on the server's flag, with nothing left running.
                        self.assertLess(rows[-1]['trail'], 0.01)
                        self.assertFalse(rows[-1]['blending'])
                        head, fields = log_fields(logs[-1])
                        self.assertEqual((head, fields['reason']), ('FLAG_RELEASE_LEAD', 'rest'))
                        self.assertEqual(fields['traceFailed'], '0')
                        # No visible jump after the ease, landing included: one frame never moves the
                        # picture against the server flag by more than the flag's own frame step
                        # plus a small share of the lead.
                        largest = max(sum(v * v for v in r['lead']) ** 0.5 for r in rows)
                        for before, after in zip(rows, rows[1:]):
                            if after['t'] > 0.61:
                                change = sum((after['lead'][i] - before['lead'][i]) ** 2 for i in range(3)) ** 0.5
                                self.assertLess(change, 0.15 * largest + after['speed'] / 60 + 50)

    def test_picture_never_steps_back_along_the_throw(self):
        # After the release ease, the picture never moves backward along the server flag's
        # horizontal direction of travel from one frame to the next: in flight, at a floor or
        # wall, at a bounce, while sliding and with sparse updates. (During the ease the
        # thrower's hands can be past the landing point; a return, pickup or reattach snaps by
        # the server's word; the 10 s expiry fades back on purpose.)
        cases = (('plain', {}), ('sparse', {'update_every': 0.2}), ('bounce', {'bounce_at': 0.5}),
                 ('wall', {'floor': None, 'wall_at': 1.0, 'duration': 1.4}))
        for name, aim in DIRECTIONS.items():
            for speed in (15, 30, 50):
                for delay in (0.05, 0.14, 0.30):
                    for case, kwargs in cases:
                        with self.subTest(direction=name, speed=speed, delay=delay, case=case):
                            rows = self.fly(speed, delay, aim, **kwargs)[0]
                            self.assertLess(largest_backward_step(rows, 0.6), BACKWARD_TOLERANCE)

    def test_surface_ahead_caps_the_picture(self):
        for name, aim in DIRECTIONS.items():
            for speed in (15, 30, 50):
                for delay in (0.05, 0.14, 0.30):
                    with self.subTest(direction=name, speed=speed, delay=delay):
                        rows, logs, _, planes, _ = simulate(self.lua, self.factory, speed, delay, aim,
                                                         floor=None, wall_at=1.0, duration=1.4)
                        wall = planes[-1]

                        def side(p):
                            return wall['X'] * p[0] + wall['Y'] * p[1] - wall['d']
                        # After the release ease, while the server flag is short of the wall, the
                        # picture is too. (During the ease the thrower's hands, carried with the
                        # flag, are blended in; they are not traced.)
                        before = [r for r in rows if side(r['server']) > 0 and r['t'] > 0.6]
                        self.assertTrue(before)
                        self.assertGreater(min(side(r['shown']) for r in before), -0.01)
                        self.assertGreater(int(log_fields(logs[-1])[1]['traceCapped']), 0)

    def test_floor_under_a_falling_arc_caps_the_picture(self):
        for speed in (15, 30, 50):
            rows, logs, offset = self.fly(speed, 0.30, DIRECTIONS['down'])
            self.assertGreater(min(r['shown'][2] for r in rows), FLOOR - 0.01)
            self.assertLess(max(r['ahead'] for r in rows if r['landed'] and r['t'] > 0.6), 100 + 0.1 * offset)
            self.assertGreater(int(log_fields(logs[-1])[1]['traceCapped']), 0)

    def test_floor_margin_and_falling_arc(self):
        for name in ('forward', 'left', 'down'):
            with self.subTest(direction=name):
                # The picture stops short of the floor while the server flag is still in the air.
                rows, logs, _ = self.fly(30, 0.30, DIRECTIONS[name])
                airborne = [r for r in rows if r['t'] > 0.61 and r['server'][2] > FLOOR + 1]
                for r in airborne:
                    self.assertGreater(r['shown'][2], min(r['server'][2], FLOOR + 1) - 0.01)
                # On a long fall the picture follows the arc, gravity included, not a straight line.
                # The flag's own measured gravity replaces the world's (here half as strong).
                for world in (True, -490):
                    rows, logs, _ = self.fly(30, 0.30, DIRECTIONS[name], floor=-30000, duration=2.5,
                                             world_gravity=world)
                    self.assertLess(max(r['error'] for r in rows if 0.7 < r['t'] < 2.0), 5)

    def test_failed_or_unreadable_trace_keeps_the_uncapped_lead(self):
        # Keep the original guard name for the registry. Open flight still
        # leads, but a confirmed block or a blind descent limits the prediction.
        for mode, kind in (('error', 'refused'), ('unreadable', 'unreadable')):
            for name in ('forward', 'left', 'down'):
                for speed, delay in ((15, 0.05), (50, 0.30)):
                    with self.subTest(mode=mode, direction=name, speed=speed, delay=delay):
                        aim = DIRECTIONS[name]
                        rows, logs, offset = self.fly(speed, delay, aim, trace_mode=mode)
                        bound = 100 + 0.1 * offset
                        flight = [r for r in rows if not r['landed'] and r['t'] > 0.6]
                        self.assertLess(max([r['side'] for r in flight] or [0]), bound)
                        self.assertLess(max([r['back'] for r in flight] or [0]), bound)
                        landed = [r for r in rows if r['landed'] and r['t'] > 0.6]
                        self.assertLess(max([r['ahead'] for r in landed] or [0]), bound)
                        if name != 'down':
                            # At 300 ms, by the end of the ease this throw has
                            # already landed. Verify the open-air lead on a
                            # rising throw instead of requiring overshoot.
                            rising = (aim[0], aim[1], 1)
                            high, _, _ = self.fly(speed, delay, rising, trace_mode=mode, duration=1)
                            self.assertGreater(min(r['trail'] for r in high if r['t'] > 0.61),
                                               0.5 * throw_horizontal(speed, rising) * delay)
                        head, fields = log_fields(logs[-1])
                        self.assertEqual((head, fields['reason']), ('FLAG_RELEASE_LEAD', 'rest'))
                        self.assertGreater(int(fields['traceFailed']), 0)
                        self.assertEqual(int(fields['trace' + kind.capitalize()]), int(fields['traceFailed']))

    def test_missing_first_hit_never_projects_through_landing(self):
        # No readable surface on this throw. A positive hit can still stop the
        # art on its verified path. A refused sweep cannot supply a floor.
        for mode in ('unreadable', 'error'):
            for name in ('forward', 'left', 'right', 'backward'):
                with self.subTest(mode=mode, direction=name):
                    rows, logs, _ = self.fly(50, 0.30, DIRECTIONS[name], trace_mode=mode)
                    settled = [r for r in rows if r['t'] > 0.6]
                    self.assertGreaterEqual(min(r['shown'][2] for r in settled), FLOOR - 0.01)
                    self.assertLess(max(r['ahead'] for r in settled if r['landed']), BACKWARD_TOLERANCE)
                    self.assertLess(largest_backward_step(rows, 0.6), BACKWARD_TOLERANCE)
                    self.assertFalse(rows[-1]['blending'])
                    self.assertEqual(log_fields(logs[-1])[1]['reason'], 'rest')

    def test_refused_sweep_eases_through_apex_and_midflight_loss(self):
        for aim, fail_at in (((1, 0, 1), None), ((1, 0, 0), 0.8)):
            with self.subTest(aim=aim, fail_at=fail_at):
                rows, _, _ = self.fly(50, 0.30, aim, floor=-1500, trace_mode='error', fail_at=fail_at)
                self.assertLess(largest_backward_step(rows, 0.6), BACKWARD_TOLERANCE)
                self.assertGreaterEqual(min(r['shown'][2] for r in rows), -1500.01)
                if fail_at is None:
                    rising = [r for r in rows if 0.7 < r['t'] < 1]
                    self.assertLess(max(r['error'] for r in rising), 5)

    def test_slide_does_not_run_ahead_between_delayed_packets(self):
        # 60 fps, 20 updates/s. Each tenth update starting at #3 may be
        # dropped. Vary arrival by up to two frames independently of loss.
        for jitter, loss in ((False, False), (True, False), (False, True), (True, True)):
            offsets = (0, 2, -2, 1, 0, -1) if jitter else (0,)
            arrivals = {3 * n + offsets[(n - 1) % len(offsets)]: 3 * n
                        for n in range(1, 45) if not loss or n % 10 != 3}
            for mode in (None, 'unreadable', 'error'):
                for name in ('forward', 'left'):
                    with self.subTest(jitter=jitter, loss=loss, mode=mode, direction=name):
                        rows, logs, _ = self.fly(50, 0.25, DIRECTIONS[name], deliveries=arrivals, trace_mode=mode)
                        settled = [r for r in rows if r['t'] > 0.6]
                        self.assertLess(max(r['ahead'] for r in settled), BACKWARD_TOLERANCE)
                        self.assertLess(largest_backward_step(rows, 0.6), BACKWARD_TOLERANCE)
                        self.assertGreaterEqual(min(r['shown'][2] for r in settled), FLOOR - 0.01)
                        self.assertEqual(log_fields(logs[-1])[1]['reason'], 'rest')
                        self.assertLess(rows[-1]['trail'], 0.01)

    def test_late_falling_updates_keep_the_same_arc(self):
        # Same 250 ms throw and 20 Hz packets, but a different arrival phase.
        # Packet 11 is missing. Frames 32 and 37 span 100 ms of flight in
        # 83 ms of wall time, which used to pull the lead back by 54 cm.
        offsets = (0, -1, 0, 2, -2, 1)
        arrivals = {3 * n + offsets[(n - 1) % 6]: 3 * n for n in range(1, 45) if n % 10 != 1}
        rows, logs, _ = self.fly(50, 0.25, DIRECTIONS['forward'], deliveries=arrivals)
        self.assertLess(largest_backward_step(rows, 0.6), BACKWARD_TOLERANCE)
        self.assertEqual(log_fields(logs[-1])[1]['reason'], 'rest')

    def test_arc_gravity_uses_paired_samples_and_rejects_unstable_estimates(self):
        # Infer the actual sweep curvature from its endpoint on an open map.
        def vec(x, z):
            return self.lua.table_from({'X': x, 'Y': 0, 'Z': z})

        def gravity(z0, vz0, z1, vz1, override):
            api = self.factory(250, 3000, False, self.lua.table_from([]), None)
            api.globalGravity = override
            api.detach(vec(750, 0), vec(0, 0), vec(3000, vz0))
            api.step(0.1, vec(300, z0), vec(3000, vz0), True)
            api.step(0.05, vec(600, z1), vec(3000, vz1), True)
            end = api.segments[len(api.segments)].b
            t = (end.X - 600) / 3000
            api.service.retire()
            self.assertGreater(t, 0)
            return 2 * (end.Z - z1 - vz1 * t) / (t * t)

        # 100 ms of fall, delivered after only 50 ms. The flag's own
        # acceleration supersedes the weaker world setting.
        self.assertAlmostEqual(gravity(0, -100, -14.9, -198, -490), -980)
        self.assertAlmostEqual(gravity(0, 100, 10, 100, 0), 0)
        for dz, before, after in ((0.1, 20, 10), (0, -100, -149), (8, 120, -20),
                                  (-10, -200, 250), (-5, -100, -500), (-20, -100, -104)):
            with self.subTest(dz=dz, before=before, after=after):
                self.assertAlmostEqual(gravity(0, before, dz, after, -490), -490)

    def test_repeated_ground_samples_wait_for_real_slide_motion(self):
        packets = {frame: frame for frame in range(3, 132, 3)}
        # Touchdown at 39 includes airborne travel. Repeat that same sample,
        # then repeat the first all-ground update at 42.
        for duplicate in (False, True):
            if duplicate:
                packets.update({40: 39, 41: 39, 43: 42, 44: 42})
            rows, _, _ = self.fly(50, 0.25, DIRECTIONS['forward'], deliveries=packets)
            self.assertEqual(rows[38]['server'], rows[40]['server'])
            self.assertAlmostEqual(rows[38]['shown'][0], rows[40]['shown'][0], delta=0.01)
            self.assertGreater(rows[43]['trail'], 100)
            self.assertLess(max(r['ahead'] for r in rows[38:]), BACKWARD_TOLERANCE)

    def test_unreadable_wall_holds_last_clear_reach_after_traces_stop(self):
        for name in ('forward', 'left'):
            with self.subTest(direction=name):
                rows, logs, _, planes, _ = simulate(self.lua, self.factory, 50, 0.30, DIRECTIONS[name],
                                                   floor=None, wall_at=1.2, duration=1.18, trace_mode='unreadable')
                wall = planes[-1]

                def distance(p):
                    return wall['X'] * p[0] + wall['Y'] * p[1] - wall['d']

                approaching = [r for r in rows if r['t'] > 0.95]
                self.assertTrue(approaching)
                self.assertGreater(min(distance(r['shown']) for r in approaching), -0.01)
                self.assertLess(distance(approaching[0]['shown']), 200)
                self.assertLess(largest_backward_step(rows, 0.6), BACKWARD_TOLERANCE)
                self.assertEqual(log_fields(logs[-1])[1]['traceOff'], '1')

    def test_unreadable_trace_gives_up_once_per_match(self):
        for mode, kind in (('error', 'refused'), ('unreadable', 'unreadable')):
            with self.subTest(mode=mode):
                rows, logs, _, _, api = simulate(self.lua, self.factory, 50, 0.30, DIRECTIONS['forward'],
                                                 trace_mode=mode, retire=False)
                rows2, logs, _, _, _ = simulate(self.lua, self.factory, 30, 0.14, DIRECTIONS['left'],
                                                trace_mode=mode, api=api)
                lines = [line for line in logs if line.startswith('FLAG_RELEASE_LEAD_TRACE|')]
                self.assertEqual(len(lines), 1, logs)
                self.assertTrue(lines[0].startswith('FLAG_RELEASE_LEAD_TRACE|unreadable|reason=' + kind), lines)
                self.assertEqual('|detail=' in lines[0], mode == 'error')
                # After the third failed sweep nothing more is traced this match.
                self.assertEqual(rows2[-1]['traces'], rows[-1]['traces'])
                if mode == 'error':
                    self.assertEqual(rows[-1]['traces'], 3)
                self.assertEqual(log_fields(logs[-1])[1]['traceOff'], '1')
        # A match that has read a hit keeps sweeping through later failures.
        _, logs, _, _, api = simulate(self.lua, self.factory, 50, 0.30, DIRECTIONS['forward'],
                                      trace_mode='error', fail_at=0.45)
        self.assertFalse(any(line.startswith('FLAG_RELEASE_LEAD_TRACE') for line in logs))
        self.assertEqual(log_fields(logs[-1])[1]['traceOff'], '0')

    def test_last_read_cap_holds_while_the_sweep_fails(self):
        # Hits are read until 0.45 s, then every sweep fails: the cap read last on this
        # throw still keeps the picture short of the floor until the server flag lands.
        for mode in ('error', 'unreadable'):
            for name in ('forward', 'left', 'backward'):
                with self.subTest(mode=mode, direction=name):
                    rows, logs, offset = self.fly(50, 0.30, DIRECTIONS[name], trace_mode=mode, fail_at=0.45)
                    bound = 100 + 0.1 * offset
                    held = [r for r in rows if r['t'] > 0.46 and r['server'][2] > FLOOR + 0.5]
                    self.assertTrue(held)
                    self.assertGreater(min(r['shown'][2] for r in held), FLOOR - 0.01)
                    self.assertLess(max([r['ahead'] for r in held if r['landed']] or [0]), bound)
                    self.assertGreater(int(log_fields(logs[-1])[1]['traceFailed']), 0)
        # The cap describes the arc it was read on: once the server flag lands (sweeps
        # failing from just before), the slide leads uncapped again.
        for name in ('forward', 'left'):
            with self.subTest(after='landing', direction=name):
                rows, _, offset = self.fly(50, 0.30, DIRECTIONS[name], trace_mode='error', fail_at=0.55)
                down = next(r['t'] for r in rows if r['server'][2] <= FLOOR + 0.5)
                self.assertGreater(down, 0.56)
                late = [r for r in rows if r['landed'] and r['t'] > down + 0.02]
                self.assertLess(max([-r['ahead'] for r in late] or [0]), 100 + 0.1 * offset)
        # A later clear read drops the cap: past a wall the flag flew through, failing
        # sweeps leave the uncapped lead, not the old wall.
        rows, _, _, planes, _ = simulate(self.lua, self.factory, 30, 0.14, DIRECTIONS['forward'], floor=None,
                                         wall_at=1.0, duration=1.6, trace_mode='error', fail_at=1.3)
        self.assertGreater(min(r['trail'] for r in rows if r['t'] > 1.35), 0.9 * throw_horizontal(30, (1, 0, 0)) * 0.14)

    def test_bounce_with_failing_sweeps_keeps_a_lead(self):
        # Hits are read on the way down, then sweeps fail and the flag bounces off the
        # floor: the old arc's cap is spent, so the bounce arc still leads.
        for mode in ('error', 'unreadable'):
            with self.subTest(mode=mode):
                rows = self.fly(30, 0.30, DIRECTIONS['forward'], trace_mode=mode, fail_at=0.45,
                                floor_bounce=0.6, duration=1.5)[0]
                # Check the rising half, before the next descent approaches the floor.
                up = [r for before, r in zip(rows, rows[1:])
                      if r['t'] > 0.75 and r['server'][2] > before['server'][2]]
                self.assertGreaterEqual(min(r['shown'][2] for r in rows if r['t'] > 0.75), FLOOR - 0.01)
                self.assertTrue(up)
                self.assertGreater(min(r['trail'] for r in up), 0.5 * throw_horizontal(30, (1, 0, 0)) * 0.30)

    def test_read_cap_is_not_carried_to_the_next_throw(self):
        # Throw 1 reads its floor; throw 2 (same match, same line, no floor) cannot read
        # anything. Its picture uses the same fallback as in a match of its own.
        _, _, _, _, api = simulate(self.lua, self.factory, 50, 0.30, DIRECTIONS['forward'], retire=False)
        second = simulate(self.lua, self.factory, 50, 0.30, DIRECTIONS['forward'], floor=None,
                          trace_mode='error', api=api, duration=1.0)[0]
        alone = simulate(self.lua, self.factory, 50, 0.30, DIRECTIONS['forward'], floor=None,
                         trace_mode='error', duration=1.0)[0]
        self.assertGreater(max(r['trail'] for r in alone), 1000)
        for a, b in zip(second, alone):
            self.assertAlmostEqual(a['trail'], b['trail'], places=3)

    def test_first_sweep_already_curves(self):
        # Before two replicated samples measure the flag's gravity, the world's is used.
        def sag(world_gravity):
            api = simulate(self.lua, self.factory, 30, 0.30, DIRECTIONS['forward'], floor=None,
                           world_gravity=world_gravity, duration=0.05)[4]
            first = [api.segments[i] for i in (1, 2, 3)]
            a, b = first[0]['a'], first[2]['b']
            mid = first[0]['b']
            f = (mid['X'] - a['X']) / (b['X'] - a['X'])
            return mid['Z'] - (a['Z'] + (b['Z'] - a['Z']) * f)
        self.assertGreater(sag(True), 5)
        self.assertAlmostEqual(sag(False), 0, places=6)

    def test_bounce_has_no_pop(self):
        # An unseen obstacle turns the flag 180 degrees in one update.
        for name in ('forward', 'left'):
            for speed in (15, 50):
                with self.subTest(direction=name, speed=speed):
                    rows, logs, _ = self.fly(speed, 0.30, DIRECTIONS[name], floor=None, bounce_at=0.8,
                                             duration=1.6)
                    change, size = largest_step(rows, 0.7, 1.5)
                    self.assertGreater(size, 100)
                    self.assertLess(change, 0.15 * size + 50)

    def test_expiry_fades_and_the_lead_is_capped(self):
        # A long round trip is held to 40 m; a flag that never lands is let go after
        # 10 s with a fade, not a snap.
        rows, logs, _ = self.fly(50, 0.30, (0, 1, 0), ping_ms=1900, floor=None, duration=10.6)
        leads = [line for line in logs if line.startswith('FLAG_RELEASE_LEAD')]
        self.assertEqual(len(leads), 1)
        fields = log_fields(leads[0])[1]
        self.assertEqual(set(fields), {'startCm', 'endCm', 'maxCm', 'leadMs', 'ms', 'traceCapped',
                                       'traceFailed', 'traceUnreadable', 'traceRefused', 'traceOff',
                                       'reason'})
        self.assertEqual((fields['maxCm'], fields['reason']), ('4000', 'expired'))
        self.assertLessEqual(max(r['trail'] for r in rows), 4000.01)
        change, size = largest_step(rows, 9.5, 10.6)
        self.assertEqual(round(size), 4000)
        self.assertLess(change, 0.15 * size + 50)
        self.assertLess(rows[-1]['trail'], 0.01)
        # No readable ping: no lead.
        rows, logs, _ = self.fly(15, 0.05, (0, 1, 0), ping_ms=0)
        self.assertFalse(any(line.startswith('FLAG_RELEASE_LEAD') for line in logs))

    def test_lead_drops_at_once_on_pickup_reattach_and_return(self):
        for kind in ('pickup', 'reattach', 'returned'):
            with self.subTest(kind=kind):
                rows, logs, _ = self.fly(50, 0.30, (0, 1, 0), event=(0.8, kind), floor=None, duration=1.5)
                index = next(i for i, r in enumerate(rows) if r['t'] >= 0.8)
                self.assertGreater(rows[index - 1]['trail'], 500)
                self.assertLess(rows[index]['trail'], 0.01)
                self.assertFalse(rows[index]['blending'])
                reason = {'pickup': 'picked_up', 'reattach': 'reattached', 'returned': 'returned'}[kind]
                self.assertEqual(log_fields(logs[-1])[1]['reason'], reason)

    def test_sparse_server_updates_do_not_end_the_lead(self):
        # Positions change only when an update lands: a 70 m/s flag steps 10-21 m.
        for every in (0.15, 0.2, 0.25, 0.3):
            for name in ('forward', 'left', 'down'):
                with self.subTest(every=every, direction=name):
                    rows, logs, _ = self.fly(50, 0.30, DIRECTIONS[name], update_every=every)
                    fields = log_fields(logs[-1])[1]
                    self.assertEqual(fields['reason'], 'rest', logs)
                    self.assertLess(rows[-1]['trail'], 0.01)
        # A real return home between sparse updates still ends it at once.
        rows, logs, _ = self.fly(50, 0.30, (0, 1, 0), update_every=0.3, event=(0.8, 'returned'),
                                 floor=None, duration=1.5)
        self.assertEqual(log_fields(logs[-1])[1]['reason'], 'returned')

    def test_lead_is_only_for_the_local_thrower(self):
        rows, logs, _ = self.fly(50, 0.30, (0, 1, 0), remote=True)
        # Another player's art only eases onto the flag (#853), then stays on it: never ahead of it.
        ease = log_fields(logs[0])[1]
        self.assertEqual(ease['mode'], 'watch')
        settled = [r for r in rows if r['t'] > int(ease['easeMs']) / 1000 + 0.02]
        self.assertTrue(settled)
        self.assertLess(max(r['trail'] for r in settled), 0.01)
        self.assertFalse(any(line.startswith('FLAG_RELEASE_LEAD') for line in logs))


class FlagReleaseWatchTests(unittest.TestCase):
    """FIX(flag-release-watch-ease) #853: another player's throw leaves from the carrier."""

    SOURCE = Path(__file__).resolve().parent / 'runtime-fixes/flag_release_handoff.lua'

    def factory(self, text=None):
        lua = LuaRuntime()
        module = lua.execute(text or self.SOURCE.read_text(encoding='utf-8'))
        arc = lua.execute((self.SOURCE.parent / 'arc_trace.lua').read_text(encoding='utf-8'))
        return lua, lua.execute(FLIGHT_FIXTURE, module, arc)

    def watch(self, speed_ms, ping_ms=50, behind_cm=182.0, trail_s=0.02, text=None, dt=1 / 60, event=None):
        """A carrier along +X throws forward. The watcher last drew the flag on the carrier,
        behind_cm plus the carrier's travel over trail_s behind the host's first position."""
        lua, factory = self.factory(text)
        carrier = speed_ms * 100.0
        api = factory(ping_ms, carrier, True, lua.table_from([]), None)
        api.worldGravity = False
        vf = (carrier + THROW_SPEED, 0.0, 0.0)
        mount = (-(behind_cm + carrier * trail_s), 0.0, -70.0)
        gap = sum(v * v for v in mount) ** 0.5

        def vec(v):
            return lua.table_from({'X': v[0], 'Y': v[1], 'Z': v[2]})

        def server(t):
            return (vf[0] * t, 0.0, -0.5 * GRAVITY * t * t), (vf[0], 0.0, -GRAVITY * t)

        api.detach(vec(mount), *(vec(v) for v in server(0.0)))
        first = tuple(api.shown())
        rows, t = [], 0.0
        for frame in range(90):
            t += dt
            location, velocity = server(t)
            if event and event[0] == frame:
                if event[1] == 'returned':
                    server = lambda _t: ((5000.0, 5000.0, 0.0), (0.0, 0.0, 0.0))  # noqa: E731
                    location, velocity = server(t)
                elif event[1] == 'pickup':
                    api.pickup()
                else:
                    api.reattach()
            blending = api.step(dt, vec(location), vec(velocity), True)
            shown = tuple(api.shown())
            root = (api.position.X, api.position.Y, api.position.Z)
            rows.append({'t': t, 'trail': math.dist(shown, root), 'root': root, 'server': location,
                         'blending': blending})
        api.service.retire()
        logs = [api.logs[i + 1] for i in range(len(api.logs))]
        return {'first': first, 'mount': mount, 'gap': gap, 'rows': rows, 'logs': logs, 'writes': api.writes}

    def check_watchers(self, text=None):
        for speed, ping in ((0, 50), (27, 50), (82, 50), (82, 300)):
            with self.subTest(speed=speed, ping=ping):
                case = self.watch(speed, ping, trail_s=0.02 if ping < 100 else 0.15, text=text)
                # The first drawn frame is where the watcher saw the flag on the carrier.
                self.assertLess(math.dist(case['first'], case['mount']), 0.01)
                head, fields = log_fields(case['logs'][0])
                self.assertEqual((head, fields['mode']), ('FLAG_RELEASE_HANDOFF', 'watch'))
                ease = min(0.6, max(0.12, case['gap'] / 2500))
                self.assertAlmostEqual(int(fields['easeMs']) / 1000, ease, delta=0.001)
                previous = case['gap'] + 0.01
                for row in case['rows']:
                    # The art rides the moving flag: only the offset shrinks, never grows.
                    s = min(row['t'] / ease, 1.0)
                    self.assertLessEqual(row['trail'], case['gap'] * (1 - s * s * (3 - 2 * s)) + 0.01)
                    self.assertLessEqual(row['trail'], previous)
                    previous = row['trail'] + 1e-6
                    if row['t'] >= ease + 2 / 60:
                        self.assertLess(row['trail'], 0.01)
                        self.assertFalse(row['blending'])
                self.assertFalse(any(line.startswith('FLAG_RELEASE_LEAD') for line in case['logs']))

    def check_root_untouched(self, text=None):
        for speed in (0, 82):
            with self.subTest(speed=speed):
                case = self.watch(speed, 50, text=text)
                # One seed at the server's position, as before; the root then follows only the server.
                self.assertEqual(case['writes'], 1)
                for row in case['rows']:
                    self.assertLess(math.dist(row['root'], row['server']), 1e-6)

    def test_watchers_see_the_flag_leave_the_carrier_standing_and_at_speed(self):
        self.check_watchers()

    def test_high_ping_watcher_still_eases_and_a_far_flag_snaps(self):
        case = self.watch(82, 300, trail_s=0.15)
        self.assertLess(math.dist(case['first'], case['mount']), 0.01)
        self.assertGreater(case['gap'], 1000)
        self.assertEqual(log_fields(case['logs'][0])[1]['mode'], 'watch')
        # Past the speed-and-delay bound the flag is not eased (and not seeded), as before.
        case = self.watch(27, 50, behind_cm=900.0)
        self.assertEqual(case['writes'], 0)
        self.assertEqual(log_fields(case['logs'][0])[1]['reason'], 'too_far')
        self.assertFalse(any(row['blending'] for row in case['rows']))

    def test_return_pickup_and_reattach_end_the_ease_at_once(self):
        for kind in ('returned', 'pickup', 'reattach'):
            with self.subTest(kind=kind):
                case = self.watch(82, 50, event=(3, kind))
                self.assertGreater(case['rows'][2]['trail'], 50)
                self.assertLess(case['rows'][3]['trail'], 0.01)
                self.assertFalse(case['rows'][3]['blending'])

    def test_root_and_collision_stay_at_the_server_position(self):
        self.check_root_untouched()

    def test_guards_fail_without_the_watcher_ease(self):
        text = self.SOURCE.read_text(encoding='utf-8')
        old = "  local duration=ease_time(distance)\n"
        self.assertEqual(text.count(old), 1)
        mutations = {
            'watchers snap': text.replace(old, "  if not release.localThrow then skipped('not_local',release,"
                                               "distance,age,allowed,true);return end\n" + old),
            'watchers get the lead': text.replace('release.localThrow and leadOK and', 'leadOK and'),
            'fixed start point': text.replace(
                "row.mesh:K2_SetRelativeLocation(nextPos,false,{},true)",
                "row.mesh:K2_SetRelativeLocation(nextPos,false,{},true)\n"
                "     if not release.localThrow and t<1 then local w=row.mesh:K2_GetComponentLocation();"
                "row.mesh:K2_SetWorldLocation({X=w.X-flag:K2_GetActorLocation().X+release.fixedX,Y=w.Y,Z=w.Z},false,{},true) end"),
        }
        mutations['fixed start point'] = mutations['fixed start point'].replace(
            "  local started=statics:GetTimeSeconds(world)\n",
            "  local started=statics:GetTimeSeconds(world)\n  release.fixedX=flag:K2_GetActorLocation().X\n", 1)
        quiet = lambda *_, **__: contextlib.nullcontext()  # noqa: E731
        self.check_watchers(text)
        for name, mutated in mutations.items():
            self.assertNotEqual(mutated, text, name)
            with patch.object(self, 'subTest', quiet):
                try:
                    self.check_watchers(mutated)
                except AssertionError:
                    caught = True
                else:
                    caught = False
            self.assertTrue(caught, f'MISSED: {name}')

    def run_overlap(self, checks, ping=50, speed=0, lua=None):
        # One observer, one pair of native hooks and one clock for both flags.
        lua = lua or LuaRuntime()
        module = lua.execute(self.SOURCE.read_text(encoding='utf-8'))
        lua.execute(r'''
local module,ping,speed=...
local function object()
    local obj=make and make({},'Flag fixture') or {}
    function obj:GetAddress() return self end
    return obj
end
local function valid(v)
    if kept_valid and v and v.IsValid then return kept_valid(v) end
    return v~=nil
end
local function vec(x) return {X=x,Y=0,Z=0} end
local world,viewer,queue,hooks=object(),object(),{},{}
local now=0
local attach='/Script/Engine.Actor:OnRep_AttachmentReplication'
local move='/Script/Engine.Actor:OnRep_ReplicatedMovement'
function RegisterHook(path,pre,post) hooks[path]={pre,post};return 1,2 end
function UnregisterHook(path) hooks[path]=nil end
function ExecuteInGameThreadAfterFrames(n,fn) assert(n==1);queue[#queue+1]=fn end
function StaticFindObject()
    return {GetTimeSeconds=function() return now end,RebaseZeroOriginOntoLocal=function(_,_,v) return v end}
end
local logs,ps={},object()
ps.ExactPing=ping
local service=module({world=world,controller={Pawn=viewer,PlayerState=ps},
    valid=valid,keep=kept_keep,scope=function() end,signature=function() end,
    report=function(line) assert(not line:find("UNAVAILABLE"),line);logs[#logs+1]=line end})
local function flag(x,own)
    local f,root,mesh=object(),object(),object()
    local carrier=own and viewer or object()
    local parent={GetOwner=function() return carrier end}
    local ref={get=function() return f end}
    function carrier:GetVelocity() return vec(speed) end
    f.RootComponent,f.r_HeldBy,f.x,f.writes=root,carrier,x,0
    f.ReplicatedMovement={LinearVelocity=vec(speed+2000)}
    function f:GetClass() return {GetFullName=function()
        return 'BlueprintGeneratedClass /Game/Topaz/Pickups/BP_TopazPickup_Flag.BP_TopazPickup_Flag_C'
    end} end
    function f:GetWorld() return world end
    function f:HasAuthority() return false end
    function f:GetOwner() return nil end
    function f:K2_GetActorLocation() return vec(self.x) end
    function f:K2_SetActorLocation(v) self.writes=self.writes+1;self.x=v.X;return true end
    function f:K2_GetComponentsByClass() return {{get=function() return mesh end}} end
    function root:GetOwner() return f end
    function root:GetAttachParent() return self.parent end
    mesh.RelativeLocation=vec(5)
    function mesh:GetOwner() return f end
    function mesh:GetAttachParent() return root end
    function mesh:GetCollisionEnabled() return 0 end
    -- A quarter turn after detach maps local X onto world Y (yaw) or Z (pitch).
    function mesh:K2_GetComponentLocation()
        local r=self.RelativeLocation
        if f.turn=='yaw' then return {X=f.x-r.Y,Y=r.X,Z=r.Z} end
        if f.turn=='pitch' then return {X=f.x-r.Z,Y=r.Y,Z=r.X} end
        return {X=f.x+r.X,Y=r.Y,Z=r.Z}
    end
    function mesh:K2_SetWorldLocation(v)
        if f.turn=='yaw' then self.RelativeLocation={X=v.Y,Y=f.x-v.X,Z=v.Z}
        elseif f.turn=='pitch' then self.RelativeLocation={X=v.Z,Y=v.Y,Z=f.x-v.X}
        else self.RelativeLocation={X=v.X-f.x,Y=v.Y,Z=v.Z} end
    end
    f.mesh,f.carrier=mesh,carrier
    function mesh:K2_SetRelativeLocation(v) self.RelativeLocation=v end
    function f.offset() return mesh.RelativeLocation.X-5 end
    function f.reattach() root.parent=parent;hooks[attach][2](ref) end
    function f.movement() hooks[move][2](ref) end
    function f.throw(gap,delay,velocity,native)
        local target=f.x
        f.x=target-gap
        root.parent=parent
        hooks[attach][1](ref)
        root.parent=nil
        hooks[attach][2](ref)
        if f.detached then f.detached() end
        now=now+(delay or 0)
        f.ReplicatedMovement.Location=vec(target)
        if velocity then f.ReplicatedMovement.LinearVelocity=vec(velocity) end
        if native then f.x=target end
        hooks[move][2](ref)
    end
    return f
end
local function step(dt,...)
    now=now+dt
    for _,f in ipairs({...}) do f.x=f.x+dt*(speed+2000) end
    local ready=queue
    queue={}
    for _,fn in ipairs(ready) do fn() end
end
''' + checks, module, ping, speed)

    def test_only_identified_meshes_move_and_return_on_pickup(self):
        # Use client.lua's real keep/valid pair. A failed first read retires that mesh wrapper.
        from test_kept_object_identity import runtime

        for own in (True, False):
            for fault in ('missing', 'blank', 'error', 'detached', 'none'):
                with self.subTest(own=own, fault=fault):
                    self.run_overlap(f"local own,fault={str(own).lower()},'{fault}'\n" + r'''
local a=flag(0,own)
local held={bReturned=false}
function a:GetHeldBy() return held end
if fault~='none' then
    function a.mesh:GetFullName()
        if fault=='error' then error('unavailable') end
        if fault=='blank' then return ' ' end
        if fault=='detached' then
            self.GetAttachParent=function() return nil end
            return 'Detached mesh'
        end
    end
end
a.throw(182,.04)
local first=a.offset()
held.Holder=object()
a.movement()
step(.2,a)
assert(a.offset()==0 and #queue==0 and a.writes==1)
assert(first==(fault=='none' and -182 or 0))
assert(service.retire())
''', lua=runtime())

    def test_unreadable_mesh_does_not_cancel_a_named_sibling(self):
        from test_kept_object_identity import runtime

        for own in (True, False):
            with self.subTest(own=own):
                self.run_overlap(f"local own={str(own).lower()}\n" + r'''
local a,b=flag(0,own),flag(0,own)
local held={bReturned=false}
function a:GetHeldBy() return held end
function b.mesh:GetFullName() return nil end
function b.mesh:GetOwner() return a end
function b.mesh:GetAttachParent() return a.RootComponent end
function a:K2_GetComponentsByClass()
    return {{get=function() return b.mesh end},{get=function() return a.mesh end}}
end
a.throw(182,.04,nil,true)
assert(b.offset()==0 and a.offset()==-182 and a.writes==0)
step(.016,a)
assert(b.offset()==0 and a.offset()<0 and #queue==1)
held.bReturned=true
step(.016,a)
assert(b.offset()==0 and a.offset()==0 and #queue==0 and a.writes==0)
assert(service.retire())
''', lua=runtime())

    def test_flag_picture_returns_after_one_failed_read_or_write(self):
        from test_kept_object_identity import runtime

        for own in (False, True):
            for ending in ('catch', 'return', 'attach'):
                for fault in ('none', 'GetOwner', 'GetAttachParent', 'GetCollisionEnabled', 'K2_SetRelativeLocation'):
                    with self.subTest(own=own, ending=ending, fault=fault):
                        self.run_overlap(f"local own,ending,fault={str(own).lower()},'{ending}','{fault}'\n" + r'''
local a,held=flag(0,own),{bReturned=false}
function a:GetHeldBy() return held end
a.throw(182,.04,2000)
assert(a.offset()==-182 and a.writes==1)
local target,calls=fault=='GetOwner' and a or a.mesh,0
local key=fault=='none' and 'K2_SetRelativeLocation' or fault
local original=target[key]
target[key]=function(...)
    calls=calls+1
    if calls==1 and fault~='none' then error('temporary') end
    return original(...)
end
if ending=='catch' then held.Holder=object();a.movement()
elseif ending=='return' then held.bReturned=true;a.movement()
else a.reattach() end
assert(a.offset()==0 and calls==(fault=='none' and 1 or fault=='GetOwner' and 3 or 2))
step(.2)
assert(a.writes==1 and #queue==0)
-- A later death drop has no ease of its own to hide a stale offset.
held.bReturned,held.Holder=false,nil
a.carrier.bInitialized=true
function a.carrier:IsAlive() return false end
a.throw(150,.04,0,true)
assert(a.offset()==0 and a.writes==1 and #queue==0)
assert(service.retire())
''', lua=runtime())

    def test_flag_picture_retry_stops_on_lost_ownership_or_new_release(self):
        from test_kept_object_identity import runtime

        for change in ('permanent', 'after_write', 'owner', 'new_owner', 'parent', 'root', 'collision', 'pose',
                       'replacement', 'owner_during_retry', 'new_release', 'retire'):
            with self.subTest(change=change):
                self.run_overlap(f"local change='{change}'\n" + r'''
local a,held=flag(0,false),{bReturned=false}
function a:GetHeldBy() return held end
a.throw(182,.04,2000)
if change=='new_owner' then function a:GetOwner() return a.carrier end end
local calls,set=0,a.mesh.K2_SetRelativeLocation
function a.mesh:K2_SetRelativeLocation(...)
    calls=calls+1
    if change=='permanent' then error('permanent') end
    if calls>1 then return set(self,...) end
    if change=='after_write' then set(self,...)
    elseif change=='owner' or change=='new_owner' then function a:GetOwner() return viewer end
    elseif change=='parent' then function self:GetAttachParent() return viewer end
    elseif change=='root' then a.RootComponent=object()
    elseif change=='collision' then function self:GetCollisionEnabled() return 1 end
    elseif change=='pose' then self.RelativeLocation=vec(37)
    elseif change=='replacement' then
        mark();purge({self.addr});make(self.addr,'Replacement');_G.now=3
    elseif change=='owner_during_retry' then
        function self:GetCollisionEnabled()
            function a:GetOwner() return viewer end
            return 0
        end
    elseif change=='new_release' then
        held.bReturned=false
        self.RelativeLocation=vec(5)
        a.throw(182,.04,2000) -- Same offset, different release.
    elseif change=='retire' then service.retire() end
    error('interrupted')
end
held.bReturned=true
a.movement()
assert(calls==(change=='permanent' and 2 or 1))
if change=='new_release' then
    assert(a.offset()==-182 and a.writes==2)
    a.mesh.K2_SetRelativeLocation=set
    a.reattach()
end
for i=1,8 do step(.1) end
assert(#queue==0 and calls==(change=='permanent' and 2 or 1))
if change~='retire' then assert(service.retire()) end
''', lua=runtime())

    def test_interrupted_flag_picture_write_restores_through_the_next_death(self):
        from test_kept_object_identity import runtime

        for own in (False, True):
            for phase in (1, 2):
                for fault in ('none', 'catch', 'attach', 'before', 'late_error', 'readback', 'partial'):
                    with self.subTest(own=own, phase=phase, fault=fault):
                        self.run_overlap(f"local own,phase,fault={str(own).lower()},{phase},'{fault}'\n" + r'''
local a,held=flag(0,own),{bReturned=false}
function a:GetHeldBy() return held end
local writes,resets=0,0
local set,reset=a.mesh.K2_SetWorldLocation,a.mesh.K2_SetRelativeLocation
function a.mesh:K2_SetRelativeLocation(...)
    resets=resets+1
    reset(self,...)
end
function a.mesh:K2_SetWorldLocation(...)
    writes=writes+1
    if writes==phase and fault=='before' then a.reattach() end
    set(self,...)
    if writes~=phase then return end
    if fault=='catch' then held.Holder=object();a.movement()
    elseif fault=='attach' then a.reattach()
    elseif fault=='late_error' then error('after write')
    elseif fault=='readback' or fault=='partial' then
        local position=self.RelativeLocation
        self.RelativeLocation=setmetatable({},{__index=function()
            self.RelativeLocation=position
            if fault=='partial' then return nil end
            error('readback unavailable')
        end})
    end
end
a.throw(182,.04,0,true)
if phase==2 then step(.016) end
if fault=='none' then
    assert(a.offset()<0 and resets==phase-1)
    held.Holder=object()
    a.movement()
end
step(.2)
assert(a.offset()==0 and writes==phase and resets==phase and #queue==0)
held.Holder=nil
a.carrier.bInitialized=true
function a.carrier:IsAlive() return false end
a.throw(70,.04,0,true)
assert(a.offset()==0 and a.writes==0 and writes==phase and resets==phase)
assert(service.retire())
''', ping=0, lua=runtime())

    def test_a_frame_cannot_finish_a_new_throw_during_mesh_reset(self):
        for local in (True, False):
            for interrupted in (True, False):
                with self.subTest(local=local, interrupted=interrupted):
                    self.run_overlap(f"local own,interrupted={str(local).lower()},{str(interrupted).lower()}\n" + r'''
local a=flag(0,own)
a.throw(182,.04,0,true)
local reset=a.mesh.K2_SetRelativeLocation
function a.mesh:K2_SetRelativeLocation(...)
    self.K2_SetRelativeLocation=reset
    reset(self,...)
    a.reattach()
    self.RelativeLocation=vec(5)
    a.throw(156,.04,0,true)
    if interrupted then error('old reset interrupted') end
end
step(.016)
assert(a.offset()==-156,a.offset())
step(.016)
assert(a.offset()>-156 and a.offset()<-140,a.offset())
a.reattach()
step(.2)
assert(a.offset()==0 and #queue==0)
''', ping=0)

    def test_interrupted_flag_picture_write_leaves_a_new_pose_or_release_alone(self):
        from test_kept_object_identity import runtime

        for change in ('owner', 'pose', 'parent', 'collision', 'replacement', 'throw'):
            with self.subTest(change=change):
                self.run_overlap(f"local change='{change}'\n" + r'''
local a,held=flag(0,false),{bReturned=false}
function a:GetHeldBy() return held end
local resets,set,reset=0,a.mesh.K2_SetWorldLocation,a.mesh.K2_SetRelativeLocation
function a.mesh:K2_SetRelativeLocation(...)
    resets=resets+1
    reset(self,...)
end
function a.mesh:K2_SetWorldLocation(...)
    self.K2_SetWorldLocation=set
    set(self,...)
    a.reattach()
    if change=='owner' then function a:GetOwner() return viewer end
    elseif change=='pose' then self.RelativeLocation=vec(37)
    elseif change=='parent' then function self:GetAttachParent() return viewer end
    elseif change=='collision' then function self:GetCollisionEnabled() return 1 end
    elseif change=='replacement' then mark();purge({self.addr});make(self.addr,'Replacement');_G.now=3
    elseif change=='throw' then
        self.RelativeLocation=vec(5)
        a.throw(182,.04,0,true)
    end
    error('after write')
end
a.throw(182,.04,0,true)
assert(resets==0 and a.writes==0)
if change=='throw' then
    assert(a.offset()==-182 and #queue==1)
    a.reattach()
    assert(a.offset()==0 and resets==1)
end
step(.2)
assert(#queue==0 and service.retire())
''', lua=runtime())

    def test_catch_during_position_read_cancels_placement(self):
        for own in (False, True):
            for dead in (False, True):
                for change in ('catch', 'transient', 'return', 'recatch', 'owner', 'holder',
                               'attach', 'travel', 'none'):
                    with self.subTest(own=own, dead=dead, change=change):
                        self.run_overlap(f"local own,dead,change={str(own).lower()},{str(dead).lower()},'{change}'\n" + r'''
local a,held=flag(0,own),{bReturned=false}
function a:GetHeldBy() return held end
a.carrier.bInitialized=true
function a.carrier:IsAlive() return not dead end
function a.detached()
    local read=a.K2_GetActorLocation
    function a:K2_GetActorLocation()
        self.K2_GetActorLocation=read
        if change=='catch' or change=='transient' then
            held.Holder=object()
            self.r_HeldBy=held.Holder
            a.movement()
            if change=='transient' then held.Holder,self.r_HeldBy=nil,nil end
        elseif change=='return' then held.bReturned=true
        elseif change=='recatch' then held.Holder=a.carrier
        elseif change=='owner' then function self:GetOwner() return viewer end
        elseif change=='holder' then self.r_HeldBy=object()
        elseif change=='attach' then a.reattach()
        elseif change=='travel' then assert(service.retire()) end
        return read(self)
    end
end
a.throw(182,.04)
if change=='none' then
    assert(a.writes==1 and a.x==0 and a.offset()==(dead and 0 or -182))
    a.movement()
    assert(a.writes==1)
else
    assert(a.writes==0 and a.x==-182 and a.offset()==0 and #queue==0)
    if change=='travel' then return end
    held.Holder,held.bReturned=nil,false
    a.movement()
    assert(a.writes==0 and #queue==0)
end
assert(service.retire())
''')

    def test_interrupted_placement_does_not_cancel_the_next_release_or_another_flag(self):
        for change in ('target', 'root', 'read_error', 'other'):
            with self.subTest(change=change):
                self.run_overlap(f"local change='{change}'\n" + r'''
local a,b=flag(0,false),flag(60,false)
local owner,root=a.GetOwner,a.RootComponent
function a.detached()
    a.detached=nil
    local read=a.K2_GetActorLocation
    function a:K2_GetActorLocation()
        self.K2_GetActorLocation=read
        if change=='target' then self.ReplicatedMovement.Location.X=100
        elseif change=='root' then self.RootComponent=object()
        elseif change=='read_error' then function self:GetOwner() error('temporary') end
        else b.throw(120,.04) end
        return read(self)
    end
end
a.throw(182,.04)
if change=='other' then
    assert(a.writes==1 and a.offset()==-182 and b.writes==1 and b.offset()==-120 and #queue==2)
else
    assert(a.writes==0 and a.offset()==0 and #queue==0)
    a.GetOwner,a.RootComponent=owner,root
    a.throw(120,.04)
    assert(a.writes==1 and a.offset()==-120 and #queue==1)
end
assert(service.retire())
''')

    def test_new_throw_during_placement_keeps_its_own_position_and_picture(self):
        for during in ('position', 'position_error', 'components', 'components_error', 'mesh', 'mesh_error'):
            with self.subTest(during=during):
                self.run_overlap(f"local during='{during}'\n" + r'''
local a=flag(0,false)
function a.detached()
    a.detached=nil
    local obj=during:find('mesh') and a.mesh or a
    local key=during:find('position') and 'K2_GetActorLocation' or
        during:find('components') and 'K2_GetComponentsByClass' or 'K2_GetComponentLocation'
    local read=obj[key]
    obj[key]=function(self,...)
        obj[key]=read
        a.reattach()
        a.x=300
        a.throw(156,.04,0,true)
        if during:find('_error') then error('interrupted') end
        return read(self,...)
    end
end
a.throw(182,.04,0,not during:find('position'))
assert(a.x==300 and a.writes==0 and a.offset()==-156 and #queue==1)
step(.016)
assert(a.offset()>-156 and a.offset()<-140)
local b=flag(500,false)
b.throw(100,.04,0,true)
assert(b.offset()==-100)
b.reattach()
a.reattach()
step(.2)
assert(a.offset()==0 and #queue==0 and service.retire())
''', ping=0)

    def test_catch_during_first_picture_read_never_moves_caught_art(self):
        for during in ('components', 'mesh'):
            with self.subTest(during=during):
                self.run_overlap(f"local during='{during}'\n" + r'''
local a,held=flag(0,true),{bReturned=false}
function a:GetHeldBy() return held end
local obj=during=='mesh' and a.mesh or a
local key=during=='mesh' and 'K2_GetComponentLocation' or 'K2_GetComponentsByClass'
local read=obj[key]
obj[key]=function(self,...)
    held.Holder=object()
    return read(self,...)
end
local writes=0
function a.mesh:K2_SetWorldLocation() writes=writes+1 end
a.throw(182,.04,0,true)
assert(a.x==0 and a.writes==0 and a.offset()==0 and writes==0 and #queue==0)
assert(service.retire())
''')

    def test_catch_or_return_before_owner_cancels_pending_release(self):
        for own in (True, False):
            for change in ('catch', 'return'):
                with self.subTest(own=own, change=change):
                    self.run_overlap(f"local own,change={str(own).lower()},'{change}'\n" + r'''
local a=flag(0,own)
local held={bReturned=false,Holder=a.carrier}
function a:GetHeldBy() return held end
function a.detached()
    held.bReturned=change=='return'
    held.Holder=object()
end
a.throw(182,.04)
assert(a.writes==0 and a.x==-182 and a.offset()==0 and #queue==0)
assert(logs[#logs]:find('reason='..(change=='return' and 'returned' or 'picked_up'),1,true))
held.bReturned,held.Holder=false,nil
a.movement()
assert(a.writes==0 and #queue==0)
assert(service.retire())
''')

    def test_catch_or_return_before_owner_ends_active_offset(self):
        for own in (True, False):
            for change in ('catch', 'return', 'recatch'):
                for update in ('movement', 'frame'):
                    with self.subTest(own=own, change=change, update=update):
                        self.run_overlap(f"local own,change,update={str(own).lower()},'{change}','{update}'\n" + r'''
local a=flag(0,own)
local held={bReturned=false}
function a:GetHeldBy() return held end
a.throw(182,.04)
assert(a.writes==1 and a.offset()==-182)
held.bReturned=change=='return'
held.Holder=change=='recatch' and a.carrier or change=='catch' and object() or nil
if update=='movement' then a.movement() else step(.016,a) end
assert(a.offset()==0 and a.writes==1)
step(.016,a)
assert(#queue==0 and a.offset()==0 and a.writes==1)
assert(service.retire())
''')

    def test_old_holder_or_missing_read_keeps_the_current_release(self):
        self.run_overlap(r'''
for _,kind in ipairs({'attached','replicated','error','unknown'}) do
    local a=flag(0)
    a.r_HeldBy=object() -- Attachment and replicated holder can differ on release.
    function a:GetHeldBy()
        if kind=='error' then error('unavailable') end
        if kind~='unknown' then return {bReturned=false,Holder=kind=='attached' and self.carrier or self.r_HeldBy} end
    end
    a.throw(182,.04)
    assert(a.writes==1 and a.offset()==-182)
    step(.016,a)
    assert(a.offset()<0)
    step(.2,a)
    assert(#queue==0 and a.offset()==0)
end
assert(service.retire())
''')

    def test_death_drop_skips_local_lead_and_watcher_ease(self):
        self.run_overlap(r'''
for _,own in ipairs({true,false}) do
    for _,when in ipairs({'attached','pending','state'}) do
        local a=flag(0,own)
        local pawn=a.carrier
        pawn.bInitialized,pawn.alive,pawn.PlayerState=true,when~='attached',object()
        function pawn:IsAlive() return self.alive end
        function a.detached()
            if when=='state' then pawn.PlayerState.r_bDead=true
            else pawn.alive=when=='attached' end
        end
        a.throw(182,.04)
        assert(a.writes==1 and a.x==0 and a.offset()==0 and #queue==0)
        assert(logs[#logs]:find('reason=carrier_dead',1,true))
        step(.05,a)
        assert(a.offset()==0)
    end
end
assert(service.retire())
''')

    def test_unknown_carrier_health_keeps_the_handoff(self):
        self.run_overlap(r'''
for _,mode in ipairs({'uninitialized','unknown','unreadable','alive'}) do
    local a=flag(0)
    a.carrier.bInitialized=mode~='uninitialized'
    function a.carrier:IsAlive()
        if mode=='unreadable' then error('missing') end
        if mode~='unknown' then return mode=='alive' end
    end
    a.throw(182,.04)
    assert(a.writes==1 and a.offset()==-182 and #queue==1)
    step(.2,a)
    assert(a.offset()==0 and #queue==0)
end
assert(service.retire())
''')

    def test_release_offset_stays_in_world_space_through_yaw_and_pitch(self):
        # #1069, T3BackEndServer#1539: spin the loose root after a high-speed release.
        for turn in ('yaw', 'pitch'):
            for own in (False, True):
                with self.subTest(turn=turn, own=own):
                    self.run_overlap(f"local turn,own='{turn}',{str(own).lower()}\n" + r'''
local a=flag(0,own)
a.throw(1000,.08,10000,not own)
a.turn=turn
step(.016,a)
local p=a.mesh:K2_GetComponentLocation()
local t=.016/.4
local k=t*t*(3-2*t)
local expected=a.x-1000*(1-k)+(own and 500*k or 0)
assert(math.abs(p.X-expected)<.01 and a.x==160)
assert(p.Y==(turn=='yaw' and 5 or 0) and p.Z==(turn=='pitch' and 5 or 0))
assert(a.writes==(own and 1 or 0))
assert(service.retire())
''', speed=8000)

    def test_rotated_release_restores_only_owned_offsets(self):
        self.run_overlap(r'''
local a,b=flag(0),flag(5000)
a.throw(300);b.throw(300)
a.turn,b.turn='yaw','pitch'
step(.03,a,b)
assert(a.mesh.RelativeLocation.Y>0 and b.mesh.RelativeLocation.Z>0)
b.mesh.RelativeLocation=vec(33)  -- native animation took ownership
a.reattach()
assert(a.offset()==0 and a.mesh.RelativeLocation.Y==0)
assert(service.retire())
step(.03)
assert(#queue==0 and a.offset()==0 and b.mesh.RelativeLocation.X==33)
''')

    def test_delayed_watched_flight_uses_the_flags_own_velocity(self):
        # A standing carrier has zero speed. The flag has already travelled while its packet was late.
        for delay, speed, gap in ((.19, 0, 562), (.4, 0, 982), (.35, 8200, 3752)):
            with self.subTest(delay=delay, speed=speed):
                self.run_overlap(f'local gap,delay={gap},{delay}\
' + r'''
local a=flag(0)
a.throw(gap,delay)
assert(a.writes==1 and a.x==0 and a.offset()==-gap and logs[1]:find('mode=watch'))
step(.05,a)
assert(a.offset()>-gap and a.offset()<0)
step(.6,a)
assert(a.offset()==0 and #queue==0 and a.writes==1)
assert(service.retire())
''', speed=speed)

    def test_native_placement_ends_the_local_offset_on_transfer(self):
        self.run_overlap(r'''
for _,change in ipairs({'catch','return','reattach','retire'}) do
    local a=flag(0,true)
    local held={bReturned=false}
    function a:GetHeldBy() return held end
    a.throw(1250,.05,7000,true)
    assert(a.offset()==-1250 and a.writes==0)
    step(.03,a)
    assert(a.offset()<0)
    if change=='catch' then held.Holder=object();a.movement()
    elseif change=='return' then held.bReturned=true
    elseif change=='reattach' then a.reattach()
    else assert(service.retire()) end
    step(.016,a)
    assert(a.offset()==0 and a.writes==0 and #queue==0)
end
''', ping=250, speed=5000)

    def test_unreadable_attachment_preserves_ordinary_seeding_and_the_next_throw(self):
        self.run_overlap(r'''
local a=flag(0,true)
local location=a.K2_GetActorLocation
function a:K2_GetActorLocation()
    self.K2_GetActorLocation=location
    return setmetatable({}, {__index=function() error('unreadable coordinate') end})
end
a.throw(182,.04)
assert(a.writes==1 and a.offset()==-182)
a.reattach()
a.throw(300,.04,2000,true)
step(.02,a)
assert(a.writes==1 and a.offset()<0 and #queue==1)
assert(service.retire())
''')

    def test_watcher_uses_last_attached_pose_when_native_movement_arrives_first(self):
        self.run_overlap(r'''
local a,b=flag(0),flag(5000)
a.throw(182,0,2000,true)
assert(a.offset()==-182 and a.writes==0 and a.x==0)
b.throw(982,.4,2000,true)
assert(b.offset()==-982 and b.writes==0 and b.x==5000)
step(.01,a,b)
assert(a.offset()==0 and b.offset()<0)
b.reattach()
assert(b.offset()==0)
step(.02,a,b)
assert(#queue==0 and service.retire())
''')

    def test_watch_extension_rejects_stops_returns_stale_packets_and_local_throws(self):
        self.run_overlap(r'''
local function refused(gap,age,v,own,reason)
    local a=flag(0,own)
    a.throw(gap,age,v)
    assert(a.writes==0 and a.offset()==0 and #queue==0 and logs[#logs]:find(reason))
end
refused(982,.4,0,false,'too_old')
refused(982,.4,-2000,false,'too_old')
refused(1700,.4,2000,false,'too_old')
refused(982,1.01,2000,false,'too_old')
refused(4001,.2,20000,false,'teleport')
refused(982,.4,2000,true,'too_old')
refused(562,.19,2000,true,'too_far')
assert(service.retire())
''')

    def test_two_watched_flags_finish_on_their_own_clocks(self):
        for ping, speed, gap in ((50, 0, 182), (300, 8200, 1412)):
            with self.subTest(ping=ping):
                self.run_overlap(f'local gap={gap}\n' + r'''
local a,b=flag(0),flag(5000)
a.throw(gap)
step(.02,a)
local before=a.offset()
assert(before<0 and before>-gap)
b.throw(gap)
assert(a.offset()==before and b.offset()==-gap,'second throw interrupted the first flag')
assert(logs[1]:find('mode=watch') and logs[2]:find('mode=watch'))
local duration=math.max(.12,gap/2500)
local elapsed=0
while elapsed+1/60<duration-.02 do
    local first,second=a.offset(),b.offset()
    step(1/60,a,b)
    elapsed=elapsed+1/60
    assert(a.offset()>first and a.offset()<0 and b.offset()>second and b.offset()<0)
    assert(#queue==2)
end
step(duration-.01-elapsed,a,b)
assert(a.offset()==0 and b.offset()<0 and #queue==1)
step(.02,a,b)
assert(b.offset()==0 and #queue==0)
assert(a.writes==1 and b.writes==1)
assert(math.abs(a.x-(speed+2000)*(duration+.03))<.001)
assert(math.abs(b.x-5000-(speed+2000)*(duration+.01))<.001)
assert(service.retire())
''', ping, speed)

    def test_flag_rethrow_and_observer_exit_invalidate_queued_frames(self):
        self.run_overlap(r'''
local a,b=flag(0),flag(5000)
a.throw(182);b.throw(182)
a.reattach()
assert(a.offset()==0 and b.offset()==-182)
a.throw(100)
assert(#queue==3)  -- includes the old callback for a
step(.02,a,b)
assert(#queue==2 and a.offset()<0 and a.offset()>-100 and b.offset()<0,'both current releases must survive')
assert(service.retire() and not next(hooks))
assert(a.offset()==0 and b.offset()==0)
step(.02)
assert(#queue==0 and a.offset()==0 and b.offset()==0)
assert(a.writes==2 and b.writes==1)
''')

    def test_only_another_local_throw_supersedes_the_thrower(self):
        for ping in (0, 50):
            with self.subTest(ping=ping):
                self.run_overlap(r'''
local own,watched=flag(0,true),flag(5000)
own.throw(182)
step(.02,own)
local before=own.offset()
watched.throw(182)
assert(own.offset()==before and before<0,'watched throw cancelled the local throw')
step(.11,own,watched)
assert(watched.offset()<0)
if ping>0 then assert(own.offset()>0) end
watched.reattach()
watched.throw(182)
if ping>0 then assert(own.offset()>0) end
own.reattach()
own.throw(182)
assert(watched.offset()==-182)
local nextOwn=flag(8000,true)
nextOwn.throw(182)
assert(own.offset()==0 and nextOwn.offset()==-182 and watched.offset()==-182)
assert(service.retire())
''', ping)
