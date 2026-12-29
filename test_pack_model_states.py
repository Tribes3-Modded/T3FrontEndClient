"""Starter #776: state meshes on checked pack models, using the real pack runtime."""
import json
import unittest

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
        log, _ = self.run_lua(self.station_rows() if station else self.rows(), fixtures.ClientLuaTest.LAYOUT,
                              models=apc.lua_value({role: drawn}), ticks=10,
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
        """, "g.PoweredComp={r_bGeneratorPowered=true,r_bOwnerDowned=false}")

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
        """, "g.PoweredComp={r_bGeneratorPowered=true,r_bOwnerDowned=false}")

    def test_bad_mesh_never_replaces_checked_look(self):
        for fault in ('missing', 'false readback', 'bad pose', 'setter threw', 'wrong type'):
            with self.subTest(fault=fault):
                drawn = self.drawn()
                extra = ''
                if fault == 'missing':
                    drawn['states']['destroyed'] = ROOT + '/Missing.Missing'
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

    def test_powered_loop_resumes_on_repair(self):
        drawn = self.drawn()
        drawn['loop'] = dict(asset=ROOT + '/Anim_Run.Anim_Run', rate=1, full_when=['alive'],
                             full=1, otherwise=0, interp_speed=2)
        self.simulate(drawn, """
            [4]=function() assert(visual.plays==1 and not visual.bForceRefpose);owner.hp=0 end,
            [5]=function() assert(visual.bForceRefpose);owner.hp=100 end,
            [6]=function() assert(visual.plays==2 and not visual.bForceRefpose) end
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
