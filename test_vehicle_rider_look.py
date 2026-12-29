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
 function o:IsA(cls) return cls==flagClass and self.flag==true end
 return o
end
world,sys=object('World'),object('Sys')
function sys:IsStandalone() return false end
function sys:IsServer() return false end
meshClass=object('Class /Script/Engine.MeshComponent')
flagClass=object('Class /Script/Topaz.TopPickup_Flag')
function StaticFindObject(path)
 if path=='/Script/Topaz.TopPickup_Flag' then return flagClass end
 assert(path=='/Script/Engine.MeshComponent',path) return meshClass
end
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
-- An infantry body: its capsule, its third-person mesh, its gun (a part the body owns, on the mesh), a jetpack that
-- isn't drawn, and the ping component (#1138's enemy check).
function body()
 local b=object('Body');b.bReplicates=true
 local cap=component(b,false);b.RootComponent,b.CapsuleComponent=cap,cap
 b.Mesh=component(b,true);hang(b.Mesh,cap)
 b.Gun=component(b,true);hang(b.Gun,b.Mesh,'Hand')
 b.Pack=component(b,true);b.Pack.visible=false;hang(b.Pack,b.Mesh,'Back')
 b.Ping=component(b,false);hang(b.Ping,cap)
 function b:GetMesh3P() return self.Mesh end
 function b:GetGunMesh3P() return self.Gun end
 function b:GetJetpackMesh() return self.Pack end
 function b:GetPing() return self.Ping end
 function b:GetAttachParentActor() local p=cap.parent;return p and p.owner end
 function b:SetActorHiddenInGame(v) self.actorHides=(self.actorHides or 0)+1 end
 return b
end
-- Another actor hung from a body's mesh: a flag, or anything else the game attaches.
function carried(b,isFlag)
 local a=object(isFlag and 'Flag' or 'Thing');a.flag=isFlag
 a.RootComponent=component(a,true);hang(a.RootComponent,b.Mesh,isFlag and 'Flag' or 'Spine')
 function a:SetActorHiddenInGame() self.actorHides=(self.actorHides or 0)+1 end
 return a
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
-- Hidden: the body and its gun, nothing else. Shown: exactly as it was.
function hidden(b)
 return b.Mesh.visible==false and b.Gun.visible==false
end
function shown(b)
 return b.Mesh.visible==true and b.Gun.visible==true
end
function untouched(b)
 return not b.Ping.sets and not b.Pack.sets and b.Pack.visible==false and not b.actorHides
end
-- Drawn and never touched here: a hidden part is recorded, and showing it again counts too.
function drawn(a)
 return a.RootComponent.visible==true and not a.RootComponent.sets and not a.actorHides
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
    'exit while the fleet cannot be read': ('d', "env.fleet.refresh=function() error('fleet') end;unhang(d.RootComponent);"
                                                 "assert(not pcall(scan),'the failure was kept quiet')"),
    'round or match end': ('d', "rows={};scan()"),
    'hull gone': ('d', "h.dead=true;scan()"),
    'passenger exit': ('q', "unhang(q.RootComponent);scan()"),
    'passenger death': ('q', "unhang(q.RootComponent);scan()"),
    'passenger disconnect': ('q', "q.PlayerState=object('PS');scan()"),
    # Showing wins: the rows, a body or the vehicles can't be read, or stop.
    'rows unreadable': ('d', "seatFault=true;scan()"),
    'body unreadable': ('d', "function d.Gun:IsVisible() error('gone') end;scan()"),
    'vehicles stop or map end': ('d', "station.close()"),
    'own body back': ('d', "pc.Pawn=d;frame()"),
}


