"""Paired Beowulf handling, T3FrontEndClient#774 and T3BackEndServer#1221."""
from pathlib import Path
import math
import unittest

from lupa.lua54 import LuaRuntime

FILES = Path(__file__).resolve().parent / 'runtime-fixes'
RULES = "handling='full',assault_tank_engine_torque=7000"


def tank(rules=RULES):
    vm = LuaRuntime(unpack_returned_tuples=True)
    for name in ('hover', 'flight'):
        vm.globals()[name] = vm.execute((FILES / f'vehicle_{name}.lua').read_text('utf-8'))
    vm.execute("rules={" + rules + "}")
    vm.execute("""
        function vec(x,y,z) return {X=x,Y=y,Z=z} end
        function floor(_,x,y)
            if not air then return 0,nil,vec(0,0,1) end
        end
        H=hover('assault_tank',floor,1.92,nil,nil,rules,flight)
        D=H.drive
        v=vec(0,0,0)
        at=vec(0,0,130)
        yaw,total,t,peak=0,0,0,0
        function frame(throttle,steer,dt,m)
            local command={heading=yaw,thrust=throttle,steer=steer,limits=m}
            local a=H.update(nil,at,v,yaw,command,t,dt)
            total=total+(command.heading-yaw+180)%360-180
            yaw=command.heading
            a=D.hold(a,v,dt,m)
            t=t+dt
            peak=math.max(peak,math.sqrt(a.X*a.X+a.Y*a.Y))
            for k in pairs(v) do
                v[k]=v[k]+a[k]*dt
                at[k]=at[k]+v[k]*dt
            end
            if verify then verify(m) end
        end
        function run(n,throttle,steer,dt,m)
            for i=1,n do frame(throttle,steer,dt,m) end
            return v.X,v.Y,v.Z,total,peak,math.sqrt(v.X^2+v.Y^2),at.X,at.Y
        end
    """)
    return vm


