import unittest

from lupa.lua54 import LuaRuntime

import test_vehicle_runtime_restart as runtime


class VehicleScaleTests(unittest.TestCase):
    def test_hover_and_crush_use_rule_units_while_shapes_keep_map_units(self):
        vm = LuaRuntime()
        vm.globals().factory = vm.execute(runtime.RUNTIME.read_text(encoding='utf-8'))
        vm.globals().hold = vm.execute(runtime.RUNTIME.with_name('vehicle_hold.lua').read_text(encoding='utf-8'))
        vm.execute(runtime.FIXTURE.replace('made=env', """
          env.rows.cm_per_unit=105
          env.rows.vehicles.rule_cm=rule
          made=env"""))
        vm.execute("""
            hoverMade=function(role,probe,scale) return {unit=scale} end
            for _,host in ipairs({true,false}) do
             for _,value in ipairs({1.92,2.5}) do
              rule=value
              start(host)
              assert(made.hoverFactory('grav_cycle',nil,105).unit==value)
              assert(made.rows.cm_per_unit==105)
              made.vehicle_rules={victim_health_pathfinder=1000,crush_damage=1100,crush_speed=100}
              local m=hold(made)
              local body={}
              function body:GetClass()
               return {GetFullName=function() return 'Class P.BP_TopazCharacter_Light_C' end}
              end
              function body:GetHealth() return 100 end
              function body:GetHealthMax() return 100 end
              assert(m.holds(body,false,{X=value*100-1,Y=0,Z=0},1,1))
              assert(not m.holds(body,false,{X=value*100+1,Y=0,Z=0},1,1))
             end
            end
        """)

    def test_pad_lights_follow_physical_units(self):
        import test_vehicle_client as client
        case = client.VehicleClientTests()
        self.addCleanup(case.doCleanups)
        run = case.start_pads("env.rows.cm_per_unit=105;env.rows.vehicles.rule_cm=1.92")
        run("""
            service.pad(pc,'a');service.pad(pc,'b');tick()
            assert(west[1].radius==295*1.92 and east[1].radius==295*1.92*2)
        """)

    def test_stop_speed_does_not_grow_with_map_units(self):
        import test_vehicle_client as client
        case = client.VehicleClientTests()
        self.addCleanup(case.doCleanups)
        run = case.start("""
            env.rows.cm_per_unit=105;env.rows.vehicles.rule_cm=1.92
            env.vehicle_rules={station_stop_speed=22,station_hold_ms=0}
            p.pos={X=15000,Y=0,Z=0}
        """)
        run("""
            tick();p.pos={X=-1210,Y=9000,Z=210};p.CharacterMovement.Velocity={X=0,Y=44,Z=0}
            tick();assert(not p.CharacterMovement.stops)
        """)
