"""A vehicle replica the engine has deleted is let go without touching its parts (#1107)."""

from pathlib import Path
import unittest
import unittest.mock

from lupa.lua54 import LuaError, LuaRuntime


SPAWN = Path(__file__).parent / 'runtime-fixes/vehicle_spawn.lua'

FIXTURE = """
local function object(name)
 local o={}
 function o:GetAddress() return self end
 function o:GetFullName() return name end
 return o
end
function FName(name) return name end
touched=0
local world=object('world')
local classes={}
local function class(name)
 classes[name]=classes[name] or object('Class /Script/Engine.'..name)
 return classes[name]
end
local function component(owner)
 local c=object('component')
 c.mode=1
 function c:GetOwner() return owner end
 function c:SetCollisionEnabled(mode) if owner.deleted then touched=touched+1 end self.mode=mode end
 function c:GetCollisionEnabled() return self.mode end
 function c:GetCollisionObjectType() return 2 end
 function c:GetCollisionResponseToChannel() return 0 end
 function c:K2_AttachToComponent(parent) self.parent=parent;return true end
 function c:K2_DestroyComponent() if owner.deleted then touched=touched+1 end self.dead=true end
 function c:SetBoxExtent() end
 function c:SetMobility() end
 function c:K2_SetRelativeRotation() end
 function c:K2_SetRelativeTransform() end
 function c:SetCollisionObjectType() end
 function c:SetCollisionResponseToChannel() end
 return c
end
function replica()
 local a=object('replica')
 local capsule=component(a)
 capsule.mode=3
 a.CapsuleComponent,a.RootComponent,a.bReplicates=capsule,capsule,true
 function a:HasAuthority() return false end
 function a:GetWorld() return world end
 function a:GetClass() return class('Character') end
 function a:AddComponentByClass() return component(self) end
 return a
end
-- The engine deletes the hull: its handle still reads valid, its parts are on their way out.
function delete(a,rootGone)
 a.deleted=true
 if rootGone then a.RootComponent,a.CapsuleComponent=nil,nil end
end
local box={kind='box',location={X=0,Y=0,Z=0},extent={X=80,Y=40,Z=20}}
local role={pack='TA-VEH',shapes={box}}
service=factory{
 world=world,replica=true,scope=function()end,
 valid=function(o) return o~=nil and not o.dead end,
 destroyed=function(o) return o==nil or o.dead or o.deleted==true end,
 paired=function(w) return w==world end,
 sys={IsStandalone=function() return false end,IsServer=function() return false end},
 load_class=class,
 rows={roles={grav_cycle=role,assault_tank=role,scout_flier=role},cm_per_unit=1},
 shapes={world_shapes=function(row) return row.shapes end},
 report=function() end,
}
"""


class VehicleReplicaRelease(unittest.TestCase):
    """FIX(vehicle-deleted-replica) #1107 [MUST STAY ACTIVE]."""

    def start(self, spawn=None, fixture=FIXTURE):
        vm = LuaRuntime()
        vm.globals().factory = vm.execute(spawn or SPAWN.read_text(encoding='utf-8'))
        vm.execute(fixture)
        return vm.execute

    def deleted(self, root_gone):
        run = self.start()
        run(f"""
            local a=replica()
            local hull=assert(service.bind_replica(a,'grav_cycle'))
            assert(#hull.boxes==1 and a.CapsuleComponent.mode==0)
            delete(a,{'true' if root_gone else 'false'})
            assert(service.unbind_replica(a)==true)
            assert(touched==0,'parts of a deleted hull were touched')
            -- The binding is gone: a second release is refused, and a new hull binds.
            local again,why=service.unbind_replica(a)
            assert(not again and why:find('unowned vehicle replica',1,true),why)
            local b=replica()
            assert(service.bind_replica(b,'grav_cycle') and service.unbind_replica(b))
        """)

    def test_guard_a_deleted_replica_without_its_capsule_is_let_go(self):
        self.deleted(True)

    def test_guard_a_deleted_replica_with_its_capsule_is_let_go_untouched(self):
        self.deleted(False)

    def test_guard_each_hull_box_keeps_its_bone(self, spawn=None):
        # FIX(vehicle-board-seat-line) T3BackEndServer#1266: the host's record of each hull box keeps the pack's bone
        # (Driver, Passenger ...), so boarding traces to the seat's own box.
        boned = "local box={kind='box',bone='Driver',location="
        run = self.start(spawn, FIXTURE.replace("local box={kind='box',location=", boned))
        run("""
            local a=replica()
            local hull=assert(service.bind_replica(a,'grav_cycle'))
            assert(#hull.boxes==1 and hull.boxes[1].bone=='Driver' and hull.boxes[1].extent.X==80,'the box lost its bone')
        """)

    def test_guard_fails_without_the_bone(self):
        line = "   record.boxes[i]={component=c,extent=shape.extent,bone=shape.bone}\n"
        source = SPAWN.read_text(encoding='utf-8')
        self.assertEqual(source.count(line), 1)
        with self.assertRaises(LuaError):
            self.test_guard_each_hull_box_keeps_its_bone(
                source.replace(line, "   record.boxes[i]={component=c,extent=shape.extent}\n"))

    def test_a_live_replica_is_restored_and_a_foreign_capsule_still_refused(self):
        run = self.start()
        run("""
            local a=replica()
            local hull=service.bind_replica(a,'grav_cycle')
            assert(service.unbind_replica(a) and a.CapsuleComponent.mode==3 and hull.boxes[1].component.dead)
            local b=replica()
            service.bind_replica(b,'grav_cycle')
            local other=replica()
            b.RootComponent=other.CapsuleComponent;b.CapsuleComponent=other.CapsuleComponent
            local ok,why=service.unbind_replica(b)
            assert(not ok and why:find('foreign replica capsule',1,true),tostring(why))
        """)

    def test_guards_fail_without_the_engine_check(self):
        source = SPAWN.read_text('utf-8')
        check = 'if not valid(pawn) or (env.destroyed and env.destroyed(pawn)) then'
        self.assertEqual(source.count(check), 1)
        real = Path.read_text

        def without(path, *args, **kwargs):
            text = real(path, *args, **kwargs)
            return text.replace(check, 'if not valid(pawn) then') if path.name == 'vehicle_spawn.lua' else text
        with unittest.mock.patch.object(Path, 'read_text', without):
            for root_gone in (True, False):
                with self.assertRaises(Exception):
                    self.deleted(root_gone)


if __name__ == '__main__':
    unittest.main()
