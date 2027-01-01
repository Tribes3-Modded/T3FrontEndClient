"""#674 converted effects through the real runtime and a synthetic local component owner."""
import unittest
from unittest.mock import patch

from lupa.lua54 import LuaRuntime

import asset_pack_contract as contract
import asset_packs
import test_vehicle_client as client
import test_vehicle_audio as audio
import test_vehicle_shot as shots
from test_vehicle_client import FIXTURE, MODULES, RUNTIME


ROOT = '/Game/Community/AssetPacks/TA/VEH'


def effect(name, *, loop=False, strip=None):
    row = dict(one_shot=not loop, units_per_metre=52, start_parameter='Effect start')
    if not loop:
        row.update(duration_s=.4)
    layer = dict(mesh=f'{ROOT}/Effects/SM_{name}.SM_{name}', material=f'{ROOT}/Effects/M_{name}.M_{name}')
    if strip:
        layer['strip'] = dict(kind=strip, rate=20 if strip == 'ribbon' else 0, lifetime_s=.35)
    return dict(row, layers=[layer])


def model():
    effects = dict(flash=effect('flash'), cloud=effect('cloud'), flight=effect('flight', loop=True),
                   ribbon=effect('ribbon', loop=True, strip='ribbon'), beam=effect('beam', strip='beam'))
    decal = dict(material=ROOT + '/Decals/M_Mark.M_Mark', size=[15, 30, 30], seconds=4)
    driver = dict(muzzle='flash', flight='flight', tracer='ribbon', explosion='cloud', decal=decal,
                  offset=[-10, 0, 0], scale=[3, 6, 6], sockets=['Left', 'Right'], gun_sockets=['Left', 'Right'], refire_s=.1,
                  sounds=dict(fire='Sound.A', flight='Sound.B', reload='Sound.C'), damage=999)
    gunner = dict(tracer='beam', impact='cloud')
    # As the Map Tool writes them: the gun sockets are rows on bones, not sockets in the cooked mesh (#1016).
    sockets = [dict(name='Left', bone='GunL', location=[0.0, 0.0, 0.0], rotation=[0.0, 0.0, 0.0]),
               dict(name='Right', bone='GunR', location=[-10.0, 0.0, 0.0], rotation=[0.0, 0.0, 0.0])]
    return dict(weapons={'driver': driver, 'gunner:1': gunner}, effects=effects, sockets=sockets)


