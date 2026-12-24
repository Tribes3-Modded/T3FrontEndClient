"""FIX(vehicle-full-drive) T3BackEndServer#1037: the original game's own drive and its boost energy in the Starter."""
import math
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import test_vehicle_client as client
import test_vehicle_motion as motion

RUNTIME = Path(__file__).resolve().parent / 'runtime-fixes'
FULL = "handling='full'"
# Another game's numbers: nothing in the code may belong to TA's.
OTHER = FULL + (',grav_cycle_thrust=900,grav_cycle_gravity=520,grav_cycle_air_speed=2200,grav_cycle_max_speed=2000,'
                'grav_cycle_boost_multiplier=1.5,grav_cycle_boost_use=50')
DRIVE = '{W=true}'
BOOST = '{W=true,LeftShift=true}'

SHARED_OTHER = FULL + (',grav_cycle_thrust=900,grav_cycle_gravity=520,grav_cycle_air_speed=2200,grav_cycle_max_speed=2600,'
                'grav_cycle_boost_multiplier=1.5,grav_cycle_boost_use=35,grav_cycle_energy_recharge=25,'
                'grav_cycle_side_damping=1.2,grav_cycle_dive_multiplier=1.5,grav_cycle_boost_fade=.5')


def drive(rules, role='grav_cycle'):
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.globals().make = lua.execute((RUNTIME / 'vehicle_hover.lua').read_text('utf-8'))
    lua.globals().flight = lua.execute((RUNTIME / 'vehicle_flight.lua').read_text('utf-8'))
    lua.execute(f"D=make('{role}',nil,1.92,nil,nil,{rules},flight).drive; function v(x,y,z) return {{X=x,Y=y,Z=z}} end")
    return lua


