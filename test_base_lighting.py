from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


SOURCE = Path(__file__).resolve().with_name('lua') / 'client.lua'


class BaseLightingTests(unittest.TestCase):
    def test_draft_bakes_follow_independent_replicated_circuits(self):
        source = SOURCE.read_text(encoding='utf-8')
        factory = source.split('local configure_draft_interior_lighting=', 1)[1]
        block = factory.split('\nend)()', 1)[0] + '\nend)()'
        lua = LuaRuntime()
        lua.execute('''
local ident=0
local function object(record)
 ident=ident+1
 local key=ident
 record.GetAddress=function() return key end
 return record
end
world=object({})
local package='/Game/Maps/Community/DraftT2001/Arena_DraftT2001_P.Arena_DraftT2001_P:'
local mesh='/Game/Community/T2Interiors/SM_Room.SM_Room'
local short='M_T2Baked_'..string.rep('a',32)
local material='/Game/Community/T2ModelTextures/'..short..'.'..short
local function generator(x)
 return object({r_TeamId=1,online=true,x=x,
  GetClass=function() return {GetFullName=function()
   return 'BlueprintGeneratedClass /Game/Topaz/Game/Objectives/BP_Objective_Generator.BP_Objective_Generator_C'
  end} end, GetWorld=function() return world end,
  K2_GetActorLocation=function(self) return {X=self.x,Y=10,Z=23} end,
  IsOnline=function(self) return self.online end})
end
gen1,gen2,gen3=generator(0),generator(200),generator(2400)
local function room(name)
 local base=object({GetFullName=function() return 'Material '..material end})
 local slots={}
 for index=0,332 do slots[index]=base end
 local actor=object({GetWorld=function() return world end,
  GetFullName=function() return 'StaticMeshActor '..package..'PersistentLevel.'..name end})
 actor.StaticMeshComponent=object({
  assigned=slots,StaticMesh={GetFullName=function() return 'StaticMesh '..mesh end},
  GetOwner=function() return actor end, GetMaterial=function(self,index) return self.assigned[index] end,
  SetMaterial=function(self,index,instance) self.assigned[index]=instance end})
 return actor.StaticMeshComponent,actor
end
local a,b
east,a=room('East')
west,b=room('West')
function FindAllOf() return {a,b} end
function valid(value) return value~=nil end
function FName(value) return value end
events={}
function report(value) events[#events+1]=value end
function loaded()
 return {CreateDynamicMaterialInstance=function()
  return object({SetScalarParameterValue=function(self,_,value) self.value=value end,
                 K2_GetScalarParameterValue=function(self) return self.value end})
 end}
end
local registry={GetArrayNum=function(self) return #self end}
registry[1]={Get=function() return gen3 end}
registry[2]={Get=function() if replicated then return gen1 end end}
registry[3]={Get=function() return gen2 end}
function duplicate_registrations()
 registry[4]=registry[1]
 registry[5]=registry[2]
 registry[6]=registry[3]
end
gs=object({r_Generators=registry,GetWorld=function() return world end,
 GetFullName=function() return 'GameState '..package..'PersistentLevel.GameState' end})
local function provider(group, x)
 return {role='generator',team=1,power_group=group,anchor_position_cm={x,0,0}}
end
local function binding(actor,group)
 local materials={}
 for index=0,332 do
  if index~=1 then materials[#materials+1]={slot=index,asset=material} end
 end
 return {actor=actor,asset=mesh,power_group=group,materials=materials}
end
mapDefinitions={DraftT2001={world=package,interior_power={
 entries={provider('T2Group11',0),provider('T2Group11',200),provider('T2Group12',2400)},
 groups={T2Group11={mode='generators',team=1},T2Group12={mode='generators',team=1}},
 interiors={binding('East','T2Group11'),binding('West','T2Group12')}
}}}
''')
        lua.globals().tick = lua.execute('return ' + block.strip())
        self.assertTrue(lua.execute('''
tick(gs)
assert(#events==0 and east.assigned[0].value==nil)
replicated=true; tick(gs)
assert(#events==2 and east.assigned[0].value==0 and west.assigned[0].value==0)
duplicate_registrations()
gen1.online=false; tick(gs)
assert(#events==2 and east.assigned[0].value==0)
gen2.online=false; tick(gs)
assert(#events==3 and east.assigned[0].value==1 and west.assigned[0].value==0)
for index=2,332 do assert(east.assigned[index].value==1 and west.assigned[index].value==0) end
assert(east.assigned[1].value==nil and west.assigned[1].value==nil)
gen2.x=2399; gen3.online=false; tick(gs)
assert(#events==3 and west.assigned[0].value==0)
gen2.x=200; gen2.online=true; tick(gs)
assert(#events==5 and east.assigned[0].value==0 and west.assigned[0].value==1)
for index=2,332 do assert(east.assigned[index].value==0 and west.assigned[index].value==1) end
return true
'''))

    def test_tagged_lights_follow_replicated_team_power(self):
        source = (Path(__file__).parent / 'lua/client.lua').read_text(encoding='utf8')
        start = source.index('local configure_base_lighting=(function()')
        end = source.index('local configure_water=', start)
        LuaRuntime().execute('''
local world={GetAddress=function()return 1 end}
local wrong={GetAddress=function()return 2 end}
local actors,reports={},{}
local function keep(actor) return actor end
local scans=0
local valid=function(object)return object~=nil end
local report=function(line)reports[#reports+1]=line end
local mapDefinitions={OptOut={world='/Game/OptOut.Test:',emergency_lighting=false}}
FName=function(name)return name end
FindAllOf=function(class)assert(class=='Actor');scans=scans+1;return actors end
local function light(tag,owner,map)
 local body={SetVisibility=function(self,on)self.visible=on end}
 local actor={LightComponent=body,GetWorld=function()return owner or world end,
              GetFullName=function()return 'PointLight /Game/'..(map or 'Test')..'.Test:PersistentLevel.Lamp' end,
              ActorHasTag=function(_,name)return name==tag end,
              SetActorHiddenInGame=function(self,hidden)self.hidden=hidden end}
 function actor:GetAddress() return self end
 function body:GetAddress() return self end
 function body:GetOwner() return actor end
 actors[#actors+1]=actor
 return actor
end
local function generator(team,id)
 return {r_TeamId=team,online=true,GetWorld=function()return world end,GetAddress=function()return id end,
         IsOnline=function(self)return self.online end}
end
local function weak(actor)return {Get=function()return actor end} end
local function state(map,refs)
 return {GetWorld=function()return world end,GetAddress=function()return map end,
         GetFullName=function()return 'GameState /Game/'..map..'.Test:PersistentLevel.GS' end,r_Generators=refs}
end
''' + source[start:end] + '''
local n1,a1=light('CwPwr_T1_Normal'),light('CwPwr_T1_Alarm')
local n2,a2=light('CwPwr_T2_Normal'),light('CwPwr_T2_Alarm')
local always=light('Amber')
local foreign=light('CwPwr_T1_Normal',wrong)
local first,second,opponent=generator(1,101),generator(1,102),generator(2,103)
local refs={weak(first),weak(second),weak(opponent),GetArrayNum=function(self)return #self end}
local match=state('Test',refs)
configure_base_lighting(match)
assert(n1.LightComponent.visible and not a1.LightComponent.visible and n2.LightComponent.visible and not a2.LightComponent.visible)
first.online=false
configure_base_lighting(match)
assert(n1.LightComponent.visible and #reports==2)
second.online=false
configure_base_lighting(match)
assert(n1.hidden and not n1.LightComponent.visible and not a1.hidden and a1.LightComponent.visible)
assert(n2.LightComponent.visible and not a2.LightComponent.visible and #reports==3)
second.online=true
configure_base_lighting(match)
assert(n1.LightComponent.visible and not a1.LightComponent.visible and #reports==4 and scans==1)
assert(always.hidden==nil and foreign.hidden==nil)
local ln,la=light('CwPwr_T1_Normal',nil,'Late'),light('CwPwr_T1_Alarm',nil,'Late')
second.online=false
refs[2]=weak(nil)
local late=state('Late',refs)
configure_base_lighting(late)
assert(ln.hidden==nil and la.hidden==nil)
refs[2]=weak(second)
configure_base_lighting(late)
assert(ln.hidden and not la.hidden)
local zn,za=light('CwPwr_T1_Normal',nil,'Zero'),light('CwPwr_T1_Alarm',nil,'Zero')
configure_base_lighting(state('Zero',{GetArrayNum=function()return 0 end}))
assert(zn.LightComponent.visible and not za.LightComponent.visible)
configure_base_lighting(state('OldMap',nil))
configure_base_lighting(state('OptOut',nil))
assert(scans==4)
''')

    def test_tagged_mesh_steady_light_and_blink_follow_team_power(self):
        source = (Path(__file__).parent / 'lua/client.lua').read_text(encoding='utf-8')
        block = source.split('local configure_base_lighting=', 1)[1].split('local configure_water=', 1)[0]
        lua = LuaRuntime()
        lua.execute('''
world={GetAddress=function() return 1 end}
other={GetAddress=function() return 2 end}
mapDefinitions={}
function valid(obj) return obj~=nil end
function keep(actor) return actor end
function report() end
function FName(s) return s end
function actor(world,tags,light)
 local a={Tags=tags}
 tags.GetArrayNum=function() return #tags end
 function a:GetWorld() return world end
 function a:GetFullName() return 'Actor /Game/Test:PersistentLevel.Test' end
 function a:ActorHasTag(tag)
  for _,value in ipairs(tags) do if value==tag then return true end end
  return false
 end
 function a:SetActorHiddenInGame(hidden) self.hidden=hidden end
 function a:GetAddress() return self end
 if light then
  a.LightComponent={SetVisibility=function(self,on) self.visible=on end,
                    GetAddress=function(self) return self end,GetOwner=function() return a end}
 end
 return a
end
normal=actor(world,{'CwPwr_T1_Normal'},false)
steady=actor(world,{'CwPwr_T1_Alarm'},true)
blink=actor(world,{'CwPwr_T1_Alarm','CwBlink'},false)
fast=actor(world,{'CwPwr_T1_Alarm','CwBlink_250'},true)
enemy=actor(world,{'CwPwr_T2_Alarm','CwBlink'},false)
mixed=actor(world,{'CwPwr_T1_Alarm','CwPwr_T1_Normal'},false)
foreign=actor(other,{'CwPwr_T1_Alarm','CwBlink'},false)
FindAllOf=function() return {normal,steady,blink,fast,enemy,mixed,foreign} end
local generator={r_TeamId=1,GetAddress=function() return 2 end,GetWorld=function() return world end,
                 IsOnline=function() return powered end}
gs={r_Generators={{Get=function() return generator end},GetArrayNum=function() return 1 end},
    GetAddress=function() return 3 end,GetWorld=function() return world end,
    GetFullName=function() return 'GameState /Game/Test:PersistentLevel.GameState' end,
    GetServerWorldTimeSeconds=function() return now end}
''')
        tick = lua.execute('return ' + block.strip())
        lua.globals().tick = tick
        self.assertTrue(lua.execute('''
powered=true; now=10; tick(gs)
assert(normal.hidden==false and steady.hidden and blink.hidden and fast.hidden and enemy.hidden)
powered=false; now=12; tick(gs)
assert(normal.hidden and not steady.hidden and steady.LightComponent.visible)
assert(not blink.hidden and not fast.hidden)
now=12.25; tick(gs)
assert(not blink.hidden and fast.hidden and not fast.LightComponent.visible)
now=12.5; tick(gs)
assert(blink.hidden and not fast.hidden)
assert(enemy.hidden and mixed.hidden==nil and foreign.hidden==nil)
powered=true; now=13; tick(gs)
assert(not normal.hidden and steady.hidden and blink.hidden and fast.hidden)
powered=false; now=15; tick(gs)
assert(not blink.hidden and not fast.hidden)
return true
'''))

    # FIX(base-lighting-tag-filter) T3FrontEndClient#1146: actors with an empty tag list are passed over first.
    SCENE = '''
world={GetAddress=function() return 1 end}
other={GetAddress=function() return 2 end}
mapDefinitions={}
calls=0
function valid(obj) return obj~=nil end
function keep(actor) return actor end
function report() end
function FName(s) return s end
local function list(tags)
 if tags==nil then return nil end
 tags.GetArrayNum=function() return #tags end
 return tags
end
function actor(owner,tags,light,answers)
 local a={Tags=list(tags),answers=answers or tags}
 function a:GetAddress() return self end
 function a:GetWorld() calls=calls+1 return owner end
 function a:GetFullName() calls=calls+1 return 'Actor /Game/Test:PersistentLevel.Test' end
 function a:ActorHasTag(tag)
  calls=calls+1
  for _,value in ipairs(self.answers or {}) do if value==tag then return true end end
  return false
 end
 function a:SetActorHiddenInGame(hidden) self.hidden=hidden end
 if light then
  a.LightComponent={SetVisibility=function(self,on) self.visible=on end,
                    GetAddress=function(self) return self end,GetOwner=function() return a end}
 end
 return a
end
scene={
 actor(world,{'CwPwr_T1_Normal'},true), actor(world,{'CwPwr_T1_Alarm'},true),
 actor(world,{'CwPwr_T1_Alarm','CwBlink'},false), actor(world,{'CwPwr_T2_Normal','Amber'},true),
 actor(world,{'CwPwr_T2_Alarm','CwBlink_250'},true), actor(world,{'Amber'},true),
 actor(world,{'CwPwr_T1_Alarm','CwPwr_T1_Normal'},false), actor(other,{'CwPwr_T1_Normal'},true),
 -- a tag list that cannot be read keeps the full check
 actor(world,nil,true,{'CwPwr_T2_Alarm'}),
}
for i=1,20 do scene[#scene+1]=actor(world,{},i%2==0) end
FindAllOf=function(class) assert(class=='Actor') return scene end
local generators={}
for team=1,2 do
 generators[team]={r_TeamId=team,GetAddress=function() return 10+team end,GetWorld=function() return world end,
                   IsOnline=function() return power[team] end}
end
gs={r_Generators={{Get=function() return generators[1] end},{Get=function() return generators[2] end},
    GetArrayNum=function() return 2 end},
    GetAddress=function() return 3 end,GetWorld=function() return world end,
    GetFullName=function() return 'GameState /Game/Test:PersistentLevel.GameState' end,
    GetServerWorldTimeSeconds=function() return now end}
'''

    def lit_scene(self, source):
        block = source.split('local configure_base_lighting=', 1)[1].split('local configure_water=', 1)[0]
        lua = LuaRuntime()
        lua.execute(self.SCENE)
        lua.globals().tick = lua.execute('return ' + block.strip())
        return lua.execute('''
local seen={}
for step,state in ipairs({{true,true},{false,true},{true,false},{false,false}}) do
 power=state; now=10+step; tick(gs)
 for i,a in ipairs(scene) do
  seen[#seen+1]=step..':'..i..':'..tostring(a.hidden)..':'..tostring(a.LightComponent and a.LightComponent.visible)
 end
end
return table.concat(seen,' ')
''')

    @staticmethod
    def without_tag_filter(source):
        return source.replace("if not (names and names:GetArrayNum()==0)\n      and same_world", "if same_world")

    def test_guard_the_tag_filter_finds_the_same_lights_as_before(self):
        source = SOURCE.read_text(encoding='utf-8')
        before = self.without_tag_filter(source)
        self.assertNotEqual(before, source)
        old, now = self.lit_scene(before), self.lit_scene(source)
        self.assertEqual(now, old)
        self.assertIn('1:1:false:true', now)  # sanity: the scene switches lights at all

    def untagged_calls(self, source):
        block = source.split('local configure_base_lighting=', 1)[1].split('local configure_water=', 1)[0]
        lua = LuaRuntime()
        lua.execute(self.SCENE)
        lua.globals().tick = lua.execute('return ' + block.strip())
        return lua.execute('''
-- Only the untagged actors are left, and calling any of them counts.
for i=#scene,1,-1 do if not scene[i].Tags or #scene[i].Tags>0 then table.remove(scene,i) end end
assert(#scene==20)
power={true,true}; now=1; calls=0; tick(gs)
return calls
''')

    def test_guard_an_untagged_actor_gets_no_world_name_or_tag_call(self):
        self.assertEqual(self.untagged_calls(SOURCE.read_text(encoding='utf-8')), 0)

    def test_undo_proof_the_untagged_guard_fails_without_the_filter(self):
        source = SOURCE.read_text(encoding='utf-8')
        undone = self.without_tag_filter(source)
        self.assertNotEqual(undone, source)
        self.assertGreater(self.untagged_calls(undone), 0)


class BakedMaterialPathTests(unittest.TestCase):
    def test_baked_materials_are_accepted_at_the_root_or_in_a_cook_folder(self):
        # The Map Tool keeps today's cook at the T2ModelTextures root and puts a changed cook in C<12 hex>
        # (shared_assets.py), so a test and a stable version of a map can use different cooks side by side.
        source = SOURCE.read_text(encoding='utf-8')
        start = source.index('-- At the T2ModelTextures root')
        end = source.index("'draft_interior_lighting_material'", start)
        condition = source[start:end].split('\n', 1)[1].strip().removeprefix('and ').rstrip(',')
        lua = LuaRuntime()
        accepts = lua.eval('function(asset) local row={asset=asset} return (' + condition + ') ~= nil end')
        name = 'M_T2Baked_' + 'a' * 32
        for folder, expected in (('', True), ('C0123456789ab/', True), ('C0123456789a/', False),
                                 ('E2/', False), ('Other/', False)):
            with self.subTest(folder=folder):
                self.assertIs(accepts(f'/Game/Community/T2ModelTextures/{folder}{name}.{name}'), expected)
        self.assertFalse(accepts(f'/Game/Community/T2Interiors/{name}.{name}'))