FAKE = """
function init()
 local a=visible[6].actor
 local root=a.RootComponent
 function root:GetOwner()return a end
 function root:IsVisible()return true end
 -- As the cooked mesh: bones, no sockets (#1016). Only the right gun's bone is on this fake.
 function root:GetBoneIndex(k)return k=='GunR' and 2 or -1 end
 gunX=200
 function root:GetSocketTransform(k,space)
  assert(k=='GunR' and space==0)
  return {Translation={X=gunX,Y=15,Z=2},Scale3D={X=2,Y=2,Z=2},Rotation={X=0,Y=0,Z=1,W=0}}
 end
 local old,mesh,mark=StaticFindObject,object(),object()
 function StaticFindObject(path)
  if path=='/Script/Engine.StaticMeshComponent' then return mesh end
  if path=='/Script/Engine.DecalComponent' then return mark end
  if path:match('/AssetPacks/') then
   local asset=object()
   asset.name=(path:match('/SM_') and 'StaticMesh ' or 'Material ')..path
   return asset
  end
  return old(path)
 end
 local add=pad.AddComponentByClass
 -- art: what is drawn, in order (a decal when made, a mesh layer when first placed in the world). made: every
 -- component, so the effect player's hidden asset holders (effect-assets-held, #1158) are checked too.
 art,made={},{}
 function pad:AddComponentByClass(cls,manual,t,defer)
  if cls~=mark and cls~=mesh then return add(self,cls,manual,t,defer) end
  assert(manual and not defer)
  local c=object()
  made[#made+1]=c
  if cls==mark then c.placed=true;art[#art+1]=c end
  function c:GetOwner()return self.owner or pad end
  function c:SetMobility(v) assert(v==2) end
  function c:K2_SetWorldLocationAndRotation(pos,q)self.at=pos;self.q=q end
  function c:SetDecalMaterial(m)self.material=m.name end
  function c:SetFadeOut(delay,duration,destroy)assert(delay==0 and not destroy);self.fade=duration end
  function c:SetVisibility(v)self.visible=v end
  function c:SetCollisionEnabled(v)assert(v==0)end
  function c:SetGenerateOverlapEvents(v)assert(not v)end
  function c:SetCastShadow(v)assert(not v)end
  function c:SetBoundsScale(v)self.bounds=v end
  function c:SetStaticMesh(m)self.mesh=m.name;return true end
  function c:K2_SetWorldLocation(p)
   if not self.placed then self.placed=true;art[#art+1]=self end
   self.at=p
  end
  function c:SetMaterial(i,m)self.slots=self.slots or {};self.slots[i]=m.name end
  function c:K2_DestroyComponent(owner)assert(self:GetOwner()==owner and not self.dead);self.dead=true end
  function c:CreateDynamicMaterialInstance()
   local m=object();self.mid=m
   function m:SetScalarParameterValue(k,v)self[k]=v end
   function m:SetVectorParameterValue(k,v)self[k]=v end
   return m
  end
  return c
 end
end
init()
launch='L|6|1|0|2|100|0|0|1000|0|0|4000|0'
"""


