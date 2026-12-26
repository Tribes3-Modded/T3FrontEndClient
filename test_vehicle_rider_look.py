"""A rider at a seat the pack doesn't draw is hidden on each Starter, never by the host (T3BackEndServer#1288, #1121).

The real shared vehicle_station.lua, Starter side, with fake engine objects. The same file is in T3BackEndServer and
T3FrontEndClient: both carry the station.
"""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

STATION = Path(__file__).resolve().parent / 'runtime-fixes/vehicle_station.lua'

FIXTURE = r"""
function object(name)
 local o={name=name}
 function o:GetAddress() return self end
 function o:GetWorld() return world end
 function o:HasAuthority() return false end
 function o:GetFullName() return self.name or 'fixture' end
 return o
end
world,sys=object('World'),object('Sys')
function sys:IsStandalone() return false end
function sys:IsServer() return false end
meshClass=object('Class /Script/Engine.MeshComponent')
function StaticFindObject(path) assert(path=='/Script/Engine.MeshComponent',path) return meshClass end
function list(...) local t={...};t.GetArrayNum=function(self) return #self end;return t end
-- A scene component of owner; mesh makes it a MeshComponent. Every visibility change is counted.
function component(owner,mesh)
 local c=object(mesh and 'Mesh' or 'Component')
 c.owner,c.mesh,c.visible,c.AttachChildren=owner,mesh,true,list()
 function c:GetOwner() return self.owner end
 function c:GetAttachParent() return self.parent end
 function c:GetAttachSocketName() return {ToString=function() return self.socket or 'None' end} end
 function c:IsA(cls) return cls==meshClass and self.mesh==true end
 function c:IsVisible() return self.visible end
 function c:SetVisibility(v,kids) assert(kids==false);self.visible=v;self.sets=(self.sets or 0)+1 end
 return c
end
function hang(child,parent,socket)
 child.parent,child.socket=parent,socket
 table.insert(parent.AttachChildren,child)
end
function unhang(child)
 local p=child.parent
 child.parent=nil
 for i,c in ipairs(p.AttachChildren) do if c==child then table.remove(p.AttachChildren,i);break end end
end
-- An infantry body: its capsule, its mesh, the ping component (#1138's enemy check), a part something else hid,
-- and a weapon: another actor hanging from the mesh.
function body()
 local b=object('Body');b.bReplicates=true
 local cap=component(b,false);b.RootComponent,b.CapsuleComponent=cap,cap
 b.Mesh=component(b,true);hang(b.Mesh,cap)
 b.Ping=component(b,false);hang(b.Ping,cap)
 b.Off=component(b,true);b.Off.visible=false;hang(b.Off,b.Mesh)
 local w=object('Weapon');w.RootComponent=component(w,true);hang(w.RootComponent,b.Mesh,'Hand');b.Weapon=w
 function b:GetAttachParentActor() local p=cap.parent;return p and p.owner end
 function b:SetActorHiddenInGame(v) self.actorHides=(self.actorHides or 0)+1 end
 return b
end
-- A hull the fleet lists; seats: {driver=,passenger=} as the rows' visible flags, nil for a seat without a row.
rows={}
function hull(id,role,seats)
 local h=object('Hull')
 h.CharacterMovement=object('Move');h.RootComponent=component(h,false);h.CapsuleComponent=h.RootComponent
 function h:K2_GetActorRotation() return {Pitch=0,Yaw=0,Roll=0} end
 local actor=object('Model');actor.RootComponent={RelativeRotation={Pitch=0,Yaw=-90,Roll=0}}
 local model={seatPlace=function(passenger)
  if seatFault then error('rows unreadable') end
  return {visible=(seats or {})[passenger and 'passenger' or 'driver']==true}
 end}
 rows[id]={id=id,team=1,role=role,pawn=h,actor=actor,model=model}
 return h
end
function seat(b,h,socket) hang(b.RootComponent,h.RootComponent,socket) end
reports={}
env={valid=function(o) return o~=nil and not o.dead end,scope=function() return sys end,
 worldMatches=function(w) return w==world end,host=false,signature=function() end,
 report=function(s) reports[#reports+1]=s end,infantry=function(p) return p.name=='Body' end,
 motion={limits=function() end},
 spawnFactory=function()
  return {bind_replica=function()
   local b=object('Boxes');function b:K2_SetRelativeRotation() end
   return {body=b}
  end,unbind_replica=function() return true end}
 end,
 fleet={prepare=function() end,refresh=function() return rows end,
  lookup=function(p) for _,r in pairs(rows) do if r.pawn==p then return r,r.pawn.RootComponent end end end}}
pc=object('PC');function pc:IsLocalPlayerController() return false end
station=factory(env)(world)
t=0
function scan() t=t+.2;station.tick(pc,t) end
function frame() t=t+.01;station.tick(pc,t) end
-- Hidden: the body's meshes and its weapon's, nothing else. Shown: exactly as it was.
function hidden(b)
 return b.Mesh.visible==false and b.Weapon.RootComponent.visible==false
end
function shown(b)
 return b.Mesh.visible==true and b.Weapon.RootComponent.visible==true
end
function untouched(b)
 return not b.Ping.sets and not b.Off.sets and b.Off.visible==false and not b.actorHides and not b.Weapon.actorHides
end
-- A Grav Cycle with no seat rows, a driver and a passenger seated.
h=hull(1,'grav_cycle',nil)
d,q=body(),body()
seat(d,h,'Driver');seat(q,h,'Passenger')
scan()
assert(hidden(d) and hidden(q),'the riders were drawn')
"""

