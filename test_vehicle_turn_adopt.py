"""FIX(vehicle-turn-adopt) T3BackEndServer#1285: the Starter takes the heading the host gives the hull it drives.

The host's word, turn|<vehicle>|<hundredths of a degree>, is handed to the drive for this player's own ride as its
driver (vehicle_client.lua), and the drive takes that heading at its next frame of the same ride (vehicle_driver.lua),
so the vehicle and the view stay together. Nothing else sets it: no look, flick or frame rate, on any vehicle. A host
that sends no turn| leaves the drive as it was. Driven through the Starter's own driver, as test_vehicle_seat_heading.py
does, and through the whole client for the word itself.
"""
import unittest

import test_vehicle_client as client
import test_vehicle_motion as motion

DRIVER = motion.RUNTIME / 'vehicle_driver.lua'
CLIENT = motion.RUNTIME / 'vehicle_client.lua'
VIEW = "handling='full',grav_cycle_turn_control='view'"
FULL = "handling='full'"
# Every vehicle with its plain drive, the Grav Cycle steered by the view and the Shrike with the full flight.
CASES = [(role, height, None) for role, height, _, _ in motion.ROLES] + [('grav_cycle', 95, VIEW),
                                                                        ('scout_flier', 2000, FULL)]
# The drive's own turn rate, in degrees a second, as test_vehicle_seat_heading.py reads it.
SETUP = """
function off(a) return math.abs((yaw-a+180)%360-180) end
function rateOf(role)
 local f=rules and role=='scout_flier' and flight.of(role,rules)
 return f and f.rate or role~='scout_flier' and hover(role,nil,1.92).turn or motion.simpleTurn
end
"""
ADOPT_BLOCK = '  if given and given.s==s then\n'
STEP = '  local command=s.step(s.read(),true,dt,s.yaw,s.hover and s.hover.turn,dx,dy,s.pilot,s.wheel)\n'
# What the host's marker is not: a drive that takes a far look as its heading by the size of the turn.
BY_SIZE = STEP + '  if dx~=0 then command.heading=(command.heading+100*dx+180)%360-180 end\n'


def ride(role, height, rules, driver=None):
    before = '' if driver is None else 'driverFactory=load([=====[' + driver + ']=====])()\n'
    vm = motion.VehicleMotionTests().start(role, height, '', rules and f'{{{rules}}}', before + SETUP)
    vm.execute(f"ROLE='{role}';RATE=rateOf(ROLE)")
    return vm


def patched(old, new, path=DRIVER):
    text = path.read_text('utf-8')
    assert text.count(old) == 1, old
    return text.replace(old, new)


class TurnAdoptDriveTests(unittest.TestCase):

    # Without subTest: a failure inside subTest is recorded, not raised, and the undo proofs need it raised.
    def adopted(self, driver=None):
        for role, height, rules in CASES:
            at = f'{role}, {rules}'
            vm = ride(role, height, rules, driver)
            vm.execute("""
            run(.5,60,{W=true})
            BEFORE=yaw
            H=(BEFORE+100+180)%360-180
            driver.turn(1,H)
            run(1/60,60,{W=true})
            FIRST=off(H)
            run(.5,60,{W=true})
            LATER=off(H)
            """)
            g = vm.globals()
            self.assertLessEqual(g.FIRST, g.RATE / 60 + 1e-6, at + ': the host\'s heading was not taken')
            self.assertLessEqual(g.LATER, g.RATE * (.5 + 1 / 60) + 1e-6, at + ': the drive went back to its own')

    def test_guard_the_hosts_heading_is_taken_at_the_next_frame_on_every_vehicle(self):
        self.adopted()

    def test_undo_proof_without_taking_it_the_guard_fails(self):
        with self.assertRaises(AssertionError):
            self.adopted(patched(ADOPT_BLOCK, '  if false then\n'))

    def test_guard_no_word_or_a_word_for_another_ride_changes_nothing(self):
        for role, height, rules in CASES:
            for word in ('', 'driver.turn(2,H)', 'driver.turn(1,0/0)', 'driver.turn(1,500)', 'driver.turn(1,nil)',
                         "driver.turn('1',H)"):
                with self.subTest(role=role, rules=rules, word=word):
                    vm = ride(role, height, rules)
                    vm.execute(f"""
                    run(.5,60,{{W=true}})
                    BEFORE=yaw
                    H=(BEFORE+100+180)%360-180
                    {word}
                    run(1/60,60,{{W=true}})
                    FIRST=off(BEFORE)
                    """)
                    g = vm.globals()
                    self.assertLessEqual(g.FIRST, g.RATE / 60 + 1e-6)

    def test_guard_a_word_from_before_a_new_ride_is_not_taken_into_it(self):
        vm = ride('grav_cycle', 95, None)
        vm.execute("""
        run(.5,60,{W=true})
        H=(yaw+100+180)%360-180
        driver.turn(1,H)
        now=now-1               -- a new session (the clock went back), as test_vehicle_seat_heading.py makes one
        BEFORE=yaw
        run(1/60,60,{W=true})
        FIRST=off(BEFORE)
        """)
        g = vm.globals()
        self.assertLessEqual(g.FIRST, g.RATE / 60 + 1e-6)

    # A fast flick of the mouse at 30, 60 and 300 frames a second: the heading never goes further than the vehicle's
    # own turn since the flick began, plus 0.15 s (as test_vehicle_seat_heading.py allows); nothing takes the look.
    FLICK = """
    local counts=FLICKCOUNTS/FPS
    function pc:GetInputAnalogKeyState(k) return k.KeyName=='MouseX' and counts or 0 end
    local t0,last,total,worst=now,yaw,0,-math.huge
    for i=1,math.floor(FPS*.6+.5) do
     if i>FPS*.15 then counts=0 end
     run(1/FPS,FPS,{W=true})
     total=total+(yaw-last+180)%360-180;last=yaw
     worst=math.max(worst,math.abs(total)-RATE*(now-t0+.15))
    end
    WORST=worst
    """

    def flicked(self, driver=None):
        for role, height, rules in CASES:
            for fps in (30, 60, 300):
                at = f'{role}, {rules}, {fps} fps'
                vm = ride(role, height, rules, driver)
                vm.execute('run(.3,60,{W=true})')
                vm.execute(f'FPS={fps};FLICKCOUNTS=20000\n' + self.FLICK)
                self.assertLessEqual(vm.globals().WORST, 1e-6, at + ': the heading went beyond the vehicle\'s turn')

    def test_guard_a_fast_flick_at_any_frame_rate_never_moves_the_heading_beyond_the_drive(self):
        self.flicked()

    def test_undo_proof_taking_a_far_look_by_its_size_fails_the_flick_guard(self):
        with self.assertRaises(AssertionError):
            self.flicked(patched(STEP, BY_SIZE))

    # With a host that sends no turn| (an older one), the drive is the one without this fix, frame for frame.
    TRACE = """
    function pc:GetInputAnalogKeyState(k) return k.KeyName=='MouseX' and 40 or 0 end
    TRACE={}
    for i=1,120 do run(1/60,60,{W=true,D=i<60,A=i>=90}) TRACE[#TRACE+1]=yaw end
    """

    def traces(self, driver):
        out = {}
        for role, height, rules in CASES:
            vm = ride(role, height, rules, driver)
            vm.execute(self.TRACE)
            out[(role, rules)] = list(vm.globals().TRACE.values())
        return out

    def older_host(self, driver=None):
        before = self.traces(patched(ADOPT_BLOCK, '  if false then\n'))
        now = self.traces(driver)
        for key, trace in before.items():
            self.assertEqual(now[key], trace, f'{key}: the drive changed without a word from the host')

    def test_guard_with_an_older_host_the_drive_is_as_before(self):
        self.older_host()

    def test_undo_proof_a_drive_that_takes_its_look_by_size_fails_the_older_host_guard(self):
        with self.assertRaises(AssertionError):
            self.older_host(patched(STEP, BY_SIZE))


