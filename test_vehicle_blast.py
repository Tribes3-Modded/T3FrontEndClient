"""Run the real wreck dispatch, debris and blast with local UE 5.3 stand-ins."""
import unittest

import test_vehicle_client as client
from test_vehicle_debris import SETUP


EFFECT = r"""
local base,add=StaticFindObject,owner.AddComponentByClass
local cls,mat,importer=object(),object(),object()
local path='/Script/ProceduralMeshComponent.ProceduralMeshComponent'
local name='/Engine/EngineMaterials/Widget3DPassThrough_Translucent.Widget3DPassThrough_Translucent'
cls.name,mat.name='Class '..path,'MaterialInstanceConstant '..name
function StaticFindObject(key)
 if key==path then if not absent then return cls end;return end
 if key==name then return mat end
 if key=='/Script/Engine.Default__KismetRenderingLibrary' then return importer end
 return base(key)
end
bursts,imports,removed,updates={},0,0,0
function importer:ImportFileAsTexture2D(ctx,file)
 assert(ctx==pc and (file=='fixture/vehicle_blast.png' or file=='fixture/vehicle_plume.png'))
 imports=imports+1
 if failedTexture then return end
 local tex=object()
 tex.name='Texture2D /Engine/Transient.Image'..imports
 tex.file=file
 return tex
end
eye={X=-4200,Y=-4210,Z=240}
pc.PlayerCameraManager=object()
function pc.PlayerCameraManager:GetCameraLocation() return eye end
local function array(n) return {GetArrayNum=function() return n end} end
function owner:AddComponentByClass(kind,manual,tr,defer)
 if kind~=cls then return add(self,kind,manual,tr,defer) end
 assert(manual and not defer and self.bReplicates==false)
 local c=object()
 bursts[#bursts+1]=c
 c.name='ProceduralMeshComponent /Engine/Transient.Blast'..#bursts
 c.ProcMeshSections,c.materials,c.bReplicates,c.pos={},{},false,tr.Translation
 function c:GetOwner()return self.foreign or owner end
 function c:K2_DestroyComponent(a)
  assert(not self.dead and self:GetOwner()==a and a==owner and not self.shown)
  self.dead=true;removed=removed+1
 end
 function c:SetVisibility(on,children)
  assert(not children)
  if on then assert(self.collision==0 and #self.ProcMeshSections==5) end
  self.shown=on
 end
 function c:SetCollisionEnabled(n)assert(n==0);self.collision=n end
 function c:GetCollisionEnabled()return self.collision end
 function c:SetCastShadow(b)assert(b==false)end
 function c:SetReceivesDecals(b)assert(b==false)end
 function c:SetAbsolute(x,y,z)assert(x and y and z)end
 function c:SetMobility(m)assert(m==2)end
 function c:K2_SetWorldTransform(t,sweep,_,teleport)assert(not sweep and teleport and t.Translation==self.pos)end
 function c:CreateMeshSection_LinearColor(i,v,index,n,uv,u1,u2,u3,color,tangent,collision,srgb)
  assert(not self.shown and self.collision==0 and collision==false and srgb==false and #uv==#v)
  for _,k in ipairs(index) do assert(k>=0 and k<#v) end
  local vertices=array(short and 0 or #v)
  vertices[1]={UV0=badUV and {X=0,Y=0} or uv[1]}
  self.ProcMeshSections[i+1]={v=v,uv=uv,shown=true,bEnableCollision=false,
   ProcVertexBuffer=vertices,ProcIndexBuffer=array(#index)}
 end
 function c:UpdateMeshSection_LinearColor(i,v,n,uv,u1,u2,u3,color,tangent,srgb)
  local s=self.ProcMeshSections[i+1]
  assert(not self.dead and s.shown and s.v==v and s.uv==uv and #v==s.ProcVertexBuffer:GetArrayNum())
  assert(srgb==false and self:GetCollisionEnabled()==0)
  if broken then error('update') end
  updates=updates+1
 end
 function c:SetMeshSectionVisible(i,b)assert(b==false);self.ProcMeshSections[i+1].shown=b end
 function c:GetMaterial(i)return self.materials[i+1] end
 function c:CreateDynamicMaterialInstance(i,parent,key)
  assert(parent==mat and key=='None')
  local m=object()
  self.materials[i+1]=m
  function m:SetTextureParameterValue(k,v)assert(k=='SlateUI');self.tex=v end
  function m:K2_GetTextureParameterValue(k)assert(k=='SlateUI');return self.tex end
  function m:SetScalarParameterValue(k,v)assert(k=='OpacityFromTexture' and v==1) end
  function m:SetVectorParameterValue(k,v)
   if k=='BackColor' then assert(v.A==0);return end
   assert(k=='TintColorAndOpacity' and v.A>=0 and v.A<=1)
   self.color=v
  end
  return m
 end
 return c
end
function observe(id)
 env.fleet.observer=function()
  return {observer=function()end,release=function()end}
 end
 service.spawned(pc,id..'|assault_tank|2|1200|-140|700|0|20|0','t3vehicleposev1')
end
function confirm(id)
 service.wreck(pc,tostring(id));service.wreck(pc,tostring(id))
end
function healthy()
 for _,line in ipairs(events) do assert(not line:find('VEHICLE_BLAST_'),line) end
end
"""

