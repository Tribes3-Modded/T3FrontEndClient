"""Client station service receives authenticated visual shot notices for a live replica."""
import unittest

from lupa.lua54 import LuaRuntime

from asset_pack_contract import TA_VEHICLE_PACK
from test_vehicle_audio import RETAIL, SOUND
from test_vehicle_client import FIXTURE, MODULES, RUNTIME


# FIX(vehicle-steady-guide) #747: no TA seat aims along two bores since the Shrike's gun aims at the screen's centre
# (FIX(scout-flier-gun) T3BackEndServer#927); the Shrike without its sight stands in for one, so the mark's midpoint
# between two bores stays guarded.
SHRIKE_SIGHT = '{-75,-.1188,10.0463},sight=true,held=true}'


def bore_source(name):
    source = (RUNTIME / f'vehicle_{name}.lua').read_text('utf-8')
    if name == 'mounts':
        assert source.count(SHRIKE_SIGHT) == 1
        source = source.replace(SHRIKE_SIGHT, '{-75,-.1188,10.0463},held=true}')
    return source

SETUP = """
env.rows.packs={{id='TA-VEH',sha256=hash}}
pad,lamps,trails=object(),{},{}
pad.bReplicates=false
env.pads={b=pad}
local lampClass=object()
lampClass.name='Class /Script/Engine.PointLightComponent'
function pad:AddComponentByClass(cls,manual,tr,deferred)
 assert(not self.bReplicates and manual and not deferred and cls==lampClass)
 local l=object()
 lamps[#lamps+1]=l
 function l:GetOwner()return pad end
 function l:SetMobility(n)assert(n==2) end
 function l:SetCastShadows(b)assert(not b)end
 function l:SetAttenuationRadius(r)assert(r>0)end
 function l:SetLightColor(color)assert(color.R==1)end
 function l:K2_SetWorldLocation(p)self.at=p end
 function l:SetIntensity(n)self.n=n end
 function l:K2_DestroyComponent(p)assert(p==pad and self.n==0);self.dead=true end
 return l
end
local old=StaticFindObject
function StaticFindObject(name)
 if name=='/Script/Engine.PointLightComponent' then return lampClass end
 if name=='/Script/Niagara.Default__NiagaraFunctionLibrary' then return clock end
 if name:find('/Game/VFX/',1,true)==1 then
  if missing then return nil end
  local asset=object();asset.name='NiagaraSystem '..name
  return asset
 end
 return old(name)
end
function clock:SpawnSystemAtLocation(w,s,p,r,scale,destroy,activate,pool,cull)
 assert(w==world and p.X==100 and r.Yaw==0 and r.Pitch==0 and destroy and activate and pool==0)
 local c=object()
 function c:K2_SetWorldLocation(pos)self.at=pos end
 function c:Deactivate()self.off=true end
 trails[#trails+1]=c
 return c
end
env.player=false
ps.bIsSpectator=true
service=modules.runtime(env)
craft=crewVehicle(6,'scout_flier')
craft.pos={X=100,Y=0,Z=0}
tick()
msg='6|1|100|0|0|2100|0|0'
function receipt(s)service.shot(pc,s or msg)end
"""