# The word itself, through the whole client: this player's own ride as its driver, the Grav Cycle's plain drive, the
# W key only, so the heading stays where it is unless the host's word moves it.
WORD = client.WEAPON_FIXTURE + """
function ride() mount(42,'grav_cycle',false);tick();for i=1,5 do tick({W=true},.05) end end
function heading() return pc.rotation and pc.rotation.Yaw end
"""


class TurnAdoptWordTests(unittest.TestCase):
    start = client.VehicleClientTests.start
    assert_healthy = client.VehicleClientTests.assert_healthy

    def word(self, text, sender='pc', source=None):
        saved = client.RUNTIME_SOURCE_OVERRIDE.get('vehicle_client.lua')
        if source is not None:
            client.RUNTIME_SOURCE_OVERRIDE['vehicle_client.lua'] = source
        try:
            run = self.start(WORD)
            run(f"ride();before=heading();service.stationReply({sender},'{text}');tick({{W=true}},.05);after=heading()")
            g = self.lua.globals()
            return g.before, g.after
        finally:
            if saved is None:
                client.RUNTIME_SOURCE_OVERRIDE.pop('vehicle_client.lua', None)
            else:
                client.RUNTIME_SOURCE_OVERRIDE['vehicle_client.lua'] = saved

    def taken(self, source=None):
        for text, want in (('turn|42|-2550', -25.5), ('turn|42|18000', 180.0), ('turn|42|700', 7.0)):
            before, after = self.word(text, source=source)
            self.assertLess(abs((after - want + 180) % 360 - 180), .5, text)
            self.assertGreater(abs((before - want + 180) % 360 - 180), 2, text + ': already there')

    def test_guard_the_hosts_word_for_this_ride_moves_the_heading(self):
        self.taken()

    def test_undo_proof_a_word_not_handed_on_fails_the_guard(self):
        source = patched('    view.turn(tonumber(turnId),yaw/100)\n', '', CLIENT)
        with self.assertRaises(AssertionError):
            self.taken(source)

    def test_guard_only_this_rides_well_formed_word_counts(self):
        for text in ('turn|43|-2550', 'turn|042|-2550', 'turn|42|-18001', 'turn|42|1.5', 'turn|42|', 'turn|42|5|1',
                     'turn|123456789|5', 'xturn|42|5', 'turn|42|+5', 'turn|42|1234567'):
            with self.subTest(text=text):
                before, after = self.word(text)
                self.assertEqual(after, before)
        before, after = self.word('turn|42|-2550', sender='object()')
        self.assertEqual(after, before, 'another controller')


if __name__ == '__main__':
    unittest.main()
