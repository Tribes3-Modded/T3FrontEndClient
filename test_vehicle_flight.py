"""FIX(vehicle-full-flight) T3BackEndServer#1037: the original game's own flight, through the Starter's real driver."""
import unittest

import test_vehicle_client as client
import test_vehicle_motion as motion

FULL = "handling='full'"
# Another game's numbers: nothing in the code may belong to TA's.
OTHER = FULL + (',scout_flier_thrust=700,scout_flier_max_speed=2200,scout_flier_air_speed=1900,scout_flier_gravity=700,'
                'scout_flier_boost_multiplier=2,scout_flier_boost_use=50,scout_flier_dive_multiplier=1.5,'
                'scout_flier_pitch_limit=60')
FLY = '{W=true}'
BOOST = '{W=true,LeftShift=true}'


class VehicleFlightDriverTests(unittest.TestCase):
    def start(self, rules, high=500000):
        vm = motion.VehicleMotionTests().start('scout_flier', high, rules='{' + rules + '}')
        vm.execute("""
        function pc:GetInputAnalogKeyState(key) return key.KeyName=='MouseX' and mouse.X or mouse.Y end
        function size() return math.sqrt(me.v.X^2+me.v.Y^2+me.v.Z^2) end
        -- The host's word that it sees the boost, as vehicle_host.lua sends it.
        local tick,F=driver.tick,flight.of('scout_flier',rules)
        driver.tick=function(...) local a,b,c=tick(...)
         if roll>2 then driver.told(1,driver.energy()*F.numbers.energy_pool,'still') end;return a,b,c end""")
        return vm

    def fly(self, vm, seconds, keys=FLY, rate=60):
        vm.globals().run(seconds, rate, vm.eval(keys))
        return vm.eval('size()')

    def test_guard_top_speed_and_boost_at_every_frame_rate(self):
        for rules, top, boosted, seconds in ((FULL, 5760, 8640, 3.5), (OTHER, 4224, 8448, 1.8)):
            for rate in (20, 60, 144):
                with self.subTest(rules=rules[:20], rate=rate):
                    vm = self.start(rules)
                    self.assertAlmostEqual(self.fly(vm, 6, FLY, rate), top, delta=top * .02)
                    self.assertAlmostEqual(self.fly(vm, seconds, BOOST, rate), boosted, delta=boosted * .03)
                    self.assertGreater(vm.eval('driver.energy()'), 0)
                    # It runs out, and what was above the top speed is gone at once.
                    self.assertLess(self.fly(vm, 4.2 - seconds, BOOST, rate), top * 1.03)
                    self.assertLess(vm.eval('apart'), 1, 'the host gets the same path from the same input')

    def test_guard_it_sinks_level_and_hangs_over_the_ground(self):
        vm = self.start(FULL)
        self.fly(vm, 1, '{}')
        self.assertLess(vm.eval('me.v.Z'), -300)
        vm = self.start(FULL, 480)
        self.fly(vm, 6, '{}')
        self.assertTrue(380 < vm.eval('me.at.Z') < 960, vm.eval('me.at.Z'))

    def test_guard_the_nose_goes_to_the_host_and_lifts_the_hull(self):
        for rules, limit in ((FULL, 80), (OTHER, 60)):
            vm = self.start(rules)
            self.fly(vm, 3)
            vm.execute('mouse=vec(0,40,0)')
            self.fly(vm, 1)
            self.assertGreater(abs(vm.eval('pitch')), 5)
            self.fly(vm, 5)
            self.assertAlmostEqual(abs(vm.eval('pitch')), limit, delta=.01)
            self.assertEqual(vm.eval('pitch') > 0, vm.eval('me.v.Z') > 0)

    def test_guard_the_mouse_turns_it_and_the_keys_only_by_choice(self):
        vm = self.start(FULL)
        vm.execute('mouse=vec(5,0,0)')
        self.fly(vm, 2)
        self.assertNotEqual(round(vm.eval('yaw')), 0)
        for extra, turns in (('', False), (',scout_flier_key_turn=1', True)):
            vm = self.start(FULL + extra)
            self.fly(vm, 1, '{D=true}')
            self.assertEqual(vm.eval('yaw') > 20, turns)
            self.assertEqual(vm.eval('me.v.Y'), 0)

    def test_guard_a_turn_waits_while_a_player_holds_the_hull(self):
        vm = motion.VehicleMotionTests().start(
            'scout_flier', 500000, motion.BOX, '{' + FULL + '}',
            before=f'directory=[[{motion.RUNTIME.as_posix()}/]];' + motion.PLAYERS)
        vm.execute('''mx=0;function pc:GetInputAnalogKeyState(k) return k.KeyName=='MouseX' and mx or 0 end
            run(.5,60,{W=true});target=player(me.at.X+100+40+flat()*.2,0,2,false)
            -- The player stays at the hull's height, however it sinks.
            function fly(n) for i=1,n do target.at.Z=me.at.Z;run(1/60,60,{W=true}) end end
            fly(120)
            assert(table.concat(reports,' '):find('VEHICLE_DRIVER|held|1',1,true),'not held')
            stood=yaw;mx=20;fly(30);mx=0;held=yaw;ahead=me.at.X+100-(target.at.X-40)
            target.at=vec(1e7,0,0);run(1/60,60,{W=true});first=yaw''')
        self.assertLess(vm.eval('ahead'), 1, 'still held')
        self.assertLess(abs(vm.eval('held-stood')), 4, 'at most a frame of it')
        self.assertLess(abs(vm.eval('first-held')), 4, 'no turn saved up at the player')

    def test_guard_a_match_of_an_older_host_keeps_the_simple_flight(self):
        # That host sends the handling alone, and doesn't know this flight.
        for rules, there in (("{handling='full'}", False), ("{handling='full',scout_flier_cap_reset=0}", True),
                             ("{handling='simple',scout_flier_cap_reset=0}", False), ('nil', False)):
            with self.subTest(rules=rules):
                test = client.VehicleClientTests('start')
                run = test.start(client.WEAPON_FIXTURE + f';env.vehicle_rules={rules}')
                run(f"assert((env.flightFactory('scout_flier')~=nil)=={str(there).lower()})")

    def test_guard_the_simple_flight_is_unchanged(self):
        # The numbers from test_vehicle_motion.ROLES; the pitch and the energy belong to the full flight only.
        vm = self.start("handling='simple',scout_flier_thrust=5")
        self.assertAlmostEqual(self.fly(vm, 12), 5980, delta=30)
        self.assertAlmostEqual(self.fly(vm, 12, '{W=true,LeftShift=true}'), 9430, delta=60)
        self.assertEqual(vm.eval('pitch'), 0)
        self.assertIsNone(vm.eval('driver.energy()'))



