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
 c.hiddenBones={}
 function c:HideBoneByName(...) assert(select('#',...)==2);local b,op=...;assert(op==0);self.hiddenBones[b]=true end
 function c:UnHideBoneByName(...) assert(select('#',...)==1);self.hiddenBones[(...)]=nil end
 function c:GetParentBone(b) return {ToString=function() return (parents or {})[b] or 'None' end} end
 function c:SetVisibility(v,propagate) assert(propagate==false);self.visible=v end
 -- As UE4SS calls UFunctions: every parameter must be given (#664), defaults are not filled in.
 function c:SetAnimationMode(...) assert(select('#',...)==2,'SetAnimationMode needs 2 arguments')
  local m,force=...;assert(m==1 and force==true);self.mode=m end
 function c:SetAnimation(a) self.anim=a end
 function c:SetPlayRate(...) assert(select('#',...)==1);local r=...;assert(r==1 or r==-1 or r==0);self.rate=r end
 function c:SetPosition(...) assert(select('#',...)==2);local t,fire=...;assert(fire==false);self.time=t;self.sets=(self.sets or 0)+1 end
 function c:Play(...) assert(select('#',...)==1);local loop=...;assert(type(loop)=='boolean' and self.anim);self.looping=loop;self.plays[#self.plays+1]=self.anim.name:match('A_[%w_]+$') end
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
  p.hiddenBones={}
  function p:HideBoneByName(b,op) assert(op==0);self.hiddenBones[b]=true end
  function p:UnHideBoneByName(b) self.hiddenBones[b]=nil end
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
            assert(stationMesh.looping==false and padMesh.looping==false,'a rest the pack does not mark looping plays once')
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

    def test_a_held_trigger_shows_a_random_frame_for_its_seconds_then_the_rest(self):
        # FIX(vehicle-anim-hold) guard (#806): T2's chaingun fire, held at a random position for each 0.1 s shot.
        setup = """
            station.triggers={{event='use_enter',play='Deploy',hold={at='random',seconds=0.3}},
                              {event='use_leave',play='Collapse'},{event='request',play='Deploy',hold={at='random',seconds=0.3}}}
        """
        self.run_lua("""
            ready()
            math.random=function() return 0.5 end
            local mate=player(1,1000+120+42-1,0,20+96);step(.1)
            assert(stationMesh.anim.name:find('A_STN_Vehicle_Deploy',1,true) and stationMesh.rate==0)
            assert(math.abs(stationMesh.time-0.5*0.9333)<1e-6 and stationMesh.looping==false and seen('play=Deploy|hold'))
            step(.1);assert(stationMesh.anim.name:find('A_STN_Vehicle_Deploy',1,true),'held until its seconds pass')
            -- a new trigger on the thread picks again and holds for its own seconds
            math.random=function() return 0.25 end
            service.pad('pad1',1,false,now)
            assert(math.abs(stationMesh.time-0.25*0.9333)<1e-6 and stationMesh.rate==0)
            step(.25);assert(stationMesh.anim.name:find('A_STN_Vehicle_Deploy',1,true))
            step(.1)
            assert(stationMesh.anim.name:find('A_STN_Vehicle_IdleClosed',1,true) and stationMesh.rate==1,'back to the rest')
        """, setup)

    def test_a_held_rest_shows_its_first_frame_and_a_hold_on_another_thread_ends_alone(self):
        # FIX(vehicle-anim-hold) guard (#806): T2's Ready, which sets no sequence; and Fire_Vis beside a held fire.
        setup = """
            station.rest_hold='first'
            station.triggers={{event='use_enter',play='Deploy'},{event='use_leave',play='Collapse',hold={at='random',seconds=0.2}},
                              {event='request',play='Collapse'}}
            station.sequences[1].thread={name='flash',priority=0,blend=false}
            station.sequences[2].thread={name='anim',priority=0,blend=false}
            station.sequences[3].thread={name='anim',priority=0,blend=false}
        """
        self.run_lua("""
            ready()
            assert(stationMesh.plays[1]=='A_STN_Vehicle_IdleClosed' and stationMesh.rate==0 and stationMesh.time==0)
            assert(stationMesh.looping==false and seen('ASSET_PACK_ANIM_READY|id=st1'))
            local mate=player(1,1000+120+42-1,0,20+96);step(.1)
            assert(stationMesh.anim.name:find('A_STN_Vehicle_Deploy',1,true) and stationMesh.rate==1,'an unheld row plays')
            math.random=function() return 0.5 end
            mate.at={X=1000+120+42+1,Y=0,Z=20};step(.1)
            assert(stationMesh.anim.name:find('A_STN_Vehicle_Collapse',1,true) and stationMesh.rate==0)
            assert(math.abs(stationMesh.time-0.35)<1e-6)
            step(.15);assert(stationMesh.anim.name:find('A_STN_Vehicle_Collapse',1,true),'held for its 0.2 s')
            step(.1)
            -- the held flash thread ends alone: the anim thread's clip shows again at its own position
            assert(stationMesh.anim.name:find('A_STN_Vehicle_Deploy',1,true) and stationMesh.rate==1)
        """, setup)
        # Released while another thread's newer clip is shown, the rest waits for that clip to end.
        self.run_lua("""
            ready()
            math.random=function() return 0.5 end
            local mate=player(1,1000+120+42-1,0,20+96);step(.1)
            assert(stationMesh.anim.name:find('A_STN_Vehicle_Deploy',1,true) and stationMesh.rate==0)
            mate.at={X=1000+120+42+1,Y=0,Z=20};step(.1)
            assert(stationMesh.anim.name:find('A_STN_Vehicle_Collapse',1,true) and stationMesh.rate==1)
            step(.15);step(.1)                         -- the hold's 0.3 s have passed; Collapse has 0.45 s left
            assert(stationMesh.anim.name:find('A_STN_Vehicle_Collapse',1,true),'the newer clip keeps the mesh')
            step(.4);assert(stationMesh.anim.name:find('A_STN_Vehicle_Collapse',1,true))
            step(.1)
            assert(stationMesh.anim.name:find('A_STN_Vehicle_IdleClosed',1,true),'then the rest shows')
        """, """
            station.triggers={{event='use_enter',play='Deploy',hold={at='random',seconds=0.3}},{event='use_leave',play='Collapse'},
                              {event='request',play='Collapse'}}
            station.sequences[1].thread={name='flash',priority=0,blend=false}
            station.sequences[2].thread={name='anim',priority=0,blend=false}
            station.sequences[3].thread={name='anim',priority=0,blend=false}
        """)
        # A held rest also holds its first frame when a held trigger on its thread is released.
        self.run_lua("""
            ready()
            math.random=function() return 0.5 end
            local mate=player(1,1000+120+42-1,0,20+96);step(.1)
            assert(stationMesh.anim.name:find('A_STN_Vehicle_Deploy',1,true) and stationMesh.rate==0)
            step(.35)
            assert(stationMesh.anim.name:find('A_STN_Vehicle_IdleClosed',1,true) and stationMesh.rate==0 and stationMesh.time==0)
        """, """
            station.rest_hold='first'
            station.triggers={{event='use_enter',play='Deploy',hold={at='random',seconds=0.3}},{event='use_leave',play='Collapse'}}
        """)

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

    FLIPBOOK = """
        swaps={}
        folder='/Game/Community/AssetPacks/T2/BASE/VehicleStation/'
        function tex(name)
         local full=folder..name..'.'..name
         assets[full]=object('Texture2D '..full)
         return folder..name
        end
        function stationMesh:CreateDynamicMaterialInstance(...)
         assert(select('#',...)==3,'CreateDynamicMaterialInstance needs 3 arguments')
         local slot,source,name=...
         assert((slot==1 or slot==2) and source==nil and name=='None')
         local mid=object('MID'..slot)
         -- Both bindings of the slot's texture change together: the glow follows the diffuse.
         function mid:SetTextureParameterValue(p,t)
          local frame=t.name:match('[%w_]+$')
          if p=='DiffuseColor:T_blink' then swaps[#swaps+1]='Diffuse:'..frame
          else assert(p=='EmissiveColor:T_blink' and swaps[#swaps]=='Diffuse:'..frame,'emissive follows diffuse');glows=(glows or 0)+1 end
         end
         return mid
        end
        -- T2's own values (tsShape.cc:1385): 30 ticks per second, holds of 3 and 4 ticks.
        station.flipbooks={{slot=1,parameters={'DiffuseColor:T_blink','EmissiveColor:T_blink'},
                            textures={tex('T_a'),tex('T_b')},ends={3/30,7/30},
                            frames={1,2},total=7/30}}
        station.sequences[2].flipbooks={slots={1},start=0.05}
    """

    def test_a_flipbook_shows_the_entry_for_its_driving_clips_time(self):
        # FIX(vehicle-anim-flipbooks) guard (T3BackEndServer#1070), with T2's 30 ticks per second.
        setup = self.FLIPBOOK + """
            station.triggers={{event='use_enter',play='Deploy'},
                              {event='use_leave',play='Deploy',direction='reverse',resume=true}}
        """
        self.run_lua("""
            ready();step()
            -- No clip drives it yet: entry 0.
            assert(table.concat(swaps,',')=='Diffuse:T_a',table.concat(swaps,','))
            local mate=player(1,1000+120+42-1,0,20+96);step(.2)
            assert(stationMesh.plays[2]=='A_STN_Vehicle_Deploy' and #swaps==1)  -- 0 + 0.05 s: entry 0
            step(.03);assert(#swaps==1)                                           -- 0.08 s
            step(.03);assert(swaps[2]=='Diffuse:T_b',table.concat(swaps,','))     -- 0.11 s: entry 1
            step(.15);assert(swaps[3]=='Diffuse:T_a',table.concat(swaps,','))     -- 0.26 s wraps to 0.027 s
            -- Reverse with resume: the flipbook turns back with the clip, from where it is.
            mate.at={X=1000+120+42+1,Y=0,Z=20};step(.2)                           -- clip 0.41: 0.46 wraps to 0.227
            assert(swaps[4]=='Diffuse:T_b' and #swaps==4,table.concat(swaps,','))
            step(.1);assert(#swaps==4)                                            -- clip 0.31: 0.127, entry 1
            step(.1);assert(swaps[5]=='Diffuse:T_a',table.concat(swaps,','))     -- clip 0.21: 0.027 (forward: entry 1)
            -- A finished clip holds its entry.
            step(1);local held=#swaps;step(1);step(1);assert(#swaps==held)
            assert(glows==#swaps,'every swap reaches the emissive binding too')
        """, setup)

    FLIPBOOK_COLLECTED = """
        ready();step()
        assert(table.concat(swaps,',')=='Diffuse:T_a',table.concat(swaps,','))
        -- vehicle-kept-assets: the material holds only the frame it shows, so the collector frees T_b; its slot comes
        -- back as another object that IsValid() still accepts, and the next find of its path is a new T_b.
        local full=folder..'T_b.T_b'
        assets[full].name='Texture2D /Engine/Transient.Reused'
        assets[full]=object('Texture2D '..full)
        player(1,1000+120+42-1,0,20+96);step(.2);step(.03);step(.03)
        assert(swaps[2]=='Diffuse:T_b','a collected texture reached the engine: '..table.concat(swaps,','))
    """

    def test_guard_a_flipbook_never_shows_a_collected_frame(self):
        # FIX(vehicle-kept-assets) guard (T3BackEndServer#1248).
        self.run_lua(self.FLIPBOOK_COLLECTED, self.FLIPBOOK)

    def test_undo_proof_the_flipbook_frame_guard_fails_without_the_fix(self):
        from lupa.lua54 import LuaError
        source = MODULE.read_text(encoding='utf-8')
        fixed = "    local t=frameTexture(f,f.frames[entry])\n"
        self.assertEqual(source.count(fixed), 1)
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(FIXTURE)
        lua.execute(self.FLIPBOOK)
        undone = source.replace(fixed, "    local t=f.textures[f.frames[entry]]\n")
        lua.globals().service = lua.execute(undone)(lua.globals().env)
        with self.assertRaisesRegex(LuaError, 'a collected texture reached the engine'):
            lua.execute(self.FLIPBOOK_COLLECTED)

    def test_a_clip_without_a_thread_ends_on_the_last_entry_despite_6_decimal_rounding(self):
        # FIX(vehicle-anim-flipbooks) guard (T3BackEndServer#1070): T2's plasma barrel Fire carries no thread (the
        # weapon image's own thread has no script name) and its flipbook follows the clip. start + duration is
        # 1.666667 + 0.766668 = 2.433335 s against a 73-tick list (2.433333 s): the finished clip holds the last
        # entry, never wraps to entry 0. Second game: 10 per second, start 0.3 + 0.1 = 0.4 against a 0.4 s list.
        for start, length, ends, frames in ((1.666667, 0.766668, '{50/30,73/30}', '{1,2}'),
                                            (0.300001, 0.1, '{0.3,0.4}', '{1,2}')):
            setup = self.FLIPBOOK + f"""
                station.sequences[2].length={length}
                station.sequences[2].flipbooks={{slots={{1}},start={start}}}
                station.flipbooks[1].ends={ends}
                station.flipbooks[1].frames={frames}
                station.flipbooks[1].total=station.flipbooks[1].ends[2]
            """
            with self.subTest(start=start):
                self.run_lua("""
                    ready();step()
                    assert(table.concat(swaps,',')=='Diffuse:T_a',table.concat(swaps,','))
                    player(1,1000+120+42-1,0,20+96);step(.2)
                    assert(stationMesh.plays[2]=='A_STN_Vehicle_Deploy',table.concat(stationMesh.plays,','))
                    step(.08);assert(swaps[#swaps]=='Diffuse:T_b',table.concat(swaps,','))
                    -- Fire runs out: the last entry shows and stays.
                    step(1);step(1)
                    assert(swaps[#swaps]=='Diffuse:T_b',table.concat(swaps,','))
                    local held=#swaps;step(1);assert(#swaps==held)
                """, setup)

    def test_a_second_games_list_takes_the_entry_at_its_end_and_a_negative_time_shows_entry_0(self):
        # FIX(vehicle-anim-flipbooks) guard (T3BackEndServer#1070): another rate and uneven holds; an entry runs to
        # its end time inclusive, and a time before the list shows entry 0 (T2 truncates, it never wraps back).
        for start, expect in ((0.3, ['T_b', 'T_c', 'T_a']), (-0.5, ['T_b', 'T_c'])):
            setup = self.FLIPBOOK + f"""
                -- 10 ticks per second, holds of 1, 2 and 1: ends 0.1, 0.3, 0.4.
                station.flipbooks[1].textures={{tex('T_a'),tex('T_b'),tex('T_c')}}
                station.flipbooks[1].ends={{0.1,0.3,0.4}}
                station.flipbooks[1].frames={{2,3,1}}
                station.flipbooks[1].total=0.4
                station.sequences[2].flipbooks.start={start}
            """
            with self.subTest(start=start):
                self.run_lua("""
                    ready();step();assert(swaps[1]=='Diffuse:T_b')
                    player(1,1000+120+42-1,0,20+96);step(.2)
                    if station.sequences[2].flipbooks.start>0 then
                     assert(swaps[2]=='Diffuse:T_c',table.concat(swaps,','))  -- 0.3 exactly: the second entry
                     step(.05);assert(swaps[3]=='Diffuse:T_a',table.concat(swaps,','))
                    else
                     step(.45);assert(#swaps==1,table.concat(swaps,','))       -- -0.05: entry 0, never the end
                     step(.2);assert(swaps[2]=='Diffuse:T_c',table.concat(swaps,','))  -- 0.15
                    end
                """, setup)

    def test_threads_keep_their_own_clocks_and_the_flipbook_follows_the_first_thread(self):
        # FIX(vehicle-anim-threads) and FIX(vehicle-anim-flipbooks) guards (T3BackEndServer#1070): T2's vehicle
        # station runs Power and Activate side by side; non-blend first, then priority, then sequence name.
        base = self.FLIPBOOK + """
            station.sequences[3].flipbooks={slots={1},start=0}
            station.sequences[2].flipbooks.start=0.1
            station.sequences[1].thread={name='activate',priority=1,blend=false}
            station.sequences[2].thread={name='activate',priority=1,blend=false}
            station.sequences[3].thread={name='power',priority=1,blend=false}
        """
        for change, deploy_drives in (('', True),
                                      ("station.sequences[3].thread.priority=2", False),
                                      ("station.sequences[2].thread.blend=true", False)):
            with self.subTest(change=change):
                self.run_lua(f"""
                    ready();step();assert(swaps[1]=='Diffuse:T_a')                -- IdleClosed holds at 0.033: entry 0
                    player(1,1000+120+42-1,0,20+96);step(.2)
                    assert(stationMesh.plays[2]=='A_STN_Vehicle_Deploy')
                    step(.03)                                               -- Deploy 0.03 + 0.1: entry 1
                    assert((swaps[2]=='Diffuse:T_b')=={'true' if deploy_drives else 'false'},table.concat(swaps,','))
                    -- Deploy ends: the mesh shows the power thread's clip again, at its own (held) position.
                    step(1)
                    assert(stationMesh.plays[3]=='A_STN_Vehicle_IdleClosed',table.concat(stationMesh.plays,','))
                    assert(math.abs(stationMesh.time-0.0333)<1e-6,stationMesh.time)
                    step(1);assert(#stationMesh.plays==3)
                """, base + change)

    def test_a_looping_rest_keeps_its_clock_and_flipbook_running_under_another_thread(self):
        # FIX(vehicle-anim-loop) guard (T3FrontEndClient#795): T2's vehicle station, Power cyclic on its own thread.
        for length, ends, total in ((0.233334, '{3/30,7/30}', '7/30'),  # T2: Power 0.233334 s, 30 per second
                                    (0.4, '{0.1,0.4}', '0.4')):           # another game: 0.4 s loop, 10 per second
            setup = self.FLIPBOOK + f"""
                station.loop=true
                station.sequences[3].length={length}
                station.sequences[3].flipbooks={{slots={{1}},start=0}}
                station.sequences[2].flipbooks=nil
                station.flipbooks[1].ends={ends}
                station.flipbooks[1].total={total}
                station.sequences[1].thread={{name='activate',priority=1,blend=false}}
                station.sequences[2].thread={{name='activate',priority=1,blend=false}}
                station.sequences[3].thread={{name='power',priority=1,blend=false}}
            """
            with self.subTest(length=length):
                self.run_lua("""
                    local L=station.sequences[3].length
                    local function expected(t)
                     t=t%L
                     for k,e in ipairs(station.flipbooks[1].ends) do if t<=e+1e-6 then return k==1 and 'T_a' or 'T_b' end end
                     return 'T_b'
                    end
                    ready();step()
                    assert(stationMesh.looping==true,'the rest loops')
                    -- The rest's flipbook keeps cycling: no clip ends, so no cycle holds.
                    local n=#swaps
                    for i=1,40 do step(.05) end
                    assert(#swaps>n+4,table.concat(swaps,','))
                    -- Another thread plays; the power thread's clock keeps running under it.
                    player(1,1000+120+42-1,0,20+96);step(.2)
                    assert(stationMesh.plays[2]=='A_STN_Vehicle_Deploy' and stationMesh.looping==false)
                    n=#swaps;for i=1,6 do step(.05) end;assert(#swaps>n,'still cycling under Deploy')
                    -- Deploy ends: the rest is shown again, looping, at its own wrapped position.
                    step(1)
                    assert(stationMesh.plays[3]=='A_STN_Vehicle_IdleClosed' and stationMesh.looping==true)
                    local p0,t0=stationMesh.time,now
                    assert(p0>=0 and p0<L,p0)
                    -- From there the entry follows the wrapped clock.
                    for _,d in ipairs({0.03,0.05,0.07,0.11,0.13}) do
                     step(d)
                     assert(swaps[#swaps]=='Diffuse:'..expected(p0+now-t0),table.concat(swaps,',')..' at '..(p0+now-t0))
                    end
                """, setup)

    def test_one_flipbook_that_fails_leaves_only_its_own_slot(self):
        # FIX(vehicle-anim-flipbooks) guard (T3BackEndServer#1070): slot 1's frame texture is missing; slot 2 plays.
        setup = self.FLIPBOOK + """
            station.flipbooks[2]={slot=2,parameters={'DiffuseColor:T_blink','EmissiveColor:T_blink'},
                                  textures={tex('T_a'),tex('T_b')},ends={3/30,7/30},frames={1,2},total=7/30}
            station.flipbooks[1].textures={tex('T_a'),folder..'T_gone'}
            station.sequences[2].flipbooks.slots={1,2}
        """
        self.run_lua("""
            ready();step()
            assert(seen('ASSET_PACK_FLIPBOOK_STATIC|id=st1|role=vehicle_station|reason='),table.concat(events,'\\n'))
            assert(seen('|slot=1') and not seen('|slot=2') and not seen('ASSET_PACK_ANIM_STATIC'),table.concat(events,'\\n'))
            assert(swaps[1]=='Diffuse:T_a',table.concat(swaps,','))
            player(1,1000+120+42-1,0,20+96);step(.2);step(.03);step(.03)
            assert(swaps[2]=='Diffuse:T_b',table.concat(swaps,','))
        """, setup)

    PARTS = """
        -- T2's vehicle station (vehicle_pad_station.dts): Screen hidden at rest and shown by Activate from keyframe 21
        -- of 53; PadInner shown at rest and faded out over keyframes 0 to 5; Pad never changes.
        station.parts={{object=0,bone='Pad-1',vis=1},{object=3,bone='PadInner128',vis=1},
                       {object=27,bone='Screen128',vis=0}}
        local screen,inner={}, {1,0.80125,0.60125,0.40125,0.20125,0.00125}
        for i=1,53 do screen[i]=i>=22 and 1 or 0 end
        for i=7,53 do inner[i]=0 end
        station.sequences[2].visibility={cyclic=false,keyframes=53,parts={{object=27,vis=screen},{object=3,vis=inner}}}
        station.visibility_cutoff=0.01
        station.visibility_jump=0.99
    """

    def test_a_part_hidden_at_rest_stays_hidden_until_its_sequence_shows_it(self):
        # FIX(vehicle-anim-part-visibility) guard (#798, T3BackEndServer#1086).
        self.run_lua("""
            ready()
            local h=stationMesh.hiddenBones
            assert(h['Screen128'] and not h['PadInner128'] and not h['Pad-1'],'the Screen starts hidden')
            local mate=player(1,1000+120+42-1,0,20+96);step(.2)
            assert(stationMesh.plays[2]=='A_STN_Vehicle_Deploy')
            step(.06)                                  -- keyframe 3.3: the Screen hidden, PadInner fading (0.33)
            assert(h['Screen128'] and not h['PadInner128'])
            step(.0333)                                -- keyframe 5.2: PadInner at 0.001, at or below the cutoff
            assert(h['PadInner128'],'the cutoff hides what the source does not draw')
            step(.1067)                                -- keyframe 11.1: PadInner gone
            assert(h['Screen128'] and h['PadInner128'])
            step(.1643)                                -- keyframe 20.3: a jump from 0 to 1 holds 0 until halfway
            assert(h['Screen128'],'a jump switches halfway, never blends')
            step(.0072)                                -- keyframe 20.7: past halfway, 1
            assert(not h['Screen128'])
            step(.0285)                                -- keyframe 22.3: the Screen shows
            assert(not h['Screen128'] and h['PadInner128'] and not h['Pad-1'])
            step(1)                                    -- the clip ends and holds its last keyframe
            assert(not h['Screen128'] and h['PadInner128'])
            -- Collapse lists no part: every object back to its default.
            mate.at={X=1000+120+42+1,Y=0,Z=20};step(.2)
            assert(stationMesh.plays[3]=='A_STN_Vehicle_Collapse')
            assert(h['Screen128'] and not h['PadInner128'])
        """, self.PARTS)

    def test_the_cutoff_and_a_looping_rest_decide_a_part_in_a_second_game(self):
        # FIX(vehicle-anim-part-visibility) guard: a looping 4-keyframe rest, no cutoff (only 0 hides), values read
        # between keyframes and wrapping from the last keyframe to the first.
        self.run_lua("""
            ready()                                    -- the rest started at 0.05; it is now at 0.10
            local h=stationMesh.hiddenBones
            assert(not h['Lamp'],'keyframe 0 is 1: shown at bind')
            step(.05)                                  -- 0.15 s: keyframe 1.5, between 0 and 0
            assert(h['Lamp'])
            step(.2)                                   -- 0.35 s: keyframe 3.5, between 0 and keyframe 0's 1: 0.5
            assert(not h['Lamp'],'the last keyframe leads back to the first')
            step(.1)                                   -- 0.45 s wraps to 0.05: keyframe 0.5, value 0.5
            assert(not h['Lamp'])
            step(.03)                                  -- 0.08 s: keyframe 0.8, value 0.2: any value above 0 shows
            assert(not h['Lamp'])
            step(.17)                                  -- 0.25 s: keyframe 2.5, value 0
            assert(h['Lamp'])
        """, """
            station.loop=true
            station.sequences[3].length=0.4
            station.parts={{object=5,bone='Lamp',vis=1}}
            station.sequences[3].visibility={cyclic=true,keyframes=4,parts={{object=5,vis={1,0,0,0}}}}
        """)

    def test_a_bone_with_a_shown_part_below_it_or_on_it_is_never_hidden(self):
        # FIX(vehicle-anim-part-visibility) guard: hiding a bone hides its children, and one bone can carry several
        # objects. The Beam's bone sits above the Screen's here; Twin carries one shown and one hidden object.
        self.run_lua("""
            ready()
            local h=stationMesh.hiddenBones
            assert(h['Screen128'] and h['Beam128'] and not h['Twin'])
            local mate=player(1,1000+120+42-1,0,20+96);step(.2);step(.4)
            assert(not h['Screen128'] and not h['Beam128'],'the Beam stays while the Screen below it shows')
            assert(seen('ASSET_PACK_PARTS_NESTED|id=st1|role=vehicle_station|bone=Beam128|below=Screen128'))
            mate.at={X=1000+120+42+1,Y=0,Z=20};step(.2)
            assert(h['Screen128'] and h['Beam128'])
        """, self.PARTS + """
            parents={['Screen128']='Beam128',['Beam128']='Root'}
            table.insert(station.parts,{object=26,bone='Beam128',vis=0})
            table.insert(station.parts,{object=40,bone='Twin',vis=0})
            table.insert(station.parts,{object=41,bone='Twin',vis=1})
        """)

    def test_the_first_ranked_thread_decides_a_part_and_a_static_model_shows_every_part(self):
        # FIX(vehicle-anim-part-visibility) guard: two running threads list the Lamp; the flipbooks' order decides.
        for priority, hidden in ((1, False), (3, True)):
            with self.subTest(priority=priority):
                self.run_lua(f"""
                    ready()
                    local h=stationMesh.hiddenBones
                    assert(not h['Lamp'])
                    player(1,1000+120+42-1,0,20+96);step(.2);step(.1)
                    assert(stationMesh.plays[2]=='A_STN_Vehicle_Deploy')
                    assert((h['Lamp']==true)=={str(hidden).lower()},'Deploy at priority {priority} against power at 2')
                """, f"""
                    station.parts={{{{object=5,bone='Lamp',vis=0}}}}
                    station.sequences[1].thread={{name='activate',priority=1,blend=false}}
                    station.sequences[2].thread={{name='activate',priority={priority},blend=false}}
                    station.sequences[3].thread={{name='power',priority=2,blend=false}}
                    station.sequences[3].visibility={{cyclic=false,keyframes=1,parts={{{{object=5,vis={{1}}}}}}}}
                    station.sequences[2].visibility={{cyclic=false,keyframes=1,parts={{{{object=5,vis={{0}}}}}}}}
                """)
        # A model that falls back to static shows every part again.
        self.run_lua("""
            stationMesh.wrong=true
            ready()
            assert(stationMesh.hiddenBones['Screen128'])
            for i=1,45 do step() end
            assert(seen('ASSET_PACK_ANIM_STATIC|id=st1'))
            assert(next(stationMesh.hiddenBones)==nil,'every part shows on the static model')
        """, self.PARTS)

    def test_parts_that_fail_show_every_part_again_and_the_animation_plays_on(self):
        # FIX(vehicle-anim-part-visibility) guard: art on art. A failure shows every part, on the spin copy too.
        for broken, tag in (("function stationMesh:GetParentBone() error('no tree') end", 'no tree'),
                            ("local hide=stationMesh.HideBoneByName; "
                             "function stationMesh:HideBoneByName(b,o) if b=='PadInner128' then error('no hide') end "
                             "hide(self,b,o) end", 'no hide')):
            with self.subTest(tag=tag):
                self.run_lua(f"""
                    {broken}
                    ready()
                    local mate=player(1,1000+120+42-1,0,20+96);step(.2);step(.2)
                    assert(seen('ASSET_PACK_PARTS_STATIC|id=st1|role=vehicle_station|reason='),table.concat(events,'\\\\n'))
                    assert(seen('{tag}') and not seen('ASSET_PACK_ANIM_STATIC'))
                    assert(next(stationMesh.hiddenBones)==nil,'every part shows again')
                    step(.4);assert(next(stationMesh.hiddenBones)==nil and stationMesh.plays[2]=='A_STN_Vehicle_Deploy')
                """, self.PARTS)
        # The pad's spin copy hides what its mesh hides.
        self.run_lua("""
            ready()
            local copy=padActor.added[1]
            assert(padMesh.hiddenBones['Cap'] and copy.hiddenBones['Cap'])
        """, "pad.parts={{object=2,bone='Cap',vis=0}}")
        # A hide that fails halfway (the mesh hid it, the copy threw) is undone: no bone stays hidden.
        self.run_lua("""
            ready()
            local copy=padActor.added[1]
            function copy:HideBoneByName() error('copy hide') end
            assert(not padMesh.hiddenBones['Cap'])
            service.pad('pad1',3,false,now);step(.1)
            assert(padMesh.plays[2]=='A_STN_VehicleSpawner_Deploy',table.concat(padMesh.plays,','))
            assert(seen('ASSET_PACK_PARTS_STATIC|id=pad1|role=vehicle_pad|reason=') and seen('copy hide'))
            assert(next(padMesh.hiddenBones)==nil and next(copy.hiddenBones)==nil,'no bone stays hidden')
        """, """
            pad.parts={{object=2,bone='Cap',vis=1}}
            pad.sequences[2].visibility={cyclic=false,keyframes=1,parts={{object=2,vis={0}}}}
        """)
        # An unhide that throws on the mesh still reaches the copy: each component is shown on its own.
        self.run_lua("""
            ready()
            local copy=padActor.added[1]
            assert(padMesh.hiddenBones['Cap'] and copy.hiddenBones['Cap'])
            function padMesh:UnHideBoneByName() error('mesh unhide') end
            service.pad('pad1',3,false,now);step(.1)
            assert(seen('ASSET_PACK_PARTS_STATIC|id=pad1|role=vehicle_pad|reason=') and seen('mesh unhide'))
            assert(next(copy.hiddenBones)==nil,'the copy shows the part although the mesh threw')
        """, """
            pad.parts={{object=2,bone='Cap',vis=0}}
            pad.sequences[2].visibility={cyclic=false,keyframes=1,parts={{object=2,vis={1}}}}
        """)

    def test_a_flipbook_that_fails_leaves_its_slot_and_the_animation_plays_on(self):
        # FIX(vehicle-anim-flipbooks) guard (T3BackEndServer#1070): art on art never stops the model.
        for setup, reason in ((self.FLIPBOOK + "assets[station.flipbooks[1].textures[2]..'.T_b']=nil",
                               'flipbook_texture='),
                              (self.FLIPBOOK + """
                                local make=stationMesh.CreateDynamicMaterialInstance
                                function stationMesh:CreateDynamicMaterialInstance(...)
                                 local mid=make(self,...)
                                 function mid:SetTextureParameterValue() error('no such parameter') end
                                 return mid
                                end""", 'no such parameter')):
            with self.subTest(reason=reason):
                self.run_lua(f"""
                    ready();step()
                    assert(seen('ASSET_PACK_FLIPBOOK_STATIC|id=st1|role=vehicle_station|reason='),table.concat(events,'\\n'))
                    assert(seen('{reason}') and not seen('ASSET_PACK_ANIM_STATIC'),table.concat(events,'\\n'))
                    player(1,1000+120+42-1,0,20+96);step(.2)
                    assert(stationMesh.plays[2]=='A_STN_Vehicle_Deploy')
                """, setup)

    def test_close_returns_the_pad_to_its_own_mesh(self):
        self.run_lua("""
            ready();service.pad('pad1',1,false,now);step()
            local copy=padActor.added[1];assert(copy.visible and not padMesh.visible)
            service.close();assert(copy.dead and padMesh.visible)
            step();service.pad('pad1',2,false,now);assert(#padMesh.plays==2)
        """)


class VehicleAnimationDelayTests(unittest.TestCase):
    """A trigger row's delay (T3BackEndServer#1330 part B): the wait in vehicle_anim.lua."""

    # The station and pad fixtures above carry no delay. Recorded on client test efa34426 before this change:
    # the clip shown, its position, rate and loop flag, and every sequence played, after each step.
    RECORDED = r"""ready:st|A_STN_Vehicle_IdleClosed|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed|dead=nil
ready:pad|A_STN_VehicleSpawner_Idle|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle|dead=nil
enter1:st|A_STN_Vehicle_Deploy|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy|dead=nil
enter1:pad|A_STN_VehicleSpawner_Idle|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle|dead=nil
enter2:st|A_STN_Vehicle_Deploy|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy|dead=nil
enter2:pad|A_STN_VehicleSpawner_Idle|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle|dead=nil
enter3:st|A_STN_Vehicle_Deploy|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy|dead=nil
enter3:pad|A_STN_VehicleSpawner_Idle|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle|dead=nil
enter4:st|A_STN_Vehicle_Deploy|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy|dead=nil
enter4:pad|A_STN_VehicleSpawner_Idle|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle|dead=nil
leave1:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse|dead=nil
leave1:pad|A_STN_VehicleSpawner_Idle|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle|dead=nil
leave2:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse|dead=nil
leave2:pad|A_STN_VehicleSpawner_Idle|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle|dead=nil
leave3:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse|dead=nil
leave3:pad|A_STN_VehicleSpawner_Idle|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle|dead=nil
leave4:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse|dead=nil
leave4:pad|A_STN_VehicleSpawner_Idle|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle|dead=nil
request:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
request:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy|dead=nil
spin1:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
spin1:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy|dead=nil
spin2:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
spin2:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy|dead=nil
spin3:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
spin3:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy|dead=nil
spin4:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
spin4:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy|dead=nil
spin5:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
spin5:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy|dead=nil
spin6:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
spin6:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy|dead=nil
board:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
board:pad|A_STN_VehicleSpawner_Collapse|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse|dead=nil
fold1:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
fold1:pad|A_STN_VehicleSpawner_Collapse|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse|dead=nil
fold2:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
fold2:pad|A_STN_VehicleSpawner_Collapse|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse|dead=nil
fold3:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
fold3:pad|A_STN_VehicleSpawner_Collapse|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse|dead=nil
fold4:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
fold4:pad|A_STN_VehicleSpawner_Collapse|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse|dead=nil
request2:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
request2:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait1:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait1:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait2:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait2:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait3:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait3:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait4:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait4:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait5:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait5:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait6:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait6:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait7:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait7:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait8:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait8:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait9:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait9:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait10:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait10:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait11:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait11:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait12:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait12:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait13:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait13:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait14:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait14:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
wait15:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait15:pad|A_STN_VehicleSpawner_Collapse|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse|dead=nil
wait16:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait16:pad|A_STN_VehicleSpawner_Collapse|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse|dead=nil
wait17:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
wait17:pad|A_STN_VehicleSpawner_Collapse|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse|dead=nil
request3:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
request3:pad|A_STN_VehicleSpawner_Deploy|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy|dead=nil
cancel:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
cancel:pad|A_STN_VehicleSpawner_Collapse|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse|dead=nil
after:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
after:pad|A_STN_VehicleSpawner_Collapse|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse|dead=nil
close:st|A_STN_Vehicle_Collapse|t=0|r=1.0|loop=false|plays=A_STN_Vehicle_IdleClosed,A_STN_Vehicle_Deploy,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse,A_STN_Vehicle_Collapse|dead=nil
close:pad|A_STN_VehicleSpawner_Collapse|t=0|r=1.0|loop=false|plays=A_STN_VehicleSpawner_Idle,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse,A_STN_VehicleSpawner_Deploy,A_STN_VehicleSpawner_Collapse|dead=nil"""

    RECORD = r"""
log={}
local function snap(label,c)
 log[#log+1]=label..'|'..(c.anim and c.anim.name:match('A_[%w_]+$') or '-')..'|t='..tostring(c.time)..'|r='..tostring(c.rate)
  ..'|loop='..tostring(c.looping)..'|plays='..table.concat(c.plays,',')..'|dead='..tostring(c.stopped)
end
function rec(label) snap(label..':st',stationMesh);snap(label..':pad',padMesh) end
"""

    SCENARIO = r"""
ready();rec('ready')
local mate=player(1,1000,0,20)
for i=1,4 do step(.2);rec('enter'..i) end
mate.at={X=5000,Y=0,Z=20}
for i=1,4 do step(.2);rec('leave'..i) end
service.pad('pad1',1,false,now);rec('request')
for i=1,6 do step(.25);rec('spin'..i) end
service.board('pad1',1,now);rec('board')
for i=1,4 do step(.5);rec('fold'..i) end
service.pad('pad1',2,false,now);rec('request2')
for i=1,17 do step(1);rec('wait'..i) end
service.pad('pad1',3,false,now);rec('request3')
service.pad('pad1',3,true,now);rec('cancel')
step(.5);rec('after')
service.close();rec('close')
return table.concat(log,'\n')
"""

    # The station's use_enter waits 0.5 s and plays Deploy; use_leave and request play Collapse at once.
    DELAYED = """
        station.triggers={{event='use_enter',play='Deploy',delay=0.5},
                          {event='use_leave',play='Collapse'},{event='request',play='Collapse'}}
    """
    DELAYED_PAD = """
        pad.triggers={{event='request',play='Deploy',spin=true,delay=2},{event='boarded',play='Collapse',spin=false}}
    """

    def run_lua(self, body, setup=''):
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(FIXTURE)
        lua.execute(setup)
        lua.globals().service = lua.execute(MODULE.read_text(encoding='utf-8'))(lua.globals().env)
        return lua.execute(body)

    def test_rows_without_delay_play_the_recorded_sequence(self):
        # FIX(vehicle-anim-trigger-delay) guard (T3BackEndServer#1330): rows without delay play exactly as before.
        got = self.run_lua(self.SCENARIO, self.RECORD)
        self.assertEqual(got, self.RECORDED)

    def test_a_delayed_row_waits_and_plays_at_due(self):
        # FIX(vehicle-anim-trigger-delay) guard (T3BackEndServer#1330).
        self.run_lua("""
            ready()
            local mate=player(1,1000,0,20);step(.2)
            local fired=now
            assert(#stationMesh.plays==1 and not seen('event=use_enter'),'a delayed row played at once')
            while now<fired+0.5-0.051 do step(.05) end
            assert(#stationMesh.plays==1,'played before due at '..now..' fired '..fired)
            assert(stationMesh.anim.name:find('IdleClosed',1,true),'the model keeps what it shows during the wait')
            while now<fired+0.5 do step(.05) end
            assert(stationMesh.plays[2]=='A_STN_Vehicle_Deploy' and seen('event=use_enter|play=Deploy'),
                   table.concat(stationMesh.plays,','))
            local n=#stationMesh.plays
            for i=1,5 do step(.1) end
            assert(#stationMesh.plays==n,'a queued row played twice')
        """, self.DELAYED)

    def test_a_queued_row_still_plays_at_due_after_another_clip_on_its_thread(self):
        # FIX(vehicle-anim-trigger-delay) guard (T3BackEndServer#1330): T2 never cancels these schedules.
        self.run_lua("""
            ready()
            local mate=player(1,1000,0,20);step(.2)
            local fired=now
            service.pad('pad1',1,false,now)
            assert(stationMesh.plays[2]=='A_STN_Vehicle_Collapse','request plays at once')
            while now<fired+0.5-0.001 do step(.05) end
            assert(stationMesh.plays[#stationMesh.plays]=='A_STN_Vehicle_Deploy',
                   'the queued row was dropped: '..table.concat(stationMesh.plays,','))
            assert(#stationMesh.plays==3)
        """, self.DELAYED)

    def test_two_events_during_a_wait_give_two_plays(self):
        # FIX(vehicle-anim-trigger-delay) guard (T3BackEndServer#1330): each event queues its own row.
        self.run_lua("""
            ready()
            service.pad('pad1',1,false,now)
            local first=now
            step(.5)
            service.pad('pad1',2,false,now)
            assert(#padMesh.plays==1,'a delayed pad row played at once')
            while now<first+2-0.001 do step(.05) end
            local afterFirst=#padMesh.plays
            assert(padMesh.plays[afterFirst]=='A_STN_VehicleSpawner_Deploy',table.concat(padMesh.plays,','))
            for i=1,12 do step(.05) end
            assert(#padMesh.plays==afterFirst+1 and padMesh.plays[#padMesh.plays]=='A_STN_VehicleSpawner_Deploy',
                   'two queued rows did not give two plays: '..table.concat(padMesh.plays,','))
        """, self.DELAYED_PAD)

    def test_a_delayed_rows_spin_starts_when_it_plays(self):
        # FIX(vehicle-anim-trigger-delay) guard (T3BackEndServer#1330): a delayed row's spin waits with its clip.
        self.run_lua("""
            ready()
            service.pad('pad1',1,false,now)
            local fired=now
            local copy=padActor.added[1]
            for i=1,4 do step(.1) end
            assert(copy.visible and not padMesh.visible,'the spin copy shows once it matches the played pose')
            local before=copy.set.Rotation and copy.set.Rotation.Z
            for i=1,10 do step(.1) end
            assert(#padMesh.plays==1,'pad played before due')
            assert(copy.set.Rotation and copy.set.Rotation.Z==before,'the pad spun before its delayed request played')
            while now<fired+2-0.001 do step(.05) end
            assert(padMesh.plays[2]=='A_STN_VehicleSpawner_Deploy')
            for i=1,5 do step(.1) end
            assert(copy.set.Rotation.Z~=before,'spin did not start with the delayed row')
        """, self.DELAYED_PAD)

    def test_a_queued_row_is_dropped_when_the_model_goes_static_or_closes(self):
        # FIX(vehicle-anim-trigger-delay) guard (T3BackEndServer#1330).
        self.run_lua("""
            ready()
            local mate=player(1,1000,0,20);step(.2)
            service.close()
            for i=1,20 do step(.1) end
            assert(#stationMesh.plays==1,'a closed model played a queued row')
        """, self.DELAYED)
        self.run_lua("""
            ready()
            local mate=player(1,1000,0,20);step(.2)
            -- The Collapse sequence is gone, so the request's Collapse fails and the model goes static before due.
            assets['/Game/Community/AssetPacks/TA/BASE/VehicleStation/A_STN_Vehicle_Collapse.A_STN_Vehicle_Collapse']=nil
            service.pad('pad1',1,false,now)
            assert(seen('ASSET_PACK_ANIM_STATIC|id=st1'),'the model did not go static')
            for i=1,20 do step(.1) end
            assert(not table.concat(stationMesh.plays,','):find('Deploy',1,true),'a static model played a queued row: '
                   ..table.concat(stationMesh.plays,','))
        """, self.DELAYED)

    def test_a_queued_row_is_dropped_in_a_new_world(self):
        # FIX(vehicle-anim-trigger-delay) guard (T3BackEndServer#1330): now going backwards is a new world.
        self.run_lua("""
            ready()
            local mate=player(1,1000,0,20);step(.2)
            now=0
            for i=1,30 do step(.1) end
            assert(#stationMesh.plays==1,'a row queued in the old world played: '..table.concat(stationMesh.plays,','))
        """, self.DELAYED)

    def test_guard_a_queued_row_never_plays_on_a_replaced_mesh_or_owner(self):
        # FIX(vehicle-anim-trigger-delay) guard (T3BackEndServer#1330, engine-object rule T3BackEndServer#1248):
        # a freed slot can come back as another object that valid() accepts; the full name tells them apart.
        for change in ("stationMesh.name='SkeletalMeshComponent Other'", "stationActor.name='Actor Other'"):
            with self.subTest(change=change):
                self.run_lua("""
                ready()
                local mate=player(1,1000,0,20);step(.2)
                """ + change + """
                for i=1,20 do step(.1) end
                assert(#stationMesh.plays==1,'a queued row reached a replaced object: '..table.concat(stationMesh.plays,','))
            """, self.DELAYED)

    def test_guard_bind_reads_no_name_from_an_invalid_owner(self):
        # FIX(vehicle-anim-trigger-delay) guard (T3BackEndServer#1330, engine-object rule T3BackEndServer#1248):
        # bind checks the owner is valid before it reads the owner's full name; a call on an object that is no
        # longer valid is the crash the rule prevents, and pcall cannot catch it in the game.
        self.run_lua("""
            stationActor.dead=true
            local read=false
            local name=stationActor.GetFullName
            stationActor.GetFullName=function(self) if self.dead then read=true end return name(self) end
            ready()
            assert(not read,'bind read the full name of an owner that is no longer valid')
        """, self.DELAYED)


if __name__ == '__main__':
    unittest.main()
