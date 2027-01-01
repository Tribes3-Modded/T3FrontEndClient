"""#1158 (T3BackEndServer#1568): a pack effect's layer assets load once, then stay held for the match.

The real vehicle_anim.lua effect player on a fake engine whose collector frees every asset that no live component
points to (its StaticMesh, a material slot, or a material instance's parent), as UE's garbage collection does.
"""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


MODULE = Path(__file__).resolve().parent / 'runtime-fixes/vehicle_anim.lua'
ROOT = '/Game/Community/AssetPacks/TA/BASE/Effects/'

ENGINE = r"""
function FName(s) return s end
local serial=0
local function object(name)
 serial=serial+1
 local o={name=name,id=serial}
 function o:GetAddress() return self.id end
 function o:GetFullName() return self.name end
 return o
end
function valid(o) return o~=nil and not o.dead end
registry,loads,components,events={},{},{},{}
local class=object('Class /Script/Engine.StaticMeshComponent')
function StaticFindObject(path)
 if path=='/Script/Engine.StaticMeshComponent' then return class end
 local o=registry[path]
 if valid(o) then return o end
end
local function load(path)
 loads[#loads+1]=path
 if onLoad then local f=onLoad;onLoad=nil;f() end
 local kind=path:find('/SM_',1,true) and 'StaticMesh' or 'Material'
 local o=object(kind..' '..path)
 registry[path]=o
 return o
end
world=object('World')
owner=object('Actor');owner.bReplicates=false
function owner:GetWorld() return world end
function owner:AddComponentByClass(c,manual,t,defer)
 assert(c==class and manual and not defer)
 local p=object('StaticMeshComponent');components[#components+1]=p;p.visible=true
 function p:GetOwner() return owner end
 function p:SetVisibility(v,propagate) assert(propagate==false);self.visible=v end
 function p:SetCollisionEnabled(m) self.collision=m end
 function p:SetGenerateOverlapEvents(v) self.overlaps=v end
 function p:SetCastShadow(v) self.shadow=v end
 function p:SetMobility(m) self.mobility=m end
 function p:SetStaticMesh(m)
  if onMesh then local f=onMesh;onMesh=nil;f() end
  if failMeshOnce then failMeshOnce=false;return false end;self.mesh=m;return true
 end
 function p:SetMaterial(i,m) if failHold then error('no material slot') end;self.slots=self.slots or {};self.slots[i]=m end
 function p:K2_SetWorldLocation(v) self.pos=v end
 function p:SetBoundsScale(s) end
 function p:K2_DestroyComponent(a) assert(a==owner);self.dead=true end
 function p:CreateDynamicMaterialInstance(i,m,n)
  local mid=object('MaterialInstanceDynamic');mid.parent=m
  function mid:SetScalarParameterValue(k,v) end
  function mid:SetVectorParameterValue(k,v) end
  self.mid=mid
  return mid
 end
 return p
end
-- The collector: an asset lives while a live component points to it.
function collect()
 local kept={}
 for _,c in ipairs(components) do
  if not c.dead then
   if c.mesh then kept[c.mesh]=true end
   for _,m in pairs(c.slots or {}) do kept[m]=true end
   if c.mid then kept[c.mid.parent]=true end
  end
 end
 for _,o in pairs(registry) do if not kept[o] then o.dead=true end end
end
function holders()
 local n=0
 for _,c in ipairs(components) do if not c.dead and c.slots then n=n+1 end end
 return n
end
function shown()
 local n=0
 for _,c in ipairs(components) do if not c.dead and c.visible then n=n+1 end end
 return n
end
env={effectsOnly=true,valid=valid,world=world,load=load,report=function(s) events[#events+1]=s end}
"""


def flash(layers=4):
    rows = ',\n'.join(f"{{mesh='{ROOT}SM_Flash{i}.SM_Flash{i}',material='{ROOT}M_Flash{i}.M_Flash{i}'}}"
                      for i in range(layers))
    return ("row={duration_s=1.0,start_parameter='Effect start',units_per_metre=52,layers={" + rows + "}}\n")


