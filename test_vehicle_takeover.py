"""Starter #1115. A host offer affects a single seat prompt. It never grants possession."""
from pathlib import Path
import unittest
from unittest.mock import patch

import test_vehicle_client
import test_vehicle_model
from community_transport import CLIENT_RULES


class SeatOffers(unittest.TestCase):
    start = test_vehicle_client.VehicleClientTests.start
    observed = test_vehicle_client.VehicleClientTests.observed
    actions = test_vehicle_client.VehicleClientTests.actions
    assert_healthy = test_vehicle_client.VehicleClientTests.assert_healthy
    OBSERVED = test_vehicle_client.VehicleClientTests.OBSERVED + """
        env.vehicle_rules={takeover='on'}
        function offer(team,word,id,role)
         service.spawned(pc,(id or 42)..'|'..(role or 'grav_cycle')..'|'..team..'|200|0|0|0|0|0|'..word,
                         't3vehicleposev1')
        end
    """

    def test_guard_only_the_host_can_offer_an_empty_enemy_replica(self):
        self.assertEqual(set(CLIENT_RULES['vehicle.takeover']), {'on', 'off'})
        for action, allowed in (('', False), ("offer(1,'both')", True), ("offer(1,'team')", False),
                                ("offer(1,'none')", False), ("offer(1,'team',43)", False),
                                ("offer(2,'both')", False), ("offer(1,'both',42,'scout_flier')", False),
                                ("offer(1,'both');offer(1,'none')", False),
                                ("offer(1,'both');tick({},1.6)", False),
                                ("offer(1,'both');car.Controller=object()", False),
                                ("offer(1,'both');car.PlayerState=object()", False),
                                ("offer(1,'both');car.speed=401", False)):
            with self.subTest(action=action):
                run = self.observed()
                run("""
                    car=crewVehicle(42,'grav_cycle');car.PlayerState=nil;car.Controller=nil
                    visible[42].team=1
                    tick()
                """)
                run(action)
                run("tick();tick({G=true})")
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|board|42'] if allowed else [])

    def test_guard_a_different_offered_hull_never_opens_the_nearer_seat(self):
        run = self.observed()
        run("""
            car=crewVehicle(42,'grav_cycle');car.PlayerState=nil;car.Controller=nil
            visible[42].team=1
            tick();offer(1,'both',43);tick();tick();tick({G=true})
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|board|43'])

    def test_guard_pose_only_offers_follow_current_team_and_seat_state(self):
        for action, allowed in (("offer(1,'both')", True), ("offer(1,'team')", False),
                                ("offer(2,'team')", True), ("offer(2,'none')", False),
                                ("offer(1,'both');tick();offer(2,'none')", False),
                                ("offer(2,'team');tick();offer(1,'team')", False),
                                ("offer(1,'team');tick();offer(2,'team')", True),
                                ("offer(1,'both');tick({},2)", False),
                                ("pose(42,200,0,2)", False)):
            with self.subTest(action=action):
                run = self.observed()
                run(action + ";tick();tick();tick({G=true})")
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|board|42'] if allowed else [])

    def test_guard_legacy_hosts_still_offer_only_their_own_team(self):
        self.OBSERVED = self.OBSERVED.replace("takeover='on'", "takeover='off'")
        for team in (1, 2):
            with self.subTest(team=team):
                run = self.observed()
                run(f"offer(1,'both');pose(42,200,0,{team});tick();tick();tick({{G=true}})")
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|board|42'] if team == 2 else [])

    def test_guard_t2_fleet_never_uses_ta_takeover_hints(self):
        self.OBSERVED += "env.rows.vehicles.pack='T2-VEH'"
        run = self.observed()
        run("offer(1,'both');pose(42,200,0,1);tick();tick();tick({G=true})")
        self.assertEqual(self.actions(), [])

    def test_guard_viewers_without_rule_headers_track_plain_poses_across_a_takeover(self):
        self.OBSERVED += 'env.player=false;env.vehicle_rules=nil;ps.bOnlySpectator=true'
        run = self.observed()
        run("""
            env.fleet.observer=function()
             return {observer=function(w,pos) drawnX=pos.X end,release=function()end}
            end
            pose(42,200,0,1);tick();assert(drawnX==200)
            pose(42,120,0,2);tick({},.2);tick({G=true},.2);assert(drawnX==120)
        """)
        self.assertEqual(self.actions(), [])

    def test_guard_a_passenger_offer_is_only_for_a_friendly_crew(self):
        for team in (1, 2):
            with self.subTest(team=team):
                run = self.observed()
                run(f"""
                    car=crewVehicle(42,'grav_cycle')
                    visible[42].team={team};car.PlayerState.r_TeamId={team}
                    tick();offer({team},'passenger');tick();tick({{G=true}})
                """)
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|board|42'] if team == 2 else [])

    def test_undo_offers_must_reach_both_kinds_of_seat(self):
        source = (test_vehicle_client.RUNTIME / 'vehicle_client.lua').read_text('utf-8')
        for old, new, guard in (
            ("return r.seat=='both' or", 'return false or', 'pose_only_offers_follow_current_team_and_seat_state'),
            ('view.nearPassenger(pc,boarding.allowed)', 'view.nearPassenger(pc)',
             'only_the_host_can_offer_an_empty_enemy_replica'),
        ):
            with self.subTest(guard=guard):
                self.assertEqual(source.count(old), 1)
                with patch.dict(test_vehicle_client.RUNTIME_SOURCE_OVERRIDE, {'vehicle_client.lua': source.replace(old, new)}):
                    result = SeatOffers('test_guard_' + guard).run()
                self.assertTrue(result.failures or result.errors, guard)


class MarkerTests(unittest.TestCase):
    setUp = test_vehicle_model.VehicleModelTests.setUp
    FLEET = test_vehicle_model.VehicleModelTests.FLEET

    def test_guard_the_host_moves_only_its_own_marker_and_checks_the_new_socket(self):
        self.run_lua("""
            env.host,sys.server,p.authority=true,true,true
            model.prepare(world);model.publish(p,2)
            local c=last.RootComponent
            fault='attach';assert(not model.transfer(p,1) and model.team()==2);fault=nil
            local attach=c.K2_AttachToComponent
            c.K2_AttachToComponent=function() return true end
            assert(not model.transfer(p,1) and model.team()==2)
            c.K2_AttachToComponent=attach
            assert(model.transfer(p,1) and model.team()==1 and c.socket:ToString():match('_T1_I3$'))
            assert(model.transfer(p,2) and model.team()==2 and c.socket:ToString():match('_T2_I3$'))
            last.owner=nil;assert(not model.transfer(p,1) and model.team()==2)
        """)

    def test_guard_only_the_same_unique_replica_can_change_team(self):
        self.run_lua("env.vehicle_rules={takeover='on'}\n" + self.FLEET + """
            local a=addReplica(3)
            assert(fleet.refresh()[3].team==2)
            a.RootComponent.socket=FName(env.prefix..'scout_flier_T1_I3')
            assert(fleet.refresh()[3].team==1 and fleet.lookup(p).team==1)
            local other=addReplica(3)
            assert(not fleet.refresh()[3])
            actors={other}
            assert(not fleet.refresh()[3])
            actors={a};a.RootComponent.socket=FName(env.prefix..'scout_flier_T2_I3')
            assert(fleet.refresh()[3].team==2)
        """)

    def test_guard_spectator_markers_can_change_team_without_granting_a_seat(self):
        self.run_lua("env.player=false;env.vehicle_rules=nil\n" + self.FLEET + """
            local a=addReplica(3)
            assert(fleet.refresh()[3].team==2)
            a.RootComponent.socket=FName(env.prefix..'scout_flier_T1_I3')
            assert(fleet.refresh()[3].team==1)
            assert(not fleet.driven(fleet.lookup(p)) and not receive())
        """)

    def test_guard_only_the_acknowledged_pilot_predicts_field_passage(self):
        source = (Path(__file__).parent / 'lua/client.lua').read_text('utf-8')
        start = source.index('fieldIgnores=function(pawn,_,boxes,delta)')
        callback = source[start:source.index('end,', source.index('vehicleFieldFailed=true', start)) + 3]
        self.run_lua("env.vehicle_rules={takeover='on'}\n" + self.FLEET + """
            local vehicleEnv={fleet=fleet}
            local mirrorFieldEnv={vehicle_ignores=function(team) return {team} end}
            local """ + callback + """
            local a=addReplica(3);fleet.refresh()
            assert(fieldIgnores(p)[1]==2)
            p.Controller=nil;assert(#fieldIgnores(p)==0);p.Controller=pc
            pc.AcknowledgedPawn=nil;assert(#fieldIgnores(p)==0);pc.AcknowledgedPawn=p
            ps.r_bDead=true;assert(#fieldIgnores(p)==0);ps.r_bDead=false
            a.RootComponent.socket=FName(env.prefix..'scout_flier_T1_I3')
            assert(#fieldIgnores(p)==0)
            fleet.refresh();assert(#fieldIgnores(p)==0)
            ps.r_TeamId=1;assert(fieldIgnores(p)[1]==1)
        """)
