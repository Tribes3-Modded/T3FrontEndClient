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