class SimpleNoseTests(unittest.TestCase):
    """FIX(scout-flier-gun) T3BackEndServer#927: with the simple drive the Shrike's nose goes to the host as the control
    pitch too (the host aims the gun at the camera that tilts with it); a hover still sends its look's pitch."""
    OLD = 'Pitch=s.pilot and s.pilot.pitch or nose or s.lookPitch or 0'

    def nose(self, role, height, source=None):
        vm = motion.VehicleMotionTests().start(role, height)
        if source is not None:
            vm.globals()['driverFactory'] = vm.execute(source)
            vm.execute(f"build('{role}',{{X=0,Y=0,Z={height}}});run(.1,60)")
        vm.execute("function pc:GetInputAnalogKeyState(key) return key.KeyName=='MouseY' and mouse.Y or 0 end")
        vm.globals().run(.5, 60, vm.eval(FLY))
        vm.execute('mouse=vec(0,40,0)')
        vm.globals().run(1, 60, vm.eval(FLY))
        return vm.eval('pitch')

    def test_guard_the_simple_drive_sends_the_shrikes_nose(self):
        self.assertGreater(abs(self.nose('scout_flier', 500000)), 5)
        source = (motion.RUNTIME / 'vehicle_driver.lua').read_text('utf-8')
        before = source.replace(self.OLD, 'Pitch=s.pilot and s.pilot.pitch or s.lookPitch or 0')
        self.assertEqual(self.nose('grav_cycle', 95), self.nose('grav_cycle', 95, before), 'a hover sent a nose')

    def test_undo_proof_the_nose_guard_fails_without_the_fix(self):
        source = (motion.RUNTIME / 'vehicle_driver.lua').read_text('utf-8')
        self.assertEqual(source.count(self.OLD), 1)
        undone = source.replace(self.OLD, 'Pitch=s.pilot and s.pilot.pitch or s.lookPitch or 0')
        self.assertLessEqual(abs(self.nose('scout_flier', 500000, undone)), 5)


if __name__ == '__main__':
    unittest.main()
