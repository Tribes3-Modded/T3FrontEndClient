"""Starter #776: state meshes on checked pack models, using the real pack runtime."""
import json
import unittest
from unittest import mock

import asset_pack_contract as apc
import asset_packs
import test_asset_packs as fixtures


ROOT = '/Game/Community/AssetPacks/TA/BASE'


def model():
    return dict(mesh=ROOT + '/Live', mesh_kind='skeletal',
                states={'destroyed': {'mesh': ROOT + '/Down'}, 'unpowered': {'mesh': ROOT + '/Off'}})


class ModelStatesTest(unittest.TestCase):
    run_lua = fixtures.ClientLuaTest.run_lua
    rows = fixtures.ClientLuaTest.rows
    station_rows = fixtures.PlainActorClientTest.station_rows

    def test_checked_paths_only(self):
        entry = dict(model=model())
        drawn = asset_packs._drawn('generator', entry, entry['model'], ROOT)
        self.assertEqual(drawn['states'], {'destroyed': ROOT + '/Down.Down', 'unpowered': ROOT + '/Off.Off'})
        for bad in ('/Game/Topaz/Fake', ROOT + '2/Fake', ROOT + '/../Fake', None, {}):
            entry['model']['states']['destroyed']['mesh'] = bad
            self.assertEqual(asset_packs._drawn('generator', entry, entry['model'], ROOT)['states'],
                             {'unpowered': ROOT + '/Off.Off'})
        role = json.loads(fixtures.DATA)['roles']['generator']
        self.assertNotIn('states', asset_packs._drawn('generator', role, role['model'], ROOT))

    def test_team_meshes_keep_their_own_states(self):
        team = model()
        team['mesh'] = ROOT + '/Team'
        team['states'] = {'destroyed': {'mesh': ROOT + '/TeamDown'}}
        entry = dict(model=model(), team_variants={'1': {'model': team}})
        drawn = asset_packs._drawn('generator', entry, entry['model'], ROOT)
        self.assertEqual(drawn['teams'][0]['states'], {'destroyed': ROOT + '/TeamDown.TeamDown'})
        self.simulate(drawn, """
            [4]=function() assert(visual.mesh.path==root..'/Team.Team');owner.hp=0 end,
            [5]=function() assert(visual.mesh.path==root..'/TeamDown.TeamDown');owner.hp=100 end,
            [6]=function() assert(visual.mesh.path==root..'/Team.Team') end
        """)

    def simulate(self, drawn, steps, extra='', *, station=False):
        role = 'vehicle_station' if station else 'generator'
        init = """
            local g=generators[1]
            g.hp=100;g.online=true
            function g:IsOnline() return self.online end
            function g:GetHealth() return self.hp end
            function g:GetWorld() return world end
            local actor=STATION and spawned[1] or g
            function actor:GetWorld() return world end
            if actor~=g then function actor:GetAddress() return 701 end end
            local mesh=actor.added[#actor.added]
            function mesh:GetOwner() return actor end
            function mesh:GetWorld() return world end
            root=ROOT
            owner=g;visual=mesh
            local set=mesh.SetSkinnedAssetAndUpdate
            changes=0
            function mesh:SetSkinnedAssetAndUpdate(m,b) changes=changes+1;set(self,m,b) end
        """.replace('STATION', 'true' if station else 'false').replace('ROOT', repr(ROOT))
        generators = """(function()
            local g=generator(1,1000,2000,250)
            function g:GetFullName() return 'Generator A' end
            return {g}
        end)()"""
        log, _ = self.run_lua(self.station_rows() if station else self.rows(), fixtures.ClientLuaTest.LAYOUT,
                              models=apc.lua_value({role: drawn}), generators=generators, ticks=10,
                              actors=fixtures.PlainActorClientTest.ACTORS if station else 'nil',
                              radars='{radar(1,1000,2000,300)}' if station else '{}',
                              after_first=init + extra, steps='{' + steps + '}')
        lines = list(log.values())
        self.assertFalse([s for s in lines if s.startswith('RUNTIME_ERROR')], lines)
        return lines

    def test_generator_priority_and_repair(self):
        self.simulate(self.drawn(), """
            [4]=function() assert(changes==0);owner.online=false end,
            [5]=function() assert(visual.mesh.path==root..'/Down.Down');owner.online=true;owner.hp=0 end,
            [6]=function() assert(changes==1);owner.hp=100 end,
            [7]=function() assert(visual.mesh.path==root..'/Live.Live');assert(visual.visible and visual.enabled==0) end,
            [9]=function() assert(changes==2) end
        """)

    def drawn(self):
        return asset_packs._drawn('generator', {}, model(), ROOT)

    def test_power_component_downed_and_restored(self):
        self.simulate(self.drawn(), """
            [4]=function() owner.PoweredComp.r_bGeneratorPowered=false end,
            [5]=function() assert(visual.mesh.path==root..'/Off.Off');owner.PoweredComp.r_bOwnerDowned=true end,
            [6]=function() assert(visual.mesh.path==root..'/Down.Down');owner.PoweredComp.r_bOwnerDowned=false end,
            [7]=function() assert(visual.mesh.path==root..'/Off.Off');owner.PoweredComp.r_bGeneratorPowered=true end,
            [8]=function() assert(visual.mesh.path==root..'/Live.Live' and changes==4) end
        """, "g.PoweredComp={r_bGeneratorPowered=true,r_bOwnerDowned=false,GetOwner=function() return g end}")

    def test_station_team_and_radar(self):
        self.simulate(self.drawn(), """
            [4]=function() owner.online=false end,
            [5]=function() assert(visual.mesh.path==root..'/Off.Off');RADARS[1].hp=0 end,
            [6]=function() assert(visual.mesh.path==root..'/Down.Down');owner.online=true end,
            [7]=function() assert(changes==2);RADARS[1].hp=25 end,
            [8]=function() assert(visual.mesh.path==root..'/Live.Live' and changes==3) end
        """, "RADARS[1].hp=100;RADARS[1].GetHealth=function(self) return self.hp end", station=True)

    def test_missing_state_mesh_uses_powered_mesh(self):
        drawn = self.drawn()
        del drawn['states']['destroyed']
        self.simulate(drawn, """
            [4]=function() owner.PoweredComp.r_bGeneratorPowered=false end,
            [5]=function() assert(visual.mesh.path==root..'/Off.Off');owner.hp=0 end,
            [6]=function() assert(visual.mesh.path==root..'/Live.Live') end
        """, "g.PoweredComp={r_bGeneratorPowered=true,r_bOwnerDowned=false,GetOwner=function() return g end}")

    def test_partial_state_write_recovers_after_transient_rollback_failure(self):
        for static in (False, True):
            with self.subTest(static=static):
                drawn = (dict(kind='static', mesh=ROOT+'/SM_Base.SM_Base',
                              states={'destroyed': ROOT+'/SM_Down.SM_Down'}) if static else self.drawn())
                setter = 'SetStaticMesh' if static else 'SetSkinnedAssetAndUpdate'
                self.simulate(drawn, """
                    [4]=function() owner.hp=0 end,
                    [6]=function() owner.hp=100 end,
                    [10]=function() assert(visual.visible and not visual.mesh.path:find('Down')) end
                """, """
                    local original=mesh.SETTER
                    local failed=false
                    function mesh:SETTER(m,b)
                     if m.path:find('Down') then
                      original(self,m,b)
                      if STATIC then return false else error('late') end
                     elseif not failed then failed=true;error('transient') end
                     return original(self,m,b)
                    end
                """.replace('SETTER', setter)
                   .replace('STATIC', 'true' if static else 'false'))

    def test_ownership_loss_during_setter_prevents_rollback(self):
        self.simulate(self.drawn(), """
            [4]=function() owner.hp=0 end,
            [6]=function() owner.hp=100 end,
            [10]=function() assert(changes==1) end
        """, """
            function mesh:SetSkinnedAssetAndUpdate(m,b)
             changes=changes+1;set(self,m,b)
             function mesh:GetOwner() return nil end
             error('owner changed')
            end
        """)

    def test_bad_mesh_never_replaces_checked_look(self):
        for fault in ('missing', 'loader threw', 'false readback', 'bad pose', 'setter threw', 'wrong type'):
            with self.subTest(fault=fault):
                drawn = self.drawn()
                extra = ''
                if fault == 'missing':
                    drawn['states']['destroyed'] = ROOT + '/Missing.Missing'
                elif fault == 'loader threw':
                    extra = "ON_ASSET_LOAD=function(path) if path:find('/Down') then error('registry') end end"
                elif fault == 'wrong type':
                    drawn['states']['destroyed'] = ROOT + '/Anim_Wrong.Anim_Wrong'
                elif fault == 'setter threw':
                    extra = "function mesh:SetSkinnedAssetAndUpdate(m,b) error('refused') end"
                elif fault == 'false readback':
                    extra = "function mesh:SetSkinnedAssetAndUpdate(m,b) if not m.path:find('/Down') then set(self,m,b) end end"
                else:
                    extra = """
                        local read=mesh.GetRefPoseTransform
                        function mesh:GetRefPoseTransform(i)
                         local pose=read(self,i)
                         if self.mesh.path:find('/Down') then pose.Translation.X=100 end
                         return pose
                        end
                    """
                logs = self.simulate(drawn, """
                    [4]=function() owner.hp=0 end,
                    [8]=function() assert(visual.visible and visual.mesh.path==root..'/Live.Live') end
                """, extra)
                self.assertEqual(sum(s.startswith('ASSET_PACK_STATE_SKIPPED|') for s in logs), 1, logs)

    def test_owner_change_during_health_read_discards_swap(self):
        self.simulate(self.drawn(), """
            [4]=function() owner.hp=0 end,
            [8]=function() assert(changes==0 and visual.visible) end
        """, """
            function g:GetHealth()
             if self.hp==0 then function mesh:GetOwner() return nil end end
             return self.hp
            end
        """)

    def test_fleet_only_binds_state_art_at_the_installed_version(self):
        pack = json.loads(fixtures.DATA)
        pack.update(asset_root=ROOT)
        pack['roles']['vehicle_station'] = dict(model=model())
        gameplay = dict(vehicles={'scenery': {}}, roles={'vehicle_station': {'pack': 'TA-BASE'}}, retail={})
        with mock.patch.object(apc, 'runtime_rows', return_value=gameplay), \
                mock.patch.object(apc, 'load_pack', return_value=pack), \
                mock.patch.object(asset_packs, 'cached', return_value=fixtures.DATA):
            for version in (None, '2026.12.10.001', fixtures.VERSION):
                staged = {'TA-BASE': version}
                result = asset_packs.match_rows(fixtures.ANNOUNCEMENT, fixtures.OBJECTIVES, None,
                                                emit=lambda _: None, staged=staged)
                if version == fixtures.VERSION:
                    self.assertEqual(result['models']['vehicle_station'], self.drawn())
                else:
                    self.assertNotIn('vehicle_station', result['models'])

    def test_only_matching_converted_destruction_templates_are_projected(self):
        art = model()
        art['states']['destroyed']['effects'] = ['P.FX', 'P.FX', 'P.Raw']
        self.assertNotIn('destroyed_effects', asset_packs._drawn('generator', {}, art, ROOT))
        layer = dict(mesh=ROOT+'/Effects/M.M', material=ROOT+'/Effects/L.L')
        row = dict(one_shot=True, duration_s=3, units_per_metre=52, start_parameter='Effect start', layers=[layer])
        art['effects'] = {'P.FX': dict(row, source='P.FX'), 'P.Raw': dict(row, source='P.Other')}
        drawn = asset_packs._drawn('generator', {}, art, ROOT)
        self.assertEqual(drawn['destroyed_effects'], [row])
        self.assertNotIn('P.FX', apc.lua_value(drawn))
        layer['mesh'] = '/Game/Topaz/Unrelated.Unrelated'
        self.assertNotIn('destroyed_effects', asset_packs._drawn('generator', {}, art, ROOT))

    def test_blast_runs_once_per_observed_destruction_then_stops_on_repair(self):
        drawn = self.drawn()
        drawn['destroyed_effects'] = [{'duration_s': 2}]
        self.simulate(drawn, """
            [4]=function() assert(blasts==0);owner.hp=100 end,
            [5]=function() assert(blasts==0);owner.hp=0 end,
            [7]=function() assert(blasts==1 and stops==0);owner.hp=100 end,
            [8]=function() assert(stops==1);owner.hp=0 end,
            [10]=function() assert(blasts==2 and #spawned==1 and visual.mesh.path==root..'/Down.Down') end
        """, """
            owner.hp=0
            function mesh:K2_GetComponentLocation() return {X=4,Y=5,Z=6} end
            setmetatable(spawned,{__newindex=function(t,k,v)
             v.bReplicates=false
             function v:GetAddress() return self end
             function v:GetFullName() return 'fx' end
             function v:GetWorld() return world end
             rawset(t,k,v)
            end})
            blasts=0;stops=0
            local find,load=StaticFindObject,loadfile
            function StaticFindObject(path)
             if path:find('GameplayStatics') then return {GetTimeSeconds=function() return 10 end} end
             return find(path)
            end
            function loadfile(path)
             if not path:find('vehicle_anim.lua') then return load(path) end
             return function() return function(env)
              assert(env.effectsOnly and env.world==world)
              return {play=function(row,a,p,q,scale,now)
               assert(row.duration_s==2 and a==spawned[1] and p.X==4 and q.W==1 and scale>0 and now==10)
               blasts=blasts+1;return {}
              end,stop=function() stops=stops+1 end,tick=function()end}
             end end
            end
        """)

    def loop_model(self):
        drawn = self.drawn()
        drawn['loop'] = dict(asset=ROOT + '/Anim_Run.Anim_Run', rate=1, full_when=['alive'],
                             full=1, otherwise=0, interp_speed=2)
        return drawn

    def test_powered_loop_resumes_on_repair(self):
        self.simulate(self.loop_model(), """
            [4]=function() assert(visual.plays==1 and not visual.bForceRefpose);owner.hp=0 end,
            [5]=function() assert(visual.bForceRefpose);owner.hp=100 end,
            [6]=function() assert(visual.plays==2 and not visual.bForceRefpose) end
        """)

    def test_guard_repaired_loop_clears_only_its_own_damaged_panels(self):
        from test_generator_panels import generator
        for speed in (None, 2):
            with self.subTest(speed=speed):
                drawn = self.loop_model()
                loop = drawn['loop']
                loop.update(panels=asset_packs._generator_panels(generator()['roles']['generator']),
                            panel_mesh=drawn['mesh'])
                if speed:
                    loop['restore_speed'] = speed
                self.simulate(drawn, """
                    [4]=function() assert(writes==0);owner.hp=0;owner.online=false end,
                    [5]=function() assert(writes==10 and amount==1 and morph==1)
                        assert(visual.mesh.path==root..'/Down.Down') end,
                    [6]=function() owner.hp=80;owner.online=true end,
                    [7]=function() assert(visual.plays==2 and writes==10);CLOCK=.125 end,
                    [8]=function() assert(writes==10);owner.hp=100;CLOCK=.25 end,
                    [9]=function() assert(writes==20 and amount==EXPECTED and morph==EXPECTED)
                        visual.SkeletalMesh=foreign;visual.mesh=foreign;CLOCK=.375 end,
                    [10]=function() assert(writes==20) end
                """.replace('EXPECTED', '.75' if speed else '0'), self.foreign_mesh + """
                    function world:GetFullName() return 'World' end
                    function g:GetHealthMax() return 100 end
                    function mesh:GetSkeletalMeshAsset() return self.mesh end
                    FName=function(n) return n end
                    writes=0
                    function mesh:SetMorphTarget(k,v) writes=writes+1;morph=v end
                    function mesh:GetMorphTarget(k) return morph end
                    function mesh:SetScalarParameterValueOnMaterials(k,v) writes=writes+1;amount=v end
                """)

    def test_guard_rate_stays_off_the_down_mesh_and_resumes_after_repair(self):
        self.simulate(self.loop_model(), """
            [4]=function() assert(visual.plays==1 and not visual.bForceRefpose)
                CLOCK=1;owner.hp=0;owner.online=false end,
            [5]=function() assert(visual.bForceRefpose and visual.rate==.5)
                assert(visual.mesh.path==root..'/Down.Down');CLOCK=1.1 end,
            [6]=function() assert(visual.rate==.5);owner.hp=100;owner.online=true;CLOCK=1.2 end,
            [7]=function() assert(visual.plays==2 and not visual.bForceRefpose)
                assert(visual.rate==1 and visual.mesh.path==root..'/Live.Live')
                owner.online=false;CLOCK=2 end,
            [8]=function() assert(visual.rate==.5 and visual.mesh.path==root..'/Down.Down') end
        """)

    def test_guard_loop_only_updates_the_original_displayed_model(self):
        for change in ("visual.SkeletalMesh=foreign;visual.mesh=foreign",
                       "function visual:GetOwner()return nil end",
                       "function visual:GetOwner()return foreign end",
                       "foreign.GetAddress=owner.GetAddress;function visual:GetOwner()return foreign end",
                       "function owner:GetFullName()return 'Generator B' end",
                       "generators={};function owner:GetAddress()return 237 end",
                       "function visual:GetWorld()return {GetAddress=function()return 2 end} end",
                       "function owner:GetWorld()return {GetAddress=function()return 2 end} end",
                       "function visual:GetFullName()return 'Other component' end",
                       "visual.address=visual.address+1"):
            with self.subTest(change=change):
                self.simulate(self.loop_model(), """
                    [4]=function() assert(visual.plays==1 and visual.rate==1)
                        CHANGE;owner.online=false;CLOCK=1 end,
                    [5]=function() CLOCK=1.1 end,
                    [6]=function() assert(visual.rate==1 and changes==0 and not visual.bForceRefpose) end
                """.replace('CHANGE', change), self.foreign_mesh)

    def test_loop_guard_distinguishes_a_new_wrapper_from_a_new_owner(self):
        self.simulate(self.loop_model(), """
            [4]=function()
                function visual:GetOwner()return setmetatable({},{__index=owner}) end
                owner.online=false;CLOCK=1
            end,
            [5]=function() assert(visual.rate==.5 and visual.mesh.path==root..'/Down.Down') end
        """)

    def test_guard_loop_without_state_art_leaves_a_new_mesh_alone_on_cleanup(self):
        drawn = self.loop_model()
        del drawn['states']
        self.simulate(drawn, """
            [4]=function() assert(visual.plays==1)
                visual.SkeletalMesh=foreign;visual.mesh=foreign
                function owner:IsOnline()error('unavailable') end
                CLOCK=1 end,
            [5]=function() assert(stops==0 and changes==0 and not visual.bForceRefpose) end
        """, self.foreign_mesh + """
            stops=0
            function mesh:Stop()stops=stops+1 end
            function mesh:GetSkeletalMeshAsset()return self.mesh end
        """)

    def test_static_state_and_repair(self):
        self.simulate(dict(kind='static',mesh=ROOT+'/SM_Base.SM_Base',states={'destroyed':ROOT+'/SM_Down.SM_Down'}), """
            [4]=function() owner.hp=0 end,
            [5]=function() assert(visual.mesh.path==root..'/SM_Down.SM_Down');owner.hp=100 end,
            [6]=function() assert(visual.mesh.path==root..'/SM_Base.SM_Base' and visual.enabled==0) end
        """)

    def test_replaced_component_or_mesh_cannot_inherit_state(self):
        for change in ("function visual:GetFullName() return 'replacement' end",
                       "visual.address=visual.address+1",
                       "visual.SkeletalMesh=foreign",
                       "visual.SkeletalMesh=foreign;function visual:GetFullName() return 'replacement' end"):
            with self.subTest(change=change):
                self.simulate(self.drawn(), """
                    [4]=function() CHANGE;owner.hp=0 end,
                    [5]=function() assert(changes==0 and visual.visible) end
                """.replace('CHANGE', change), self.foreign_mesh)

    foreign_mesh = """
        foreign={GetAddress=function() return 930 end,GetFullName=function() return 'SkeletalMesh Other' end}
    """

    def test_foreign_visual_before_or_during_pose_stays_untouched(self):
        for change in ("function mesh:GetOwner() return nil end", "mesh.SkeletalMesh=foreign",
                       "function mesh:GetWorld() return {GetAddress=function() return 123 end} end",
                       "mesh.address=mesh.address+1", "function mesh:GetFullName() return 'replacement' end",
                       "local read=mesh.GetRefPoseTransform;function mesh:GetRefPoseTransform(i) "
                       "function mesh:GetOwner() return nil end;return read(self,i) end"):
            with self.subTest(change=change):
                logs = self.simulate(self.drawn(), """
                    [6]=function() assert(not visual.visible and not visual.destroyed and changes==0) end
                """, self.foreign_mesh+change)
                self.assertTrue(any('ASSET_PACK_MODEL_POSE|' in line and '|ok=0' in line for line in logs))

    def test_replacement_during_health_or_asset_read(self):
        for replace in ("""
                function g:GetHealth()
                 if self.hp==0 then mesh.SkeletalMesh=foreign end
                 return self.hp
                end
            """, """
                ON_ASSET_LOAD=function(path)
                 if path:find('/Down') then mesh.SkeletalMesh=foreign end
                end
            """):
            with self.subTest(replace=replace):
                self.simulate(self.drawn(), """
                    [4]=function() owner.hp=0 end,
                    [5]=function() assert(changes==0 and visual.visible and visual.SkeletalMesh==foreign) end
                """, self.foreign_mesh+replace)

    def test_replacement_after_successful_switch_is_not_repaired(self):
        self.simulate(self.drawn(), """
            [4]=function() owner.hp=0 end,
            [5]=function() assert(changes==1);visual.SkeletalMesh=foreign;owner.hp=100 end,
            [6]=function() assert(changes==1 and visual.SkeletalMesh==foreign) end
        """, self.foreign_mesh)

    def test_static_replacement_is_left_alone(self):
        self.simulate(dict(kind='static', mesh=ROOT+'/SM_Base.SM_Base', states={'destroyed':ROOT+'/SM_Down.SM_Down'}), """
            [4]=function() visual.StaticMesh=foreign;owner.hp=0 end,
            [5]=function() assert(visual.StaticMesh==foreign and visual.visible) end
        """, self.foreign_mesh)
