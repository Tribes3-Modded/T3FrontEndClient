"""TA station art on the same client actors that received pack collision."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


RUNTIME = Path(__file__).parent / 'runtime-fixes'
FIXTURE = """
function object(name)
 local o={}
 function o:GetFullName() return name end
 function o:GetAddress() return self end
 return o
end
actor={bReplicates=false}
function actor:GetClass() return object('Class /Script/Engine.Actor') end
function actor:AddComponentByClass(cls,manual,t,defer)
 assert(manual and not defer)
 local c=object('component')
 function c:SetCollisionEnabled(v) self.collision=v end
 function c:GetCollisionEnabled() return self.collision end
 function c:SetAbsolute(x,y,z) self.absolute=x and y and z end
 function c:SetMobility(m) self.mobility=m end
 function c:K2_SetWorldTransform(x,sweep,hit,teleport) assert(not sweep and teleport);self.transform=x end
 if cls==box then
  originals[#originals+1]=c
  function c:SetBoxExtent(size) self.size=size end
  function c:SetCollisionObjectType(kind) self.kind=kind end
  function c:SetCollisionResponseToChannel() end
  return c
 end
 assert(cls==skeletal and not added)
 added=c
 c.materials={}
 function c:SetVisibility(v,children)
  assert(children==false)
  self.visible,self.everShown=v,self.everShown or v
 end
 -- As retail TRIBES 3: no SetForceRefPose (absent from TribesRivals.exe, #633), the reflected bForceRefpose
 -- flag (noFlag makes its write fail) and SetSkinnedAssetAndUpdate with a pose reset.
 if noFlag then
  setmetatable(c,{__newindex=function(t,k,v) if k=='bForceRefpose' then error('no_property') end rawset(t,k,v) end})
 end
 function c:SetSkinnedAssetAndUpdate(asset,reinit)
  assert(self.collision==0 and self.visible==false and self.VisibilityBasedAnimTickOption==0)
  self.mesh,self.reinit=asset,reinit
 end
 function c:GetNumBones() return 3 end
 function c:GetBoneName(i) return 'bone_'..i end
 function c:GetRefPoseTransform(i)
  return {Translation={X=15*i,Y=0,Z=-2*i},Rotation={X=0,Y=0,Z=0,W=1}}
 end
 function c:GetSocketTransform(name,space)
  assert(space==3 and self.VisibilityBasedAnimTickOption==0 and self.visible==false)
  local i=tonumber(name:match('bone_(%d+)'))
  local t=self:GetRefPoseTransform(i)
  if i==2 then
   if pose=='exploded' then t.Translation.X=410
   elseif pose=='tilted' then t.Rotation={X=0,Y=1,Z=0,W=0}
   elseif pose=='nan' then t.Translation.Z=0/0
   elseif pose=='unreadable' then error('no_pose') end
  end
  return t
 end
 function c:GetSkeletalMeshAsset() return self.mesh end
 function c:SetMaterial(slot,mat) self.materials[slot]=mat end
 function c:GetMaterial(slot) if not (badSlot==slot) then return self.materials[slot] end end
 function c:K2_DestroyComponent(owner) assert(owner==actor);self.dead=true end
 return c
end
box=object('Class /Script/Engine.BoxComponent')
skeletal=object('Class /Script/Engine.SkeletalMeshComponent')
function StaticFindObject(path) if path=='/Script/Engine.SkeletalMeshComponent' then return skeletal end end
logs,loaded={},{}
function load(path)
 if missing and path:find(missing,1,true) then return end
 local kind=path:find('/SK_',1,true) and 'SkeletalMesh' or 'MaterialInstanceConstant'
 local result=object(kind..' '..path)
 loaded[#loaded+1]=result
 return result
end
env={valid=function(o) return o and not o.dead end, shapes=shapes,
     report=function(line) logs[#logs+1]=line end,load=load,
     load_class=function(path) assert(path=='/Script/Engine.BoxComponent');return box end,
     spawn=function() originals={};return actor end}
function setup(role)
 local pad=role=='vehicle_pad'
 local root='/Game/Community/AssetPacks/TA/BASE/'..(pad and 'VehiclePad/' or 'VehicleStation/')
 spec={mesh=root..(pad and 'SK_STN_VehicleSpawner' or 'SK_STN_Vehicle'),scale=2,
       paints=pad and {root..'MI_Vehicle_Pad',root..'MI_Vehicle_Pad_Hex'}
                   or {root..'MI_Vehicle_Station',root..'MI_VehicleStation_Screen'}}
 data={pack='TA-BASE',source_scale=1,pivot={0,0,pad and 0 or -50},
       shapes={{kind='box',centre={0,0,0},rotation={0,0,0},half_extent={3,4,5}}}}
 env.rows={roles={[role]=data},cm_per_unit=2,vehicles={scenery={[role]=spec}}}
 local h=math.sqrt(.5)
 placement={role=role,id='test',team=1,source_transform={
   position_cm={100,200,300},rotation_xyzw={h,0,0,h},scale={1.25,1.25,1.25}}}
 local spawned,collision=shapes.place_actor(env,env.rows,placement)
 assert(spawned==actor and #collision==2)
end
function untouched()
 assert(not originals[1].dead and originals[1].collision==3 and originals[1].kind==0)
 assert(not originals[2].dead and originals[2].collision==1 and originals[2].kind==16)
end
"""


class VehicleSceneryTests(unittest.TestCase):
    def run_lua(self, code, role='vehicle_station'):
        vm = LuaRuntime()
        vm.globals().shapes = vm.execute((RUNTIME / 'asset_pack_shapes.lua').read_text('utf-8'))
        vm.globals().draw = vm.execute((RUNTIME / 'vehicle_scenery.lua').read_text('utf-8'))
        vm.execute(FIXTURE)
        vm.globals().setup(role)
        vm.execute(code)

    def test_station_and_pad_share_their_collision_frame(self):
        for role in ('vehicle_station', 'vehicle_pad'):
            with self.subTest(role=role):
                self.run_lua("""
                local c=assert(draw(env,actor,placement))
                assert(c==added and c.absolute and not c.visible and c.collision==0 and c.reinit and c.bForceRefpose)
                assert(c.SetForceRefPose==nil)
                assert(#loaded==3 and c.mesh==loaded[1] and c.materials[0]==loaded[2] and c.materials[1]==loaded[3])
                local t=c.transform
                local y=placement.role=='vehicle_pad' and 200 or 325
                assert(t.Translation.X==100 and math.abs(t.Translation.Y-y)<1e-8 and math.abs(t.Translation.Z-300)<1e-8)
                assert(math.abs(t.Rotation.X-math.sqrt(.5))<1e-8 and t.Rotation.W==t.Rotation.X)
                for _,axis in ipairs({'X','Y','Z'}) do
                 assert(t.Scale3D[axis]==2.5)
                 assert(t.Translation[axis]==originals[1].transform.Translation[axis])
                end
                untouched()
                assert(logs[#logs]=='VEHICLE_SCENERY|id=test|role='..placement.role)
                """, role)

    def run_ticks(self, code, role='vehicle_station'):
        template = (RUNTIME.parent / 'lua/client.lua').read_text('utf-8')
        start = template.index('local asset_pack_runtime=function(env)')
        runtime = template[start:template.index('local assetPacks=asset_pack_runtime(', start)]
        self.run_lua(runtime + """
        -- No replicated radars here (the #947 station radar pass looks for them).
        function FindAllOf() return {} end
        local world,gs=object('Game'),object('/Game/Maps/Community/Fixture')
        function gs:GetWorld() return world end
        local pc,fleet=object('Local')
        pc.PlayerState=object('Player')
        function pc:IsLocalPlayerController() return true end
        local row={world='Fixture',asset_pack_actors={placement},asset_pack_gameplay=env.rows,
                   asset_pack_models={[placement.role]={kind='skeletal',mesh=spec.mesh}}}
        env.descriptors={Fixture=row}
        env.load_asset,env.spawn_actor,env.shapes_path=load,env.spawn,'fixture/asset_pack_shapes.lua'
        function loadfile(path)
         if path==env.shapes_path then return function()return shapes end end
         if path=='fixture/vehicle_runtime.lua' then
          return function()return function(args) fleet=args;return {} end end
         end
         assert(path=='fixture/vehicle_scenery.lua')
         return function()return draw end
        end
        local runtime=asset_pack_runtime(env)
        assert(runtime.vehicles(gs))
        local function tick(n) for i=1,n do runtime.tick(gs,pc) end end
        """ + code + """
        for _,msg in ipairs(logs) do
         assert(not msg:find('RUNTIME_ERROR') and not msg:find('ASSET_PACK_MODEL|'),msg)
        end
        assert(fleet.world==world)
        if placement.role=='vehicle_pad' then assert(fleet.pads[placement.id]==actor) end
        untouched()
        """, role)

    def test_station_and_pad_wait_for_reference_pose(self):
        for role in ('vehicle_station', 'vehicle_pad'):
            with self.subTest(role=role):
                self.run_ticks("""
                pose='exploded'
                tick(6)
                assert(added.reinit and not added.everShown and not added.dead)
                assert(not fleet.padMeshes[placement.id])
                pose='ref'
                tick(4)
                assert(added.visible and #loaded==3 and added.collision==0)
                if placement.role=='vehicle_pad' then assert(fleet.padMeshes[placement.id]==added)
                else assert(not fleet.padMeshes[placement.id]) end
                assert(logs[#logs]:find('ASSET_PACK_MODEL_POSE|id=test|role='..placement.role..'|ok=1|bones=3',1,true))
                """, role)

    def test_fleet_station_follows_power_without_replacing_its_collision(self):
        self.run_ticks("""
        local art=row.asset_pack_models.vehicle_station
        art.mesh=spec.mesh..'.SK_STN_Vehicle'
        art.states={unpowered=spec.mesh..'_Off.SK_STN_Vehicle_Off'}
        function actor:GetWorld() return world end
        function actor:GetAddress() return self end
        local on=true
        local generator={r_TeamId=1,IsOnline=function() return on end,GetClass=function() return object('Fixture') end}
        gs.r_Generators={GetArrayNum=function() return 1 end,{Get=function() return generator end}}
        pose='ref'
        tick(1)
        function added:GetOwner() return actor end
        function added:GetWorld() return world end
        tick(3)
        assert(fleet.sceneryMeshes[placement.id]==added and added.visible)
        on=false;tick(2)
        assert(added.visible and added.mesh:GetFullName()=='SkeletalMesh '..art.states.unpowered,table.concat(logs,'|'))
        on=true;tick(2)
        assert(added.visible and added.mesh:GetFullName()=='SkeletalMesh '..art.mesh)
        assert(fleet.sceneryMeshes[placement.id]==added and added.collision==0)
        """)

    def test_bad_pose_removes_only_scenery(self):
        for pose in ('exploded', 'tilted', 'unreadable', 'nan'):
            with self.subTest(pose=pose):
                self.run_ticks(f"pose='{pose}'\n" + """
                tick(45)
                assert(added.dead and not added.everShown and not fleet.padMeshes[placement.id])
                assert(logs[#logs-1]:find('ASSET_PACK_MODEL_POSE|id=test|role=vehicle_pad|ok=0',1,true))
                """, 'vehicle_pad')

    def test_pose_flag_is_optional_but_readback_is_required(self):
        # Guard for asset-pack-skeletal-ref-pose (#633): a failed bForceRefpose write never removes the art.
        self.run_ticks("""
        noFlag=true
        pose='tilted'
        tick(4)
        assert(not added.everShown and not added.dead)
        pose='ref'
        tick(1)
        assert(added.visible)
        """)

    def test_world_change_discards_pending_art(self):
        self.run_ticks("""
        tick(2)
        local previous=added
        placement.id='next'
        world,added=object('Next'),nil
        tick(3)
        assert(not previous.everShown and added.visible and #loaded==6 and not fleet.pads.test)
        """, 'vehicle_pad')

    def test_failed_material_does_not_disable_runtime(self):
        self.run_ticks("""
        badSlot=1
        tick(3)
        assert(added.dead and not added.everShown)
        assert(logs[#logs-1]:find('VEHICLE_SCENERY_ERROR',1,true))
        """)

    def test_class_draw_scale_does_not_multiply_the_actor_pivot(self):
        self.run_lua("""
        data.source_scale=3;spec.scale=6
        local c=assert(draw(env,actor,placement))
        assert(c.transform.Scale3D.X==7.5 and math.abs(c.transform.Translation.Y-325)<1e-8)
        """)

    def test_refuse_missing_foreign_or_invalid_art_before_component_creation(self):
        for change in ("missing='SK_STN'", "missing='MI_VehicleStation_Screen'", "actor.bReplicates=true",
                       "spec.mesh='/Game/Community/AssetPacks/TA/BASE/VehiclePad/SK_STN_VehicleSpawner'",
                       "placement.source_transform.scale={1,2,1}"):
            with self.subTest(change=change):
                self.run_lua(change + """
                local c,why=draw(env,actor,placement)
                assert(not c and why and not added and logs[#logs]:match('^VEHICLE_SCENERY_ERROR|'))
                untouched()
                """)

    def test_material_failure_removes_only_the_visual(self):
        self.run_lua("""
        badSlot=1
        local c,why=draw(env,actor,placement)
        assert(not c and why:find('scenery_material') and added.dead and not added.visible)
        untouched()
        """)

    def test_base_only_never_loads_or_draws(self):
        self.run_lua("""
        env.rows.vehicles=nil
        assert(not draw(env,actor,placement) and not added and #loaded==0)
        untouched()
        """)
