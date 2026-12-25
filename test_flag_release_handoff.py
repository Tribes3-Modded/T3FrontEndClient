from pathlib import Path
import re
import unittest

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
            local observe_lift_zones, observe_launchers = noop, noop
            local configure_geometry, configure_community_lighting, configure_stock_clouds = noop, noop, noop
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
        # Another player's throw is seeded but its art is never eased.
        result, logs, _ = self.throw(30, 0.14, (0, 1, 0), remote=True)
        self.assertEqual((result.writes, result.frames), (1, 0))
        self.assertEqual(log_fields(logs[0])[1]['reason'], 'not_local')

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


# Flight fixture for the thrower's lead (T3BackEndServer#1174). Python drives
# the server path; the fixture exposes the flag art the thrower sees.
FLIGHT_FIXTURE = """
local module = ...
local function object() return {GetAddress = function(self) return self end} end
local FLAG = 'BlueprintGeneratedClass /Game/Topaz/Pickups/BP_TopazPickup_Flag.BP_TopazPickup_Flag_C'
return function(pingMs, carrierSpeed, remote)
    local api = {time = 0, logs = {}, writes = 0}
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
    StaticFindObject = function()
        return {GetTimeSeconds = function() return api.time end,
                RebaseZeroOriginOntoLocal = function(_, _, p) return p end}
    end
    ExecuteInGameThreadAfterFrames = function(n, fn) assert(n == 1 and not frame); frame = fn end
    local attachment, attached, movementUpdate
    RegisterHook = function(path, before, after)
        if path:find('AttachmentReplication', 1, true) then attachment, attached = before, after
        else movementUpdate = after end
        return 1, 2
    end
    UnregisterHook = function() end
    local ps = object()
    ps.ExactPing = pingMs
    local controller = {Pawn = remote and object() or carrier, PlayerState = ps}
    api.service = module({world = world, controller = controller, valid = function(v) return v ~= nil end,
        scope = function() end, signature = function() end,
        report = function(line) api.logs[#api.logs + 1] = line end})
    local context = {get = function() return flag end}
    function api.detach(hands, location, velocity)
        api.position = hands
        root.parent = parent
        attachment(context)
        root.parent = nil
        movement.Location, movement.LinearVelocity = location, velocity
        movementUpdate(context)
    end
    -- One rendered frame: native replication has applied the server state.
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


def simulate(lua, factory, speed_ms, delay, aim, ping_ms=None, remote=False, event=None,
             fly=1.2, slide=0.25, rest=1.0, dt=1 / 60, update_every=None):
    """Fly one throw. The server path trails the perfect throw by the delay."""
    norm = sum(a * a for a in aim) ** 0.5
    aim = tuple(a / norm for a in aim)
    carrier = speed_ms * 100.0
    vf = tuple((carrier if i == 0 else 0.0) + aim[i] * THROW_SPEED for i in range(3))
    start = tuple(a * 80 for a in aim)

    def path(tau):
        if tau <= fly:
            return tuple(start[i] + vf[i] * tau for i in range(3)), vf
        u = min(tau - fly, slide)
        k = u - u * u / (2 * slide)
        scale = 1 - u / slide
        return tuple(start[i] + vf[i] * (fly + k) for i in range(3)), tuple(v * scale for v in vf)

    def vec(v):
        return lua.table_from({'X': v[0], 'Y': v[1], 'Z': v[2]})

    api = factory(delay * 1000 if ping_ms is None else ping_ms, carrier, remote)
    api.time = delay
    hands = (carrier * delay, 0.0, 0.0)
    location, velocity = path(0.0)
    api.detach(vec(hands), vec(location), vec(velocity))
    offset = sum(v * v for v in vf) ** 0.5 * delay
    rows, t, next_update = [], delay, delay
    while t < delay + fly + slide + rest:
        t += dt
        # Server updates land every frame, or only every update_every seconds.
        update = update_every is None or t >= next_update - 1e-9
        if update:
            location, velocity = path(t - delay)
            next_update = t + (update_every or 0)
        if event and event[0] <= t - delay:
            if event[1] == 'returned':
                location, velocity = (5000.0, 5000.0, 0.0), (0.0, 0.0, 0.0)
                path = lambda tau: ((5000.0, 5000.0, 0.0), (0.0, 0.0, 0.0))  # noqa: E731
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
        trail = tuple(shown[i] - location[i] for i in range(3))
        rows.append({'t': t - delay, 'side': side, 'back': max(0.0, -along),
                     'error': sum(v * v for v in error) ** 0.5,
                     'trail': sum(v * v for v in trail) ** 0.5, 'blending': api.blending()})
    logs = [api.logs[i + 1] for i in range(len(api.logs))]
    return rows, logs, offset


class FlagThrowLeadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parent
        module = (root / 'runtime-fixes/flag_release_handoff.lua').read_text(encoding='utf-8')
        cls.lua = LuaRuntime()
        cls.factory = staticmethod(cls.lua.execute(FLIGHT_FIXTURE, cls.lua.execute(module)))

    def fly(self, *args, **kwargs):
        return simulate(self.lua, self.factory, *args, **kwargs)

    def test_lead_keeps_every_throw_on_the_perfect_path(self):
        for name, aim in DIRECTIONS.items():
            for speed in (15, 30, 50):
                for delay in (0.05, 0.14, 0.30):
                    with self.subTest(direction=name, speed=speed, delay=delay):
                        rows, logs, offset = self.fly(speed, delay, aim)
                        bound = 100 + 0.1 * offset
                        # In flight the picture never leaves the perfect throw across the view,
                        # and is behind it only while the release ease runs.
                        flight = [r for r in rows if r['t'] + delay <= 1.2]
                        self.assertLess(max(r['side'] for r in flight), bound)
                        self.assertLess(max(r['back'] for r in flight if r['t'] > 0.6), bound)
                        # The perfect flag lands one delay before the server's: the picture
                        # can run past the landing by at most the lead, never behind it.
                        landing = [r for r in rows if r['t'] + delay > 1.2]
                        self.assertLess(max(r['error'] for r in landing), offset + 100)
                        # From the server's first slowing update the picture never runs past
                        # the point where the flag comes to rest.
                        stopped = [r for r in rows if r['t'] > 1.2 + 1.5 / 60]
                        self.assertLess(max(r['error'] for r in stopped), bound)
                        # At rest it sits exactly on the server's flag, with nothing left running.
                        self.assertLess(rows[-1]['trail'], 0.01)
                        self.assertFalse(rows[-1]['blending'])
                        head, fields = log_fields(logs[-1])
                        self.assertEqual((head, fields['reason']), ('FLAG_RELEASE_LEAD', 'rest'))
                        self.assertLessEqual(float(fields['endCm']), 1)

    def test_lead_drops_at_once_on_pickup_reattach_and_return(self):
        for kind in ('pickup', 'reattach', 'returned'):
            with self.subTest(kind=kind):
                rows, logs, _ = self.fly(50, 0.30, (0, 1, 0), event=(0.8, kind))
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
        rows, logs, _ = self.fly(50, 0.30, (0, 1, 0), update_every=0.3, event=(0.8, 'returned'))
        self.assertEqual(log_fields(logs[-1])[1]['reason'], 'returned')

    def test_lead_is_only_for_the_local_thrower(self):
        rows, logs, _ = self.fly(50, 0.30, (0, 1, 0), remote=True)
        self.assertLess(max(r['trail'] for r in rows), 0.01)
        self.assertFalse(any(line.startswith('FLAG_RELEASE_LEAD') for line in logs))

    def test_lead_is_capped_and_logged_once(self):
        # A long round trip is held to 40 m and the flag still settles at rest.
        rows, logs, _ = self.fly(50, 0.30, (0, 1, 0), ping_ms=1900, fly=0.5)
        leads = [line for line in logs if line.startswith('FLAG_RELEASE_LEAD')]
        self.assertEqual(len(leads), 1)
        fields = log_fields(leads[0])[1]
        self.assertEqual(fields['maxCm'], '4000')
        self.assertLessEqual(max(r['trail'] for r in rows), 4000.01)
        self.assertEqual(fields['reason'], 'rest')
        self.assertEqual(set(fields), {'startCm', 'endCm', 'maxCm', 'leadMs', 'ms', 'reason'})
        # A flag that never stops is let go after 10 s.
        rows, logs, _ = self.fly(30, 0.14, (0, 1, 0), fly=12, slide=0.25, rest=0)
        fields = log_fields(logs[-1])[1]
        self.assertEqual(fields['reason'], 'expired')
        self.assertLess(rows[-1]['trail'], 0.01)
        # No readable ping: no lead.
        rows, logs, _ = self.fly(15, 0.05, (0, 1, 0), ping_ms=0)
        self.assertFalse(any(line.startswith('FLAG_RELEASE_LEAD') for line in logs))