# Every way a ride ends as a Starter sees it, from a seat the rows don't draw. (who, what happens)
WAYS_OUT = {
    'exit': ('d', "unhang(d.RootComponent);scan()"),
    'exit to park': ('d', "unhang(d.RootComponent);scan();scan()"),
    'failed boarding': ('d', "unhang(d.RootComponent);d.PlayerState=object('PS');scan()"),
    'death': ('d', "unhang(d.RootComponent);scan()"),
    'team change': ('d', "d.PlayerState=object('PS');scan()"),
    'disconnect': ('d', "unhang(d.RootComponent);scan()"),
    'wreck': ('d', "rows[1]=nil;scan()"),
    'rejoin on a new body': ('d', "unhang(d.RootComponent);scan()"),
    'taken by another controller': ('d', "d.Controller=object('Other');scan()"),
    'error in the seat code': ('d', "env.signature=function() error('reflection') end;scan()"),
    'round or match end': ('d', "rows={};scan()"),
    'hull gone': ('d', "h.dead=true;scan()"),
    'passenger exit': ('q', "unhang(q.RootComponent);scan()"),
    'passenger death': ('q', "unhang(q.RootComponent);scan()"),
    'passenger disconnect': ('q', "q.PlayerState=object('PS');scan()"),
    # Showing wins: the rows, a body or the vehicles can't be read, or stop.
    'rows unreadable': ('d', "seatFault=true;scan()"),
    'body unreadable': ('d', "d.Mesh.AttachChildren.GetArrayNum=function() error('gone') end;scan()"),
    'vehicles stop or map end': ('d', "station.close()"),
    'own body back': ('d', "pc.Pawn=d;frame()"),
}


