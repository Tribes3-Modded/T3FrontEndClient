"""FIX(vehicle-view-steering) T3BackEndServer#1037: the Grav Cycle turns toward where the driver looks."""
import unittest

from community_transport import CLIENT_RULES
import test_vehicle_client as client
import test_vehicle_motion as motion

VIEW = "handling='full',grav_cycle_turn_control='view'"
KEYS = "handling='full',grav_cycle_turn_control='keys'"
MOUSE = """mx=0
function pc:GetInputAnalogKeyState(k) return k.KeyName=='MouseX' and mx or 0 end
function off(a) return math.abs((yaw-a+180)%360-180) end"""


class VehicleSteeringDriverTests(unittest.TestCase):
    """Through the Starter's own driver and controls."""

    def start(self, rules):
        vm = motion.VehicleMotionTests().start('grav_cycle', 95, '', rules and f'{{{rules}}}')
        vm.execute(MOUSE + ';run(.1,60)')
        return vm

    def test_guard_the_hull_turns_toward_the_view_at_every_frame_rate(self):
        for rate in (20, 60, 144):
            with self.subTest(rate=rate):
                vm = self.start(VIEW)
                # 250 counts of .16 degrees in one frame, then the mouse rests.
                vm.execute(f'mx=250;run(1/{rate},{rate},{{W=true}});mx=0;first=yaw;run(1.5,{rate},{{W=true}})')
                self.assertLess(vm.eval('first'), 16, 'no jump')
                self.assertAlmostEqual(vm.eval('yaw'), 40, delta=.3)
                self.assertLess(vm.eval('apart'), .5, 'the host gets the same move')
                vm.execute(f'mx=-250;run(1/{rate},{rate},{{W=true}});mx=0;run(1.5,{rate},{{W=true}})')
                self.assertAlmostEqual(vm.eval('yaw'), 0, delta=.3)

    def test_guard_a_and_d_turn_it_only_with_their_setting(self):
        for rules, turned in ((VIEW, 0), (KEYS, 106), ("handling='full'", 106), (None, 106)):
            with self.subTest(rules=rules):
                vm = self.start(rules)
                vm.execute('run(1,50,{D=true})')
                self.assertAlmostEqual(vm.eval('off(0)'), turned, delta=3)
                if turned:  # Here the mouse steers nothing.
                    vm.execute('was=yaw;mx=50;run(1,50,{W=true})')
                    self.assertAlmostEqual(vm.eval('off(was)'), 0, delta=.01)

    def test_guard_a_turn_without_room_waits_and_starts_from_rest(self):
        vm = self.start(VIEW)
        vm.execute('''local make=driverFactory
            driverFactory=function(env,world,view,floor,sweep,...)
             return make(env,world,view,floor,function(a,b,c,d,...)
              if stuck and d.yaw and d.Z==.5 then return true end
              return sweep(a,b,c,d,...)
             end,...)
            end
            build('grav_cycle',{X=0,Y=0,Z=95});''' + MOUSE + ''';run(.1,60)
            stuck=true;mx=250;run(1/60,60,{W=true});mx=0;run(1,60,{W=true})
            held=yaw;stuck=false;run(1/60,60,{W=true});first=yaw;run(1.5,60,{W=true})''')
        self.assertEqual(vm.eval('held'), 0)
        self.assertLess(vm.eval('first'), 4, 'no turn saved up at the wall')
        self.assertAlmostEqual(vm.eval('yaw'), 40, delta=.3, msg='it still wants to where the driver looks')

    def test_guard_no_keys_yet_no_turn(self):
        # A key still held from boarding: nothing counts until all are up.
        vm = self.start(VIEW)
        vm.execute("build('grav_cycle',{X=0,Y=0,Z=95});" + MOUSE + ';mx=50;run(.5,60,{W=true})')
        self.assertAlmostEqual(vm.eval('off(0)'), 0, delta=.01)
        vm.execute('mx=0;run(.1,60);run(1,60,{W=true})')
        self.assertAlmostEqual(vm.eval('off(0)'), 0, delta=.01, msg='nor afterwards')

    def test_guard_a_turn_waits_while_a_player_holds_the_hull(self):
        held = motion.HeldPlayerTests('ahead')
        vm = held.ahead(2, 'false', hover=f'{{{VIEW}}}', seconds=2)
        vm.execute(MOUSE + '''
            mx=250;run(1/60,60,{W=true});mx=0;run(1,60,{W=true});stood=yaw
            target.at=vec(1e6,0,95);run(1/60,60,{W=true});first=yaw;run(1.5,60,{W=true})''')
        self.assertLess(vm.eval('stood'), 2, 'at most the one frame before it is held again')
        self.assertLess(vm.eval('first'), 5, 'no turn saved up at the player')
        self.assertAlmostEqual(vm.eval('yaw'), 40, delta=.3)


