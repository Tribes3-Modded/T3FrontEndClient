"""TA station and pad animation player (#638, T3BackEndServer#889). Fake components, real vehicle_anim.lua."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


MODULE = Path(__file__).resolve().parent / 'runtime-fixes/vehicle_anim.lua'
FIXTURE = r"""
function object(name)
 local o={name=name}
 function o:GetAddress() return self end
 function o:GetFullName() return self.name end
 return o
end
function FName(key) return key end
events={}
local folder='/Game/Community/AssetPacks/TA/BASE/'
local function seq(name,length) return {name=name,asset=folder..name:gsub('_.*',''):gsub('^(%a+)','%1')..'/A_'..name,length=length,rate=1.0} end
-- Each sequence's fake pose: bone positions (source units) the component reports while it plays.
poses={}
assets={}
local function anim(path,first,last)
 local full=path..'.'..path:match('([^/]+)$')
 assets[full]=object('AnimSequence '..full)
 assets[full].first,assets[full].last=first,last
 return path
end
local closed={{0,0,0},{0,0,40}}
local open={{0,0,0},{0,0,90}}
station={bones={'Root','Arm'},rest='IdleClosed',rest_pose=closed,
 sequences={{name='Collapse',asset=anim(folder..'VehicleStation/A_STN_Vehicle_Collapse',open,closed),length=0.7,rate=1.0},
            {name='Deploy',asset=anim(folder..'VehicleStation/A_STN_Vehicle_Deploy',closed,open),length=0.9333,rate=1.0},
            {name='IdleClosed',asset=anim(folder..'VehicleStation/A_STN_Vehicle_IdleClosed',closed,closed),length=0.0333,rate=1.0}},
 triggers={{event='use_enter',play='Deploy'},{event='use_leave',play='Collapse'},{event='request',play='Collapse'}},
 spins={},use={centre={0,0,10},radius=60,half_height=5}}
pad={bones={'Root','BaseRotate'},rest='Idle',rest_pose=closed,
 sequences={{name='Collapse',asset=anim(folder..'VehiclePad/A_STN_VehicleSpawner_Collapse',open,closed),length=2,rate=1.0},
            {name='Deploy',asset=anim(folder..'VehiclePad/A_STN_VehicleSpawner_Deploy',closed,open),length=2,rate=1.0},
            {name='Idle',asset=anim(folder..'VehiclePad/A_STN_VehicleSpawner_Idle',closed,closed),length=0.0333,rate=1.0}},
 triggers={{event='request',play='Deploy',spin=true},{event='boarded',play='Collapse',spin=false}},
 spins={{bone='BaseRotate',axis={0,0,1},degrees_per_second=360,spin_up=1,spin_down=5}}}
poseable=object('Class /Script/Engine.PoseableMeshComponent')
function StaticFindObject(path)
 if path=='/Script/Engine.PoseableMeshComponent' then return poseable end
 return assets[path]