class RiderLookTests(unittest.TestCase):
    def load(self, source=None):
        vm = LuaRuntime()
        vm.globals().factory = vm.execute(source or STATION.read_text('utf-8'))
        vm.execute(FIXTURE)
        self.lua = vm
        return vm.execute

    def way_out(self, name, source=None):
        who, way = WAYS_OUT[name]
        run = self.load(source)
        run(way)
        run(f"assert(shown({who}),'left unseen after: {name}');assert(untouched({who}),'touched: {name}')")

    def test_guard_a_seat_the_rows_do_not_draw_hides_the_rider_here(self):
        """FIX(vehicle-rider-seat-hidden) #1288, #1121: the body's meshes and its weapon's are hidden on the Starter;
        a seat whose row says visible is drawn; a body at no seat, or on another actor, is drawn."""
        run = self.load()
        run("""
            assert(untouched(d) and untouched(q))
            local g=hull(2,'scout_flier',{driver=true})
            local e,w=body(),body()
            seat(e,g,'Driver');scan()
            assert(shown(e) and not e.Mesh.sets and not e.Weapon.RootComponent.sets,'a drawn seat was hidden')
            assert(shown(w) and not w.Mesh.sets,'a body at no seat was hidden')
            scan();assert(hidden(d) and d.Mesh.sets==1,'hidden once while seated')
        """)

    def test_guard_the_starter_never_hides_the_actor_or_its_other_components(self):
        """FIX(vehicle-rider-seat-hidden) #1288, #1138: only drawing is hidden. The actor's hidden flag (a hidden actor
        with collision off is relevant to nobody) and the body's other components, such as the ValPingComponent enemy
        check #1138 relies on, are left alone; a part already invisible is never touched."""
        run = self.load()
        run("""
            for _,b in ipairs({d,q}) do
             assert(not b.actorHides and not b.Weapon.actorHides,'an actor was hidden')
             assert(not b.Ping.sets and b.Ping.visible==true,'a component that draws nothing was touched')
             assert(not b.Off.sets and b.Off.visible==false,'a part already invisible was touched')
            end
            unhang(d.RootComponent);scan()
            assert(not d.Off.sets and d.Off.visible==false,'a part already invisible was shown')
        """)

    def test_guard_every_way_out_shows_the_rider_again(self):
        """FIX(vehicle-rider-seat-shown) #1288 [MUST STAY ACTIVE]: a rider hidden here is never left unseen."""
        for name in WAYS_OUT:
            with self.subTest(way=name):
                self.way_out(name)

    def test_guard_an_error_here_is_named_once_and_shows_everyone(self):
        """FIX(vehicle-rider-seat-shown) #1288: a fault in the look shows every rider and is named once."""
        run = self.load()
        run("""
            env.signature=function() error('reflection') end
            scan();scan()
            assert(shown(d) and shown(q))
            local n=0
            for _,s in ipairs(reports) do if s:find('^VEHICLE_RIDER_LOOK|error|') then n=n+1 end end
            assert(n==1,'named '..n..' times')
        """)

    def test_undo_proof_the_look_guards_fail_without_their_fixes(self):
        source = STATION.read_text('utf-8')
        undo = (
            # Nothing shown when a body leaves its seat.
            ("     if not (valid(l.body) and want[key]==l.body) then restore(key) end\n", "",
             ('exit', 'wreck', 'taken by another controller', 'round or match end', 'passenger exit', 'rows unreadable')),
            # No showing on a fault in the look.
            ("    showAll()\n    if not lookFault then\n", "    if not lookFault then\n", ('error in the seat code',)),
            # No showing for a body that can't be read.
            ("     if not done then restore(key) end\n", "", ('body unreadable',)),
            # No showing when the vehicles stop or the map ends.
            ("   showAll() -- vehicle-rider-seat-shown: the vehicles stop or the map ends\n", "",
             ('vehicles stop or map end',)),
            # The player's own body only at the next scan.
            ("   own(pc) -- vehicle-rider-seat-shown\n", "", ('own body back',)),
            # Every component, not only meshes: the ping component is touched.
            ("    if c:IsA(meshClass) then found[#found+1]=c end\n", "    found[#found+1]=c\n", ('exit',)),
            # A part already invisible hidden and shown again.
            ("       if c:IsVisible() then\n", "       if true then\n", ('exit',)),
            # The actor hidden as well.
            ("        c:SetVisibility(false,false)\n", "        c:SetVisibility(false,false)\n        body:SetActorHiddenInGame(true)\n",
             ('exit',)),
        )
        for old, new, ways in undo:
            self.assertEqual(source.count(old), 1, old)
            for name in ways:
                with self.subTest(way=name, undo=old):
                    with self.assertRaises(Exception):
                        self.way_out(name, source.replace(old, new))
        # The hiding itself: without it the riders are drawn.
        old = "        c:SetVisibility(false,false)\n"
        with self.assertRaises(Exception):
            self.load(source.replace(old, ""))  # the fixture asserts both riders hidden


if __name__ == '__main__':
    unittest.main()
