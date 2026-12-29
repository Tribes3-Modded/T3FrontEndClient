"""Deploy a light turret against the actual pack scanner and collision builder."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import asset_pack_contract as apc
from test_turret_anim import TURRET_MOCK
import asset_packs

ROOT = Path(__file__).resolve().parent


class SentryTurretPackTests(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        path = ROOT / 'runtime-fixes/asset_pack_shapes.lua'
        self.lua.globals().api = self.lua.execute(path.read_text(encoding='utf-8'))
        self.lua.globals().actor, self.lua.globals().ue = self.lua.execute(TURRET_MOCK)[:2]
        entry = {'source_scale': 1.4, 'pivot': {'translation': [0, 0, 0]}, 'gameplay': {'deployed_sentry': True, 'collision': [
            {'kind': 'box', 'centre': [x, 0, 0], 'half_extent': [1, 2, 3], 'rotation': [0, 0, 0],
             'source': 'PhysicsAsset mock'} for x in range(6)]}}
        role, why = apc.role_gameplay('sentry_turret', entry)
        self.assertIsNone(why)
        rows = {'roles': {'sentry_turret': role}, 'cm_per_unit': 1.0}
        self.lua.globals().rows = self.lua.execute('return ' + apc.lua_value(rows))
        self.assertIn('sentry_turret', asset_packs.CLIENT_ROLES)
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        dispatch = source[source.index('   local packRoles=row.asset_pack_gameplay.roles'):
                          source.index("   if type(packRoles)=='table' and packRoles.base_turret then")]
        self.lua.execute("""
            world={GetAddress=function()return 11 end,GetFullName=function()return 'World A' end}
            current=world
            actor.world=world
            actor.team=1
            actor.authority=true
            actor.hp=100
            actor.kind='BlueprintGeneratedClass /Game/AI/BotPawns/BP_Turret_Deployable.BP_Turret_Deployable_C'
            function actor:GetClass() return {GetFullName=function()return self.kind end} end
            function actor:GetWorld() return self.world end
            function actor:GetFullName() return 'Turret_1' end
            function actor:GetAddress() return 42 end
            function actor:HasAuthority() return self.authority end
            function actor:GetHealth() return self.hp end
            function actor:GetTeamId() return self.team end
            function actor:K2_GetActorLocation() return {X=100,Y=20,Z=0} end
            actor.parts[1].GetOwner=function()return actor end
            calls,shown,sentries,logs=0,0,{},{}
            function FindAllOf(name)
             assert(name=='BP_Turret_Deployable_C')
             calls=calls+1
             return {actor,actor}
            end
            function report(line) logs[#logs+1]=line end
            function module() return api end
            row={asset_pack_gameplay=rows}
            env={asset_pack_gameplay=rows,asset_pack_shapes=api,load_class=ue.load_class}
            StaticFindObject=ue.load_class
            valid=ue.valid
            function show_model(map,t,id,role,placement,hide,team)
             assert(map==row and t==actor and id=='sentry_42' and role=='sentry_turret' and hide)
             assert(placement.position_cm[1]==100 and placement.rotation_xyzw[4]==1)
             shown=shown+1
             colour=team
            end
            function scan()
             sentries.next=nil
        """ + dispatch + "\nend")

    def test_live_sentry_is_built_once_with_a_known_team(self):
        self.lua.execute("""
            actor.team=-1
            scan()
            assert(#actor.added==0 and shown==0)
            actor.PlayerState={r_TeamId=2}
            scan()
            assert(#actor.added>=6,table.concat(logs))
            local count=#actor.added
            scan()
            assert(calls==3 and #actor.added==count and logs[#logs]:find('ASSET_PACK_PLACEMENT|id=sentry_42',1,true))
            assert(shown==1 and colour==2)
        """)

    def test_retail_fallback_does_not_replace_the_model(self):
        for fault, reason in (("rows.roles.sentry_turret.shapes={}", "shapes"),
                              ("function actor:K2_GetComponentsByClass()return {} end", "retail_collision")):
            with self.subTest(reason=reason):
                self.setUp()
                self.lua.execute(fault + ";scan();scan()")
                self.lua.execute("""
                    assert(shown==0 and #actor.added==0 and #logs==1,table.concat(logs))
                    assert(logs[1]:find('ASSET_PACK_COLLISION_FALLBACK',1,true),logs[1])
                """)
                self.assertIn('reason=' + reason, self.lua.globals().logs[1])

    def test_existing_pack_keeps_dormant_sentry_shapes_retail(self):
        gameplay = {'collision': [{'kind': 'box', 'centre': [0, 0, 0], 'half_extent': [1, 2, 3],
                                    'rotation': [0, 0, 0], 'source': 'PhysicsAsset mock'}]}
        entry = {'source_scale': 1.4, 'pivot': {'translation': [0, 0, 0]}, 'gameplay': gameplay}
        for value in (None, False, 1, 'true'):
            if value is not None:
                gameplay['deployed_sentry'] = value
            self.assertEqual(apc.role_gameplay('sentry_turret', entry), (None, 'turret gameplay is not built yet'))
        gameplay['deployed_sentry'] = True
        self.assertIsNotNone(apc.role_gameplay('sentry_turret', entry)[0])

    def test_recheck_team_and_health_after_location_read(self):
        for change in ('self.hp=0', 'self.team=nil', 'self.team=2'):
            with self.subTest(change=change):
                self.setUp()
                self.lua.execute("""
                    function FindAllOf()return {actor} end
                    local old=actor.K2_GetActorLocation
                    function actor:K2_GetActorLocation()
                     """ + change + """
                     return old(self)
                    end
                    scan()
                    assert(#actor.added==0 and shown==0 and #logs==0)
                """)

    def test_ineligible_sentries_are_ignored(self):
        self.lua.execute("""
            local role=rows.roles.sentry_turret
            rows.roles.sentry_turret=nil
            scan()
            assert(calls==0)
            rows.roles.sentry_turret=role
            actor.world={}
            scan()
            actor.world=world
            actor.hp=0
            scan()
            actor.hp=100
            actor.kind='Wrong'
            scan()
            assert(#actor.added==0 and shown==0 and #logs==0)
        """)