end
function valid(o) return o~=nil and not o.dead end
local function transform(v) return {Translation={X=v[1],Y=v[2],Z=v[3]},Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}} end
function mesh(owner)
 local c=object('SkeletalMeshComponent');c.visible=true;c.bForceRefpose=true;c.asset=object('SkeletalMesh');c.plays={}
 function c:GetOwner() return owner end
 function c:GetCollisionEnabled() return 0 end
 function c:IsVisible() return self.visible end
 function c:SetVisibility(v,propagate) assert(propagate==false);self.visible=v end
 -- As UE4SS calls UFunctions: every parameter must be given (#664), defaults are not filled in.
 function c:SetAnimationMode(...) assert(select('#',...)==2,'SetAnimationMode needs 2 arguments')
  local m,force=...;assert(m==1 and force==true);self.mode=m end
 function c:SetAnimation(a) self.anim=a end
 function c:SetPlayRate(...) assert(select('#',...)==1);local r=...;assert(r==1 or r==-1);self.rate=r end
 function c:SetPosition(...) assert(select('#',...)==2);local t,fire=...;assert(fire==false);self.time=t;self.sets=(self.sets or 0)+1 end
 function c:Play(...) assert(select('#',...)==1);local loop=...;assert(loop==false and self.anim);self.plays[#self.plays+1]=self.anim.name:match('A_[%w_]+$') end
 function c:Stop() self.stopped=true end
 function c:GetSkeletalMeshAsset() return self.asset end
 function c:SetSkinnedAssetAndUpdate(m,reset) assert(m==self.asset and reset);self.rebound=true end
 function c:GetNumMaterials() return 2 end
 function c:GetMaterial(i) return object('M'..i) end
 function c:GetSocketTransform(bone,space)
  assert(space==2)
  local index=bone=='Root' and 1 or 2
  local rows=self.anim and (self.ended and self.anim.last or self.anim.first) or closed
  if self.wrong then return transform({0,0,7}) end
  return transform(rows[index])
 end
 return c
end
function actor()
 local a=object('Actor');a.bReplicates=false;a.added={}
 function a:AddComponentByClass(class,manual,tr,defer)
  assert(class==poseable and manual and not defer)
  local p=object('PoseableMeshComponent');p.visible=true;p.set={}
  function p:GetOwner() return a end
  function p:SetVisibility(v) self.visible=v end
  function p:SetCollisionEnabled(m) assert(m==0) end
  function p:K2_AttachToComponent(parent) self.parent=parent;return true end
  function p:SetSkinnedAssetAndUpdate(m) self.asset=m end
  function p:SetMaterial(i,m) end
  function p:CopyPoseFromSkeletalComponent(c) assert(c==self.parent);self.copied=true end
  function p:GetSocketTransform(bone,space) return self.parent:GetSocketTransform(bone,space) end
  function p:GetBoneTransformByName(bone,space)
   assert(space==1);return transform({0,0,40})
  end
  function p:SetBoneTransformByName(bone,t,space) assert(space==1 and bone=='BaseRotate');self.set=t end
  function p:K2_DestroyComponent(owner) assert(owner==a);self.dead=true end
  a.added[#a.added+1]=p
  return p
 end
 return a
end
stationActor,padActor,enemyPad=actor(),actor(),actor()
stationMesh,padMesh=mesh(stationActor),mesh(padActor)
players={}
gs=object('GameState')
gs.PlayerArray={ForEach=function(self,fn) for i,ps in ipairs(players) do fn(i,{get=function() return ps end}) end end}
function player(team,x,y,z)
 local ps,pawn,capsule=object('PlayerState'),object('Pawn'),object('Capsule')
 ps.r_TeamId,ps.bOnlySpectator,ps.r_bDead=team,false,false
 function ps:GetPawn() return pawn end
 pawn.CapsuleComponent=capsule;pawn.at={X=x,Y=y,Z=z}
 function pawn:K2_GetActorLocation() return self.at end
 function capsule:GetScaledCapsuleRadius() return 42 end
 function capsule:GetScaledCapsuleHalfHeight() return 96 end
 players[#players+1]=ps
 return pawn
end
env={valid=valid,gs=gs,sceneryMeshes={},
 report=function(text) events[#events+1]=text end,
 load=function(path) return assets[path] end,
 rows={cm_per_unit=2,vehicles={scenery={vehicle_station={animation=station},vehicle_pad={animation=pad}}}},
 actors={{id='st1',role='vehicle_station',team=1,linked='pad1',source_transform={}},
         {id='pad1',role='vehicle_pad',team=1,source_transform={}}},
 shapes={source_transform=function() return {position={1000,0,0},rotation={W=1},scale=1} end,
         rotate=function(r,v) return v end}}
now=0
function step(dt) now=now+(dt or .05);service.tick(now) end
function seen(tag) return table.concat(events,'\n'):find(tag,1,true)~=nil end
function ready()
 env.sceneryMeshes.st1,env.sceneryMeshes.pad1=stationMesh,padMesh
 step();step();step()
end
"""


class VehicleAnimationTests(unittest.TestCase):
    def run_lua(self, body, setup=''):
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(FIXTURE)
        lua.execute(setup)
        lua.globals().service = lua.execute(MODULE.read_text(encoding='utf-8'))(lua.globals().env)
        lua.execute(body)

    def test_rest_plays_after_the_pose_matches_the_pack(self):
        # FIX(vehicle-scenery-animation) guard (#638).
        self.run_lua("""
            step();assert(#stationMesh.plays==0)
            ready()
            assert(stationMesh.plays[1]=='A_STN_Vehicle_IdleClosed' and padMesh.plays[1]=='A_STN_VehicleSpawner_Idle')
            assert(stationMesh.bForceRefpose==false and seen('ASSET_PACK_ANIM_READY|id=st1'))
            assert(seen('ASSET_PACK_ANIM_READY|id=pad1') and #padActor.added==1)
        """)

    def test_station_deploys_for_a_teammate_in_its_own_cylinder_and_collapses_when_they_leave(self):
        self.run_lua("""
            ready()
            local enemy=player(2,1000,0,20);step(.2)
            assert(#stationMesh.plays==1)
            local mate=player(1,1000+120+42-1,0,20+96);step(.2)
            assert(stationMesh.plays[2]=='A_STN_Vehicle_Deploy' and seen('event=use_enter|play=Deploy'))
            step(.2);assert(#stationMesh.plays==2)
            mate.at={X=1000+120+42+1,Y=0,Z=20};step(.2)
            assert(stationMesh.plays[3]=='A_STN_Vehicle_Collapse' and seen('event=use_leave'))
        """)

    def test_station_skips_missing_and_invalid_pawns_before_a_live_teammate(self):
        self.run_lua("""
            ready()
            player(1,1000,0,20)
            players[1].GetPawn=function() return nil end
            local stale=player(1,1000,0,20)
            stale.dead=true
            step(.2)
            assert(#stationMesh.plays==1)
            local mate=player(1,1000,0,20)
            step(.2)
            assert(stationMesh.plays[2]=='A_STN_Vehicle_Deploy')
            mate.dead=true
            step(.2)
            assert(stationMesh.plays[3]=='A_STN_Vehicle_Collapse')
        """)

    def test_pad_order_deploys_and_spins_and_boarding_folds_and_spins_down(self):
        self.run_lua("""
            ready()
            service.pad('pad1',3,false,now)
            assert(padMesh.plays[2]=='A_STN_VehicleSpawner_Deploy' and stationMesh.plays[2]=='A_STN_Vehicle_Collapse')
            local copy=padActor.added[1]
            step(.05);assert(copy.visible and not padMesh.visible and seen('ASSET_PACK_ANIM_SPIN|id=pad1'))
            for i=1,10 do step(.1) end
            local z=copy.set.Rotation
            assert(copy.copied and z and math.abs(z.X)<1e-9 and math.abs(z.Y)<1e-9)
            service.board('pad1',2,now);assert(#padMesh.plays==2)
            service.board('pad1',3,now);assert(padMesh.plays[3]=='A_STN_VehicleSpawner_Collapse')
            local a=z.Z;step(.1);step(.1)
            assert(copy.set.Rotation.Z~=a)
        """)

    def test_cancel_folds_only_a_deployed_pad_and_a_driver_who_never_boards_still_folds_it(self):
        self.run_lua("""
            ready()
            service.pad('pad1',1,true,now);assert(#padMesh.plays==1)
            service.pad('pad1',2,false,now);service.pad('pad1',1,true,now);assert(#padMesh.plays==2)
            service.pad('pad1',2,true,now);assert(padMesh.plays[3]=='A_STN_VehicleSpawner_Collapse')
            service.pad('pad1',4,false,now);assert(#padMesh.plays==4)
            for i=1,14 do step(1) end;assert(#padMesh.plays==4)
            step(1.1);assert(padMesh.plays[5]=='A_STN_VehicleSpawner_Collapse')
        """)

    def test_a_wrong_pose_or_missing_sequence_leaves_the_static_checked_model(self):
        for setup, reason in (("stationMesh.wrong=true", 'anim_pose bone=Arm'),
                              ("assets['/Game/Community/AssetPacks/TA/BASE/VehicleStation/A_STN_Vehicle_Deploy."
                               "A_STN_Vehicle_Deploy']=nil", 'anim_asset=')):
            with self.subTest(reason=reason):
                self.run_lua(f"""
                    ready();for i=1,40 do step() end
                    assert(seen('ASSET_PACK_ANIM_STATIC|id=st1|role=vehicle_station|reason='),table.concat(events,'\\n'))
                    assert(seen('{reason}'),table.concat(events,'\\n'))
                    assert(stationMesh.rebound and stationMesh.bForceRefpose==true)
                    local n=#stationMesh.plays
                    player(1,1000,0,20);step(.2);assert(#stationMesh.plays==n)
                    assert(seen('ASSET_PACK_ANIM_READY|id=pad1'))
                """, setup)

    def test_second_order_resolves_the_deploy_sequence_again(self):
        self.run_lua("""
            ready();service.pad('pad1',1,false,now)
            local old=padMesh.anim
            service.board('pad1',1,now)
            local path=old.name:sub(#'AnimSequence '+1)
            local fresh=object(old.name)
            fresh.first,fresh.last=old.first,old.last
            old.dead=true;assets[path]=fresh
            service.pad('pad1',2,false,now)
            assert(padMesh.anim==fresh and #padMesh.plays==4)
        """)

    def test_a_reverse_row_plays_back_from_the_end_and_resume_only_turns_it(self):
        # FIX(vehicle-anim-reverse) guard (T3BackEndServer#1070): T2's setThreadDir as a trigger row.
        setup = """
            station.triggers={{event='use_enter',play='Deploy'},
                              {event='use_leave',play='Deploy',direction='reverse',resume=true},
                              {event='request',play='Deploy',direction='reverse'}}
        """
        self.run_lua("""
            ready()
            local mate=player(1,1000+120+42-1,0,20+96);step(.2)
            assert(stationMesh.anim.name:find('A_STN_Vehicle_Deploy',1,true) and stationMesh.rate==1 and stationMesh.time==0)
            local sets,plays=stationMesh.sets,#stationMesh.plays
            stationMesh.time=0.4
            mate.at={X=1000+120+42+1,Y=0,Z=20};step(.2)
            -- resume: same sequence, same position, only the direction turns
            assert(stationMesh.rate==-1 and stationMesh.time==0.4 and stationMesh.sets==sets)
            assert(#stationMesh.plays==plays+1 and seen('event=use_leave|play=Deploy|reverse'))
            -- without resume: reverse starts from the last frame
            service.pad('pad1',1,false,now)
            assert(stationMesh.rate==-1 and math.abs(stationMesh.time-0.9333)<1e-6 and stationMesh.sets==sets+1)
        """, setup)

    def test_a_resume_row_on_another_sequence_starts_it_from_its_end(self):
        # FIX(vehicle-anim-reverse) guard (T3BackEndServer#1070): resume never borrows another sequence's position.
        setup = """
            station.triggers={{event='use_enter',play='Collapse',direction='reverse',resume=true}}
        """
        self.run_lua("""
            ready();stationMesh.time=0.02
            player(1,1000+120+42-1,0,20+96);step(.2)
            assert(stationMesh.anim.name:find('A_STN_Vehicle_Collapse',1,true))
            assert(stationMesh.rate==-1 and math.abs(stationMesh.time-0.7)<1e-6)
        """, setup)

    def test_close_returns_the_pad_to_its_own_mesh(self):
        self.run_lua("""
            ready();service.pad('pad1',1,false,now);step()
            local copy=padActor.added[1];assert(copy.visible and not padMesh.visible)
            service.close();assert(copy.dead and padMesh.visible)
            step();service.pad('pad1',2,false,now);assert(#padMesh.plays==2)
        """)


if __name__ == '__main__':
    unittest.main()