class ShotVisualTests(unittest.TestCase):
    def scene(self, body, audio=RETAIL, shot=None):
        lua = LuaRuntime()
        lua.globals().hash = TA_VEHICLE_PACK[1]
        lua.globals().modules = lua.table()
        for name in MODULES:
            source = (RUNTIME / f'vehicle_{name}.lua').read_text('utf-8')
            if name == 'shot' and shot is not None:
                source = shot
            lua.globals().modules[name] = lua.execute(source)
        lua.execute(FIXTURE + SOUND + audio + SETUP + body + """
            service.stop()
            for _,event in ipairs(events) do
             assert(not event:find('UNAVAILABLE',1,true),event)
            end
            assert(#actions==0)
        """)

    def test_only_local_crew_projects_steady_bore_mark_and_clears_guide_on_menu(self):
        lua = LuaRuntime()
        lua.globals().hash = TA_VEHICLE_PACK[1]
        lua.globals().modules = lua.table()
        for name in MODULES:
            lua.globals().modules[name] = lua.execute(bore_source(name))
        lua.globals().maths = lua.execute((RUNTIME / 'asset_pack_shapes.lua').read_text('utf8'))
        lua.execute(FIXTURE + """
        env.rows.packs={{id='TA-VEH',sha256=hash}}
        env.rows.roles={scout_flier={pack='TA-VEH',source_scale=1}}
        env.shapes.rotate,env.shapes.rotator_quat=maths.rotate,maths.rotator_quat
        local create,add=StaticConstructObject,panel.AddChildToCanvas
        function StaticConstructObject(cls,owner)
         if not label or not label.parent then return create(cls,owner) end
         local first=label
         label=nil
         mark=create(cls,owner)
         label=first
         return mark
        end
        function panel:AddChildToCanvas(widget)
         if widget~=mark then return add(self,widget) end
         local first=label;label=mark
         local slot=add(self,widget)
         label=first
         function slot:SetPosition(at)mark.at=at end
         return slot
        end
        local layout,lookup=object(),StaticFindObject
        function layout:GetViewportSize(c)return {X=1280,Y=720} end
        function layout:GetViewportScale(c)return 1.25 end
        function StaticFindObject(name)
         if name=='/Script/UMG.Default__WidgetLayoutLibrary' then return layout end
         if name=='/Script/Engine.SoundBase' then return nil end
         return lookup(name)
        end
        function pc:ProjectWorldLocationToScreen(pos,out,relative)
         assert(relative and math.abs(pos.X-(100+12000-.1188*1.92))<.01)
         out.ScreenLocation={X=640+pos.Y,Y=240}
         return not self.off
        end
        service=modules.runtime(env)
        local v=vehicle(6,'scout_flier')
        function v:K2_GetActorLocation()return {X=100,Y=0,Z=0}end
        possess(v);tick();assert(not mark)
        local body=visible[6].hull.body
        function body:K2_GetComponentLocation()return v:K2_GetActorLocation()end
        function body:K2_GetComponentRotation()return {Pitch=0,Yaw=-90,Roll=0}end
        service.health(pc,'6|0|1500|1500')
        tick()
        -- FIX(vehicle-steady-guide) #747: midway between PilotGun01 (+75.5) and PilotGun02 (-75).
        assert(mark.parent and mark.text=='+' and math.abs(mark.at.X-(640-.25*1.92)/1.25)<.01)
        assert(mark.at.Y==192)
        service.shot(pc,'6|1|100|-145|20|40100|-145|20')
        tick();assert(math.abs(mark.at.X-(640-.25*1.92)/1.25)<.01)
        pc.bShowMouseCursor=true;tick();assert(not mark.parent)
        pc.bShowMouseCursor=false;tick();assert(mark.parent)
        pc.off=true;tick();assert(not mark.parent)
        pc.off=false;tick();assert(mark.parent)
        service.stop();assert(not mark.parent and not label.parent)
        """)

    def test_sighted_crew_never_get_a_second_guide_during_alternating_fire(self):
        # Use the unmodified mount tables. The midpoint tests below remove the Shrike sight.
        from test_vehicle_client import VehicleClientTests, WEAPON_FIXTURE
        for role, seat, marked in (('scout_flier', 0, False), ('grav_cycle', 0, False),
                                   ('assault_tank', 1, True)):
            with self.subTest(role=role):
                fixture = VehicleClientTests()
                run = fixture.start("local original=modules.shot\n" + WEAPON_FIXTURE + """
                modules.shot=original
                local factory=modules.hud
                modules.hud=function(e)
                 local hud,remove,guide=factory(e)
                 return hud,remove,function(row,pass,ray,seq,...)
                  seen=seq
                  marked=row~=nil
                  return guide(row,pass,ray,seq,...)
                 end
                end
                """)
                run(f"mount(42,'{role}',{str(bool(seat)).lower()});tick()")
                self.addCleanup(fixture.assert_healthy, fixture.lua)
                run(f"local seat,expected={seat},{str(marked).lower()}\n" + """
                for n=1,6 do
                 local b=seat==1 and 1 or (n-1)%2+1
                 service.shot(pc,table.concat({'L',42,n,seat,b,0,0,100,0,9000,0,1000,40},'|'))
                 tick({},.05)
                 assert(seen==n,'shot not accepted')
                 assert(marked==expected,'unexpected guide while firing')
                end
                service.stop()
                """)

    def test_guide_mark_holds_still_when_the_shot_number_changes(self):
        # FIX(vehicle-steady-guide) #747: a weapon with two barrels shows one mark at the midpoint of their bores, the
        # same before and after every shot (bore_source()'s sightless Shrike). The one-barrel Beowulf seats keep their
        # own bore. The Grav Cycle's driver and the Shrike's pilot get no mark at all: their guns aim at the screen's
        # centre (vehicle-sight, T3BackEndServer#1205 and #927; test_vehicle_client
        # test_guard_only_a_seat_aiming_elsewhere_gets_the_mark).
        for role, passenger, mid in (('scout_flier', False, (75.5 - 75) / 2),
                                     ('assault_tank', False, None), ('assault_tank', True, None)):
            with self.subTest(role=role, passenger=passenger):
                lua = LuaRuntime()
                lua.globals().hash = TA_VEHICLE_PACK[1]
                lua.globals().modules = lua.table()
                for name in MODULES:
                    lua.globals().modules[name] = lua.execute(bore_source(name))
                lua.globals().maths = lua.execute((RUNTIME / 'asset_pack_shapes.lua').read_text('utf8'))
                lua.globals().role, lua.globals().passenger = role, passenger
                lua.globals().mid = mid
                lua.execute(FIXTURE + """
                env.rows.packs={{id='TA-VEH',sha256=hash}}
                env.rows.roles={[role]={pack='TA-VEH',source_scale=1}}
                env.shapes.rotate,env.shapes.rotator_quat=maths.rotate,maths.rotator_quat
                local factory=modules.hud
                modules.hud=function(e)
                 local hud,remove,guide=factory(e)
                 return hud,remove,function(row,pass,ray,seq,now,aim)
                  if row then
                   marks={}
                   for shot=0,3 do
                    seen=nil
                    guide(row,pass,ray,shot,now+shot*.03,aim)
                    marks[shot]=seen
                   end
                   local _,_,at=ray(row.role,pass,row.hull.body,0,12000,aim)
                   own=at
                  end
                  return guide(row,pass,ray,seq,now+.2,aim)
                 end
                end
                local layout,lookup=object(),StaticFindObject
                function layout:GetViewportSize(c)return {X=1280,Y=720} end
                function layout:GetViewportScale(c)return 1 end
                function StaticFindObject(name)
                 if name=='/Script/UMG.Default__WidgetLayoutLibrary' then return layout end
                 if name=='/Script/Engine.SoundBase' then return nil end
                 return lookup(name)
                end
                function pc:ProjectWorldLocationToScreen(pos,out)
                 seen=pos;out.ScreenLocation={X=640,Y=240};return true
                end
                service=modules.runtime(env)
                local v
                if passenger then v=crewVehicle(6,role);ride(6) else v=vehicle(6,role);possess(v) end
                function v:K2_GetActorLocation()return {X=100,Y=0,Z=0}end
                tick()
                local body=visible[6].hull.body
                function body:K2_GetComponentLocation()return v:K2_GetActorLocation()end
                function body:K2_GetComponentRotation()return {Pitch=0,Yaw=-90,Roll=0}end
                service.health(pc,'6|0|1500|1500')
                tick()
                assert(marks and marks[0] and own,'guide projected')
                local function near(a,b) return math.abs(a.X-b.X)<1e-6 and math.abs(a.Y-b.Y)<1e-6 and math.abs(a.Z-b.Z)<1e-6 end
                for shot=1,3 do assert(near(marks[shot],marks[0]),'mark moved with the shot number') end
                if mid then
                 -- Yaw -90: the model's +X is world -Y; 1.92 is the fixture's centimetres per source unit.
                 assert(math.abs(marks[0].Y+mid*1.92)<.01,'mark at the midpoint of the two bores')
                else
                 assert(near(marks[0],own),'one-barrel seat keeps its own bore')
                end
                service.stop()
                """)

    def test_observer_hears_one_resident_shot_and_tracks_flight_then_hit(self):
        self.scene("""
        -- An end record with no launch record (an older host): a muzzle light and a flight light from its start.
        receipt();receipt()
        assert(#lamps==2 and #trails==1 and lamps[1].at.X==100 and lamps[2].at.X==100)
        assert(#voices.AUD_WEP_Light_Spinfusor_Fire==1)
        tick({},.045)
        assert(math.abs(lamps[2].at.X-1100)<.01 and trails[1].at.X==lamps[2].at.X)
        -- Landed: the flight light goes, an impact light shows at the end.
        tick({},.05);assert(lamps[1].dead and lamps[2].dead and #lamps==3 and lamps[3].at.X==2100 and lamps[3].n>500)
        tick({},.12);assert(lamps[3].dead and trails[1].off)
        receipt();assert(#lamps==3)
        """)

    # FIX(vehicle-shot-trail-ends) #874: the shot of test_observer_hears_one_resident_shot_and_tracks_flight_then_hit
    # lands at X 2100 about .095 s after it is drawn.
    def trail_ends(self, shot=None):
        self.scene("""
        receipt();receipt()
        trails[1].DeactivateImmediate=function(self) self.gone=true end
        tick({},.045);tick({},.05)
        assert(trails[1].gone,'the trail stayed after its shot ended')
        """, shot=shot)

    def trail_hidden(self, shot=None):
        # Where DeactivateImmediate can't be called: hidden, then deactivated.
        self.scene("""
        receipt();receipt()
        trails[1].SetVisibility=function(self,on,children) self.hidden=on==false and children==true end
        tick({},.045);tick({},.05)
        assert(trails[1].hidden and trails[1].off,'the trail stayed in view after its shot ended')
        """, shot=shot)

    def trail_follows(self, shot=None):
        # The flight light taken (room for another): the trail still flies with the shot to its end.
        self.scene("""
        receipt();receipt()
        lamps[2].dead=true
        tick({},.045)
        assert(math.abs(trails[1].at.X-1100)<.01,'the trail stopped with its light')
        """, shot=shot)

    def test_guard_a_shots_trail_goes_when_the_shot_ends(self):
        self.trail_ends()
        self.trail_hidden()

    def test_guard_a_shots_trail_flies_on_without_its_light(self):
        self.trail_follows()

    def test_undo_proof_the_trail_guards_fail_without_their_fix(self):
        from lupa.lua54 import LuaError
        source = (RUNTIME / 'vehicle_shot.lua').read_text('utf-8')
        undo = (
            ((("  if pcall(function() c:DeactivateImmediate() end) then return end\n", ""),), self.trail_ends),
            ((("  pcall(function() c:SetVisibility(false,true) end)\n", ""),), self.trail_hidden),
            ((("   elseif s.glow or s.trail then\n", "   elseif s.glow then\n"),
              ("    if here(s.trail) then s.trail:K2_SetWorldLocation", "    if s.glow and here(s.trail) then s.trail:K2_SetWorldLocation")),
             self.trail_follows),
        )
        for changes, guard in undo:
            with self.subTest(guard=guard.__name__):
                broken = source
                for old, new in changes:
                    self.assertEqual(broken.count(old), 1, old)
                    broken = broken.replace(old, new)
                with self.assertRaises(LuaError):
                    guard(broken)

    def test_mounted_fire_attaches_once_at_world_muzzle_for_resident_and_pack(self):
        for audio, event in ((RETAIL, 'AUD_WEP_Light_Spinfusor_Fire'), ('', 'vehicle.scout_flier.fire')):
            with self.subTest(event=event):
                self.scene("event='" + event + "'" + """
                    local packet='6|1|100|140|65|3100|140|65'
                    receipt(packet);receipt(packet)
                    local sound=voices[event][1]
                    assert(#voices[event]==1 and sound.root==craft.RootComponent and sound.relative==1)
                    assert(sound.at.X==100 and sound.at.Y==140 and sound.at.Z==65)
                    craft.pos.X=400;tick()
                    assert(sound.root==craft.RootComponent and #voices[event]==1)
                    service.stop()
                    assert(sound.stopped)
                """, audio=audio)

    def test_lost_replica_during_sound_lookup_cannot_attach_to_replacement(self):
        self.scene("""
            local original=env.load
            env.load=function(path)
             if path:find('%.fire$') then visible[6]=nil end
             return original(path)
            end
            receipt()
            assert(not voices['vehicle.scout_flier.fire'])
            assert(#lamps==2)
        """, audio='')

    def test_unknown_replica_foreign_controller_and_bad_coordinates_do_nothing(self):
        self.scene("""
        service.shot(object(),msg)
        for _,m in ipairs({'07|2|1|2|3|4|5|6','7|1|0|0|0|0|0|0','6|1|100||0|0|0|0|0',
          '6|1|100|0|0|40110|0|0','6|1|100|0|0|0.1|0|0','6|1|100|0|0|0|0|0|',
          '6|1|30001|0|0|30004|0|0','6|1|100|0|0|4|0|0|0','6|1|100|0|0|0|0|1e20'}) do receipt(m) end
        visible[6]=nil;tick();receipt()
        assert(#lamps==0 and #trails==0 and not next(voices))
        """)

    def test_resident_effect_optional_and_rewind_or_shutdown_releases_components(self):
        self.scene("""
        missing=true;receipt()
        assert(#trails==0 and #lamps==2 and #voices['vehicle.scout_flier.fire']==1)
        tick({},-.1);assert(lamps[1].dead and lamps[2].dead)
        receipt();assert(#lamps==4)
        service.stop();assert(lamps[4].dead and voices['vehicle.scout_flier.fire'][1].stopped)
        """, audio='')

    def test_no_light_on_replicating_pad_or_looped_sound(self):
        self.scene("""
        pad.bReplicates=true;looping=true
        receipt();assert(#lamps==0 and #trails==0 and not next(voices))
        """)


