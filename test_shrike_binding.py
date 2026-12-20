"""Direct fleet discovery from a possessed pawn before global enumeration."""
from pathlib import Path
import unittest
from lupa.lua54 import LuaRuntime


class AttachedShrike(unittest.TestCase):
    def test_pending_owner_and_duplicate_guard(self):
        vm = LuaRuntime()
        vm.globals().fleet = vm.execute((Path(__file__).parent / 'runtime-fixes/vehicle_fleet.lua').read_text())
        vm.execute("""
        local function obj(kind)
         local a={bReplicates=true}
         function a:GetAddress()return self end
         function a:GetWorld()return world end
         function a:GetClass()return {GetFullName=function()return 'Class /Script/Engine.'..kind end} end
         function a:HasAuthority()return false end
         function a:GetOwner()return self.owner end
         return a
        end
        world=obj('World')
        local p=obj('Character')
        local children={GetArrayNum=function(self)return #self end}
        p.RootComponent=obj('Capsule');p.RootComponent.AttachChildren=children
        local log,actors={},{}
        function FindAllOf()return actors end
        local env={scope=function()end,pc={Pawn=p},valid=function(o)return o~=nil end,
         rows={packs={{id='TA-VEH',sha256=string.rep('a',64)}}},
         report=function(s)log[#log+1]=s end}
        local function replica()
         local a,c=obj('SkeletalMeshActor'),obj('Mesh')
         a.RootComponent,a.SkeletalMeshComponent,c.owner=c,c,a
         function a:GetAttachParentActor()return p end
         function c:GetAttachParent()return p.RootComponent end
         function c:GetAttachSocketName()return {ToString=function()return 'TA_VEH_aaaaaaaa_scout_flier_T1_I3' end} end
         children[#children+1]=c
         return a
        end
        local a=replica()
        local f=fleet(env,{{spec={role='scout_flier'}}},function()
         return {accepts=function(_,actor,pawn)return actor.owner==pawn end,
          prepare=function()end,find=function(_,actor)return actor.RootComponent end,
          team=function()return 1 end}
        end)
        f.prepare(world)
        f.refresh();f.refresh()
        assert(not f.lookup(p) and #log==1 and log[1]=='VEHICLE_BIND_WAIT|owner_pending')
        a.owner=p
        f.refresh();assert(f.lookup(p).actor==a)
        actors[1]=a
        f.refresh();assert(f.lookup(p).actor==a)
        replica().owner=p
        f.refresh();assert(not f.lookup(p))
        """)