class VehicleSteeringViewTests(unittest.TestCase):
    def test_guard_the_camera_looks_where_the_driver_looks(self):
        test = client.VehicleClientTests('start')
        run = test.start(client.WEAPON_FIXTURE + client.CAMERA_FIXTURE + f';env.vehicle_rules={{{VIEW}}}')
        run("""
            function pc:GetInputAnalogKeyState(k) return k.KeyName=='MouseX' and (mx or 0) or 0 end
            mount(13,'grav_cycle',false);tick();tick()
            local lens,car=camera.RootComponent,visible[13].pawn
            assert(lens.loc.X==-590 and lens.loc.Y==0 and lens.loc.Z==240)
            local before=lens.rot.Yaw
            mx=250;tick({},.016);mx=0
            local look=lens.rot.Yaw-before
            assert(look>20 and look<=40,'look '..look)
            -- Behind the hull as seen along the view, at the same distance and height.
            assert(math.abs(math.deg(math.atan(-lens.loc.Y,-lens.loc.X))-look)<.01,lens.loc.Y)
            assert(math.abs(math.sqrt(lens.loc.X^2+lens.loc.Y^2)-590)<.01 and lens.loc.Z==240)
            -- The way to the camera is checked there, not behind the hull.
            wallAt=300;tick({},.016)
            look=lens.rot.Yaw-before
            assert(math.sqrt(lens.loc.X^2+lens.loc.Y^2)<=300)
            -- The probe goes to where the camera stood before this tick's turn.
            tick({},.016);assert(math.abs((heading-look-180-car:K2_GetActorRotation().Yaw+180)%360-180)<1,heading..' '..look)
            look=lens.rot.Yaw-before
            assert(math.abs(math.deg(math.atan(-lens.loc.Y,-lens.loc.X))-look)<.01)
            service.stop()
        """)
        test.assert_healthy(test.lua)

    def test_the_starter_knows_both_words(self):
        self.assertEqual(set(CLIENT_RULES['vehicle.grav_cycle_turn_control']), {'view', 'keys'})



# TA's limits: 15000 and 16383 of 65536 a turn.
TA_DOWN, TA_UP = 15000 * 360 / 65536, 16383 * 360 / 65536
LOOKS = ((VIEW, TA_DOWN, TA_UP), ("handling='simple'", TA_DOWN, TA_UP), (KEYS, TA_DOWN, TA_UP),
         ('grav_cycle_view_down=45,grav_cycle_view_up=30', 45, 30))
MOUSE_Y = """my=0
function pc:GetInputAnalogKeyState(k) return k.KeyName=='MouseY' and my or 0 end"""