class VehicleDriveRuleTests(unittest.TestCase):
    """The shared rule, as the host has it (shared-contracts.json)."""

    def test_guard_only_the_full_setting_changes_the_drive(self):
        for rules in ('nil', '{}', "{handling='simple'}", "{handling='FULL'}", '{grav_cycle_thrust=5}'):
            self.assertIsNone(drive(rules).eval('D'), rules)
        self.assertIsNone(drive("{handling='full'}", 'assault_tank').eval('D'))
        self.assertIsNotNone(drive("{handling='full'}").eval('D'))

    def test_guard_the_forces_are_the_originals(self):
        # thrust/mass: TA 1100/18.17, the other 900/18.17; 50 units a metre, 1.92 cm a unit.
        for rules, push, limit in ((FULL, 5811.8, 5438.4), (SHARED_OTHER, 4755.1, 4350.7)):
            lua = drive('{' + rules + '}')
            f = lua.eval('function(x,y,thrust,m,empty) return D.force(v(x,y,0),1,0,thrust,m,true,empty) end')
            self.assertAlmostEqual(f(0, 0, 1, 1, False)[0], push, 0)
            self.assertAlmostEqual(f(limit, 0, 1, 1, False)[0], 0, delta=2, msg='the limiter holds the push')
            self.assertGreater(f(limit, 0, 1, 1.5, False)[0], push * .5, 'boost moves the limiter, not the push')
            self.assertAlmostEqual(f(limit, 0, 1, 1.5, False)[0], push * (1 - 1 / 1.5 ** 2), delta=2)
            idle = f(1000, 0, 0, 1, True)
            self.assertAlmostEqual(idle[0], -1000 * .3 / 18.17 * 50, 3, 'an empty hull has the idle damping only')

    def test_guard_speed_above_the_cap_is_gone_at_once(self):
        for rules, top, dive in ((FULL, 5280, 1.2), (SHARED_OTHER, 4992, 1.5)):
            lua = drive('{' + rules + '}')
            lua.execute('function after(x,z,dt,m) local a=D.hold(v(0,0,0),v(x,0,z),dt,m);'
                        'return math.sqrt((x+a.X*dt)^2+(z+a.Z*dt)^2) end')
            after = lua.globals().after
            for dt in (1 / 144, 1 / 30):
                self.assertAlmostEqual(after(top * 1.4, 0, dt, 1), top, 3)
                self.assertAlmostEqual(after(top * 1.9, -900, dt, 1), top * dive, 3, 'falling')
                self.assertAlmostEqual(after(top * 1.4, 0, dt, 1.45), top * 1.4, 3, 'boost raises it')
                self.assertAlmostEqual(after(top * .9, 0, dt, 1), top * .9, 3)

    def test_guard_the_energy_is_the_originals(self):
        # use, recharge, the seconds until it is empty, and what is left of the limits right after.
        for rules, full, wait, fade in ((FULL, 5, 1, 0), (SHARED_OTHER, 100 / 35, 15 / 25, .5)):
            lua = drive('{' + rules + '}')
            lua.execute("""
            P=D.pool();now=0
            function run(key,forward,seconds) local on=0
             for i=1,math.floor(seconds*50+.5) do now=now+.02;if P.on then P.told(P.energy,'still') end;local a,m=P.step(key,forward,now,.02);if a then on=on+.02 end;M=m end
             return on end""")
            run = lua.globals().run
            self.assertEqual(run(True, True, 1), 0, 'nothing starts before the host has said how much there is')
            lua.execute('P.told(100)')
            run(False, True, .1)
            self.assertEqual(run(True, False, 1), 0, 'it needs forward throttle')
            run(False, True, .1)
            self.assertAlmostEqual(run(True, True, full + .02), full, delta=.05)
            if fade:
                self.assertGreater(lua.eval('M'), 1.2, 'the limits fade')
                self.assertAlmostEqual(run(True, True, fade), 0, delta=.02)
            self.assertEqual(lua.eval('M'), 1, 'no boost left')
            if not fade:
                self.assertAlmostEqual(run(True, True, wait - .04), 0, 5, 'below its least share')
                self.assertGreater(run(True, True, .5), .3, 'a held key starts it again by itself')
                run(False, True, 5)
                run(True, True, 4.9)
                run(False, True, .1)
                self.assertEqual(run(True, True, 3), 0, 'a press with too little waits for the next one')
                run(False, True, .02)
                self.assertGreater(run(True, True, .5), .4)

    def test_guard_the_stick_and_the_boost_do_not_mix(self):
        lua = drive('{' + FULL + '}')
        for stick in (-1, -.25, 0, 1):
            for on in (True, False):
                self.assertEqual(tuple(lua.eval(f'function(on) return D.read(D.signal({stick},on)) end')(on)),
                                 (stick, on))
        self.assertFalse(lua.eval('select(2,D.read(0/0))'))
        self.assertFalse(lua.eval('select(2,D.read(90))'))


    def test_guard_the_host_answers_boost_or_it_ends(self):
        for rules in (FULL, SHARED_OTHER):
            lua = drive('{' + rules + '}')
            lua.execute("""
            function fresh() P=D.pool();now=0;P.told(D.numbers.energy_pool);D.numbers.boost_use=1 end
            function run(key,seconds,word) local on=0
             for i=1,math.floor(seconds*50+.5) do now=now+.02;if word~=nil then P.told(P.energy,word) end
              if P.step(key,true,now,.02) then on=on+.02 end end
             return on end;fresh()""")
            run = lua.globals().run
            self.assertAlmostEqual(run(True, 6), 1.5, delta=.05, msg='nobody answers')
            self.assertTrue(lua.eval('P.unheard'))
            run(False, .1)
            self.assertAlmostEqual(run(True, 6), 1.5, delta=.05, msg='the next press tries again')
            for word in (True, 'still'):
                lua.execute('fresh()')
                self.assertAlmostEqual(run(True, 1, None) + run(True, .02, word) + run(True, 6, None), 7, delta=.1)
                self.assertFalse(lua.eval('P.unheard'))
            lua.execute("fresh();run(true,1);P.told(4,'no')")
            self.assertFalse(lua.eval('P.on'))
            self.assertEqual((lua.eval('P.energy'), run(True, .2)), (4, 0), 'the host has too little: its count is taken over')