class VehicleBlastTests(unittest.TestCase):
    def boot(self, role='grav_cycle', extra=''):
        case = client.VehicleClientTests()
        self.addCleanup(case.doCleanups)
        self.addCleanup(lambda: self.assertEqual(case.actions(), []))
        run = case.start(f"version='local';role='{role}'\n" + SETUP + EFFECT + extra)
        run('tick()')
        return run

    def test_one_sequence_per_confirmed_wreck_for_both_delivery_orders(self):
        for role in ('grav_cycle', 'scout_flier', 'assault_tank'):
            for first in (True, False):
                with self.subTest(role=role, notice_first=first):
                    run = self.boot(role)
                    run('death();vanish()' if first else 'vanish();tick(nil,.1);death()')
                    run("""
                      tick(nil,.03);healthy()
                      local b=bursts[1]
                      assert(#bursts==1 and b.shown and b.pos.X==5100 and b.pos.Z==60 and imports==2)
                      assert(b.materials[4].tex.file=='fixture/vehicle_blast.png')
                      assert(b.materials[1].tex.file=='fixture/vehicle_plume.png')
                      local smoke,skirt,arc,fire,glow=table.unpack(b.ProcMeshSections)
                      assert(glow.shown and fire.uv[1].X<.01)
                      tick(nil,.295)
                      local function radius() return skirt.v[1].X/1.3 end
                      assert(math.abs(radius()-4900*(1-.75^2))<.01)
                      assert(fire.uv[1].Y>.12)
                      tick(nil,.295);death()
                      assert(math.abs(radius()-3675)<.01 and not glow.shown)
                      tick(nil,.45);assert(radius()>4800 and skirt.shown and lamp.dead)
                      tick(nil,.17);assert(not skirt.shown and not arc.shown and fire.shown)
                      tick(nil,5.2);assert(not fire.shown and smoke.shown and b.shown)
                      tick(nil,2.6);assert(b.materials[1].color.A>0 and b.materials[1].color.A<.74)
                      tick(nil,1.4);death();tick();healthy()
                      assert(b.dead and not b.shown and #bursts==1 and removed==1)
                    """)

    def test_replica_and_observer_share_a_single_dispatch_for_remote_and_spectator(self):
        for player in (True, False):
            with self.subTest(player=player):
                run = self.boot(extra='env.player=true;ps.bOnlySpectator=false' if player else '')
                run("""
                   observe(37);observe(44)
                   confirm(37);confirm(44);tick(nil,.04);healthy()
                   assert(#bursts==2 and imports==2)
                   local seen={}
                   for _,c in ipairs(bursts) do seen[c.pos.X]=c.pos.Z end
                   assert(seen[5100]==60 and seen[1200]==700)
                   observe(44);confirm(44);tick();assert(#bursts==2)
                   service.stop();assert(removed==2)
                """)

    def test_no_guess_for_exit_stale_missing_foreign_or_invalid_data(self):
        self.boot()("""
            service.wreck(object(),'37');service.wreck(pc,'037');service.wreck(pc,'37|bad')
            pc.remote=true;death();pc.remote=false
            tick();assert(not lamp and #bursts==0)
            observe(85);vanish();tick(nil,1.6);confirm(85);death();confirm(92)
            tick();assert(#bursts==0 and imports==0);healthy()
        """)

    def test_replay_after_dispatch_window_and_many_simultaneous_wrecks(self):
        self.boot()("""
            for i=100,171 do
             observe(i);confirm(i);tick(nil,.032)
             assert(#bursts-removed<=8)
            end
            assert(#bursts==72 and removed==64 and imports==2)
            observe(100);confirm(100);tick(nil,.04)
            assert(#bursts==72)
            tick(nil,11);assert(removed==72);healthy()
        """)

    def test_updates_are_bounded_and_stop_after_expiry(self):
        self.boot()("""
            death();vanish()
            for i=1,1300 do tick(nil,.01) end
            healthy()
            assert(#bursts==1 and removed==1 and imports==2)
            assert(updates>250 and updates<520,updates)
            local sum=0
            for _,s in ipairs(bursts[1].ProcMeshSections) do sum=sum+#s.v end
            assert(sum<=208)
            local n=updates
            for i=1,100 do tick(nil,.016) end
            assert(n==updates and removed==1)
        """)

    def test_early_stop_rewind_and_match_end_dispose_of_the_mesh_once(self):
        for stop in ('service.stop();service.stop()', 'now=0;tick(nil,.01)', 'ended=true;tick()'):
            with self.subTest(stop=stop):
                run = self.boot()
                run('death();vanish();tick(nil,.04);' + stop + ';healthy();assert(removed==1)')

    def test_debris_failure_does_not_shorten_the_blast(self):
        self.boot()("""
            bad=true;death();vanish()
            for i=1,15 do tick(nil,.08) end
            assert(cleared==2 and bursts[1].shown and removed==0)
            service.stop();assert(removed==1);healthy()
        """)

    def test_missing_optional_module_or_art_leaves_debris_working(self):
        for fault in ('modules.blast=nil', 'absent=true', 'failedTexture=true', 'short=true', 'badUV=true', 'broken=true'):
            with self.subTest(fault=fault):
                self.boot(extra=fault)("""
                    death();vanish()
                    for i=1,5 do tick(nil,.04) end
                    assert(lamp and pose.visible and removed==#bursts)
                    tick(nil,.7);assert(cleared==2)
                """)

    def test_never_modify_a_foreign_or_recycled_component(self):
        for replace in ("b.foreign=object()", "b.name='Texture2D /Engine/Transient.Reused'"):
            with self.subTest(replace=replace):
                self.boot()("death();tick();local b=bursts[1];" + replace +
                            ";tick();service.stop();assert(not b.dead and removed==0 and updates==0)")

    def test_missing_shell_assets_still_allow_the_cached_position(self):
        self.boot(extra="function root:GetSkeletalMeshAsset() return nil end")(
            "vanish();death();tick();healthy();assert(#bursts==1 and not lamp and not pose)")

    def test_no_components_on_a_remote_pad(self):
        self.boot()("owner.bReplicates=true;death();tick();assert(#bursts==0 and imports==0);healthy()")


if __name__ == '__main__':
    unittest.main()