class WeaponLayers(unittest.TestCase):
    def test_only_exact_installed_weapons_project(self):
        # FIX(vehicle-weapon-layers) guard
        doc = dict(version='v', asset_root=ROOT, roles=dict(scout_flier=dict(model=model())))
        row = dict(pack='TA-VEH')
        gameplay = dict(vehicles={'enabled': True}, roles=dict(scout_flier=row), retail={})
        announcement = dict(style='original', packs=[dict(id='TA-VEH', version='v', sha256='a')])
        with (patch.object(contract, 'validated_announcement', return_value=announcement),
              patch.object(contract, 'requested', return_value=([], 52)),
              patch.object(contract, 'resolve', return_value=('TA-VEH',)),
              patch.object(contract, 'load_pack', return_value=doc),
              patch.object(contract, 'runtime_rows', return_value=gameplay),
              patch.object(asset_packs, 'cached', return_value=b'fixture')):
            for version in (None, 'old', 'v'):
                asset_packs.match_rows(announcement, '', '', staged={'TA-VEH': version}, emit=lambda *_: None)
                self.assertEqual('weapons' in row, version == 'v')
        self.assertEqual(row['weapons']['gunner']['tracer']['strips'][0]['kind'], 'beam')
        self.assertEqual(row['weapons']['driver']['sounds']['flight'], 'Sound.B')
        self.assertNotIn('damage', row['weapons']['driver'])
        contract.lua_value(row)

    def test_bad_optional_art_is_not_loaded(self):
        data = model()
        source = data['weapons']['driver']
        source.update(gun_sockets=['../wrong'], sounds={'fire': 'bad/name'}, decal=dict(source['decal'], seconds=True))
        data['effects']['ribbon']['layers'][0]['strip']['rate'] = float('nan')
        data['effects']['flight']['layers'][0]['mesh'] = ROOT + '/Effects/SM_X.SM_Z'
        data['effects']['cloud'] = effect('other', loop=True)
        self.assertEqual(set(asset_packs._weapon_art(data, ROOT)), {'gunner'})

        data = model()
        data['effects']['flash'] = effect('flash', loop=True)
        flash = asset_packs._weapon_art(data, ROOT)['driver']['muzzle']
        self.assertEqual((flash['one_shot'], flash['duration_s']), (True, .1))
        self.assertFalse(data['effects']['flash']['one_shot'])
        for interval in (None, True, 0, -1, float('nan'), 31):
            data['weapons']['driver']['refire_s'] = interval
            self.assertNotIn('muzzle', asset_packs._weapon_art(data, ROOT)['driver'])

    def scene(self, body):
        lua = LuaRuntime()
        lua.globals().hash = contract.TA_VEHICLE_PACK[1]
        lua.globals().modules = lua.table()
        for name in (*MODULES, 'anim'):
            lua.globals().modules[name] = lua.execute((RUNTIME / f'vehicle_{name}.lua').read_text('utf-8'))
        lua.globals().shape = lua.execute((RUNTIME / 'asset_pack_shapes.lua').read_text('utf-8'))
        art = contract.lua_value(asset_packs._weapon_art(model(), ROOT))
        lua.execute(FIXTURE + audio.SOUND + audio.RETAIL + """
            heard={}
            modules.audio=function()
             return setmetatable({},{__index=function(_,k)
              return function(row,p,seat,weapon,key,time)
               if k=='shot' or k=='impact' or k=='flight' or k=='endFlight' or k=='reload' then
                assert(weapon and (key=='6|1' or key=='6|2'))
                heard[k]=(heard[k] or 0)+1
               end
              end
             end})
            end
            env.shapes.rotate=shape.rotate
            env.rows.roles={scout_flier={source_scale=1,weapons=""" + art + """}}
        """ + shots.SETUP + FAKE)
        lua.execute(body)
        lua.execute("""
            service.stop()
            for _,e in ipairs(events) do assert(not e:find('UNAVAILABLE',1,true),e) end
            assert(#actions==0)
            for _,c in ipairs(art) do assert(c.dead or c.owner,'leaked component') end
            -- A component never placed is a holder: hidden the whole time, and gone once the service stops.
            for _,c in ipairs(made) do
             if not c.placed then assert(c.visible==false and c.mesh and not c.mid and c.dead,'holder left or shown') end
            end
        """)

    def test_muzzle_tracks_socket_and_ribbon_stays_in_world(self):
        self.scene("""
            receipt(launch);receipt(launch)
            assert(#art==2 and #trails==0 and heard.shot==1 and heard.flight==1)
            local flash,bolt=art[1],art[2]
            assert(flash.mesh:match('flash') and math.abs(flash.at.X-220)<.001)
            assert(flash.mid['Effect axis scale']==nil and flash.mid['Effect rotation'].B==1)
            assert(bolt.mesh:match('flight') and bolt.at.X==100)
            gunX=500;tick({},.06)
            assert(math.abs(flash.at.X-520)<.001 and bolt.at.X>100)
            local strip=art[3]
            assert(strip.mesh:match('ribbon') and strip.at.X==100)
            assert(strip.mid['Effect segment'].R==bolt.at.X-100 and strip.bounds>1)
            tick({},.06)
            assert(strip.at.X==100 and art[4].mid['Effect distance']==strip.mid['Effect segment'].R)
            receipt('X|6|1');receipt();tick()
            assert(heard.endFlight==1 and not heard.impact and #art==4)
            for _,c in ipairs(art) do assert(c.dead) end
        """)

    def unplaceable(self, setup, reason):
        self.scene(setup + """
            receipt('L|6|1|0|1|100|0|0|1000|0|0|4000|0');receipt('L|6|2|0|1|100|0|0|1000|0|0|4000|0')
            local said=0
            for i=#events,1,-1 do
             if events[i]:find('VEHICLE_MUZZLE_UNAVAILABLE',1,true) then
              assert(events[i]:find('|reason=""" + reason + """|mesh=SkeletalMesh /Game/Retail/SK_Bike.SK_Bike',1,true),
                     events[i])
              said=said+1
              table.remove(events,i)
             end
            end
            assert(said==1,said)
            for _,c in ipairs(art) do assert(not c.mesh:match('flash')) end
        """)

    def test_unplaceable_flash_says_why_once_per_role(self):
        # FIX(pack-socket-place) guard: the left gun's bone is not on this mesh. Its shots still fly, without a
        # flash, and the reason is logged once for the role, not once per shot, with the mesh it looked on.
        self.unplaceable("""
            local root=visible[6].actor.RootComponent
            function root:GetSkeletalMeshAsset()
             return {GetFullName=function() return 'SkeletalMesh /Game/Retail/SK_Bike.SK_Bike' end}
            end
        """, 'bone=GunL')

    def test_a_mesh_place_cannot_read_is_reported(self):
        # FIX(pack-socket-place) guard (review of #1016): a mesh without bone lookups throws in place(); that is
        # logged as place_error, not swallowed.
        self.unplaceable("""
            local root=visible[6].actor.RootComponent
            root.GetBoneIndex=nil
            function root:GetSkeletalMeshAsset()
             return {GetFullName=function() return 'SkeletalMesh /Game/Retail/SK_Bike.SK_Bike' end}
            end
        """, 'place_error')

    def test_gunner_beam_then_single_hit(self):
        self.scene("""
            receipt('L|6|1|1|1|100|0|0|0|0|0|0|0')
            assert(#art==0)
            receipt();receipt()
            assert(#art==1 and #trails==0 and art[1].mid['Effect segment'].R==2000)
            tick({},.10)
            assert(art[1].dead and #art==2 and art[2].mesh:match('cloud') and art[2].at.X==2100)
            receipt();tick();assert(#art==2 and heard.impact==1 and heard.endFlight==1)
        """)

    def test_hit_only_decal_lifetime_and_foreign_owner(self):
        for change in ('', 'mark.owner=object()'):
            with self.subTest(change=change):
                self.scene("""
                    receipt(launch);receipt();tick({},2.1)
                    local mark=art[4]
                    assert(art[2].dead and art[3].mesh:match('cloud') and mark.material:match('Mark'))
                    assert(mark.at.X==2100 and mark.q.Yaw==0 and mark.DecalSize.Y==30 and mark.fade==4)
                    receipt();tick();assert(#art==4 and heard.impact==1 and not mark.dead)
                """ + change + """
                    tick({},4);assert(art[3].dead and (mark.dead or mark.owner))
                """)

    def test_reload_requires_bound_pilot_and_new_reload(self):
        fixture = client.VehicleClientTests()
        self.addCleanup(fixture.doCleanups)
        run = fixture.start(client.WEAPON_FIXTURE + """
            env.rows.roles={scout_flier={source_scale=1,weapons={driver={sounds={reload='S'}}}}}
            plays=0
            modules.audio=function()
             return setmetatable({reload=function(row,p,seat,w)
              assert(row.id==42 and p.X==100 and seat==0 and w.sounds.reload=='S')
              plays=plays+1
             end},{__index=function() return function()end end})
            end
        """)
        run("""
            mount(42,'scout_flier');tick()
            service.stationReply(object(),'ammo|42|0|9|40')
            service.stationReply(pc,'ammo|41|0|9|40')
            service.stationReply(pc,'ammo|42|0|9|700')
            assert(plays==0)
            service.stationReply(pc,'ammo|42|0|9|40')
            service.stationReply(pc,'ammo|42|0|9|39')
            assert(plays==1)
            service.stationReply(pc,'ammo|42|9|9|0')
            service.stationReply(pc,'ammo|42|0|9|40')
            assert(plays==2)
        """)

    def test_open_expiry_and_rewind_do_not_invent_hits(self):
        self.scene("""
            receipt(launch);tick({},.1);tick({},4)
            assert(heard.endFlight==1 and not heard.impact and #art==3 and art[2].dead)
            tick({},.2);assert(heard.endFlight==1)
        """)
        self.scene("""
            receipt(launch);tick({},.06);tick({},-.15)
            assert(not heard.impact and heard.endFlight==1)
            for _,c in ipairs(art) do assert(c.dead) end
        """)
