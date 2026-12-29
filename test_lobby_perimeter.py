"""Replay the perimeter override against tagged components without a live match."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


class PerimeterTests(unittest.TestCase):
    def test_tagged_pawn_channel_and_failed_change_rollback(self):
        source = (Path(__file__).parent / 'lua/client.lua').read_text(encoding='utf-8')
        code = source.split('-- BEGIN lobby perimeter', 1)[1].split('-- END lobby perimeter', 1)[0]
        LuaRuntime().execute(code + """
            function FName(tag) return tag end
            local function object()
                return {GetAddress=tostring,GetFullName=tostring}
            end
            local world,other=object(),object()
            local function wall(w,tagged,kind)
                local actor,c=object(),{response=0,writes=0}
                function actor:GetWorld() return w end
                function actor:GetClass() return {GetFullName=function() return 'Class /Script/Engine.'..kind end} end
                function actor:ActorHasTag(tag) return tagged and tag=='T3MissionPerimeter' end
                function c:GetWorld() return w end
                function c:GetOwner() return actor end
                function c:GetCollisionObjectType() return 0 end
                function c:GetCollisionResponseToChannel(channel) assert(channel==2);return self.response end
                function c:SetCollisionResponseToChannel(channel,value)
                    assert(channel==2)
                    self.writes=self.writes+1
                    if not self.refuse then self.response=value end
                end
                actor.StaticMeshComponent,actor.CollisionComponent=c,c
                return actor,c
            end
            local box,a=wall(world,true,'TriggerBox')
            local mesh,b=wall(world,true,'StaticMeshActor')
            local prop,c=wall(world,false,'StaticMeshActor')
            local stale,d=wall(other,true,'TriggerBox')
            function FindAllOf(kind) return kind=='TriggerBox' and {box,stale} or {mesh,prop} end
            local function run(block)
                apply_perimeter(world,block,function(v) return v~=nil end,function()end,function()end)
            end
            b.refuse=true
            assert(not pcall(run,true) and a.response==0 and a.writes==2)
            b.refuse=false
            run(true)
            assert(a.response==2 and b.response==2)
            local before=a.writes
            run(true)
            assert(a.writes==before)
            run(false)
            assert(a.response==0 and b.response==0 and c.writes==0 and d.writes==0)
            function FindAllOf() return {} end
            run(true)
        """)
