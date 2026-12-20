"""Client station service receives authenticated visual shot notices for a live replica."""
import unittest

from lupa.lua54 import LuaRuntime

from asset_pack_contract import TA_VEHICLE_PACK
from test_vehicle_audio import RETAIL, SOUND
from test_vehicle_client import FIXTURE, MODULES, RUNTIME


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
    def scene(self, body, audio=RETAIL):
        lua = LuaRuntime()
        lua.globals().hash = TA_VEHICLE_PACK[1]
        lua.globals().modules = lua.table()
        for name in MODULES:
            lua.globals().modules[name] = lua.execute((RUNTIME / f'vehicle_{name}.lua').read_text('utf-8'))
        lua.execute(FIXTURE + SOUND + audio + SETUP + body + """
            service.stop()
            for _,event in ipairs(events) do
             assert(not event:find('UNAVAILABLE',1,true),event)
            end
            assert(#actions==0)
        """)

    def test_only_local_crew_projects_own_next_barrel_and_clears_guide_on_menu(self):
        lua = LuaRuntime()
        lua.globals().hash = TA_VEHICLE_PACK[1]
        lua.globals().modules = lua.table()
        for name in MODULES:
            lua.globals().modules[name] = lua.execute((RUNTIME / f'vehicle_{name}.lua').read_text('utf-8'))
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
        assert(mark.parent and mark.text=='+' and math.abs(mark.at.X-(640-75.5*1.92)/1.25)<.01)
        assert(mark.at.Y==192)
        service.shot(pc,'6|1|100|-145|20|40100|-145|20')
        tick();assert(math.abs(mark.at.X-(640+75*1.92)/1.25)<.01)
        pc.bShowMouseCursor=true;tick();assert(not mark.parent)
        pc.bShowMouseCursor=false;tick();assert(mark.parent)
        pc.off=true;tick();assert(not mark.parent)
        pc.off=false;tick();assert(mark.parent)
        service.stop();assert(not mark.parent and not label.parent)
        """)

    def test_observer_hears_one_resident_shot_and_tracks_flight_then_hit(self):
        self.scene("""
        receipt();receipt()
        assert(#lamps==1 and #trails==1 and lamps[1].at.X==100)
        assert(#voices.AUD_WEP_Light_Spinfusor_Fire==1)
        tick({},.045)
        assert(math.abs(lamps[1].at.X-1100)<.01 and trails[1].at.X==lamps[1].at.X)
        tick({},.05);assert(lamps[1].at.X==2100 and lamps[1].n>500)
        tick({},.12);assert(lamps[1].dead and trails[1].off)
        receipt();assert(#lamps==1)
        """)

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
            assert(#lamps==1)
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
        assert(#trails==0 and #lamps==1 and #voices['vehicle.scout_flier.fire']==1)
        tick({},-.1);assert(lamps[1].dead)
        receipt();assert(#lamps==2)
        service.stop();assert(lamps[2].dead and voices['vehicle.scout_flier.fire'][1].stopped)
        """, audio='')

    def test_no_light_on_replicating_pad_or_looped_sound(self):
        self.scene("""
        pad.bReplicates=true;looping=true
        receipt();assert(#lamps==0 and #trails==0 and not next(voices))
        """)
