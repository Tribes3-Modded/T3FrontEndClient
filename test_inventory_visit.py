"""Inventory visits play a single use_enter on the checked mesh, never on proximity (#642)."""
import unittest

import asset_pack_contract as contract
import asset_packs
from test_asset_pack_roles import actor, neutral_rows
import test_asset_packs as packs

ROOT = '/Game/Community/AssetPacks/TA/BASE'
ROLE = 'inventory_station'


def model(name):
    return dict(mesh=ROOT + '/SK_' + name, mesh_kind='skeletal', animation={
        'sequences': [dict(name='Open', asset=ROOT + '/A_' + name, length=1.67)],
        'triggers': [dict(event='use_enter', play='Open')]})


def read(base, team):
    entry = dict(model=base, team_variants={'1': {'model': team}})
    return asset_packs._model({'roles': {ROLE: entry}}, ROLE, ROOT)


class InventoryAnimationTests(unittest.TestCase):
    def test_delayed_inventory_entry_never_plays_immediately(self):
        base, team = model('Neutral'), model('Blue')
        team['animation']['triggers'][0]['delay'] = 0.533334
        self.assertNotIn('events', read(base, team)['teams'][0])
        self.assertIn('events', read(base, team))
        self.scene('send();assert(not a.plays and not b.plays)', team)
        for delay in (0.533334, 60, 0, -1, True, None):
            with self.subTest(delay=delay):
                base['animation']['triggers'][0]['delay'] = delay
                self.assertNotIn('events', read(base, model('Blue')))
        base = model('Neutral')
        base['animation']['triggers'].append(dict(event='use_leave', play='Open', delay=1))
        self.assertIn('events', read(base, team))

    def test_clip_belongs_to_the_selected_mesh(self):
        base, team = model('Neutral'), model('Blue')
        self.assertEqual(read(base, team)['events']['use_enter']['asset'], ROOT + '/A_Neutral')
        self.assertEqual(read(base, team)['teams'][0]['events']['use_enter']['asset'], ROOT + '/A_Blue')
        team['animation']['triggers'] *= 2
        self.assertNotIn('events', read(base, team)['teams'][0])
        for bad in ('/Game/Other/Deploy', ROOT + '/../Deploy'):
            base['animation']['sequences'][0]['asset'] = bad
            self.assertNotIn('events', read(base, team))
        self.assertNotIn('events', read(dict(model('Neutral'), mesh_kind='static'), team))

    def scene(self, command, team=None, pose='ref'):
        drawn = read(model('Neutral'), team or model('Blue'))
        drawn.update(pack='TA-BASE', version='v')
        test = packs.ClientLuaTest()
        actors = '{' + actor('S1', ROLE, 1) + ',' + actor('S2', ROLE, 255) + '}'
        setup = """
         function world:GetFullName()return 'Test World' end
         local function identify(o,id)
          o.address=id
          function o:GetAddress()return self.address end
          function o:GetFullName()return 'Test '..self.address end
          function o:GetWorld()return world end
          function o:HasAuthority()return false end
          return o
         end
         local gs=state({})
         function gs:HasAuthority()return false end
         function gs:GetAddress()return 2 end
         function gs:GetServerWorldTimeSeconds()return 10 end
         local pc=identify({},3);pc.PlayerState=identify({},4)
         function pc:IsLocalPlayerController()return true end
         local meshes={}
         for i,owner in ipairs(spawned) do
          identify(owner,i+10)
          local c=owner.added[#owner.added]
          identify(c,i+20)
          identify(c.SkeletalMesh,i+30)
          function c:GetOwner()return owner end
          function c:Play(loop)assert(loop==false);self.plays=(self.plays or 0)+1 end
          meshes[i]=c
         end
         local a,b=meshes[1],meshes[2]
         local function send(text)runtime.inventoryVisit(pc,text or 'B|S1|1|1|10000') end
         -- No display before the reference pose passes, and no delayed playback of early visits.
         send()
         runtime.tick(gs,pc);runtime.tick(gs,pc)
         assert(not a.plays and not b.plays)
        """
        log, _ = test.run_lua(contract.lua_value(neutral_rows()), '{}',
                              models=contract.lua_value({ROLE: drawn}), generators='{}', actors=actors,
                              ticks=1, after_first=setup + command, pose=pose)
        self.assertFalse([s for s in log.values() if s.startswith(('RUNTIME_ERROR', 'ASSET_PACK_INVENTORY_VISIT_'))])

    def test_guard_station_wait_uses_only_the_checked_pack_clock(self):
        self.scene("""
         assert(runtime.inventoryClock(pc,'B')==10)
         assert(not runtime.inventoryClock(pc,'Other'))
         local saved=pc.PlayerState
         pc.PlayerState=identify({},77)
         assert(not runtime.inventoryClock(pc,'B'))
         pc.PlayerState=saved
         runtime.reset()
         assert(not runtime.inventoryClock(pc,'B'))
        """)

    def test_plays_once_for_the_matching_station(self):
        self.scene("""
         send();send()
         assert(a.plays==1 and not a.bForceRefpose and a.anim:match('A_Blue%.A_Blue$'))
         assert(a.rate==1 and a.position==0 and not b.plays)
         send('B|S2|255|2|10000')
         assert(b.plays==1 and b.anim:match('A_Neutral%.A_Neutral$'))
         send('B|S1|1|3|10000');send('B|S1|1|2|10000');assert(a.plays==2)
        """)

    def test_no_fallback_to_the_wrong_clip_or_a_failed_pose(self):
        missing = model('Blue')
        missing['animation']['sequences'][0]['asset'] = ROOT + '/Missing'
        for team in (dict(model('Blue'), animation={}), missing):
            self.scene('send();assert(not a.plays)', team)
        self.scene('send();assert(not a.plays)', pose='bad')

    def test_wrong_or_stale_notice_and_recycled_component_do_nothing(self):
        self.scene("""
         for _,bad in ipairs({'C|S1|1|1|10000','B|S1|2|1|10000','B|S3|1|1|10000','B|S1|1|1|7000',
          'B|S1|1|1|12000','B|S1|1|0|10000','B|S1|1|1|10000|extra'}) do send(bad) end
         assert(not a.plays and not b.plays)
         send();assert(a.plays==1)
         function a:GetFullName()return 'Another component' end
         send('B|S1|1|2|10000');assert(a.plays==1)
        """)
        for mutation in ('pc.PlayerState=identify({},6)', 'a.SkeletalMesh=identify({},9)',
                         'function a:GetOwner()return spawned[2] end', 'runtime.reset()',
                         'function a:IsVisible()pc.address=100;return true end',
                         'function a:SetAnimation(anim)pc.address=100 end'):
            self.scene(mutation + ';send();assert(not a.plays and not b.plays)')

    def test_visual_notice_reaches_the_local_controller_only(self):
        self.scene("""
         function RegisterHook(path,pre,post) receive=post;return 1,2 end
         function StaticFindObject(path)
          return {GetFullName=function()return 'Function '..path end,
           ForEachProperty=function(_,f)
            for _,field in ipairs({{'S','StrProperty',0},{'Type','NameProperty',16},{'MsgLifeTime','FloatProperty',24}}) do
             f({GetFullName=function()return field[2]..' '..path..':'..field[1] end,
                GetOffset_Internal=function()return field[3] end})
            end
           end}
         end
         local refresh=assert(loadfile((shapes_file:gsub('asset_pack_shapes.lua','mission_boundary_warning.lua'))))()(
          {valid=valid,scope=function()end,report=report,inventoryVisit=runtime.inventoryVisit,boundary_warnings=false})
         refresh(pc,pc.PlayerState,true)
         local function deliver(who,tag)
          receive({get=function()return who end},{get=function()return 'B|S1|1|1|10000' end},
                  {get=function()return {ToString=function()return tag end} end})
         end
         deliver(identify({},103),'T3InventoryVisitV1');deliver(pc,'T3InventoryVisitV2')
         assert(not a.plays);deliver(pc,'T3InventoryVisitV1');assert(a.plays==1)
        """)
        client = (packs.ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertIn('inventoryVisit=assetPacks.inventoryVisit', client)