class EffectAssetsHeld(unittest.TestCase):
    def run_lua(self, script, source=None):
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(ENGINE)
        module = MODULE.read_text(encoding='utf-8') if source is None else source
        lua.globals().player = lua.execute(module)(lua.globals().env)
        lua.execute(flash() + script)
        return lua.globals()

    # The turret's muzzle flash: fired, faded, collected, fired again.
    AGAIN = """
        assert(player.play(row,owner,{X=1,Y=2,Z=3},{W=1,X=0,Y=0,Z=0},1,0))
        assert(#loads==8,'first play loads its 8 assets')
        player.tick(2);collect()
        assert(player.play(row,owner,{X=1,Y=2,Z=3},{W=1,X=0,Y=0,Z=0},1,3))
        assert(#loads==8,'loaded '..(#loads-8)..' again')
    """

    def test_guard_a_collected_effect_plays_again_without_loading(self):
        """FIX(effect-assets-held) #1158: the second play after the collector ran loads nothing."""
        self.run_lua(self.AGAIN)

    def test_guard_holders_stay_hidden_and_apart_from_the_played_layers(self):
        """FIX(effect-assets-held) #1158: one hidden, collision-free holder per distinct layer, made once; a stopped
        or expired effect never destroys one, and the played layers look and end as before."""
        g = self.run_lua("""
            player.play(row,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,0)
            assert(holders()==4 and shown()==4,'4 holders, 4 shown layers')
            for _,c in ipairs(components) do
             if c.slots then assert(c.visible==false and c.collision==0 and c.overlaps==false and c.shadow==false
                                    and c.mobility==2) end
            end
            player.tick(2)
            assert(holders()==4 and shown()==0,'the layers ended, the holders stayed')
            local r=player.play(row,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,3);player.stop(r)
            assert(holders()==4 and #components==12,'no second holder for the same layer')
        """)
        self.assertEqual(list(g.events.values()), [])

    def test_guard_a_holder_that_is_gone_is_made_again(self):
        """FIX(effect-assets-held) #1158: a destroyed holder is replaced on the next play."""
        self.run_lua("""
            player.play(row,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,0);player.tick(2)
            for _,c in ipairs(components) do if c.slots then c.dead=true end end
            collect()
            player.play(row,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,3);player.tick(5);collect()
            assert(holders()==4)
            local before=#loads
            player.play(row,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,6)
            assert(#loads==before,'held again')
        """)

    def test_guard_a_holder_that_fails_never_stops_the_effect(self):
        """FIX(effect-assets-held) #1158: the effect still plays; one line however often it fails."""
        g = self.run_lua("""
            failHold=true
            assert(player.play(row,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,0))
            assert(shown()==4)
            player.tick(2)
            assert(player.play(row,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,3))
        """)
        lines = list(g.events.values())
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith('ASSET_PACK_EFFECT_HOLD_UNAVAILABLE|'), lines)

    def test_guard_holders_stop_at_the_limit_and_the_effect_plays_on(self):
        """FIX(effect-assets-held) #1158: at most 256 holders per player; past that, one line and the effect plays."""
        g = self.run_lua("""
            for i=1,65 do
             local r={duration_s=1.0,start_parameter='Effect start',units_per_metre=52,layers={}}
             for k=1,4 do r.layers[k]={mesh='/Game/Community/AssetPacks/TA/BASE/Effects/SM_'..i..'_'..k..'.X',
                                       material='/Game/Community/AssetPacks/TA/BASE/Effects/M_'..i..'_'..k..'.X'} end
             assert(player.play(r,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,i*2),'played '..i)
             player.tick(i*2+1.5)
            end
            assert(holders()==256)
        """)
        lines = list(g.events.values())
        self.assertEqual(len(lines), 1, lines)
        self.assertIn('effect_hold_limit', lines[0])

    def test_guard_warm_holds_one_file_per_tick_and_play_then_loads_nothing(self):
        """FIX(effect-assets-held) #1158: warmed at set-up, one file per tick, so the first play loads nothing."""
        self.run_lua("""
            player.warm(row,owner);player.warm(row,owner)
            for i=1,8 do player.tick(i/10);assert(#loads==i,'tick '..i..' loaded '..#loads) end
            player.tick(1);assert(#loads==8 and holders()==4 and shown()==0)
            collect()
            assert(player.play(row,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,2))
            assert(#loads==8 and shown()==4,'the first play loaded '..(#loads-8))
        """)

    def test_guard_warm_skips_a_gone_owner_and_a_failed_file(self):
        """FIX(effect-assets-held) #1158: a warm that can't finish leaves the queue; play still loads as before."""
        g = self.run_lua("""
            local other={}
            for k,v in pairs(owner) do other[k]=v end
            player.warm(row,other);other.dead=true
            for i=1,4 do player.tick(i) end
            assert(#loads==0 and holders()==0)
            local load=env.load
            env.load=function(path) if path:find('SM_Flash0',1,true) then return nil end return load(path) end
            player.warm(row,owner)
            for i=1,12 do player.tick(10+i) end
            assert(holders()==3)
        """)
        lines = list(g.events.values())
        self.assertEqual(len(lines), 1, lines)
        self.assertIn('effect_asset=', lines[0])

    def test_guard_a_failing_holder_leaves_no_component_and_is_not_tried_again(self):
        """FIX(effect-assets-held) #1158: a holder that fails is destroyed at once; its layer isn't tried again."""
        g = self.run_lua("""
            local function alive() local n=0 for _,c in ipairs(components) do if not c.dead then n=n+1 end end return n end
            failMeshOnce=true
            assert(player.play(row,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,0))
            assert(shown()==4 and holders()==3 and alive()==7,'alive '..alive())
            player.tick(2)
            local made=#components
            for i=1,5 do player.play(row,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,2*i+1);player.tick(2*i+2) end
            assert(#components==made+20 and alive()==3,'made '..(#components-made)..', alive '..alive())
            failHold=true
            local other=row.layers[1]
            row.layers={{mesh=other.mesh..'X',material=other.material}}
            player.play(row,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,20);player.tick(22)
            player.play(row,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,23);player.tick(25)
            assert(alive()==3,'a failed material left '..(alive()-3))
        """)
        lines = list(g.events.values())
        self.assertEqual(len(lines), 1, lines)

    def test_guard_a_close_during_a_holders_set_up_leaves_nothing(self):
        """FIX(effect-assets-held) #1158: a close() from inside the engine call doesn't keep the holder it interrupted."""
        self.run_lua("""
            onMesh=function() player.close() end
            player.warm(row,owner);player.tick(1)
            for _,c in ipairs(components) do assert(c.dead,'a component outlived close()') end
            assert(not player.play(row,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,2),'a closed player played')
        """)

    def test_guard_a_close_during_the_warm_load_adds_nothing(self):
        """FIX(effect-assets-held) #1158: the warm step asks again after its file: a close that ran inside the load
        leaves no component on the owner."""
        self.run_lua("""
            onLoad=function() player.close() end
            player.warm(row,owner);player.tick(1)
            assert(#components==0,'a component was added after close()')
        """)

    def test_guard_a_holder_whose_owner_changed_is_not_kept_or_destroyed(self):
        """FIX(effect-assets-held) #1158: a component that changed owner during its set-up is neither recorded nor
        destroyed by this player, at once or at close; the failure is reported once."""
        g = self.run_lua("""
            other={GetAddress=function() return -1 end}
            onMesh=function() local c=components[#components];function c:GetOwner() return other end end
            player.warm(row,owner);player.tick(1)
            assert(#components==1 and not components[1].dead,'the other owner component was destroyed')
            player.close()
            assert(not components[1].dead,'close() destroyed the other owner component')
        """)
        self.assertEqual([e for e in g.events.values() if 'effect_hold_owner' in e],
                         ['ASSET_PACK_EFFECT_HOLD_UNAVAILABLE|effect_hold_owner'])

    def test_guard_close_lets_the_assets_go(self):
        """FIX(effect-assets-held) #1158: a closed player destroys its holders."""
        self.run_lua("""
            player.play(row,owner,{X=0,Y=0,Z=0},{W=1,X=0,Y=0,Z=0},1,0)
            player.close()
            assert(holders()==0 and shown()==0)
        """)

    def test_undo_proof_the_load_guard_fails_without_the_holders(self):
        source = MODULE.read_text(encoding='utf-8')
        undone = source.replace("   local kept,why=pcall(hold,class,r.owner.o,layer,mesh,mat)\n",
                                "   local kept,why=true\n", 1)
        self.assertNotEqual(source, undone)
        with self.assertRaises(Exception):
            self.run_lua(self.AGAIN, undone)


if __name__ == '__main__':
    unittest.main()