# FIX(vehicle-shot-from-shown-gun) #674: vehicle shots start at the gun as this player shows the vehicle.
GUN = """
missing=true
env.shapes.rotate,env.shapes.rotator_quat=maths.rotate,maths.rotator_quat
env.rows.roles={scout_flier={pack='TA-VEH',source_scale=1},grav_cycle={pack='TA-VEH',source_scale=1},
 assault_tank={pack='TA-VEH',source_scale=1}}
local function place(id,role,at)
 local v=id==6 and craft or crewVehicle(id,role)
 v.pos=at
 return v
end
place(6,'scout_flier',{X=100,Y=0,Z=0});place(7,'grav_cycle',{X=100,Y=2000,Z=0});place(8,'assault_tank',{X=100,Y=-2000,Z=0})
tick()
for id=6,8 do
 local v,body=visible[id].pawn,visible[id].hull.body
 function body:K2_GetComponentLocation() return v:K2_GetActorLocation() end
 function body:K2_GetComponentRotation() return {Pitch=0,Yaw=-90,Roll=0} end
end
mray=modules.mounts(env)
-- The muzzle as this player shows the vehicle: the mount data on the hull here.
function shown(id,seat,barrel,aim)
 local row=visible[id]
 local _,start,_,b=mray(row.role,seat==1,row.hull.body,barrel-1,1,aim)
 assert(start and b==barrel)
 return start
end
function L(id,n,seat,barrel,s,v,life,age)
 return table.concat({'L',id,n,seat,barrel,s.X,s.Y,s.Z,v.X,v.Y,v.Z,life,age},'|')
end
function E(id,n,s,e) return table.concat({id,n,s.X,s.Y,s.Z,e.X,e.Y,e.Z},'|') end
function close(a,b,e) return math.abs(a.X-b.X)<(e or .01) and math.abs(a.Y-b.Y)<(e or .01) and math.abs(a.Z-b.Z)<(e or .01) end
-- Lights by where they were made: an impact light is made at the end, a flight light at the muzzle.
local make=pad.AddComponentByClass
function pad:AddComponentByClass(cls,manual,tr,deferred)
 local l=make(self,cls,manual,tr,deferred);l.born=tr.Translation;return l
end
function lampAt(at,e) local n=0;for _,l in ipairs(lamps) do if l.born and close(l.born,at,e) then n=n+1 end end;return n end
"""