class BeowulfDriveTests(unittest.TestCase):
    def test_only_a_paired_full_lobby_enables_the_drive(self):
        for old in ("handling='full'", "handling='simple',assault_tank_engine_torque=7000", ""):
            self.assertIsNone(tank(old).eval('D'))
        vm = tank()
        self.assertAlmostEqual(vm.eval('D.limit'), 2112)
        self.assertAlmostEqual(vm.eval('H.fall'), 3993.6)
        self.assertAlmostEqual(vm.eval('D.top'), 3456)

    def test_drive_ramp_and_steering_follow_the_two_sides(self):
        for fps in (20, 60, 144):
            for throttle in (1, -1):
                vm = tank()
                speed, _, _, turn, peak, *_ = vm.globals().run(4*fps, throttle, 0, 1/fps, 1)
                self.assertEqual(turn, 0)
                self.assertTrue(1970 < speed*throttle <= 2112)
                self.assertTrue(3000 < peak < 5000)
            for steer in (-1, 1):
                for throttle in (0, 1, -1):
                    vm = tank()
                    *_, turn, peak, speed, _, _ = vm.globals().run(4*fps, throttle, steer, 1/fps, 1)
                    self.assertGreater(turn*steer*(throttle or 1), 90)
                    if not throttle:
                        self.assertLess(speed, 100)
                    else:
                        self.assertTrue(1100 < speed < 1900)

    def test_boost_and_other_lobby_numbers(self):
        vm = tank()
        self.assertAlmostEqual(vm.eval('D.numbers.boost_use'), 25)
        self.assertAlmostEqual(vm.eval('D.numbers.energy_recharge'), 10)
        vm.execute('pool=D.pool();pool.told(100);on,m=pool.step(true,true,.1,.1)')
        self.assertTrue(vm.eval('on'))
        self.assertAlmostEqual(vm.eval('pool.energy'), 97.5)
        self.assertAlmostEqual(vm.eval('m'), 1.5)
        self.assertTrue(2900 < vm.globals().run(180, 1, 0, 1/60, 1.5)[0] <= 3168)
        vm = tank(RULES.replace("7000", "3500") + ",assault_tank_gravity_scale=1")
        self.assertAlmostEqual(vm.eval('H.fall'), 1996.8)
        self.assertTrue(900 < vm.globals().run(240, 1, 0, 1/60, 1)[0] <= 1056)

    def test_guard_beowulf_boost_uses_its_own_start_percentage(self):
        # A legacy host sends no threshold. Even a change to the bike's fallback must leave the tank at 15%.
        vm = tank()
        source = (FILES / 'vehicle_hover.lua').read_text('utf-8')
        vm.globals().hover = vm.execute(source.replace('boost_minimum=15', 'boost_minimum=60', 1))
        for role, expected in (('grav_cycle', 60), ('assault_tank', 15)):
            self.assertEqual(vm.eval(f"hover('{role}',floor,1.92,nil,nil,rules,flight).drive.numbers.boost_minimum"),
                             expected)
        for value in (None, 0, 5, 90):
            with self.subTest(value=value):
                choice = '' if value is None else f',assault_tank_boost_minimum={value}'
                vm = tank(RULES + ',assault_tank_energy_pool=200' + choice)
                start = 2 * (15 if value is None else value)
                self.assertEqual(vm.eval("hover('grav_cycle',floor,1.92,nil,nil,rules,flight).drive.numbers.boost_minimum"), 15)
                vm.execute(f"""
                    pool=D.pool()
                    pool.told({start})
                    assert(not pool.step(true,false,.01,.01)) -- forward throttle is still required
                    pool=D.pool()
                    pool.told({max(0, start - .01)})
                    assert(not pool.step(true,true,.01,.01)) -- an empty pool cannot give free boost
                    pool.step(false,true,.11,.1)
                    assert(pool.step(true,true,.12,.01)) -- recharged and pressed again
                    pool=D.pool()
                    pool.told({start or 1})
                    local on,m=pool.step(true,true,.01,.01)
                    assert(on and m==1.5 and pool.energy=={start or 1}-.25)
                    assert(pool.step(true,true,.02,.01)) -- no second threshold while boosting
                """)

    def test_guard_a_first_boost_receipt_preserves_the_exact_threshold(self):
        for tenths in (1, 2):
            with self.subTest(tenths=tenths):
                vm = tank(RULES + ',assault_tank_energy_pool=1,assault_tank_boost_use=1'
                          + f',assault_tank_boost_minimum={tenths * 10}')
                vm.execute(f'''
                    for _,first in ipairs({{true,false}}) do
                        local p=D.pool()
                        if first then p.step(false,false,.01,.01) else p.told(.9) end
                        local amount={tenths}/10
                        p.told(amount)
                        assert(p.energy==amount)
                        assert(p.step(true,true,.03,1/60))
                    end
                ''')

    def test_guard_a_matching_receipt_keeps_history_and_later_corrections_are_relative(self):
        tank().execute("""
            local bike=hover('grav_cycle',floor,1.92,nil,nil,rules,flight).drive
            for _,drive in ipairs({D,bike,flight.of('scout_flier',rules)}) do
                local p=drive.pool()
                p.step(false,false,.01,.01)
                p.told(100)
                p.told(99.5)
                assert(p.energy==100) -- the first receipt matched, so that sample still explains the second
                p=drive.pool()
                p.told(100)
                p.step(true,true,.11,.1)
                local afterOne=p.energy
                p.step(true,true,.21,.1)
                p.told(100)
                assert(p.energy==afterOne) -- keep the later frame's cost
                p.told(20)
                p.step(false,false,.31,.1)
                local first=p.energy
                p.step(false,false,.41,.1)
                local recovery=p.energy-first
                p.told(18)
                assert(p.energy==18+recovery)
            end
        """)

    def test_guard_one_tenth_from_the_host_starts_a_ten_percent_tank(self):
        from test_vehicle_client import VehicleClientTests, WEAPON_FIXTURE
        client = VehicleClientTests()
        run = client.start(WEAPON_FIXTURE + ';env.vehicle_rules={' + RULES +
                           ',assault_tank_energy_pool=1,assault_tank_boost_use=1,assault_tank_boost_minimum=10}')
        run("""
            mount(42,'assault_tank');tick();tick()
            service.stationReply(pc,'boost|42|1')
            tick({W=true,LeftShift=true},1/60)
            assert(select(2,modules.flight.read(pc.rotation.Roll)))
        """)
        client.assert_healthy(client.lua)

    def test_airborne_fall_and_downhill_cap(self):
        vm = tank()
        vm.execute('air=true')
        x, y, z, angle, *_ = vm.globals().run(10, 1, 1, .05, 1.5)
        self.assertEqual((x, y, angle), (0, 0, 0))
        self.assertAlmostEqual(z, -3993.6/2)
        self.assertAlmostEqual(vm.globals().run(60, 1, 0, .05, 1.5)[2], -3801.6)

    def test_drive_distance_and_coast_are_independent_of_render_rate(self):
        for slope in (0, .5, .9):
            for fps in (60, 20, 30, 50, 90, 120, 144, 240):
                with self.subTest(slope=slope, fps=fps):
                    vm = tank()
                    vm.globals().slope = slope
                    vm.execute("""
                        function floor(_,x,y,top,bottom)
                            local z=slope*x
                            local w=math.sqrt(1+slope*slope)
                            if z>=bottom and z<=top then return z,nil,vec(-slope/w,0,1/w) end
                        end
                        H=hover('assault_tank',floor,1.92,nil,nil,rules,flight)
                        D=H.drive
                    """)
                    run = vm.globals().run
                    speed, _, _, _, _, _, distance, _ = run(fps*4, 1, 0, 1/fps, 1)
                    stop = run(fps, 0, 0, 1/fps, 1)
                    # This fixture advances by end velocity. Compare its trapezoid
                    # integral so sampling later in long frames cannot shorten a stop.
                    coast = stop[6] - distance + (speed-stop[0])/(2*fps)
                    if fps == 60:
                        reference = speed, distance, coast
                    self.assertGreater(speed, 1100)
                    self.assertAlmostEqual(speed, reference[0], delta=reference[0]*.015)
                    self.assertAlmostEqual(distance, reference[1], delta=reference[1]*.01)
                    self.assertAlmostEqual(coast, reference[2], delta=reference[2]*.04)

    def test_turn_and_pivot_follow_elapsed_time(self):
        for throttle in (1, 0):
            for fps in (60, 20, 50, 144, 240):
                with self.subTest(throttle=throttle, fps=fps):
                    turn = tank().globals().run(4*fps, throttle, 1, 1/fps, 1)[3]
                    if fps == 60:
                        reference = turn
                    self.assertAlmostEqual(turn, reference, delta=3)

    def test_a_hitch_never_exceeds_five_wheel_steps(self):
        vm = tank(RULES + ",assault_tank_physics_step=.001,assault_tank_solver_iterations=64")
        # One tire slip angle per wheel per step. D.advance alone excludes attitude reads.
        vm.execute("""
            frame(0,0,.01,1)
            local atan=math.atan
            calls=0
            math.atan=function(...) calls=calls+1; return atan(...) end
            force=D.advance(v,1,0,{thrust=1,steer=1},H.below(),.1)
        """)
        self.assertEqual(vm.eval('calls'), 30)
        self.assertTrue(math.isfinite(vm.eval('force')))

    def test_driver_uses_the_drive_for_yaw_while_the_mouse_aims(self):
        from test_vehicle_motion import VehicleMotionTests

        for fps in (20, 60, 144):
            vm = VehicleMotionTests().start('assault_tank', 130, rules="{" + RULES + "}")
            vm.execute("""
                function pc:GetInputAnalogKeyState(k) return k.KeyName=='MouseX' and 30 or 0 end
            """)
            vm.execute(f'run(3,{fps},{{W=true}})')
            self.assertAlmostEqual(vm.eval("yaw"), 0, delta=.2)
            self.assertTrue(1950 < vm.eval('flat()') <= 2112)
            vm.execute(f'run(3,{fps},{{W=true,D=true}})')
            self.assertTrue(80 < vm.eval("yaw") < 120)
            self.assertLess(vm.eval("apart"), .5)
