"""TA generator panel endpoints from replicated health, without inferring hit locations."""
import unittest

from lupa.lua54 import LuaRuntime

import asset_pack_contract as contract
import asset_packs
from test_objective_anim import ASSET_ROOT, COMPONENT, MODULE, document


def generator():
    pack = document()
    pack['pack'] = 'TA-BASE'
    entry = pack['roles']['generator']
    entry['source_mesh'] = 'GEN_BaseGenerator.Models.SKL_STN_BaseGenerator'
    entry['model']['morph_sets'] = [{'name': 'MTS_STN_BaseGenerator',
                                     'source': 'Default__TrPowerGenerator.ObjectiveMesh.MorphSets'}]
    entry['model']['materials'] = [{'parameters': [{'name': 'SCL_Damage_' + side, 'value': 0.0}
                                                 for side in ('Back', 'Left', 'Top', 'Front', 'Right')]}]
    entry['gameplay'] = {'collision': [{'kind': 'box', 'bone': bone, 'centre': [0, 0, 0], 'half_extent': [1, 2, 3]}
                                       for bone in ('Root', 'Top', 'back', 'Front', 'Left', 'Right')]}
    return pack


class GeneratorPanelTest(unittest.TestCase):
    def test_only_named_panel_boxes(self):
        boxes = generator()['roles']['generator']['gameplay']['collision']
        self.assertEqual([contract._shape(row, 'generator').get('bone') for row in boxes],
                         [None, 'Top', 'back', 'Front', 'Left', 'Right'])
        self.assertNotIn('bone', contract._shape(boxes[1], 'sensor'))
        self.assertNotIn('bone', contract._shape(dict(boxes[1], bone='Other'), 'generator'))

    def test_reject_incomplete_or_different_art_without_losing_loop(self):
        for fault in ('bone', 'scalar', 'mesh', 'set', 'pack', 'duplicate'):
            with self.subTest(fault=fault):
                pack = generator()
                entry = pack['roles']['generator']
                parameters = entry['model']['materials'][0]['parameters']
                if fault == 'bone':
                    entry['gameplay']['collision'][1]['bone'] = 'Root'
                if fault == 'scalar':
                    parameters[2]['value'] = 1
                if fault == 'duplicate':
                    parameters.append(parameters[0])
                if fault == 'mesh':
                    entry['source_mesh'] = 'Other'
                if fault == 'set':
                    entry['model']['morph_sets'] = []
                if fault == 'pack':
                    pack['pack'] = 'T2-BASE'
                self.assertNotIn('panels', asset_packs._model(pack, 'generator', ASSET_ROOT)['loop'])

    def scene(self,pack=None, *, source=None):
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(COMPONENT)
        lua.globals().factory = lua.execute(source or MODULE.read_text(encoding='utf-8'))
        loop = asset_packs._model(pack or generator(), 'generator', ASSET_ROOT)['loop']
        lua.globals().loop = lua.table_from(loop, recursive=True)
        lua.execute("""
          FName=function(n) return n end
          local function obj(o,n)
           function o:GetAddress()return n end
           function o:GetFullName()return n end
           return o
          end
          world=obj({},'world')
          actor=obj({hp=100,online=true},'actor')
          function actor:GetWorld()return world end
          function actor:GetHealth()return self.hp end
          function actor:GetHealthMax()return 100 end
          function actor:IsOnline()return self.online end
          c=obj(component(),'component')
          c.owner=actor
          function c:GetOwner()return self.owner end
          function c:GetWorld()return world end
          obj(c.asset,'SkeletalMesh '..loop.panel_mesh)
          morphs={};scalars={};writes=0;warnings=0
          function c:SetMorphTarget(name,v,remove)
           assert(remove);morphs[name]=v;writes=writes+1
          end
          function c:GetMorphTarget(name)return morphs[name] end
          function c:SetScalarParameterValueOnMaterials(name,v)scalars[name]=v;writes=writes+1 end
          player=factory({valid=function(x)return x~=nil and not x.gone end,
            load=function(path)return obj({},'AnimSequence '..path)end,
            report=function(line)if line:find('PANELS_SKIPPED')then warnings=warnings+1 end end})
          powered=true;shown=true
          assert(player.bind('gen',c,loop,function(k)if k=='alive'then return actor.online end return powered end,
                             function()return shown end))
          function tick(hp,online)
           actor.hp=hp;actor.online=online
           player.tick(.1);player.tick(.1)
          end
          function expect(weight)
           for _,side in ipairs({'Back','Top','Left','Right','Front'}) do
            assert(morphs['SKL_STN_BaseGenerator_'..side]==weight and scalars['SCL_Damage_'..side]==weight)
           end
          end
        """)
        return lua.execute

    def test_endpoints_never_infer_partial_damage_or_replay_active(self):
        self.scene()("""
          tick(60,true);tick(0,true);tick(100,false);assert(writes==0)
          tick(0,false);expect(1);assert(writes==10)
          powered=false;tick(0,false);tick(32,true);expect(1);assert(writes==10)
          powered=true;tick(100,true);tick(100,true);expect(0);assert(writes==20)
          local plays=0
          for _,call in ipairs(c.calls)do if call[1]=='Play'then plays=plays+1 end end
          assert(plays==1 and warnings==0)
          player.stop();tick(0,false);assert(writes==20)
        """)

    def test_lose_ownership_or_failed_readback_disables_only_panels(self):
        for change in ("c.owner=nil", "c.asset={}", "world=nil", "function actor:GetHealth() c.owner=nil;return 0 end",
                       "function c:GetMorphTarget()return 0 end"):
            with self.subTest(change=change):
                self.scene()(change + """
                  tick(0,false);tick(0,false);assert(warnings==1 and writes<=1 and next(scalars)==nil)
                  assert(player.scale('gen')<1 and player.scale('gen')>0)
                """)

    def test_failed_deformation_can_still_clear_on_repair(self):
        for method in ('SetMorphTarget', 'GetMorphTarget', 'SetScalarParameterValueOnMaterials'):
            with self.subTest(method=method):
                self.scene()(f"""
                  tick(100,true);assert(writes==0)
                  local previous=c.{method}
                  function c:{method}(name,...)
                   if name:find('Front') then self.{method}=previous;error('transient') end
                   return previous(self,name,...)
                  end
                  tick(0,false);assert(warnings==1 and writes>0)
                  local failed=writes
                  tick(0,false);tick(25,true);assert(writes==failed)
                  tick(100,true);expect(0);assert(writes==failed+10 and warnings==1)
                """)

    def events(self, *, source=None):
        run = self.scene(source=source)
        client = (MODULE.parents[1] / 'lua/client.lua').read_text(encoding='utf-8')
        helpers = client[client.index(' local function remember(o)'):client.index(' local function bind_station(item)')]
        route = client[client.index(' local function observe_stations'):client.index(' local function play_visit')]
        run("""
          actor.r_TeamId=1
          function actor:HasAuthority()return false end
          local function viewerObject(id)
           local t={}
           function t:GetAddress()return id end
           function t:GetFullName()return 'Test '..id end
           function t:GetWorld()return world end
           function t:HasAuthority()return false end
           return t
          end
          clock=10
          gs=viewerObject(5);pc=viewerObject(6);pc.PlayerState=viewerObject(7)
          function gs:GetServerWorldTimeSeconds()return clock end
          function pc:IsLocalPlayerController()return true end
          local world='world'
          local function valid(x)return x~=nil end
          local objectives=player
          local role={panel_response={}}
          local descriptors={B={asset_pack_gameplay={roles={generator=role}}}}
        """ + helpers + route + """
          observe_stations(gs,pc,descriptors.B)
          send=generatorPanels
          function disable()role.panel_response=nil end
          function front(m,s) assert(morphs.SKL_STN_BaseGenerator_Front==m and scalars.SCL_Damage_Front==s) end
          one='B|gen|1|1|10000|8000|0,0|5000,2500|0,0|0,0|0,0'
          two='B|gen|1|2|10000|7000|2500,1250|5000,2500|0,0|0,0|0,0'
          repair='B|gen|1|3|10000|8000|1250,625|3750,1875|0,0|0,0|0,0'
        """)
        return run

    def panel_notice(self, change, *, source=None):
        # The message can arrive between two map ticks. Count reads as well as panel writes.
        run = self.events(source=source)
        run("""
          tick(80,true);send(pc,one);front(.5,.25);assert(writes==10)
          tick(70,true);reads=0
          function c:GetOwner()reads=reads+1;return actor end
        """)
        return run(change + ';send(pc,two);return reads,writes')

    def test_guard_panel_notice_checks_the_bound_component_before_reading_its_owner(self):
        for change in ('shown=false', 'c.gone=true', "function c:GetFullName()return 'Other component' end",
                       "function c:GetAddress()return 'other' end"):
            with self.subTest(change=change):
                self.assertEqual(self.panel_notice(change), (0, 10))

    def test_guard_panel_notice_rechecks_display_after_reading_health(self):
        change = "function actor:GetHealth() shown=false;return self.hp end"
        reads, writes = self.panel_notice(change)
        self.assertGreater(reads, 0)
        self.assertEqual(writes, 10)

    def test_undo_panel_notice_guard_reaches_the_owner_after_a_display_change(self):
        source = MODULE.read_text(encoding='utf-8')
        guard = 'if not current(id,item) or not matches(c,state.component) then return end'
        self.assertEqual(source.count(guard), 1)
        reads, writes = self.panel_notice('shown=false', source=source.replace(guard, ''))
        self.assertGreater(reads, 0)
        self.assertEqual(writes, 10)  # The second check after reading health still blocks the writes.
        later = 'if not current(id,item) then return end\n  local function check()'
        self.assertEqual(source.count(later), 1)
        _, writes = self.panel_notice('shown=false', source=source.replace(guard, '').replace(later, 'local function check()'))
        self.assertEqual(writes, 20)

    def test_guard_panel_world_changed_while_reading_health(self):
        self.events()("""
          tick(80,true);send(pc,one);assert(writes==10)
          tick(70,true)
          function actor:GetHealth() function c:GetWorld()return nil end;return self.hp end
          send(pc,two);assert(writes==10)
        """)

    def test_apply_independent_morph_and_material_and_repair(self):
        self.events()("""
          tick(80,true);send(pc,one);front(.5,.25);assert(writes==10)
          send(pc,one);assert(writes==10)
          tick(70,true);send(pc,two);front(.5,.25)
          assert(morphs.SKL_STN_BaseGenerator_Back==.25 and scalars.SCL_Damage_Back==.125)
          tick(80,true);send(pc,repair);front(.375,.1875)
          assert(morphs.SKL_STN_BaseGenerator_Back==.125 and scalars.SCL_Damage_Back==.0625)
          send(pc,one);front(.375,.1875)
          tick(100,true);expect(0)
          local plays=0
          for _,row in ipairs(c.calls)do if row[1]=='Play'then plays=plays+1 end end
          assert(plays==1 and warnings==0)
        """)

    def test_require_matching_health_viewer_art_source_and_packet(self):
        self.events()("""
          tick(70,true);send(pc,one);tick(80,true)
          send(gs,one);clock=14;send(pc,one);clock=10
          for _,bad in ipairs({'C'..one:sub(2),one:gsub('gen','unknown'),one:gsub('gen|1','gen|2'),
            one:gsub('5000','10001'),one:gsub('2500','-1'),one..'|1,1',one:sub(1,-5),one..'|'}) do
           send(pc,bad)
          end
          assert(writes==0);send(pc,one);front(.5,.25)
        """)
        for change in ('disable()', 'player.stop()', 'actor.r_TeamId=2', 'pc.PlayerState=nil', 'c.asset={}',
                       'function actor:HasAuthority()return true end'):
            with self.subTest(change=change):
                self.events()('tick(80,true);' + change + ';send(pc,one);assert(writes==0)')

    def test_source_rate_eases_full_restore_without_restarting(self):
        pack = generator()
        pack['sources'] = [{'name': 'synthetic', 'sha256': '1' * 64}]
        pack['roles']['generator']['model']['panel_response'] = dict(
            source_sha256='1' * 64, source_health=12000, max_morph_damage=250, spread_divisor=6,
            shield_fraction=.8, restore_speed=8,
            citations={k: 'fixture' for k in ('hit', 'repair', 'all', 'threshold', 'curve')})
        self.scene(pack)("""
          tick(0,false);expect(1)
          actor.hp=100;actor.online=true
          player.tick(.0625);expect(.5)
          player.tick(.0625);expect(.25)
          player.tick(.125);expect(0)
          assert(warnings==0 and writes==40)
        """)

    def test_visual_dispatch_both_copies(self):
        for path in ('lua/client.lua', 'runtime-fixes/mission_boundary_warning.lua'):
            source = (MODULE.parents[1] / path).read_text(encoding='utf8')
            start = source.index('local visual=tag==')
            end = source.index('if receive and same(row.ps:GetWorld(),row.world) then', start)
            select = LuaRuntime().execute('return function(tag) local row,env={visualsOnly=true},{generatorPanels=1}\n'
                                          + source[start:end] + 'return receive end end')
            self.assertEqual(select('t3generatorpanelsv1'), 1)
            self.assertIsNone(select('t3generatorpanelsv2'))
        self.assertIn('generatorPanels=assetPacks.generatorPanels', (MODULE.parents[1] / 'lua/client.lua').read_text(
            encoding='utf8'))