class VehicleViewPitchDriverTests(unittest.TestCase):
    """FIX(vehicle-view-pitch) T3BackEndServer#1104: the mouse looks up and down within the lobby's limits; the hull
    stays level and turns no other way for it."""

    def test_guard_the_driver_looks_up_and_down_within_the_limits(self):
        for rules, down, up in LOOKS:
            with self.subTest(rules=rules):
                vm = VehicleSteeringDriverTests.start(self, rules)
                # 100 counts of .145 degrees in one frame, then the mouse rests: the view stays there.
                vm.execute(MOUSE_Y + ';my=100;run(1/60,60,{W=true});my=0;run(.5,60,{W=true})')
                self.assertAlmostEqual(vm.eval('pitch'), min(14.5, up), delta=.001)
                vm.execute('my=1000;run(1,60,{W=true});my=0;run(.1,60,{W=true})')
                self.assertAlmostEqual(vm.eval('pitch'), up, delta=.001)
                vm.execute('my=-1000;run(1,60,{W=true});my=0;run(.1,60,{W=true})')
                self.assertAlmostEqual(vm.eval('pitch'), -down, delta=.001)
                self.assertAlmostEqual(vm.eval('yaw'), 0, delta=.01, msg='looking up and down turns nothing')
                self.assertLess(vm.eval('apart'), .5, 'the host gets the same move')

    def test_guard_level_when_the_lobby_says_so_and_no_look_before_the_keys(self):
        vm = VehicleSteeringDriverTests.start(self, 'grav_cycle_view_down=0,grav_cycle_view_up=0')
        vm.execute(MOUSE_Y + ';my=100;run(.5,60,{W=true})')
        self.assertEqual(vm.eval('pitch'), 0)
        vm = VehicleSteeringDriverTests.start(self, VIEW)
        vm.execute("build('grav_cycle',{X=0,Y=0,Z=95});" + MOUSE_Y + ';my=100;run(.5,60,{W=true})')
        self.assertEqual(vm.eval('pitch'), 0, 'a key still held from boarding')
        vm.execute('my=0;run(.1,60);my=100;run(1/60,60,{W=true})')
        self.assertAlmostEqual(vm.eval('pitch'), 14.5, delta=.001, msg='then it looks')


class VehicleViewPitchCameraTests(unittest.TestCase):
    def test_guard_the_camera_swings_around_the_hull_as_the_driver_looks(self):
        """FIX(vehicle-view-pitch) T3BackEndServer#1104."""
        for rules, down, up in LOOKS:
            with self.subTest(rules=rules):
                test = client.VehicleClientTests('start')
                run = test.start(client.WEAPON_FIXTURE + client.CAMERA_FIXTURE + f';env.vehicle_rules={{{rules}}}')
                run(f"""
                    function pc:GetInputAnalogKeyState(k) return k.KeyName=='MouseY' and (my or 0) or 0 end
                    mount(13,'grav_cycle',false);tick();tick()
                    local lens=camera.RootComponent
                    local level,reach=lens.rot.Pitch,math.sqrt(590^2+240^2)
                    assert(lens.loc.X==-590 and lens.loc.Z==240)
                    my=100;tick({{}},.016);my=0
                    local up=math.min(14.5,{up})
                    assert(math.abs(lens.rot.Pitch-level-up)<.01,lens.rot.Pitch)
                    -- Looking up it swings down behind the hull, at the same distance.
                    local a=math.rad(up)
                    assert(math.abs(lens.loc.X-(-590*math.cos(a)-240*math.sin(a)))<.01 and math.abs(lens.loc.Y)<.01)
                    assert(math.abs(lens.loc.Z-(-590*math.sin(a)+240*math.cos(a)))<.01)
                    assert(math.abs(math.sqrt(lens.loc.X^2+lens.loc.Z^2)-reach)<.01)
                    my=-1000;for i=1,30 do tick({{}},.016) end;my=0
                    assert(math.abs(lens.rot.Pitch-level+{down})<.01,lens.rot.Pitch)
                    assert(lens.loc.Z>240,'looking down it rises behind')
                    service.stop()
                """)
                test.assert_healthy(test.lua)

    def test_the_starter_knows_both_limits(self):
        self.assertEqual((CLIENT_RULES['vehicle.grav_cycle_view_down'], CLIENT_RULES['vehicle.grav_cycle_view_up']),
                         ((), ()))


if __name__ == '__main__':
    unittest.main()