class VehicleDriveTests(unittest.TestCase):
    def start(self, rules=FULL, planes=''):
        vm = motion.VehicleMotionTests().start('grav_cycle', 95, planes, f'{{{rules}}}')
        # The host's word that it sees the boost, as vehicle_host.lua sends it.
        vm.execute("""function answer()
         local tick,D,quiet=driver.tick,hover('grav_cycle',nil,1.92).drive,false
         driver.tick=function(...) local a,b,c=tick(...)
          if not silent and roll>2 then driver.told(1,driver.energy()*D.numbers.energy_pool,'still') end;return a,b,c end
        end;answer()""")
        return vm

    def run_keys(self, vm, seconds, keys, rate=60):
        vm.globals().run(seconds, rate, vm.eval(keys))
        return vm.eval('flat()')

    def test_top_speed_and_boost_at_every_frame_rate(self):
        # cm/s: TA 2750 units of 1.92 cm, twice that with boost; the other numbers 2000 and 1.5 times.
        for rules, top, boosted, seconds in ((FULL, 5280, 10560, 5), (OTHER, 3840, 5760, 2)):
            for rate in (20, 60, 144):
                with self.subTest(rules=rules[:20], rate=rate):
                    vm = self.start(rules)
                    self.assertAlmostEqual(self.run_keys(vm, 5, DRIVE, rate), top, delta=2)
                    self.assertAlmostEqual(vm.eval('me.at.Z'), 88, delta=8)
                    self.assertAlmostEqual(self.run_keys(vm, seconds - .2, BOOST, rate), boosted, delta=30)
                    self.assertGreater(vm.eval('driver.energy()'), 0)
                    # It runs out, and what was above the top speed is gone at once.
                    self.assertAlmostEqual(self.run_keys(vm, .4, BOOST, rate), top, delta=2)
                    self.assertLess(vm.eval('apart'), .5, 'the host gets the same move')

    def test_no_energy_known_no_boost(self):
        vm = self.start()
        vm.execute("build('grav_cycle',{X=0,Y=0,Z=95});answer();run(.1,60)")
        self.run_keys(vm, 4, BOOST)
        self.assertIsNone(vm.eval('driver.energy()'))
        self.assertLess(vm.eval('flat()'), 5290)
        self.assertLessEqual(abs(vm.eval('roll')), 1)
        vm.execute('driver.told(1,40)')
        self.assertGreater(self.run_keys(vm, 1.5, BOOST), 7000)
        self.assertAlmostEqual(vm.eval('driver.energy()'), .1, delta=.02)
        self.assertEqual(vm.eval('roll'), 3, 'the stick and the word for boost')

    def test_guard_a_boost_nobody_answers_ends(self):
        # The host's word never comes: back at the top speed by itself, and one line in the log.
        vm = self.start()
        vm.execute("silent=true")
        self.assertGreater(self.run_keys(vm, 1.4, BOOST), 5300)
        self.assertAlmostEqual(self.run_keys(vm, 2, BOOST), 5280, delta=5)
        self.assertLessEqual(abs(vm.eval('roll')), 1)
        vm.execute("driver.told(1,100);silent=false")
        self.run_keys(vm, .1, DRIVE)
        self.assertGreater(self.run_keys(vm, 2.5, BOOST), 9000, 'the next press works')

    def test_guard_the_top_speed_holds_along_a_face_too(self):
        # Boosting along a steep face until the energy is gone: the face turns the push, and the cap comes last.
        vm = self.start()
        self.run_keys(vm, 4, BOOST)
        vm.execute("""
        local a,y=math.rad(75),math.rad(60)
        local n=vec(-math.sin(a)*math.cos(y),-math.sin(a)*math.sin(y),math.cos(a))
        planes={{n=n,d=n.X*(me.at.X+300)+n.Y*me.at.Y+n.Z*me.at.Z}}
        most=0
        for i=1,420 do
         run(1/60,60,{W=true,LeftShift=true})
         local top=5280*(roll>2 and 2 or 1)*(me.v.Z<-5 and 1.2 or 1)
         most=math.max(most,math.sqrt(me.v.X^2+me.v.Y^2+me.v.Z^2)/top)
        end""")
        self.assertLess(vm.eval('most'), 1.01)

    def test_a_steep_face_as_in_the_original(self):
        # Metres up in 10 s from standstill, worked out from TA's numbers: 119, and 181 boosting without an end.
        t = math.tan(math.radians(66))
        for keys, metres in ((DRIVE, 119), (BOOST, 181)):
            vm = self.start(planes='planes={{n={X=-math.sin(math.rad(66)),Y=0,Z=math.cos(math.rad(66))},d=0}}')
            vm.execute(f'groundHeight=function(x) return x*{t} end;me.at.Z=0;host.at.Z=0')
            z = vm.eval('me.at.Z')
            for _ in range(20):
                vm.execute('driver.told(1,100)')
                self.run_keys(vm, .5, keys)
            self.assertAlmostEqual((vm.eval('me.at.Z') - z) / 100, metres, delta=4)

    def test_without_the_setting_nothing_changes(self):
        for rules in ("handling='simple'", 'grav_cycle_thrust=5000'):
            vm = motion.VehicleMotionTests().start('grav_cycle', 95)
            vm.execute(f"local real=hover;hover=function(a,b,c,d,e) return real(a,b,c,d,e,{{{rules}}},flight) end")
            vm.execute("build('grav_cycle',{X=0,Y=0,Z=95});run(.1,60)")
            self.assertAlmostEqual(self.run_keys(vm, 6, DRIVE), 3910, delta=2)
            self.assertAlmostEqual(self.run_keys(vm, 9, BOOST), 5865, delta=2)
            self.assertIsNone(vm.eval('driver.energy()'))
            self.assertLessEqual(abs(vm.eval('roll')), 1, 'only the stick')

    def test_the_hosts_word_is_followed(self):
        vm = self.start()
        self.run_keys(vm, 1, BOOST)
        mine = vm.eval('driver.energy()')
        vm.execute(f'driver.told(1,{mine * 100 + 10})')    # as old as the connection is slow: nothing to change
        self.run_keys(vm, .02, BOOST, 50)
        self.assertAlmostEqual(vm.eval('driver.energy()'), mine - .004, 3)
        vm.execute('driver.told(1,30)')                     # nothing here explains this one
        self.run_keys(vm, .02, BOOST, 50)
        self.assertLess(vm.eval('driver.energy()'), .45)
        vm.execute('driver.told(2,90)')                     # another vehicle
        self.run_keys(vm, .02, BOOST, 50)
        self.assertLess(vm.eval('driver.energy()'), .45)

    def test_the_driver_sees_the_energy(self):
        test = client.VehicleClientTests('start')
        run = test.start(client.WEAPON_FIXTURE + ";env.vehicle_rules={handling='full'}")
        run("""
            mount(42,'grav_cycle',false);tick()
            assert(not label.text:find('Boost',1,true),label.text)
            for _,text in ipairs({'boost|0|500','boost|42|','boost|42|5x','boost|42|123456'}) do service.stationReply(pc,text) end
            service.stationReply(object(),'boost|42|500')
            tick();tick();assert(not label.text:find('Boost',1,true),label.text)
            service.stationReply(pc,'boost|42|500')
            tick();tick();assert(label.text:find('Boost 5',1,true) and label.text:find('%',1,true),label.text)
            for _,word in ipairs({'on','still','no'}) do service.stationReply(pc,'boost|42|500|'..word) end;service.stationReply(pc,'boost|42|900|maybe')
            service.stationReply(pc,'boost|42|200|still')
            tick();tick();assert(label.text:find('Boost 2',1,true),label.text)
            service.stationReply(pc,'boost|42|-30|off')
            tick();tick();assert(label.text:find('Boost ',1,true) and not label.text:find('-',1,true),label.text)
        """)
        test.assert_healthy(test.lua)


if __name__ == '__main__':
    unittest.main()