class ShotFromGunTests(unittest.TestCase):
    def scene(self, body, shot=None, client=None, audio=None):
        lua = LuaRuntime()
        lua.globals().hash = TA_VEHICLE_PACK[1]
        lua.globals().modules = lua.table()
        sources = {'shot': shot, 'client': client, 'audio': audio}
        for name in MODULES:
            source = sources.get(name) or (RUNTIME / f'vehicle_{name}.lua').read_text('utf-8')
            lua.globals().modules[name] = lua.execute(source)
        lua.globals().maths = lua.execute((RUNTIME / 'asset_pack_shapes.lua').read_text('utf8'))
        lua.execute(FIXTURE + SOUND + SETUP + GUN + body + """
            service.stop()
            for _,event in ipairs(events) do
             assert(not event:find('UNAVAILABLE',1,true),event)
            end
        """)

    OBSERVER = """
        -- On foot, viewing the other team's fire.
        env.player,ps.bIsSpectator,ps.r_TeamId=true,false,1
        local model=object()
        model.bReplicates=false
        model.RootComponent=object()
        function model:K2_GetActorLocation() return self.at end
        function model.RootComponent:K2_GetComponentLocation() return model.at end
        function model.RootComponent:K2_GetComponentRotation() return model.angle end
        env.fleet.observer=function(role,id)
         assert(id==42)
         return {observer=function(w,p,r)
          assert(w==world)
          model.at,model.angle=p,r
          return model
         end,release=function() model.released=true end}
        end
        local function send(role)
         service.spawned(pc,'42|'..role..'|2|100|0|0|0|-90|0','t3vehicleposev1')
        end
        local s,v,e={X=3100,Y=0,Z=0},{X=12000,Y=0,Z=0},{X=9100,Y=0,Z=0}
        local function fire(n)
         service.shot(pc,L(42,n,0,2,s,v,1000,0))
        end
    """

    # FIX(vehicle-shot-observer) #674, T3BackEndServer#1378
    # Depends on: a remote vehicle drawn from T3VehiclePoseV1 without a vehicle pawn.
    def test_guard_remote_vehicle_fires_from_observed_barrel_and_finishes_once(self):
        self.scene(self.OBSERVER + """
        send('grav_cycle');tick()
        assert(model.at and not visible[42])
        local _,m=mray('grav_cycle',false,model.RootComponent,1,1)
        fire(1);fire(1)
        assert(lampAt(m)==2,'no muzzle and flight at the observed barrel')
        local heard=voices['vehicle.grav_cycle.fire']
        assert(heard and #heard==1 and heard[1].root==model.RootComponent and close(heard[1].at,m))
        tick({},.25)
        assert(lamps[2].at.X>m.X,'the flight stayed at the muzzle')
        local car=crewVehicle(42,'grav_cycle')
        car.pos={X=100,Y=0,Z=0}
        tick({},.12)  -- station refresh runs every 100 ms
        assert(model.released,'the replica did not take over')
        fire(1)
        service.shot(pc,E(42,1,s,e));tick({},.25)
        assert(lampAt(e)==1 and #heard==1,'lost impact or repeated shot after handoff')
        fire(2)
        assert(#heard==2 and heard[2].root==car.RootComponent,'new fire must follow the replica')
        assert(#actions==0 and pc.Pawn==p)
        """)

    def test_guard_observed_gunner_uses_shown_aim_and_rejects_retired_sources(self):
        self.scene(self.OBSERVER + """
        send('assault_tank')
        service.spawned(pc,'aim|42|4500|0|-9000|0','t3vehicleposev1')
        tick()
        local aim={driver={yaw=45,pitch=0},gunner={yaw=-90,pitch=0}}
        local _,m=mray('assault_tank',true,model.RootComponent,0,1,aim)
        local launch=L(42,1,1,1,s,{X=0,Y=0,Z=0},0,0)
        service.shot(object(),launch)
        service.shot(pc,'42|2|30001|0|0|30004|0|0')
        model.bReplicates=true;fire(3);model.bReplicates=false
        model.world=object();fire(4);model.world=world
        model.name='replacement';fire(7);model.name=nil
        ended=true;fire(8);ended=false
        assert(#lamps==0)
        service.shot(pc,launch);service.shot(pc,E(42,1,s,e))
        assert(lampAt(m)==2,'instant shot missed the observed turret')
        assert(voices['vehicle.assault_tank.gunner.fire'][1].root==model.RootComponent)
        tick({},.4);assert(lampAt(e)==1)
        tick({},1.2);assert(model.released)
        local count=#lamps
        fire(5)
        send('assault_tank');tick()
        service.wreck(pc,'42');fire(6)
        assert(#lamps==count,'a retired source admitted a shot')
        """)

    def test_guard_first_shot_waits_for_the_draw_and_follows_the_shrike(self):
        self.scene(self.OBSERVER + """
        send('scout_flier')
        local launch=L(42,1,0,1,s,{X=0,Y=0,Z=0},0,0)
        service.shot(pc,launch);service.shot(pc,E(42,1,s,e))
        assert(#lamps==0,'model not drawn yet')
        tick()
        local _,m=mray('scout_flier',false,model.RootComponent,0,1)
        assert(lampAt(m)==2,'lost first shot when the pose and fire arrived together')
        assert(voices['vehicle.scout_flier.fire'][1].root==model.RootComponent)
        service.spawned(pc,'42|scout_flier|2|500|0|0|0|-90|0','t3vehicleposev1')
        tick({},.025)
        assert(lamps[1].at.X>m.X,'muzzle did not follow the moving model')
        tick({},.35);assert(lampAt(e)==1)
        tick({},1.2)
        local count=#lamps
        send('scout_flier');fire(2);service.wreck(pc,'42');tick()
        assert(#lamps==count,'deferred fire survived a wreck')
        """)

    def test_guard_four_pending_records_keep_two_distinct_shots_once(self):
        self.scene(self.OBSERVER + """
        send('grav_cycle')
        local other={X=10300,Y=0,Z=0}
        for _=1,6 do fire(1) end
        service.shot(pc,L(42,1,0,2,s,v,1000,10))  -- same launch with a later reported age
        for _=1,6 do service.shot(pc,E(42,1,s,e)) end
        fire(2);service.shot(pc,E(42,2,s,other))
        fire(3) -- a fifth distinct record has no slot
        assert(#lamps==0)
        tick()
        local heard=voices['vehicle.grav_cycle.fire']
        assert(#lamps==4 and heard and #heard==2,'expected two distinct shots within four records')
        tick({},.7)
        assert(lampAt(e)==1 and lampAt(other)==1,'both impacts must survive repeated notices')
        assert(#lamps==6 and #heard==2)
        tick({},1.0) -- let the pose expire while the completed shots are still remembered
        send('grav_cycle')
        fire(1);service.shot(pc,E(42,1,s,e))
        fire(2);service.shot(pc,E(42,2,s,other))
        fire(4);service.shot(pc,E(42,4,s,e))
        tick();tick({},.7)
        assert(#heard==3 and lampAt(e)==2 and lampAt(other)==1,'old records crowded out a new shot')
        """)

    def test_guard_replica_binds_before_first_pose_shot_replay(self):
        self.scene(self.OBSERVER + """
        send('grav_cycle');fire(1);service.shot(pc,E(42,1,s,e))
        assert(#lamps==0 and not visible[42])
        local car=crewVehicle(42,'grav_cycle')
        car.pos={X=1200,Y=300,Z=0}
        -- Supply the replica's geometry as soon as the station binds it in this tick.
        local lookup=env.fleet.lookup
        env.fleet.lookup=function(pawn)
         local row,c=lookup(pawn)
         if pawn==car and row and row.hull then
          function row.hull.body:K2_GetComponentLocation() return car.pos end
          function row.hull.body:K2_GetComponentRotation() return {Pitch=0,Yaw=-90,Roll=0} end
         end
         return row,c
        end
        tick()
        local m=shown(42,0,2)
        assert(not model.at and lampAt(m)==2,'first shot did not use the new replica')
        local heard=voices['vehicle.grav_cycle.fire']
        assert(heard and #heard==1 and heard[1].root==car.RootComponent and close(heard[1].at,m))
        fire(1);service.shot(pc,E(42,1,s,e));tick({},.6)
        assert(lampAt(e)==1 and #lamps==3 and #heard==1,'duplicated effects after binding')
        visible[42]=nil;tick()
        send('grav_cycle');fire(1);service.shot(pc,E(42,1,s,e));tick()
        assert(model.at and #lamps==3 and #heard==1,'a retired shot came back with the pose')
        """)

    def test_guard_first_frame_at_the_shown_muzzle_for_every_seat_at_speed_and_ping(self):
        """Each role and seat at 300 ms ping, the host's start 30 m ahead of the vehicle as shown: the shot starts
        at the shown muzzle, is on the host's path once eased, lands at the host's end (past 400 m), and is heard
        at the muzzle with the seat's event."""
        self.scene("""
        ps.CompressedPing=75
        local aim={driver={yaw=45,pitch=0},gunner={yaw=-90,pitch=0}}
        local cases={{6,0,1,'vehicle.scout_flier.fire'},{6,0,2,'vehicle.scout_flier.fire'},
                     {7,0,1,'vehicle.grav_cycle.fire'},{7,0,2,'vehicle.grav_cycle.fire'},
                     {8,0,1,'vehicle.assault_tank.fire'},{8,1,1,'vehicle.assault_tank.gunner.fire'}}
        for i,c in ipairs(cases) do
         local id,seat,barrel,event=c[1],c[2],c[3],c[4]
         -- The Beowulf's turrets turned by the host's aim record (fresh for a second).
         service.spawned(pc,'aim|8|4500|0|-9000|0','t3vehicleposev1')
         local m=shown(id,seat,barrel,id==8 and aim or nil)
         local s={X=math.floor(m.X)+3000,Y=math.floor(m.Y),Z=math.floor(m.Z)}
         local v={X=17280,Y=0,Z=0}
         local first=#lamps
         local t0=now
         service.shot(pc,L(id,i,seat,barrel,s,v,10000,50))
         -- The first drawn frame: the muzzle light and the flight light at the shown muzzle.
         assert(#lamps==first+2,'lights '..#lamps-first)
         assert(close(lamps[first+1].at,m) and close(lamps[first+2].at,m),'case '..i..' not at the shown muzzle')
         local heard=voices[event] or {}
         local voice=heard[#heard]
         assert(voice and close(voice.at,m),'case '..i..' heard away from the muzzle')
         -- Eased onto the host's path: its start plus velocity for the shot's age (50 ms) and half the ping.
         tick({},1.8)
         local h=s.X+17280*(.05+.15+(now-t0))
         assert(math.abs(lamps[first+2].at.X-h)<1 and math.abs(lamps[first+2].at.Y-s.Y)<1,'case '..i..' off the path')
         -- The host ends it 2.5 s out (43 200 cm); it lands there.
         local e={X=s.X+43200,Y=s.Y,Z=s.Z}
         tick({},.3);service.shot(pc,E(id,i,s,e));tick({},.2)
         assert(lampAt(e)==1,'case '..i..' no impact at the end')
         tick({},.2)
        end
        """, audio=None)

    def test_cancelled_flight_stops_even_when_the_host_skips_its_end(self):
        # The fourth notification in a host update can be X. The end then has no slot.
        self.scene("""
        local s,v,e={X=100,Y=2000,Z=0},{X=12000,Y=0,Z=0},{X=6100,Y=2000,Z=0}
        service.shot(pc,L(7,1,0,1,s,v,10000,0))
        service.shot(pc,L(7,2,0,2,s,v,10000,0))
        tick({},.1)
        assert(not lamps[2].dead and not lamps[4].dead)
        service.shot(pc,'X|7|1')
        tick({},.05)
        assert(lamps[2].dead and not lamps[4].dead,'cancelled shot still in flight')
        service.shot(pc,E(7,1,s,e))
        service.shot(pc,E(7,2,s,e))
        tick({},.6)
        assert(lampAt(e)==1 and #lamps==5)
        """)

    def test_cancel_without_a_launch_is_not_a_legacy_hit(self):
        self.scene("""
        local s,e={X=100,Y=2000,Z=0},{X=6100,Y=2000,Z=0}
        service.shot(pc,'X|7|1')
        service.shot(pc,E(7,1,s,e))
        tick({},.4)
        assert(#lamps==0,'cancel replayed as a new shot')
        service.shot(pc,E(7,2,s,e))
        tick({},.4)
        assert(lampAt(e)==1 and #lamps==3)
        """)

    def test_repeated_end_cannot_redirect_an_accepted_impact(self):
        self.scene("""
        local s,v,e={X=100,Y=2000,Z=0},{X=12000,Y=0,Z=0},{X=6100,Y=2000,Z=0}
        local far={X=100000,Y=2000,Z=0}
        service.shot(pc,L(7,1,0,1,s,v,1000,0))
        service.shot(pc,E(7,1,s,e))
        service.shot(pc,E(7,1,s,far))
        tick({},.6)
        assert(lampAt(e)==1 and lampAt(far)==0,'repeat changed the impact')
        """)

    def test_guard_long_flights_and_out_of_order_ends_are_drawn(self):
        """Ends in any order, a repeated end once, an expired shot and one taken out for room without an impact."""
        self.scene("""
        local m=shown(7,0,1)
        local s={X=math.floor(m.X),Y=math.floor(m.Y),Z=math.floor(m.Z)}
        local v={X=17280,Y=0,Z=0}
        for n=1,4 do service.shot(pc,L(7,n,0,(n-1)%2+1,s,v,1000,0)) end
        local function at(k) return {X=s.X+math.floor(17280*k),Y=s.Y,Z=s.Z} end
        local e1,e2,e3,e4=at(.3),at(1),at(.5),at(.4)
        tick({},.35)
        service.shot(pc,E(7,3,s,e3));service.shot(pc,E(7,1,s,e1));service.shot(pc,E(7,2,s,e2))
        service.shot(pc,'X|7|4');service.shot(pc,E(7,4,s,e4))
        for i=1,10 do tick({},.05) end
        service.shot(pc,E(7,3,s,e3))
        for i=1,10 do tick({},.05) end
        assert(lampAt(e3)==1 and lampAt(e1)==1,'impacts of shots 3 and 1')
        assert(lampAt(e2)==0,'an expired shot has no impact')
        assert(lampAt(e4)==0,'a shot taken out for room has no impact')
        -- A Grav Cycle shot ending 600 m out (beyond the instant ray's reach) is drawn.
        service.shot(pc,L(7,5,0,1,s,{X=17280,Y=0,Z=0},10000,0))
        local far=at(3.5)
        tick({},3.3);service.shot(pc,E(7,5,s,far));tick({},.2)
        assert(lampAt(far)==1,'the long shot landed')
        """)

    DRAWN = """
        -- The Grav Cycle drawn 25 degrees nose down (the look's lean) while its boxes keep the hull's level attitude.
        local row=visible[7]
        local body=row.hull.body
        function body:K2_GetComponentRotation()
         local r=self.RelativeRotation or {Pitch=0,Yaw=-90,Roll=0}
         return {Pitch=r.Pitch,Yaw=r.Yaw,Roll=r.Roll}
        end
        body.RelativeRotation={Pitch=0,Yaw=-90,Roll=0}
        local drawn={Pitch=0,Yaw=-90,Roll=25}
        row.actor.RootComponent.RelativeRotation=drawn
        local level=shown(7,0,1)
        body.RelativeRotation=drawn
        local m=shown(7,0,1)
        body.RelativeRotation={Pitch=0,Yaw=-90,Roll=0}
        assert(not close(level,m,1),'the scene proves nothing')
        local s={X=math.floor(m.X)+3000,Y=math.floor(m.Y),Z=math.floor(m.Z)}
        service.shot(pc,L(7,1,0,1,s,{X=17280,Y=0,Z=0},10000,50))
        assert(#lamps==2 and close(lamps[1].at,m),'not from the drawn barrel')
        assert(body.RelativeRotation.Roll==0,'the boxes kept the drawn attitude')
    """

    def test_guard_a_shot_starts_at_the_drawn_barrel_and_the_boxes_keep_the_hull(self):
        """FIX(vehicle-nose-drawn) T3BackEndServer#1204: with the look's lean drawn on the model only, a shot still
        starts at the barrel as this player sees it; the hull's boxes are put back."""
        self.scene(self.DRAWN)

    def test_guard_a_rejected_rotation_is_not_used_for_the_shot_query(self):
        """T3FrontEndClient#869: leave the last valid hull pose alone while the local row awaits a recheck."""
        from lupa.lua54 import LuaError
        case = self.DRAWN.replace('local row=visible[7]', 'local row=visible[7];row.rotationMiss=1').replace(
            'close(lamps[1].at,m)', 'close(lamps[1].at,level)').replace('not from the drawn barrel', 'bad shot pose')
        self.scene(case)
        source = (RUNTIME / 'vehicle_client.lua').read_text('utf-8')
        with self.assertRaisesRegex(LuaError, 'bad shot pose'):
            self.scene(case, client=source.replace('not row.rotationMiss and valid(c)', 'valid(c)'))

    def test_undo_proof_the_drawn_barrel_guard_fails_without_it(self):
        from lupa.lua54 import LuaError
        source = (RUNTIME / 'vehicle_client.lua').read_text('utf-8')
        for old, new in (("  local _,start,_,b=drawn(row,row.role,", "  local _,start,_,b=ray(row.role,"),
                         ("  body:K2_SetRelativeRotation(was,false,{},true)\n  if not out[1]", "  if not out[1]")):
            with self.subTest(undo=old):
                self.assertEqual(source.count(old), 1)
                with self.assertRaisesRegex(LuaError, 'not from the drawn barrel|kept the drawn attitude'):
                    self.scene(self.DRAWN, client=source.replace(old, new))

    def test_guard_old_and_new_records_together(self):
        """An end record with no launch (an older host) starts at the shown barrel nearest its start; bad records do
        nothing."""
        self.scene("""
        local m=shown(8,1,1)
        local s={X=math.floor(m.X)+40,Y=math.floor(m.Y),Z=math.floor(m.Z)}
        for _,bad in ipairs({'L|8|1|2|1|0|0|0|0|0|0|0|0','L|8|1|0|9|0|0|0|0|0|0|0|0','L|8|1|0|1|0|0|0|0|0|0|60001|0',
            'L|8|1|0|1|0|0|0|0|0|0|0','X|8','L|08|1|0|1|0|0|0|0|0|0|0|0'}) do service.shot(pc,bad) end
        assert(#lamps==0)
        service.shot(pc,E(8,1,s,{X=s.X+2000,Y=s.Y,Z=s.Z}))
        assert(#lamps==2 and close(lamps[1].at,m),'not from the shown gunner barrel')
        assert(#voices['vehicle.assault_tank.gunner.fire']==1)
        """)

    def test_guard_a_launch_only_shot_goes_out_at_its_life_and_a_late_hit_still_lands(self):
        """The host sends no end record for a shot that ends in the open: its light is out at its life. A hit record
        that comes late, within 2 s, still draws the impact; after that the shot is forgotten."""
        self.scene("""
        ps.CompressedPing=0
        local m=shown(7,0,1)
        local s={X=math.floor(m.X),Y=math.floor(m.Y),Z=math.floor(m.Z)}
        local v={X=17280,Y=0,Z=0}
        local hitAt={X=s.X+math.floor(17280*.9),Y=s.Y,Z=s.Z}
        -- Shot 1: launch record only (life 1 s).
        local first=#lamps
        service.shot(pc,L(7,1,0,1,s,v,1000,0))
        local glow=lamps[first+2]
        tick({},.9);assert(not glow.dead,'out before its life')
        tick({},.15);assert(glow.dead,'still lit after its life')
        -- Shot 2: its hit record comes 0.5 s after its life.
        service.shot(pc,L(7,2,0,1,s,v,1000,0))
        tick({},1.5)
        service.shot(pc,E(7,2,s,hitAt));tick({},.05)
        assert(lampAt(hitAt)==1,'a late hit drew no impact')
        -- Shot 3: nothing for more than its life plus 2 s: forgotten, and a record after that draws nothing.
        service.shot(pc,L(7,3,0,1,s,v,1000,0))
        tick({},3.2)
        local before=#lamps
        service.shot(pc,E(7,3,s,hitAt));tick({},.2)
        assert(#lamps==before and lampAt(hitAt)==1,'a forgotten shot was drawn')
        """)

    def test_guard_a_falling_shell_is_drawn_on_the_hosts_fall(self):
        """FIX(vehicle-gun-falling-shell) T3BackEndServer#1449: a launch record with a 13th number, the fall (the
        Beowulf's shell, 234 cm/s2 at 1 cm a unit), is drawn falling as the host flies it, and its impact lands where
        the host ended it. A fall of 0 or past 100000 is no record."""
        self.scene("""
        ps.CompressedPing=0
        local m=shown(8,0,1)
        local s={X=math.floor(m.X),Y=math.floor(m.Y),Z=math.floor(m.Z)}
        local v={X=9000,Y=0,Z=0}
        for _,bad in ipairs({L(8,1,0,1,s,v,8000,0)..'|0',L(8,1,0,1,s,v,8000,0)..'|100001'}) do service.shot(pc,bad) end
        local first=#lamps
        assert(first==0,'a bad fall was drawn')
        service.shot(pc,L(8,1,0,1,s,v,8000,0)..'|234')
        local glow=lamps[first+2]
        assert(glow,'no flight light')
        for i=1,20 do tick({},.05) end
        assert(math.abs(glow.at.X-(s.X+9000))<2,'not a second on: '..glow.at.X)
        assert(math.abs(glow.at.Z-(s.Z-117))<2,'not falling: '..glow.at.Z..' from '..s.Z)
        local e={X=s.X+13500,Y=s.Y,Z=s.Z-263}
        tick({},.45);service.shot(pc,E(8,1,s,e));for i=1,4 do tick({},.05) end
        assert(lampAt(e,1)==1,'the falling shell did not land where the host ended it')
        """)

    def test_guard_a_limited_shell_is_drawn_on_tas_path(self):
        """FIX(vehicle-gun-falling-shell) T3BackEndServer#1449: a record with a fall of 2000 and a limit of 9200 (a level
        shot of 9000 reaches it after about 0.95 s) is drawn on TA's path: a run of 0.5 ms ticks that add the gravity
        and then cut the speed back to the limit; and it lands where the host ended it."""
        self.scene("""
        ps.CompressedPing=0
        local m=shown(8,0,1)
        local s={X=math.floor(m.X),Y=math.floor(m.Y),Z=math.floor(m.Z)}
        local run,p,v={},{X=s.X,Y=s.Y,Z=s.Z},{X=9000,Y=0,Z=0}
        for i=1,6000 do
         v.Z=v.Z-2000*.0005
         local n=math.sqrt(v.X^2+v.Y^2+v.Z^2)
         if n>9200 then v={X=v.X*9200/n,Y=v.Y*9200/n,Z=v.Z*9200/n} end
         p={X=p.X+v.X*.0005,Y=p.Y+v.Y*.0005,Z=p.Z+v.Z*.0005}
         run[i]=p
        end
        local function off(q)
         local best=math.huge
         for _,r in ipairs(run) do best=math.min(best,(r.X-q.X)^2+(r.Y-q.Y)^2+(r.Z-q.Z)^2) end
         return math.sqrt(best)
        end
        local first=#lamps
        service.shot(pc,L(8,1,0,1,s,{X=9000,Y=0,Z=0},8000,0)..'|2000|9200')
        local glow=lamps[first+2]
        assert(glow,'no flight light')
        for i=1,40 do tick({},.05) end
        assert(off(glow.at)<8,'not on TA path: '..off(glow.at))
        local now,plain=run[4000],{X=s.X+18000,Y=s.Y,Z=s.Z-4000}
        local function gap(a,b) return math.sqrt((a.X-b.X)^2+(a.Y-b.Y)^2+(a.Z-b.Z)^2) end
        assert(gap(glow.at,now)<20,'not where TA has it after 2 s: '..gap(glow.at,now))
        assert(gap(glow.at,plain)>250,'the limit made no difference: '..gap(glow.at,plain))
        local e=run[5000]
        e={X=math.floor(e.X),Y=math.floor(e.Y),Z=math.floor(e.Z)}
        tick({},.45);service.shot(pc,E(8,1,s,e));for i=1,6 do tick({},.05) end
        assert(lampAt(e,1)==1,'the limited shell did not land where the host ended it')
        """)

    def test_guard_the_widest_falling_record_is_read(self):
        """FIX(vehicle-gun-falling-shell) T3BackEndServer#1449: the widest record parse() allows (8-digit numbers,
        coordinates to 1,999,999, velocities to 999,999, life 60 s, age 10 s, fall 100,000, limit 999,999) is 100
        characters; both length gates admit it, and the old cap of 88 would not."""
        import re
        widest = '|'.join(map(str, ['L', 99999999, 99999999, 1, 8, -1999999, -1999999, -1999999, -999999, -999999,
                                    -999999, 60000, 10000, 100000, 999999]))
        self.assertEqual(len(widest), 100)

        gates = {'vehicle_shot.lua': (r"#text>(\d+) then return end", '#text>104 then', '#text>88 then'),
                 'vehicle_client.lua': (r"#text>0 and #text<=(\d+) then", '#text<=104 then', '#text<=88 then')}
        for name, (pattern, now, old) in gates.items():
            with self.subTest(gate=name):
                source = (RUNTIME / name).read_text('utf-8')
                self.assertEqual(len(re.findall(pattern, source)), 1)
                self.assertGreaterEqual(int(re.search(pattern, source).group(1)), len(widest))
                self.assertLess(int(re.search(pattern, source.replace(now, old)).group(1)), len(widest))

    def test_undo_proof_each_guard_fails_without_its_part(self):
        from lupa.lua54 import LuaError
        shot = (RUNTIME / 'vehicle_shot.lua').read_text('utf-8')
        client = (RUNTIME / 'vehicle_client.lua').read_text('utf-8')
        audio = (RUNTIME / 'vehicle_audio.lua').read_text('utf-8')
        undo = [
            ('test_guard_first_frame_at_the_shown_muzzle_for_every_seat_at_speed_and_ping', 'shot',
             '  shot.from=muzzleOf(shot) or s\n', '  shot.from=s\n'),
            ('test_guard_first_frame_at_the_shown_muzzle_for_every_seat_at_speed_and_ping', 'shot',
             '  return add(path(shot,t),shot.gap,w)\n', '  return add(shot.from,shot.v,math.max(0,t-shot.t0))\n'),
            ('test_guard_first_frame_at_the_shown_muzzle_for_every_seat_at_speed_and_ping', 'shot',
             "  sound('shot',shot.row,shot.from,shot.seat)\n", "  sound('shot',shot.row,shot.s,shot.seat)\n"),
            ('test_guard_first_frame_at_the_shown_muzzle_for_every_seat_at_speed_and_ping', 'client',
             'row.hull.body,barrel-1,1,turretShown[row.id] or aims[row.id])', 'row.hull.body,barrel-1,1,nil)'),
            ('test_guard_first_frame_at_the_shown_muzzle_for_every_seat_at_speed_and_ping', 'audio',
             "  if seat==1 and resolve('vehicle.'..row.role..'.gunner.fire') then", '  if false then'),
            ('test_guard_long_flights_and_out_of_order_ends_are_drawn', 'shot',
             '   shot.reach=math.min(shot.limit or math.huge,speed+shot.fall*shot.life)*shot.life+3\n',
             '   shot.reach=REACH\n'),
            ('test_guard_long_flights_and_out_of_order_ends_are_drawn', 'shot',
             '   if s then forget(s)\n', '   if s then return\n'),
            # The old rule back: an end record older than the newest one seen for its vehicle is dropped.
            ('test_guard_long_flights_and_out_of_order_ends_are_drawn', 'shot',
             '  local s=shots[key]\n',
             '  local s=shots[key]\n  newest=newest or {}\n'
             "  if s and kind=='end' and v[2]<(newest[v[1]] or 0) then return end\n"
             "  if kind=='end' then newest[v[1]]=math.max(newest[v[1]] or 0,v[2]) end\n"),
            ('test_guard_long_flights_and_out_of_order_ends_are_drawn', 'shot',
             '  local expired=len(sub(e,pathAt(shot,shot.life)))<=2+shot.life\n', '  local expired=false\n'),
            # vehicle-gun-falling-shell: a straight path; the 13-number record dropped.
            ('test_guard_a_falling_shell_is_drawn_on_the_hosts_fall', 'shot',
             '  if shot.fall>0 then return fallen(shot.s,shot.v,shot.fall,shot.limit,k) end\n', ''),
            ('test_guard_a_limited_shell_is_drawn_on_tas_path', 'shot',
             '  if L then tc=math.max(0,(v.Z+math.sqrt(math.max(0,L*L-h*h)))/g) end\n', ''),
            ('test_guard_a_limited_shell_is_drawn_on_tas_path', 'shot',
             'muzzle=muzzle,fall=v[13] or 0,limit=v[14]}', 'muzzle=muzzle,fall=v[13] or 0}'),
            ('test_guard_a_falling_shell_is_drawn_on_the_hosts_fall', 'shot',
             '   local v=integers(text,2,14) or integers(text,2,13) or integers(text,2,12)\n',
             '   local v=integers(text,2,12)\n'),
            ('test_guard_old_and_new_records_together', 'shot',
             '  one.from=best and best.at or start\n', '  one.from=start\n'),
            # The light left on past the life; forgotten at the life instead of 2 s later; never forgotten.
            ('test_guard_a_launch_only_shot_goes_out_at_its_life_and_a_late_hit_still_lands', 'shot',
             '    if s.glow then release(s.glow);s.glow=nil end\n    stopTrail(s)\n', '    s.dark=true\n'),
            ('test_guard_a_launch_only_shot_goes_out_at_its_life_and_a_late_hit_still_lands', 'shot',
             '   elseif not s.ended and s.life>0 and now-s.t0>s.life-s.a0+2 then\n',
             '   elseif not s.ended and s.life>0 and now-s.t0>s.life-s.a0 then\n'),
            ('test_guard_a_launch_only_shot_goes_out_at_its_life_and_a_late_hit_still_lands', 'shot',
             '   elseif not s.ended and s.life>0 and now-s.t0>s.life-s.a0+2 then\n    forget(s)\n', ''),
        ]
        sources = {'shot': shot, 'client': client, 'audio': audio}
        for name, part, old, new in undo:
            with self.subTest(guard=name, undo=old.strip()):
                self.assertEqual(sources[part].count(old), 1, old)
                changed = {part: sources[part].replace(old, new)}
                original = self.scene
                self.scene = lambda body, **kw: original(body, **changed)
                try:
                    with self.assertRaises(LuaError):
                        getattr(self, name)()
                finally:
                    self.scene = original