class RiderLookTests(unittest.TestCase):
    override = None  # an undo proof's station source, for guards that load their own

    def load(self, source=None):
        vm = LuaRuntime()
        vm.globals().factory = vm.execute(source or self.override or STATION.read_text('utf-8'))
        vm.execute(FIXTURE)
        self.lua = vm
        return vm.execute

    def rider_fixture(self):
        run = self.load()
        self.lua.globals().make_model = self.lua.execute(
            STATION.with_name('vehicle_model.lua').read_text(encoding='utf-8'))
        run("""
            function row(role,driver,other)
             local function s(name,bone,x)
              return {name=name,bone=bone,visible=role~='assault_tank',
                      place={location={0,x,0},rotation={0,90,0}}}
             end
             local seats={Seat_Driver=s('Seat_Driver','Driver',driver)}
             if other then
              local key=role=='assault_tank' and 'Seat_Top' or 'Seat_Rear'
              seats[key]=s(key,'Passenger',other)
             end
             return {spec={role=role,scale=2},seats=seats}
            end
            function setup(choices)
             env.rows={vehicles={choices=choices}}
             env.fleet.observer=function(role)
              for _,c in ipairs(choices) do
               if c.spec.role==role then return make_model({choice=c}) end
              end
             end
            end
            setup({row('assault_tank',10,20),row('grav_cycle',30,40),row('scout_flier',50)})
            env.matchLive=function() return true end
            g=object('Unlisted');g.bReplicates=true
            function g:GetClass() return {GetFullName=function() return 'Class /Script/Engine.Character' end} end
            g.RootComponent=component(g,false);g.CapsuleComponent=g.RootComponent
            walker=body();walker.PlayerState={r_bDead=false}
            function FindAllOf(name) assert(name=='ValCharacter');return {walker} end
            mesh=walker.Mesh
            mesh.RelativeLocation={X=3,Y=-2,Z=-83}
            function mesh:GetCollisionEnabled() return 0 end
            function mesh:K2_SetRelativeLocation(p) self.moved=(self.moved or 0)+1;self.RelativeLocation=p end
            function aboard(socket,x)
             walker.PlayerState=nil
             seat(walker,g,socket)
             walker.RootComponent.RelativeLocation={X=x,Y=0,Z=0}
            end
            function drift() mesh.RelativeLocation={X=350,Y=-2,Z=-83} end
        """)
        return run

    def test_guard_late_rider_keeps_a_verified_sample_through_scan_gaps(self):
        for gap in ("FindAllOf=nil", "FindAllOf=function() return {} end",
                    "FindAllOf=function() error('busy') end"):
            for misses in (1, 5, 6):
                with self.subTest(gap=gap, misses=misses):
                    self.rider_fixture()(f"""
                        scan();local saved=FindAllOf
                        aboard('Passenger',80);drift();{gap}
                        for i=1,{misses} do scan() end
                        assert(not mesh.moved)
                        FindAllOf=saved;scan()
                        if {misses}<=5 then
                         assert(mesh.moved==1 and mesh.RelativeLocation.Z==-83)
                        else assert(not mesh.moved) end
                    """)

    def test_guard_late_rider_retries_missing_offset_signature(self):
        self.rider_fixture()("""
            local tries=0
            function env.signature(path)
             if path:find('GetBaseTranslationOffset') then
              tries=tries+1;if tries==1 then error('busy') end
             end
            end
            function walker:GetBaseTranslationOffset() return {X=0,Y=0,Z=-87} end
            aboard('Driver',100);drift();scan();assert(not mesh.moved)
            scan();scan();assert(tries==2 and mesh.moved==1 and mesh.RelativeLocation.Z==-87)
        """)

    def test_guard_ambiguous_rider_needs_the_other_seat_on_this_hull(self):
        for x, hidden, moved in ((40, True, False), (80, False, True), (0, False, False)):
            with self.subTest(x=x):
                self.rider_fixture()(f"""
                    setup({{row('assault_tank',30,20),row('grav_cycle',30,40)}})
                    local flag=carried(walker,true)
                    function walker:GetBaseTranslationOffset() return {{X=0,Y=0,Z=-76}} end
                    aboard('Driver',60);drift()
                    local nearby=object('Nearby');nearby.RootComponent=component(nearby,false)
                    local witness=body();seat(witness,nearby,'Passenger')
                    witness.RootComponent.RelativeLocation={{X={x},Y=0,Z=0}}
                    scan();assert(shown(walker) and not mesh.moved)
                    unhang(witness.RootComponent);seat(witness,g,'Passenger');scan()
                    assert(hidden(walker)=={str(hidden).lower()} and drawn(flag))
                    assert((mesh.moved==1)=={str(moved).lower()})
                    assert(not witness.Mesh.sets and untouched(witness))
                    unhang(walker.RootComponent);scan();assert(shown(walker))
                """)

    def test_guard_ambiguous_rider_loses_evidence_during_mesh_read(self):
        for x in (40, 80):
            with self.subTest(x=x):
                self.rider_fixture()(f"""
                    setup({{row('assault_tank',30,20),row('grav_cycle',30,40)}})
                    local witness=body();seat(witness,g,'Passenger')
                    witness.RootComponent.RelativeLocation={{X={x},Y=0,Z=0}}
                    local called=false
                    local function interrupt()
                     if not called then unhang(witness.RootComponent);called=true end
                    end
                    function mesh:IsVisible() interrupt();return true end
                    function walker:GetBaseTranslationOffset() interrupt();return {{X=0,Y=0,Z=-76}} end
                    aboard('Driver',60);drift();scan()
                    assert(called and shown(walker) and not mesh.moved and not mesh.sets)
                """)

    def test_guard_hidden_rider_must_still_be_seated_after_visibility_read(self):
        for change in ("unhang(walker.RootComponent)", "walker.Controller=pc", "walker.PlayerState=object('PS')",
                       "walker.RootComponent.RelativeLocation.X=60"):
            with self.subTest(change=change):
                self.rider_fixture()("function mesh:IsVisible() " + change +
                                     ";return true end;aboard('Driver',20);scan();"
                                     "assert(shown(walker) and not mesh.sets and not walker.Gun.sets)")

    def test_guard_restore_after_extended_reads_requires_same_live_rider(self):
        for key in ("mesh.GetOwner", "walker.GetMesh3P"):
            for missing in ("return nil", "error('busy')"):
                for recovery in ("", "mesh.owner=body()", "walker.Mesh=component(walker,true)"):
                    with self.subTest(key=key, missing=missing, recovery=recovery):
                        self.rider_fixture()(f"""
                            aboard('Driver',20);scan();assert(hidden(walker))
                            unhang(walker.RootComponent);walker.PlayerState={{r_bDead=false}}
                            local saved={key};{key}=function() {missing} end
                            for i=1,9 do scan() end
                            assert(walker.Gun.visible and not mesh.visible)
                            {key}=saved;{recovery}
                            scan();scan()
                            assert(mesh.sets=={1 if recovery else 2})
                        """)

    def test_guard_restore_resets_on_reboard_and_expires_if_permanently_unreadable(self):
        for reboard in (True, False):
            with self.subTest(reboard=reboard):
                self.rider_fixture()(f"""
                    aboard('Driver',20);scan();unhang(walker.RootComponent)
                    local saved=walker.GetMesh3P
                    function walker:GetMesh3P() error('busy') end
                    for i=1,{9 if reboard else 60} do scan() end
                    walker.GetMesh3P=saved
                    if {str(reboard).lower()} then
                     aboard('Passenger',40);scan();assert(hidden(walker));unhang(walker.RootComponent)
                    else walker.PlayerState={{r_bDead=false}} end
                    scan();assert(mesh.sets=={2 if reboard else 1} and walker.Gun.visible)
                """)

    def test_guard_station_lost_before_a_bound_or_unlisted_hide(self):
        for listed in (True, False):
            for change in ("unhang(walker.RootComponent)", "walker.Controller=pc", "walker.PlayerState=object('PS')",
                           "walker.RootComponent.socket='Door'", "g.RootComponent.owner=body()"):
                for member in ("mesh", "walker.Gun"):
                    with self.subTest(listed=listed, change=change, member=member):
                        run = self.rider_fixture()
                        if listed:
                            run("g=hull(91,'assault_tank',{})")
                        run("function " + member + ":IsVisible() " + change + ";return true end;"
                            "aboard('Driver',20);scan();assert(shown(walker) and not " + member + ".sets)")

    def test_guard_late_hull_authority_read_cannot_redirect_a_write(self):
        for change in ("unhang(walker.RootComponent)", "unhang(mesh)", "mesh.owner=body()", "mesh.name='Other'"):
            with self.subTest(change=change):
                self.rider_fixture()("""
                    scan();aboard('Driver',60);drift()
                    local n=0
                    function g:HasAuthority()
                     n=n+1
                     if n==2 then """ + change + """ end
                     return false
                    end
                    scan();assert(n==2 and not mesh.moved)
                """)

    def test_guard_extended_restore_follows_same_body_to_visible_seat(self):
        for transferred in (False, True):
            with self.subTest(transferred=transferred):
                self.rider_fixture()("""
                    aboard('Driver',20);scan();unhang(walker.RootComponent)
                    local saved=mesh.GetOwner;function mesh:GetOwner() return nil end
                    for i=1,8 do scan() end
                    mesh.GetOwner=saved
                    local prev=g
                    g=object('Next');g.bReplicates=true;g.GetClass=prev.GetClass
                    g.RootComponent=component(g,false);g.CapsuleComponent=g.RootComponent
                    aboard('Driver',60);drift()
                """ + ("mesh.owner=body()" if transferred else "") + """
                    scan();scan()
                    assert(walker.Gun.visible and not mesh.moved)
                """ + ("assert(not mesh.visible and mesh.sets==1)" if transferred
                       else "assert(mesh.visible and mesh.sets==2)"))

    def test_guard_nested_scan_during_shutdown_cannot_rehide_rider(self):
        self.load()("""
            local called=false
            function env.fleet.close() called=true;scan() end
            station.close();assert(called and shown(d) and shown(q))
            assert(d.Mesh.sets==2 and q.Mesh.sets==2)
        """)

    def test_guard_hidden_rider_rechecks_mesh_after_seat_confirmation(self):
        for listed in (False, True):
            for change in ("mesh.owner=body()", "walker.Mesh=component(walker,true)", "mesh.name='Other'"):
                with self.subTest(listed=listed, change=change):
                    run = self.rider_fixture()
                    if listed:
                        run("g=hull(91,'assault_tank',{})")
                    run("aboard('Driver',20);local change=false;"
                        "function mesh:IsVisible()change=true;return true end;"
                        "function walker:HasAuthority() if change then change=false;" + change +
                        " end;return false end;scan();assert(not mesh.sets)")

    def test_guard_last_rider_part_owner_read_cannot_hide_after_detach(self):
        self.rider_fixture()("""
            aboard('Driver',20)
            local changed=false
            function mesh:IsVisible() changed=true;return true end
            function mesh:GetOwner()
             if changed then changed=false;unhang(walker.RootComponent) end
             return self.owner
            end
            scan();assert(shown(walker) and not mesh.sets)
        """)

    def test_guard_hidden_rider_without_a_model_needs_an_exact_seat(self):
        # T3BackEndServer#1374. The rendered model and the attached body can arrive independently.
        for socket, x in (('Driver', 20), ('Passenger', 40)):
            with self.subTest(socket=socket):
                run = self.rider_fixture()
                run(f"aboard('{socket}',{x}+.2);scan();assert(hidden(walker) and untouched(walker))")
                run("unhang(walker.RootComponent);scan();assert(shown(walker))")

    def test_guard_only_the_same_visible_riders_own_displaced_mesh_is_repaired(self):
        for socket, x in (('Driver', 60), ('Passenger', 80), ('Driver', 100)):
            with self.subTest(socket=socket, x=x):
                run = self.rider_fixture()
                run(f"scan();aboard('{socket}',{x});drift();scan();scan()")
                run("""
                    local p=mesh.RelativeLocation
                    assert(shown(walker) and untouched(walker) and mesh.moved==1)
                    assert(p.X==3 and p.Y==-2 and p.Z==-83)
                    unhang(walker.RootComponent);drift();scan();assert(mesh.moved==1)
                """)

    def test_guard_late_observer_uses_this_characters_saved_mesh_offset(self):
        for socket, x in (('Driver', 60), ('Passenger', 80), ('Driver', 100)):
            with self.subTest(socket=socket, x=x):
                run = self.rider_fixture()
                run(f"aboard('{socket}',{x});drift()")
                run('''
                    local flag=carried(walker,true)
                    function walker:GetBaseTranslationOffset() return {X=-4,Y=6,Z=-90} end
                    scan();scan()
                    local p=mesh.RelativeLocation
                    assert(mesh.moved==1 and p.X==-4 and p.Y==6 and p.Z==-90)
                    assert(drawn(flag) and shown(walker) and untouched(walker))
                    unhang(walker.RootComponent);drift();scan();assert(mesh.moved==1)
                ''')
        self.rider_fixture()('''
            function walker:GetBaseTranslationOffset() error('unexpected fallback') end
            scan();aboard('Driver',60);drift();scan()
            assert(mesh.moved==1 and mesh.RelativeLocation.X==3)
        ''')

    def test_guard_late_mesh_offset_requires_a_live_verified_seat_and_mesh(self):
        for change in ("walker.Controller=pc", "walker.PlayerState=object('PS')",
                       "unhang(walker.RootComponent)", "walker.RootComponent.socket='Passenger'",
                       "walker.RootComponent.RelativeLocation.X=20", "walker.RootComponent.dead=true",
                       "g.dead=true", "g.RootComponent.owner=body()", "walker.dead=true",
                       "walker.Mesh=component(walker,true)", "mesh.dead=true", "mesh.owner=body()",
                       "mesh.name='different'", "mesh.parent=g.RootComponent", "mesh.RelativeLocation.X=3",
                       "function mesh:GetCollisionEnabled() return 1 end", "error('unreadable')",
                       "v.X=0/0", "v.Y=251", "v.Z=math.huge", "v=nil"):
            with self.subTest(change=change):
                run = self.rider_fixture()
                run("aboard('Driver',60);drift();function walker:GetBaseTranslationOffset() "
                    "local v={X=3,Y=8,Z=-93};" + change + ";return v end;scan();assert(not mesh.moved)")
        for change in ("function env.signature()error('unavailable')end",
                       "function walker:GetMesh3P()return mesh end;walker.Mesh=component(walker,true)"):
            with self.subTest(change=change):
                self.rider_fixture()("aboard('Driver',60);drift();" + change +
                                     ";function walker:GetBaseTranslationOffset()return {X=0,Y=0,Z=-85} end;"
                                     "scan();assert(not mesh.moved)")

    def test_guard_bound_role_can_disambiguate_the_same_seat_offset(self):
        self.rider_fixture()('''
            setup({row('assault_tank',30,20),row('grav_cycle',30,40)})
            function walker:GetBaseTranslationOffset() return {X=0,Y=0,Z=-75} end
            aboard('Driver',60);drift();scan();assert(not mesh.moved and shown(walker))
            unhang(walker.RootComponent)
            g=hull(12,'grav_cycle',{driver=true});g.bReplicates=true
            function g:GetClass()return {GetFullName=function()return 'Class /Script/Engine.Character' end} end
            aboard('Driver',60);scan()
            assert(mesh.moved==1 and mesh.RelativeLocation.Z==-75 and shown(walker))
        ''')

    def test_guard_bound_seat_evidence_must_survive_the_offset_read(self):
        for change in ("station.close()", "rows[12]=nil;scan()", "rows[12].role='assault_tank'",
                       "rows[12].pawn=object('other')"):
            with self.subTest(change=change):
                self.rider_fixture()('''
                    setup({row('assault_tank',30,20),row('grav_cycle',30,40)})
                    g=hull(12,'grav_cycle',{driver=true});g.bReplicates=true
                    function g:GetClass()return {GetFullName=function()return 'Class /Script/Engine.Character' end} end
                    aboard('Driver',60);drift()
                    local called=false
                    function walker:GetBaseTranslationOffset()
                     called=true
                ''' + change + '''
                     return {X=0,Y=0,Z=-75}
                    end
                    scan();assert(called and not mesh.moved)
                ''')

    def test_guard_final_mesh_offset_read_cannot_redirect_a_write(self):
        for change in ("station.close()", "mesh.owner=body()", "unhang(walker.RootComponent)",
                       "walker.Mesh=component(walker,true)"):
            with self.subTest(change=change):
                self.rider_fixture()('''
                    scan();aboard('Driver',60);drift()
                    local saved=mesh.RelativeLocation
                    mesh.RelativeLocation=nil
                    local reads=0
                    setmetatable(mesh,{__index=function(_,key)
                     if key=='RelativeLocation' then
                      reads=reads+1
                      if reads==2 then
                ''' + change + '''
                      end
                      return saved
                     end
                    end})
                    scan();assert(reads==2 and not mesh.moved)
                ''')

    def test_guard_station_close_during_visibility_read_cannot_hide_any_part(self):
        for part in ('mesh', 'walker.Gun'):
            with self.subTest(part=part):
                self.rider_fixture()('''
                    local closed=false
                    function ''' + part + ''':IsVisible()
                     station.close();closed=true;return true
                    end
                    aboard('Driver',20);scan()
                    assert(closed and shown(walker) and untouched(walker))
                ''')

    def test_guard_final_getter_cannot_transfer_a_seated_mesh(self):
        for sample in (True, False):
            for change in ("mesh.owner=body()", "unhang(mesh)", "walker.Controller=pc",
                           "unhang(walker.RootComponent)", "walker.Mesh=component(walker,true)", ""):
                with self.subTest(sample=sample, change=change):
                    run = self.rider_fixture()
                    if sample:
                        run("scan()")
                    run('''
                        aboard('Driver',60);drift()
                        function walker:GetBaseTranslationOffset()return {X=0,Y=0,Z=-75} end
                        local reads=0
                        function walker:GetMesh3P()
                         reads=reads+1
                         if reads==3 then
                    ''' + change + '''
                         end
                         return mesh
                        end
                        scan();assert(reads>=3)
                    ''')
                    run("assert(not mesh.moved)" if change else "assert(mesh.moved==1)")

    def test_guard_last_mesh_owner_read_cannot_move_a_departed_rider(self):
        for change in ("unhang(walker.RootComponent)", "walker.Controller=pc",
                       "walker.PlayerState=object('PS')", "mesh.parent=g.RootComponent",
                       "walker.Mesh=component(walker,true)", "mesh.name='Other'",
                       "mesh.dead=true", "station.close()"):
            with self.subTest(change=change):
                self.rider_fixture()('''
                    aboard('Driver',60);drift()
                    function walker:GetBaseTranslationOffset()return {X=0,Y=0,Z=-75} end
                    local reads=0
                    function mesh:GetOwner()
                     reads=reads+1
                     if reads==2 then
                ''' + change + '''
                     end
                     return self.owner
                    end
                    scan();assert(reads==2 and not mesh.moved)
                ''')

    def test_guard_seat_replication_can_take_several_scans(self):
        run = self.rider_fixture()
        run("""
            scan();walker.PlayerState=nil;drift();scan()
            aboard('Driver',0);scan();assert(not mesh.moved)
            walker.RootComponent.RelativeLocation.X=60;scan()
            assert(mesh.moved==1 and mesh.RelativeLocation.Z==-83)
        """)
        run = self.rider_fixture()
        run("""
            scan();walker.PlayerState=nil;drift()
            for i=1,6 do scan() end
            aboard('Driver',60);scan();assert(not mesh.moved)
        """)

    def test_guard_dropped_bound_hull_does_not_hide_a_rider_again(self):
        self.rider_fixture()("""
            g=hull(12,'assault_tank',{driver=false})
            g.bReplicates=true
            function g:GetClass() return {GetFullName=function() return 'Class /Script/Engine.Character' end} end
            aboard('Driver',20);scan();assert(hidden(walker))
            rows[12]=nil;scan();scan();assert(shown(walker))
        """)

    def test_unverified_seats_or_visual_parts_stay_untouched(self):
        for setup in (
            "aboard('Driver',0)",
            "aboard('Passenger',100)",
            "aboard('Driver',20);g.bReplicates=false",
            "aboard('Driver',20);walker.bReplicates=false",
            "aboard('Driver',20);walker.Controller=object('PC')",
            "aboard('Driver',20);g.RootComponent.owner=object('Other')",
            "aboard('Driver',20);unhang(walker.RootComponent)",
            "aboard('Driver',20);walker.RootComponent.owner=object('Other')",
            "aboard('Driver',20);walker.PlayerState=object('New')",
            "aboard('Driver',20);env.matchLive=function() return false end",
            "setup({row('assault_tank',10,20),row('grav_cycle',10,40)});aboard('Driver',20)",
            "aboard('Driver',60);function mesh:GetCollisionEnabled() return 1 end",
            "aboard('Driver',60);mesh.owner=object('Other')",
            "walker=body();walker.Mesh=mesh;mesh.owner=walker;mesh.parent=walker.RootComponent;aboard('Driver',60)",
        ):
            with self.subTest(setup=setup):
                run = self.rider_fixture()
                run("scan();" + setup + ";drift();scan();assert(shown(walker) and not mesh.moved)")
        self.rider_fixture()("aboard('Driver',60);drift();scan();assert(not mesh.moved)")
        self.rider_fixture()("scan();aboard('Driver',60);mesh.RelativeLocation.X=8;scan();assert(not mesh.moved)")

    def test_guard_bound_rider_stays_shown_across_incomplete_scans(self):
        # Losing an enumeration or reading possession out of order cannot turn a wreck into a new ride.
        for gap in (
            "local find=FindAllOf;FindAllOf=function() return {} end;scan();FindAllOf=find",
            "local find=FindAllOf;FindAllOf=function() error('busy') end;scan();FindAllOf=find",
            "walker.PlayerState=object('PS');scan();walker.PlayerState=nil",
            "walker.Controller=object('PC');scan();walker.Controller=nil",
            "local find=FindAllOf;FindAllOf=nil;scan();FindAllOf=find",
            "setmetatable(walker,{__index=function(_,k) if k=='PlayerState' then error('busy') end end});"
            "scan();setmetatable(walker,nil)",
        ):
            with self.subTest(gap=gap):
                run = self.rider_fixture()
                run("""
                    g=hull(12,'assault_tank',{driver=false})
                    g.bReplicates=true
                    function g:GetClass() return {GetFullName=function() return 'Class /Script/Engine.Character' end} end
                    aboard('Driver',20);scan();assert(hidden(walker))
                    local saved=rows[12];rows[12]=nil
                """ + gap + """
                    assert(shown(walker));scan();scan();assert(shown(walker),'a dropped hull hid its rider again')
                    rows[12]=saved;scan();assert(hidden(walker),'real rebind lost its rider')
                    rows[12]=nil;scan();assert(shown(walker))
                    unhang(walker.RootComponent);scan()
                    aboard('Driver',20);scan();assert(hidden(walker),'verified reboard was blocked')
                """)

    def test_guard_listed_child_survives_a_missed_first_enumeration(self):
        self.rider_fixture()("""
            g=hull(12,'assault_tank',{driver=false})
            g.bReplicates=true
            function g:GetClass() return {GetFullName=function() return 'Class /Script/Engine.Character' end} end
            local find=FindAllOf;FindAllOf=function() return {} end
            aboard('Driver',20);scan();assert(hidden(walker))
            rows[12]=nil;scan();assert(shown(walker))
            FindAllOf=find;scan();assert(shown(walker),'bound child was classified as a new ride')
            unhang(walker.RootComponent)
            local prior=g
            g=object('Other');g.bReplicates=true;g.GetClass=prior.GetClass
            g.RootComponent=component(g,false);g.CapsuleComponent=g.RootComponent
            aboard('Driver',20);scan();assert(hidden(walker),'a different hull inherited the old suppression')
        """)

    def test_guard_restore_only_the_original_verified_rider_mesh(self):
        for listed in (True, False):
            for fault in (
                "mesh.owner=body()", "mesh.owner=carried(walker,true)", "mesh.dead=true",
                "mesh.mesh=false", "mesh.name='OtherMesh'", "walker.Mesh=component(walker,true)",
                "function walker:GetMesh3P() error('unavailable') end",
                "function mesh:GetOwner() error('unreadable') end",
                "function mesh:GetWorld() return object('OtherWorld') end",
            ):
                with self.subTest(listed=listed, fault=fault):
                    if listed:
                        run = self.load()
                        run("walker=d;mesh=d.Mesh")
                    else:
                        run = self.rider_fixture()
                        run("aboard('Driver',20);scan()")
                    run("assert(hidden(walker));local n=mesh.sets;" + fault + """
                        unhang(walker.RootComponent);scan();station.close()
                        assert(mesh.sets==n,'wrote to a foreign or unreadable mesh on restore')
                        assert(walker.Gun.visible and walker.Gun.sets==2 and untouched(walker))
                    """)

    def test_guard_no_write_after_an_ownership_change_during_visibility_read(self):
        self.rider_fixture()("""
            function mesh:IsVisible() self.owner=body();return true end
            aboard('Driver',20);scan()
            assert(not mesh.sets,'ownership changed during visibility check')
            assert(not walker.Gun.visible)
            station.close();assert(walker.Gun.visible)
        """)

    def test_guard_visible_correction_requires_a_verified_mesh(self):
        for fault in ("mesh.mesh=false", "mesh.name='ChangedMesh'", "function mesh:GetFullName() return nil end",
                      "function mesh:GetWorld() return object('OtherWorld') end",
                      "function mesh:GetOwner() error('unreadable') end",
                      "function mesh:GetCollisionEnabled() self.owner=body();return 0 end"):
            with self.subTest(fault=fault):
                self.rider_fixture()("scan();aboard('Driver',60);" + fault +
                                     ";drift();scan();assert(not mesh.moved and shown(walker))")

    def test_guard_recycled_address_cannot_hide_a_replacement(self):
        for same_name in (True, False):
            with self.subTest(same_name=same_name):
                run = self.rider_fixture()
                run("""
                    aboard('Driver',20);scan();assert(hidden(walker))
                    local old=walker.Mesh;old.dead=true
                    local fresh=component(walker,true)
                    function fresh:GetAddress() return old end
                    walker.Mesh=fresh
                """ + ("" if same_name else "fresh.name='NewMesh'") + """
                    scan();unhang(walker.RootComponent);scan()
                    assert(fresh.visible and not fresh.sets,'replacement mesh inherited a stale hide')
                """)

    def test_guard_close_retries_only_unreadable_rider_parts(self):
        for key in ("d.Mesh.GetOwner", "d.GetMesh3P"):
            for delay, transfer in ((1, False), (5, False), (6, False), (1, True)):
                with self.subTest(key=key, delay=delay, transfer=transfer):
                    run = self.load()
                    run(f'''
                        local saved={key}
                        local calls=0
                        assert(hidden(d))
                        {key}=function(self)
                            calls=calls+1
                            if calls<={delay} then
                                if {str(transfer).lower()} then d.Mesh.owner=body() end
                                error('busy')
                            end
                            return saved(self)
                        end
                        station.close();station.close()
                        if {delay}==6 then assert(calls==6) end
                        assert(d.Gun.visible and d.Gun.sets==2)
                        if {delay}<6 and not {str(transfer).lower()} then
                            assert(d.Mesh.visible and d.Mesh.sets==2,'left rider hidden on close')
                        else
                            assert(not d.Mesh.visible and d.Mesh.sets==1,'unverified restore')
                        end
                    ''')

    def test_guard_transient_restore_only_retries_original_parts(self):
        for key in ("mesh.GetOwner", "walker.GetMesh3P"):
            for delay in (1, 5, 6):
                with self.subTest(key=key, delay=delay):
                    run = self.rider_fixture()
                    run("aboard('Driver',20);scan();assert(hidden(walker))")
                    run(f"saved={key};{key}=function() error('busy') end")
                    run("unhang(walker.RootComponent)")
                    run(f"for i=1,{delay} do scan() end")
                    run("assert(not mesh.visible and walker.Gun.visible)")
                    run(f"{key}=saved;scan();scan()")
                    run("assert(mesh.visible and mesh.sets==2)" if delay<=5 else "assert(not mesh.visible and mesh.sets==1)")
        self.rider_fixture()("""
            aboard('Driver',20);scan();assert(hidden(walker))
            local get=mesh.GetOwner
            function mesh:GetOwner() error('busy') end
            unhang(walker.RootComponent);scan();mesh.GetOwner=get
            mesh.owner=body();scan();mesh.owner=walker;scan()
            assert(not mesh.visible and mesh.sets==1,'retried after a verified transfer')
        """)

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
            assert(shown(e) and not e.Mesh.sets and not e.Gun.sets,'a drawn seat was hidden')
            assert(d.Gun.visible==false and q.Gun.visible==false,'the gun was drawn')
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
             assert(not b.actorHides,'an actor was hidden')
             assert(not b.Ping.sets and b.Ping.visible==true,'a component that draws nothing was touched')
             assert(not b.Pack.sets and b.Pack.visible==false,'a part already invisible was touched')
            end
            unhang(d.RootComponent);scan()
            assert(not d.Pack.sets and d.Pack.visible==false,'a part already invisible was shown')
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

    def test_guard_a_carried_flag_is_always_drawn(self):
        """FIX(vehicle-rider-seat-hidden) #1288: a flag on a rider at a hidden seat stays drawn, carried from before
        boarding or taken mid-ride; only the rider's own named parts are hidden."""
        self.load()("""
            local b=body();local f=carried(b,true)
            seat(b,h,'Passenger');scan();scan()
            assert(hidden(b),'the rider was drawn')
            assert(drawn(f),'a flag carried aboard was hidden')
            local g=carried(d,true);scan();scan()
            assert(hidden(d) and drawn(g),'a flag taken mid-ride was hidden')
        """)

    def test_guard_a_flag_carried_then_dropped_leaves_nothing_behind(self):
        """FIX(vehicle-rider-seat-hidden) #1288: a flag taken and dropped mid-ride was never hidden nor recorded: nothing
        here ever sets it, not even when every record is shown again."""
        self.load()("""
            local f=carried(d,true);scan()
            unhang(f.RootComponent);scan()
            assert(drawn(f),'the dropped flag was left hidden')
            unhang(d.RootComponent);scan()
            assert(shown(d) and untouched(d))
            station.close()
            assert(drawn(f),'the flag was recorded')
        """)

    def test_guard_an_unknown_attached_actor_stays_drawn(self):
        """FIX(vehicle-rider-seat-hidden) #1288: anything else attached to a hidden rider stays drawn."""
        self.load()("""
            local a=carried(d,false);scan();scan()
            assert(hidden(d) and drawn(a),'an unknown attached actor was hidden')
            local b=body();local c=carried(b,false)
            seat(b,h,'Passenger');scan()
            assert(hidden(b) and drawn(c),'an actor attached before boarding was hidden')
        """)

    def test_undo_proof_the_flag_and_attachment_guards_fail_without_the_named_parts(self):
        source = STATION.read_text('utf-8')
        old = "   return kept\n  end\n"
        self.assertEqual(source.count(old), 1)
        walk = ("   for _,c in ipairs(found) do\n"
                "    local ch=c.AttachChildren\n"
                "    for i=1,(ch and ch:GetArrayNum() or 0) do\n"
                "     local r=ch[i];local o=r:GetOwner()\n"
                "     if not same(o,body) and r:IsA(meshClass) KEEP then kept[#kept+1]=r end\n"
                "    end\n"
                "   end\n")
        guards = (self.test_guard_a_carried_flag_is_always_drawn,
                  self.test_guard_a_flag_carried_then_dropped_leaves_nothing_behind,
                  self.test_guard_an_unknown_attached_actor_stays_drawn)
        # Everything attached hidden, as before the fix: every guard fails.
        self.addCleanup(setattr, self, 'override', None)
        # Simulate the old unrestricted traversal past both selection and the final ownership check.
        final_check = "local verified,getter=currentPart(c,body)"
        self.assertEqual(source.count(final_check), 1)
        source = source.replace(final_check, "local verified,getter=true,'GetMesh3P'")
        self.override = source.replace(old, walk.replace(' KEEP', '') + old)
        for guard in guards:
            with self.subTest(guard=guard.__name__):
                with self.assertRaises(Exception):
                    guard()
        # The flag rule alone still keeps a flag drawn, while an unknown attachment is hidden.
        self.override = source.replace(old, walk.replace(' KEEP', ' and not o:IsA(flagClass)') + old)
        self.test_guard_a_carried_flag_is_always_drawn()
        with self.assertRaises(Exception):
            self.test_guard_an_unknown_attached_actor_stays_drawn()
        self.override = None

    def test_undo_proof_the_look_guards_fail_without_their_fixes(self):
        source = STATION.read_text('utf-8')
        undo = (
            # Nothing shown when a body leaves its seat.
            ("     if not (valid(l.body) and want[key]==l.body) then restore(key,false,visible[key]) end\n", "",
             ('exit', 'wreck', 'taken by another controller', 'round or match end', 'passenger exit', 'rows unreadable')),
            # No showing on a fault in the look.
            ("    showAll()\n    if not lookFault then\n", "    if not lookFault then\n", ('error in the seat code',)),
            # No showing for a body that can't be read.
            ("     if not done then restore(key) end\n", "", ('body unreadable',)),
            # No showing when the vehicles stop or the map ends.
            ("   showAll(true) -- vehicle-rider-seat-shown: the vehicles stop or the map ends\n", "",
             ('vehicles stop or map end',)),
            # The player's own body only at the next scan.
            ("   own(pc) -- vehicle-rider-seat-shown\n", "", ('own body back',)),
            # Not only meshes: a component that draws nothing is touched.
            ("    if c:IsA(meshClass) and same(o,body)", "    if same(o,body)", ()),
            # The look only after a refresh that worked.
            ("    local fresh,fault=pcall(refresh,now)\n    look() -- vehicle-rider-seat-hidden, vehicle-rider-seat-shown\n"
             "    if not fresh then error(fault,0) end\n",
             "    refresh(now)\n    look() -- vehicle-rider-seat-hidden, vehicle-rider-seat-shown\n",
             ('exit while the fleet cannot be read',)),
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
        # A component that draws nothing, named among the parts, is left alone only by the mesh rule.
        named = source.replace("'GetJetpackMesh'}", "'GetJetpackMesh','GetPing'}")
        self.way_out('exit', named)
        with self.assertRaises(Exception):
            no_type = named.replace("    if c:IsA(meshClass) and same(o,body)", "    if same(o,body)")
            self.way_out('exit', no_type.replace("and valid(c) and c:IsA(meshClass)", "and valid(c)"))
        # The hiding itself: without it the riders are drawn.
        old = "        c:SetVisibility(false,false)\n"
        with self.assertRaises(Exception):
            self.load(source.replace(old, ""))  # the fixture asserts both riders hidden


if __name__ == '__main__':
    unittest.main()
