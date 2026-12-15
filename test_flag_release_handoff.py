from pathlib import Path
import re
import unittest

from lupa.lua54 import LuaRuntime


class FlagReleaseHandoffTests(unittest.TestCase):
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
            local attachment, movementUpdate
            function RegisterHook(path, before, after)
                if path:find('AttachmentReplication', 1, true) then attachment = before
                else movementUpdate = after end
                return 1, 2
            end
            function UnregisterHook() end
            flag.r_TeamId = 2
            local samples = {}
            local env = {
                clock = function() return time+100 end,
                world = world, valid = function(value) return value ~= nil end,
                scope = function() end, signature = function() end, report = function(line)
                    if line:find('FLAG_FLIGHT|',1,true) then samples[#samples+1] = line end
                end,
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
                    samples = {}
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
                    assert(#samples==10 and samples[1]:find('side=client|team=2|server=',1,true))
                    assert(samples[6]:find('|age=0.540|cm=',1,true) and samples[6]:find('|rep=',1,true))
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
                env.clock = function() error('clock unavailable') end
                receive(true)
                assert(writes==before+1, 'diagnostics blocked release')
                before = writes
                assert(service.retire())
                receive(true)
                assert(writes == before)
            end
        """)
        exercise(lua.execute(module))
