"""FIX(vehicle-view-steering) T3BackEndServer#1037: the Grav Cycle turns toward where the driver looks."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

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

    def start(self, rules, driver=None):
        # driver: a changed vehicle_driver.lua, for an undo proof.
        before = '' if driver is None else 'driverFactory=load([=====[' + driver + ']=====])()'
        vm = motion.VehicleMotionTests().start('grav_cycle', 95, '', rules and f'{{{rules}}}', before)
        vm.execute(MOUSE + ';run(.1,60)')
        return vm

    def test_guard_invalid_turn_parameters_keep_mouse_and_key_steering(self):
        # Exercise both inputs together without changing the chosen key rate.
        def ride(extra):
            vm = self.start("handling='full',grav_cycle_turn_control='both',grav_cycle_turn_key_rate=90" + extra)
            vm.execute('mx=40;run(1/60,60,{D=true});mx=0;run(.25,60,{D=true})')
            return vm.eval('yaw')
        expected = ride('')
        self.assertGreater(expected, 5)
        for invalid in ('gain=0', 'limit=0/0', 'damping=0', 'inertia=-1', 'damping=math.huge',
                        'limit=1200,grav_cycle_turn_damping=2e-307', 'limit=1e-323,grav_cycle_turn_damping=.8'):
            with self.subTest(invalid=invalid):
                self.assertAlmostEqual(ride(',grav_cycle_turn_' + invalid), expected, delta=.01)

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
            -- vehicle-camera-ta: measured from the seat's pivot; the ride's distance R (vehicle-camera-framing: the
            -- Grav Cycle's framing on this 16:9 screen) and TA's eye height H.
            local b=env.boomFor.grav_cycle
            local pv,R,H=b.pivot,b.framing or -b.position.X,b.position.Z
            local function rel() local l=lens.loc return l.X-pv.X,l.Y-pv.Y,l.Z-pv.Z end
            local x,y,z=rel()
            assert(math.abs(x+R)<1e-6 and math.abs(y)<1e-6 and math.abs(z-H)<1e-6)
            local before=lens.rot.Yaw
            mx=250;tick({},.016);mx=0
            local look=lens.rot.Yaw-before
            assert(look>20 and look<=40,'look '..look)
            -- Behind the pivot as seen along the view, at the same distance and height.
            x,y,z=rel()
            assert(math.abs(math.deg(math.atan(-y,-x))-look)<.01,y)
            assert(math.abs(math.sqrt(x^2+y^2)-R)<.01 and math.abs(z-H)<1e-6)
            -- The way to the camera is checked there, not behind the hull.
            wallAt=R*.6;tick({},.016)
            look=lens.rot.Yaw-before
            x,y,z=rel()
            assert(math.sqrt(x^2+y^2)<=R*.6+1e-6)
            -- The probe goes to where the camera stood before this tick's turn.
            tick({},.016);assert(math.abs((heading-look-180-car:K2_GetActorRotation().Yaw+180)%360-180)<1,heading..' '..look)
            look=lens.rot.Yaw-before
            x,y,z=rel()
            assert(math.abs(math.deg(math.atan(-y,-x))-look)<.01)
            service.stop()
        """)
        test.assert_healthy(test.lua)

    def test_the_starter_knows_both_words(self):
        self.assertEqual(set(CLIENT_RULES['vehicle.grav_cycle_turn_control']), {'view', 'keys', 'both'})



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
                    -- vehicle-camera-ta: measured from the seat's pivot; the ride's distance R (vehicle-camera-framing: the
                    -- Grav Cycle's framing on this 16:9 screen) and TA's eye height H.
                    local b=env.boomFor.grav_cycle
                    local pv,R,H=b.pivot,b.framing or -b.position.X,b.position.Z
                    local function rel() local l=lens.loc return l.X-pv.X,l.Y-pv.Y,l.Z-pv.Z end
                    local level=lens.rot.Pitch
                    local x,y,z=rel()
                    assert(level==0 and math.abs(x+R)<1e-6 and math.abs(z-H)<1e-6)
                    my=100;tick({{}},.016);my=0
                    local up=math.min(14.5,{up})
                    assert(math.abs(lens.rot.Pitch-level-up)<.01,lens.rot.Pitch)
                    -- Looking up it swings down behind the pivot; the Grav Cycle (no bRotateCameraUnderVehicle)
                    -- shortens the arm below the pivot as TA does, then adds the eye height up the view.
                    local a=math.rad(up)
                    local dx,dz=-R*math.cos(a),-R*math.sin(a)
                    if dz<0 then local k=(R-math.abs(dz))/(R+math.abs(dz));dx,dz=dx*k,dz*k end
                    x,y,z=rel()
                    assert(math.abs(x-(dx-H*math.sin(a)))<.01 and math.abs(y)<.01,x)
                    assert(math.abs(z-(dz+H*math.cos(a)))<.01,z)
                    if up>0 then assert(math.sqrt(x^2+z^2)<math.sqrt(R^2+H^2),'looking up it comes in') end
                    my=-1000;for i=1,30 do tick({{}},.016) end;my=0
                    assert(math.abs(lens.rot.Pitch-level+{down})<.01,lens.rot.Pitch)
                    x,y,z=rel()
                    assert(z>H,'looking down it rises behind')
                    service.stop()
                """)
                test.assert_healthy(test.lua)

    def test_the_starter_knows_both_limits(self):
        self.assertEqual((CLIENT_RULES['vehicle.grav_cycle_view_down'], CLIENT_RULES['vehicle.grav_cycle_view_up']),
                         ((), ()))


CONTROLS = Path(__file__).resolve().parent / 'runtime-fixes' / 'vehicle_controls.lua'
BOTH = "handling='full',grav_cycle_turn_control='both',grav_cycle_turn_key_rate=106"
VIEW_KEYS = VIEW + ',grav_cycle_turn_key_rate=106'


def own_look(across, up):
    """A driver whose env carries a learnt look of across and up degrees per count."""
    return ('local make=driverFactory;driverFactory=function(env,...) '
            f'env.look={{scale=function() return {across},{up} end}};return make(env,...) end')


class VehicleOwnMouseDriverTests(unittest.TestCase):
    """FIX(vehicle-own-mouse) T3BackEndServer#1157: a vehicle's view turns by the player's own look."""

    def test_guard_the_hull_and_the_view_follow_the_players_own_look(self):
        for across, up in ((.1, -.05), (.02, .03)):
            with self.subTest(across=across, up=up):
                vm = motion.VehicleMotionTests().start('grav_cycle', 95, '', f'{{{VIEW}}}', before=own_look(across, up))
                vm.execute(MOUSE + ';run(.1,60);mx=250;run(1/60,60,{W=true});mx=0;run(1.5,60,{W=true})')
                self.assertAlmostEqual(vm.eval('yaw'), 250 * across, delta=.3)
                self.assertLess(vm.eval('apart'), .5, 'the host gets the same move')
                # Up and down too, invert-Y included: the learnt number carries its sign.
                vm.execute(MOUSE_Y + ';my=100;run(1/60,60,{W=true});my=0;run(.5,60,{W=true})')
                self.assertAlmostEqual(vm.eval('pitch'), 100 * up, delta=.001)

    def test_guard_nothing_learnt_keeps_the_fixed_degrees(self):
        for look in ('nil,nil', "'x',0/0", "error('broken')"):
            with self.subTest(look=look):
                before = ('local make=driverFactory;driverFactory=function(env,...) '
                          f'env.look={{scale=function() return {look} end}};return make(env,...) end')
                vm = motion.VehicleMotionTests().start('grav_cycle', 95, '', f'{{{VIEW}}}', before=before)
                vm.execute(MOUSE + ';run(.1,60);mx=250;run(1/60,60,{W=true});mx=0;run(1.5,60,{W=true})')
                self.assertAlmostEqual(vm.eval('yaw'), 40, delta=.3)


class VehicleOwnMouseControlsTests(unittest.TestCase):
    """FIX(vehicle-own-mouse) T3BackEndServer#1157: the Shrike's nose and the simple flight take the same degrees."""

    def vm(self, scale):
        vm = LuaRuntime(unpack_returned_tuples=True)
        vm.globals().controls = vm.execute(CONTROLS.read_text(encoding='utf-8'))
        vm.globals().motion = vm.execute(CONTROLS.with_name('vehicle_motion.lua').read_text(encoding='utf-8'))
        vm.execute(f"""function FName(s) return s end
            pc={{IsInputKeyDown=function() return false end}}
            read,step,mouse,accelerate,degrees=controls(pc,motion,{scale})""")
        return vm

    def test_guard_every_axis_takes_the_learnt_degrees_or_the_fixed_ones(self):
        for scale, x, y in (('function() return .05,-.04 end', .5, -.8), ('nil', 1.6, 2.9),
                            ('function() return .05 end', .5, 2.9), ('function() return nil,-.04 end', 1.6, -.8),
                            ('function() error("no") end', 1.6, 2.9), ('function() return 0,1/0 end', 1.6, 2.9)):
            with self.subTest(scale=scale):
                vm = self.vm(scale)
                got = vm.eval('{degrees(10,20)}')
                self.assertAlmostEqual(got[1], x, places=9)
                self.assertAlmostEqual(got[2], y, places=9)
                # The Shrike's nose gets the same degrees.
                vm.execute('pilot={heading=0,bank=0,pitch=0,step=function(a,b) moved={a,b} end}'
                           ';step({},true,.02,0,nil,10,20,pilot)')
                self.assertAlmostEqual(vm.eval('moved[1]'), x, places=9)
                self.assertAlmostEqual(vm.eval('moved[2]'), y, places=9)
                # And the simple flight: the whole turn ends up in the heading.
                vm = self.vm(scale)
                vm.execute('h=0;for i=1,200 do h=step({},true,.02,h,nil,i==1 and 10 or 0,0).heading end')
                self.assertAlmostEqual(vm.eval('h'), x, delta=1e-6)


# The game's own look on foot: each frame it turns the control rotation by the mouse times the player's degrees per
# count; the Starter reads once in its tick and once a frame later.
LOOKING = """
afterFrames={}
function ExecuteInGameThreadAfterFrames(n,fn) assert(n==1);afterFrames[#afterFrames+1]=fn end
frame=1/60
function clock:GetWorldDeltaSeconds(w) assert(w==world);return frame end
view={yaw=0,pitch=0}
mx,my=0,0
function pc:GetControlRotation() return {Pitch=view.pitch,Yaw=view.yaw,Roll=0} end
function pc:GetInputAnalogKeyState(k) return k.KeyName=='MouseX' and mx or k.KeyName=='MouseY' and my or 0 end
function gameFrame(x,y,across,up)
 mx,my=x,y;view.yaw=view.yaw+x*across;view.pitch=view.pitch+y*up;now=now+frame
 local waiting=afterFrames;afterFrames={}
 for _,fn in ipairs(waiting) do fn() end
end
function lookAround(times,across,up)
 for i=1,times do tick({},.016);gameFrame(3+i%4,-(2+i%3),across,up) end
 mx,my=0,0
end
"""


def learner(setup=''):
    """look() over a game whose look turns the view by the mouse times across and up each frame. setup runs first."""
    vm = LuaRuntime(unpack_returned_tuples=True)
    vm.globals().controls = vm.execute(CONTROLS.read_text(encoding='utf-8'))
    vm.execute("""now,yaw,pitch,level,mx,my,body,waiting,frames,kick=0,0,0,0,0,0,1,{},1,0
        step=1/60
        function read() return {yaw=yaw,pitch=pitch,dx=mx,dy=my,time=now,delta=step,pawn=body} end
        function later(fn) waiting[#waiting+1]=fn;return true end""")
    vm.execute(setup)
    vm.execute("""L=controls.look(read,later)
        -- One sample: a reading, the game's frame with this mouse, then the reading one frame later.
        function sample(x,y,across,up)
         pitch=level
         L.sample(function() return true end)
         mx,my=x,y;yaw=yaw+x*across+kick;pitch=pitch+y*up;now=now+step*frames
         local w=waiting;waiting={}
         for _,fn in ipairs(w) do fn() end
        end""")
    return vm


class VehicleLookLearningTests(unittest.TestCase):
    """FIX(vehicle-own-mouse) T3BackEndServer#1157: what the game's own look does per count, learnt on foot."""

    def test_guard_it_learns_the_games_own_turn_per_count_with_its_sign(self):
        for across, up in ((.07 * 2.5, .07 * 2.5), (.02, -.031), (-.5, 1.2)):
            with self.subTest(across=across, up=up):
                vm = learner()
                vm.execute(f'for i=1,4 do sample(3+i,-(2+i),{across},{up}) end')
                self.assertEqual(vm.eval('{L.scale()}')[1], None, 'not from four frames')
                # A few frames with something else turning the view (recoil): the median keeps the look.
                vm.execute(f'for i=1,15 do kick=(i%5==0) and 7 or 0;sample(3+i%4,-(2+i%3),{across},{up}) end;kick=0')
                got = vm.eval('{L.scale()}')
                self.assertAlmostEqual(got[1], across, places=9)
                self.assertAlmostEqual(got[2], up, places=9)
                # A new sensitivity is taken over as it is looked with.
                vm.execute(f'for i=1,15 do sample(3+i%4,-(2+i%3),{across * 2},{up * 2}) end')
                got = vm.eval('{L.scale()}')
                self.assertAlmostEqual(got[1], across * 2, places=9)
                self.assertAlmostEqual(got[2], up * 2, places=9)

    def test_guard_frames_that_dont_show_the_look_are_left_out(self):
        for setup, why in (('frames=2', 'two frames apart'),
                           ('function read() body=body+1;return {yaw=yaw,pitch=pitch,dx=mx,dy=my,time=now,delta=step,'
                            'pawn=body} end', 'a new body'),
                           ('kick=60', 'a jump of the view'), ('level=85', 'up and down near the limit'),
                           ('function later() return false end', 'no next frame'),
                           ('function later() error("gone") end', 'the next frame fails'),
                           ('function read() error("gone") end', 'nothing to read')):
            with self.subTest(why=why):
                vm = learner(setup)
                # The same mouse every frame: what is left in would agree with itself and be taken.
                vm.execute('for i=1,20 do sample(4,3,.1,.05) end')
                got = vm.eval('{L.scale()}')
                if why == 'up and down near the limit':
                    self.assertAlmostEqual(got[1], .1, places=9, msg='across still counts')
                    self.assertIsNone(got[2])
                elif why == 'a jump of the view':
                    self.assertIsNone(got[1])
                    self.assertAlmostEqual(got[2], .05, places=9, msg='up and down still counts')
                else:
                    self.assertEqual((got[1], got[2]), (None, None))
        vm = learner()
        vm.execute('for i=1,20 do sample(0,0,.1,.1) end')
        self.assertEqual(vm.eval('{L.scale()}')[1], None, 'no mouse, nothing learnt')


class VehicleOwnMouseClientTests(unittest.TestCase):
    def test_guard_the_starter_learns_the_look_on_foot_and_drives_with_it(self):
        """FIX(vehicle-own-mouse) T3BackEndServer#1157."""
        test = client.VehicleClientTests('start')
        run = test.start(client.WEAPON_FIXTURE + client.CAMERA_FIXTURE + f';env.vehicle_rules={{{VIEW}}}' + LOOKING)
        run("""
            lookAround(20,.1,-.05)
            local x,y=env.look.scale()
            assert(math.abs(x-.1)<1e-9 and math.abs(y+.05)<1e-9,tostring(x)..' '..tostring(y))
            mount(13,'grav_cycle',false);tick();tick()
            -- Riding, nothing is learnt.
            lookAround(20,.3,.3)
            x,y=env.look.scale()
            assert(math.abs(x-.1)<1e-9 and math.abs(y+.05)<1e-9,tostring(x)..' '..tostring(y))
            for i=1,10 do tick({},.2) end
            local lens=camera.RootComponent
            local before,level=lens.rot.Yaw,lens.rot.Pitch
            mx=250;tick({},.016);mx=0
            local look=lens.rot.Yaw-before
            assert(look>12 and look<=25,'look '..look)
            my=100;tick({},.016);my=0
            assert(math.abs(lens.rot.Pitch-level+5)<.01,'pitch '..(lens.rot.Pitch-level))
            service.stop()
        """)
        test.assert_healthy(test.lua)


class VehicleKeySteeringTests(unittest.TestCase):
    """FIX(vehicle-key-steering) T3BackEndServer#1157: keys turn the view, and the hull follows."""

    def test_guard_arrows_and_with_both_a_and_d_turn_the_view(self):
        for rules, keys, turned in ((VIEW_KEYS, 'Right', 53), (VIEW_KEYS, 'Left', -53), (VIEW_KEYS, 'D', 0),
                                    (BOTH, 'D', 53), (BOTH, 'A', -53), (BOTH, 'Right', 53), (BOTH, 'D=true,Right', 53),
                                    (BOTH, 'D=true,Left', 0),
                                    (VIEW, 'Right', 0), (BOTH.replace('=106', '=0'), 'D', 0),
                                    (VIEW_KEYS.replace('=106', '=212'), 'Right', 106)):
            with self.subTest(rules=rules, keys=keys):
                vm = VehicleSteeringDriverTests.start(self, rules)
                vm.execute(f'run(.5,60,{{{keys}=true}});run(1.5,60)')
                self.assertAlmostEqual(vm.eval('yaw'), turned, delta=.5)

    def test_guard_a_and_d_still_turn_the_hull_itself_when_the_lobby_chose_them(self):
        for keys, turned in (('D', 53), ('Right', 0)):
            with self.subTest(keys=keys):
                vm = VehicleSteeringDriverTests.start(self, KEYS + ',grav_cycle_turn_key_rate=106')
                vm.execute(f'run(.5,60,{{{keys}=true}});run(1.5,60)')
                self.assertAlmostEqual(vm.eval('off(0)'), turned, delta=1.5)

    def test_the_starter_knows_the_key_rate(self):
        self.assertEqual(CLIENT_RULES['vehicle.grav_cycle_turn_key_rate'], ())


if __name__ == '__main__':
    unittest.main()


class VehicleNoseAimDriverTests(unittest.TestCase):
    """FIX(vehicle-nose-aim) T3BackEndServer#1204: with the lobby's setting on, the Starter leans the nose for the
    look it sends the host, at the setting's rate and within its limit; off, and without the setting, the hull stays
    as W and S and the ground leave it. Through the Starter's own driver and controls."""

    def lean(self, rules, counts, seconds=.5, frames=1, driver=None):
        # vehicle-nose-drawn (T3BackEndServer#1204): the look leans the drawn mesh (pilotPose) only, never the boxes.
        vm = VehicleSteeringDriverTests.start(self, rules, driver)
        vm.execute('drivenRow.pilotPose=function(p,r) drawnRot=r end;' + MOUSE_Y +
                   f';run(.5,60);level=-drivenRow.hull.body.RelativeRotation.Roll;drawnLevel=-drawnRot.Roll'
                   f';my={counts};run({frames}/60,60);my=0;run({seconds},60)')
        self.assertAlmostEqual(vm.eval('-drivenRow.hull.body.RelativeRotation.Roll-level'), 0, delta=1e-9,
                               msg='the boxes take no look')
        return vm.eval('-drawnRot.Roll-drawnLevel'), vm.eval('pitch')

    def test_guard_the_nose_follows_the_look_the_host_gets(self):
        for rules, limit, rate in ((VIEW + ",grav_cycle_nose_follows_aim='on'", 25, 90),
                                   ("grav_cycle_nose_follows_aim='on',grav_cycle_nose_aim_limit=10,"
                                    "grav_cycle_nose_aim_rate=30", 10, 30)):
            with self.subTest(rules=rules):
                nose, pitch = self.lean(rules, 100, 1)
                self.assertAlmostEqual(pitch, 14.5, delta=.001)
                self.assertAlmostEqual(nose, min(14.5, limit), delta=.01)
                nose, pitch = self.lean(rules, 300, 1, 3)  # at most 20.3 degrees a frame
                self.assertAlmostEqual(nose, limit, delta=.01)
                nose, _ = self.lean(rules, 100, 1 / 60)
                self.assertAlmostEqual(nose, rate * 2 / 60, delta=.01, msg='at its rate')

    def test_undo_proof_with_the_look_on_the_query_boxes_the_guard_fails(self):
        # FIX(vehicle-nose-drawn) T3BackEndServer#1204: the boxes leaning by the drawn attitude fail the look guard.
        import test_vehicle_client as client_tests
        source = (client_tests.RUNTIME / 'vehicle_driver.lua').read_text('utf-8')
        old = 'a,shown,gap,_,tilt=s.hover.update('
        self.assertEqual(source.count(old), 1)
        with self.assertRaisesRegex(AssertionError, 'the boxes take no look'):
            self.lean(VIEW + ",grav_cycle_nose_follows_aim='on'", 100, 1,
                      driver=source.replace(old, 'a,tilt,gap,_,shown=s.hover.update('))

    def test_guard_off_and_without_the_setting_the_look_leans_nothing(self):
        for rules in (VIEW + ",grav_cycle_nose_follows_aim='off'", VIEW, None):
            with self.subTest(rules=rules):
                nose, pitch = self.lean(rules, 100, 1)
                self.assertAlmostEqual(pitch, 14.5, delta=.001)
                self.assertAlmostEqual(nose, 0, delta=1e-9)

    # On a 15 degree slope at rest the hull leans with the ground; a box ends up inside something once it leans more
    # than 5 degrees either way.
    ROOM = """
        groundHeight=function(x,y) return x*math.tan(math.rad(15)) end
        boxIn=function(d) return math.abs(drivenRow.hull.body.RelativeRotation.Roll)>5 end
        most=0
        for i=1,120 do run(1/60,60);most=math.max(most,math.abs(drivenRow.hull.body.RelativeRotation.Roll)) end
    """

    def test_guard_on_the_ground_a_tilt_with_a_box_inside_is_not_taken(self):
        # FIX(vehicle-ground-tilt-room) T3BackEndServer#1204: as on the host, the Starter's query hull takes a ground
        # tilt only where none of its boxes ends up inside something.
        vm = VehicleSteeringDriverTests.start(self, "handling='full'")
        vm.execute(self.ROOM)
        self.assertLessEqual(vm.eval('most'), 5)
        self.assertGreater(vm.eval('most'), 1, 'the scene leans the hull at all')

    def test_undo_proof_without_the_ground_room_check_the_boxes_go_inside(self):
        import test_vehicle_client as client_tests
        source = (client_tests.RUNTIME / 'vehicle_driver.lua').read_text('utf-8')
        old = "    if not (ok and (hit==false or (c~=nil and not c.inside))) then s.hover.keep();tilt=nil end\n"
        self.assertEqual(source.count(old), 1)
        vm = VehicleSteeringDriverTests.start(self, "handling='full'", source.replace(old, ''))
        vm.execute(self.ROOM)
        self.assertGreater(vm.eval('most'), 5)

    def test_the_starter_knows_the_settings(self):
        self.assertEqual(set(CLIENT_RULES['vehicle.grav_cycle_nose_follows_aim']), {'on', 'off'})
        self.assertEqual((CLIENT_RULES['vehicle.grav_cycle_nose_aim_limit'],
                          CLIENT_RULES['vehicle.grav_cycle_nose_aim_rate']), ((), ()))
