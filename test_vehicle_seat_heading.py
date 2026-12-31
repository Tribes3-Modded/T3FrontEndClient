"""vehicle-seat-heading, T3BackEndServer#1279 (must stay active): seating never turns the hull, on the Starter too.

The ride starts at the heading the host gave the hull before the player sat in it (vehicle_station.lua's row.heading),
never at the view the Starter had on foot. A hull already turned away (the host's view turn hadn't reached the
Starter yet, or a flick faster than the vehicle turns) is turned back through the drive's own swept turn, without a
line: only the host, which holds, names an odd hold (vehicle_driver.lua). Driven through
the Starter's own driver, as test_vehicle_steering.py does.
"""
from pathlib import Path
import unittest

from lupa.lua54 import LuaError, LuaRuntime

import test_vehicle_motion as motion

RUNTIME = Path(__file__).resolve().parent / 'runtime-fixes'
DRIVER = RUNTIME / 'vehicle_driver.lua'
STATION = RUNTIME / 'vehicle_station.lua'
VIEW = "handling='full',grav_cycle_turn_control='view'"
FULL = "handling='full'"

# The moment of seating, as the Starter sees it: the station's scan left the host's heading on the row (`heading`), and
# by the first frame of the ride the hull already faces `look`, the view the Starter had on foot.
SEATED = """
reports={}
turns={}
local make=driverFactory
driverFactory=function(env,world,view,floor,sweep,...)
 env.test_logging=testLogging~=false
 local real=view.lookup
 view.lookup=function(p)
  local row,root=real(p)
  if seat and not seat.done then
   seat.done=true;row.heading=seat.heading;yaw=seat.look
   -- The rotation the host last replicated here, kept as it was (the engine sends none to the controlling Starter);
   -- 'unreadable': none can be read; 'default': none was received (the engine's {0,0,0}, at the world's origin).
   if seat.replicated=='unreadable' then p.ReplicatedMovement=nil
   elseif seat.replicated=='default' then
    p.ReplicatedMovement={Location={X=0,Y=0,Z=0},Rotation={Pitch=0,Yaw=0,Roll=0}}
   elseif seat.replicated then
    local at=p:K2_GetActorLocation()
    p.ReplicatedMovement={Location={X=at.X,Y=at.Y,Z=at.Z},Rotation={Pitch=0,Yaw=seat.replicated,Roll=0}}
   end
  end
  return row,root
 end
 -- Every turn the driver asks the sweep about.
 local function counted(a,b,c,d,...)
  if type(d)=='table' and d.yaw and d.yaw~=0 then turns[#turns+1]=d.yaw end
  return sweep(a,b,c,d,...)
 end
 return make(env,world,view,floor,counted,...)
end
function faults()
 local n=0
 for _,s in ipairs(reports) do if s:find('VEHICLE_SEAT_HELD|',1,true)==1 then n=n+1 end end
 return n
end
function off(a) return math.abs((yaw-a+180)%360-180) end
"""


def ride(role, height, rules, heading, look, driver=None, extra=''):
    before = '' if driver is None else 'driverFactory=load([=====[' + driver + ']=====])()\n'
    before += SEATED + f'\nseat={{heading={heading},look={look}}}\n' + extra
    return motion.VehicleMotionTests().start(role, height, '', rules and f'{{{rules}}}', before)


def undone():
    text = DRIVER.read_text('utf-8')
    old = '  local before=row.heading\n'
    assert text.count(old) == 1
    return text.replace(old, '  local before=nil\n')


class StarterSeatHeadingTests(unittest.TestCase):

    # Without subTest: a failure inside subTest is recorded, not raised, and the undo proof needs it raised.
    def turned_back(self, driver=None):
        for role, height, _, _ in motion.ROLES:
            for rules in (None, VIEW):
                if rules and role != 'grav_cycle':
                    continue
                for look in (90, 180, -90):
                    at = f'{role}, {rules}, view {look} away'
                    vm = ride(role, height, rules, 0, look, driver)
                    self.assertLess(vm.eval('off(0)'), 1e-6, at + ': the ride kept the view on foot')
                    self.assertEqual(vm.eval('faults()'), 0, at + ': a line for an ordinary boarding')
                    # The turn back was asked of the sweep, as any turn: from the view to the heading, the short way.
                    back = (-look + 180) % 360 - 180
                    asked = [t for t in vm.eval('turns').values() if abs((t - back + 180) % 360 - 180) < 1]
                    self.assertTrue(asked, at + ': the turn back was not swept')

    def test_guard_a_hull_turned_to_the_view_on_foot_turns_back_through_the_sweep(self):
        self.turned_back()

    def test_guard_a_turn_back_without_room_keeps_where_the_hull_is(self):
        # Beside a wall: every turn of the hull would put a box inside something.
        vm = ride('grav_cycle', 95, None, 0, 90, extra='boxIn=function(d) return d.yaw~=nil and d.yaw~=0 end\n')
        self.assertLess(vm.eval('off(90)'), 1e-6)
        self.assertEqual(vm.eval('faults()'), 0)
        self.assertGreater(vm.eval('#turns'), 0, 'a turn not asked of the sweep')

    def test_guard_within_the_replicated_step_no_line_and_no_turn(self):
        vm = ride('grav_cycle', 95, None, 0, 1)
        self.assertEqual(vm.eval('faults()'), 0)
        self.assertLess(vm.eval('off(1)'), 1e-6)

    def test_guard_a_ride_that_starts_again_takes_no_old_heading(self):
        vm = ride('grav_cycle', 95, None, 0, 90)
        vm.execute('yaw=50;now=now-1;run(.1,60)')  # a new session (the clock went back), the hull driven to 50
        self.assertEqual(vm.eval('faults()'), 0)
        self.assertLess(vm.eval('off(50)'), 1e-6)

    def test_undo_proof_without_the_heading_the_guards_fail(self):
        with self.assertRaises(AssertionError):
            self.turned_back(undone())

    # An honest mouse turn while being seated: the engine turned the hull 5 degrees with the player's view before the
    # ride began, less than any of these hulls turns in SEAT_SLACK (the tank's 58 degrees a second gives 8.7; the
    # simple flyer's, vehicle_motion.lua simpleTurn, 27).
    def honest(self, driver=None):
        for role, height, _, _ in motion.ROLES:
            for rules in (None, VIEW, FULL):
                if rules == VIEW and role != 'grav_cycle' or rules == FULL and role != 'scout_flier':
                    continue
                at = f'{role}, {rules}, a 5 degree mouse turn'
                vm = ride(role, height, rules, 0, 5, driver)
                self.assertLess(vm.eval('off(5)'), 1e-9, at + ': snapped back')
                self.assertEqual(vm.eval('faults()'), 0, at + ': a line for an honest turn')
                self.assertEqual(vm.eval('#turns'), 0, at + ': a turn asked of the sweep')

    def test_guard_an_honest_mouse_turn_while_seated_is_kept_without_a_line(self):
        self.honest()

    def test_undo_proof_a_check_without_the_vehicles_turn_fails_the_honest_guard(self):
        text = DRIVER.read_text('utf-8')
        old = '   local room=math.max(SEAT_DEG,(finite(rate) and rate or 0)*(since+SEAT_SLACK))\n'
        self.assertEqual(text.count(old), 1)
        with self.assertRaises(AssertionError):
            self.honest(text.replace(old, '   local room=SEAT_DEG\n'))

    def test_undo_proof_a_simple_flyer_without_its_turn_rate_fails_the_honest_guard(self):
        text = DRIVER.read_text('utf-8')
        old = 'hover and hover.turn or env.motion.simpleTurn\n'
        self.assertEqual(text.count(old), 1)
        with self.assertRaises(AssertionError):
            self.honest(text.replace(old, 'hover and hover.turn or 0\n'))

    # A big honest flick at seating (the view 180 degrees off), then the driver steers hard right with the keys and
    # the mouse for 1.5 s. From its first frame, every heading this Starter sends is within what the vehicle could have
    # turned since it saw itself seated (its rate times the time since, plus SEAT_SLACK): the host's room
    # (vehicle_host.lua seatLook(): the same rate, or 1.05 times it, over a longer time) takes each of them, so the
    # host's hold ends at the first look it reads from this ride. And the ride steers as any other: at least 60% of
    # the vehicle's rate.
    FLICK = """
    function pc:GetInputAnalogKeyState(k) return k.KeyName=='MouseX' and 40 or 0 end
    local rate=rules and flight.of('scout_flier',rules)
    rate=rate and rate.rate or ROLE~='scout_flier' and hover(ROLE,nil,1.92).turn or motion.simpleTurn
    local t0,last,total,worst=1/60,yaw,0,-math.huge
    for i=1,90 do
     run(1/60,60,{D=true})
     total=total+(yaw-last+180)%360-180;last=yaw
     worst=math.max(worst,math.abs(total)-rate*(now-t0+.15))
    end
    result={worst=worst,total=total,rate=rate,seconds=90/60}
    """

    def flicked(self, driver=None):
        for role, height, _, _ in motion.ROLES:
            for rules in (None, FULL):
                if rules and role != 'scout_flier':
                    continue
                at = f'{role}, {rules}, a 180 degree flick then steering'
                vm = ride(role, height, rules, 0, 180, driver)
                self.assertLess(vm.eval('off(0)'), 1e-6, at + ': not put back')
                vm.execute(f"ROLE='{role}'\n" + self.FLICK)
                got = vm.eval('result')
                self.assertLessEqual(got['worst'], 1e-6, at + ': a heading beyond the host\'s room')
                self.assertGreater(got['total'], .6 * got['rate'] * got['seconds'], at + ': did not steer')
                self.assertEqual(vm.eval('faults()'), 0, at + ': a line from the Starter')

    def test_guard_a_big_flick_at_seating_then_steering_stays_within_the_hosts_room(self):
        self.flicked()

    def test_undo_proof_without_the_put_back_the_flick_guard_fails(self):
        text = DRIVER.read_text('utf-8')
        old = ' then yaw=before end\n'
        self.assertEqual(text.count(old), 1)
        with self.assertRaises(AssertionError):
            self.flicked(text.replace(old, ' then end\n'))


class StarterReplicatedHeadingTests(unittest.TestCase):
    """vehicle-seat-heading-replicated: getting back on with a stale row (no row.heading), the ride starts at the hull's
    rotation the host last replicated here, not at the hull's own yaw, which follows the view on foot. Test .003,
    Katabatic: the Shrike parked at -57.08, the view on foot at 166.30 (136.6 degrees away)."""

    STALE = "VEHICLE_SEAT_HEADING_FAULT|"

    def lines(self, vm, start):
        return [s for s in vm.eval('reports').values() if s.startswith(start)]

    # Without subTest, as above: the undo proofs need a failure raised.
    def reentered(self, driver=None):
        for role, height, _, _ in motion.ROLES:
            for parked in (-57.08, 302.92):  # the same heading, as the engine may give it
                at = f'{role}, parked at {parked}, view on foot at 166.3'
                vm = ride(role, height, None, 'nil', 166.3, driver, extra=f'seat.replicated={parked}\n')
                self.assertLess(vm.eval('off(-57.08)'), 1e-6, at + ': the ride started along the view')
                self.assertEqual(vm.eval('faults()'), 0, at + ': a line for an ordinary boarding')
                self.assertEqual(self.lines(vm, self.STALE), [], at + ': a fault for a readable rotation')
                back = (-57.08 - 166.3 + 180) % 360 - 180
                asked = [t for t in vm.eval('turns').values() if abs((t - back + 180) % 360 - 180) < 1]
                self.assertTrue(asked, at + ': the turn back was not swept')

    def test_guard_getting_back_on_with_a_stale_row_does_not_start_along_the_view(self):
        self.reentered()

    def test_undo_proof_without_the_replicated_heading_the_reentry_guard_fails(self):
        text = DRIVER.read_text('utf-8')
        old = "  if type(before)~='number' and first then before=replicated(row.pawn,row.id) end\n"
        self.assertEqual(text.count(old), 1)
        with self.assertRaises(AssertionError):
            self.reentered(text.replace(old, ''))

    # The ride stops (a frame without the drive) and starts again in the same seat, the hull driven to 120 by then: the
    # replicated rotation is still the one from before seating, and is not taken.
    def restarted(self, driver=None):
        vm = ride('grav_cycle', 95, None, 'nil', 0, driver, extra='seat.replicated=0\n')
        self.assertLess(vm.eval('off(0)'), 1e-6)
        vm.execute('now=now+1/60;driver.tick(pc,now,false);yaw=120;run(.1,60)')
        self.assertLess(vm.eval('off(120)'), 1e-6, 'a ride started again took the heading from before seating')

    def test_guard_a_ride_that_starts_again_in_the_same_seat_keeps_the_hulls_own(self):
        self.restarted()

    def test_undo_proof_taking_it_at_every_start_fails_the_restart_guard(self):
        text = DRIVER.read_text('utf-8')
        old = " and first then before=replicated("
        self.assertEqual(text.count(old), 1)
        with self.assertRaises(AssertionError):
            self.restarted(text.replace(old, " then before=replicated("))

    def test_guard_an_unreadable_rotation_is_named_once_and_keeps_the_hulls_own(self):
        vm = ride('grav_cycle', 95, None, 'nil', 90, extra="seat.replicated='unreadable'\n")
        self.assertLess(vm.eval('off(90)'), 1e-6)
        self.assertEqual(self.lines(vm, self.STALE), ['VEHICLE_SEAT_HEADING_FAULT|1'])
        self.assertEqual(self.lines(vm, self.OWN), [], 'an unreadable rotation named as never received')
        vm.execute('now=now+1/60;driver.tick(pc,now,false);run(.1,60)')
        self.assertEqual(len(self.lines(vm, self.STALE)), 1, 'named more than once')

    # A hull first seen here once already this player's (a seat taken from far away): the engine never sent it
    # ReplicatedMovement, which keeps its default {0,0,0} at the world's origin. The flier rides 20 m above it, and a
    # yaw of 0 is not the hull's heading. That is ordinary, not a fault: one neutral line, no fault line.
    OWN = 'VEHICLE_SEAT_HEADING|'

    def never_received(self, driver=None):
        vm = ride('scout_flier', 2000, None, 'nil', 90, driver, extra="seat.replicated='default'\n")
        self.assertLess(vm.eval('off(90)'), 1e-6, 'the ride started at the default rotation')
        self.assertEqual(self.lines(vm, self.OWN), ['VEHICLE_SEAT_HEADING|1|own_yaw'])
        self.assertEqual(self.lines(vm, self.STALE), [], 'a fault line for an ordinary seat from far away')
        vm.execute('now=now+1/60;driver.tick(pc,now,false);run(.1,60)')
        self.assertEqual(len(self.lines(vm, self.OWN)), 1, 'named more than once')

    def test_guard_a_stable_starter_keeps_the_hulls_own_without_a_line(self):
        # test-logging-channel (T3BackEndServer#1512): the ordinary case is a test-channel Starter's line only.
        vm = ride('scout_flier', 2000, None, 'nil', 90, None, extra="seat.replicated='default'\ntestLogging=false\n")
        self.assertLess(vm.eval('off(90)'), 1e-6, 'the ride started at the default rotation')
        self.assertEqual(self.lines(vm, self.OWN), [])

    def test_guard_a_rotation_never_received_is_named_once_and_keeps_the_hulls_own(self):
        self.never_received()

    def test_undo_proof_without_the_location_check_the_never_received_guard_fails(self):
        text = DRIVER.read_text('utf-8')
        old = '   if d>SEAT_FAR then return nil,true end\n'
        self.assertEqual(text.count(old), 1)
        with self.assertRaises(AssertionError):
            self.never_received(text.replace(old, ''))

    def test_undo_proof_naming_it_a_fault_fails_the_never_received_guard(self):
        text = DRIVER.read_text('utf-8')
        old = "  if ok and far then\n"
        self.assertEqual(text.count(old), 1)
        with self.assertRaises(AssertionError):
            self.never_received(text.replace(old, "  if false then\n"))

    # The first start fails on the way, after the heading is chosen (here the flight's pilot, once), and is tried again
    # at the next tick: that start is still the seat's first and takes the replicated heading.
    RETRIED = """
    local made=driverFactory
    driverFactory=function(...)
     local d=made(...)
     local tick=d.tick
     d.tick=function(...)
      local ok,a,b,c=pcall(tick,...)
      if ok then return a,b,c end
      failures=(failures or 0)+1
     end
     return d
    end
    local of=flight.of
    flight.of=function(...)
     local f=of(...)
     if f and f.pilot then
      local pilot=f.pilot
      f.pilot=function(...) if not thrown then thrown=true;error('pilot_once') end return pilot(...) end
     end
     return f
    end
    seat.replicated=-57.08
    """

    def retried(self, driver=None):
        vm = ride('scout_flier', 2000, FULL, 'nil', 166.3, driver, extra=self.RETRIED)
        self.assertEqual(vm.eval('failures'), 1, 'the first start did not fail once')
        self.assertLess(vm.eval('off(-57.08)'), 1e-6, 'the start tried again lost the replicated heading')

    def test_guard_a_first_start_that_fails_and_is_tried_again_still_takes_the_replicated_heading(self):
        self.retried()

    def test_undo_proof_spending_the_first_start_before_it_returns_fails_the_retry_guard(self):
        text = DRIVER.read_text('utf-8')
        first = '  local first=seen and seen.key==key and not seen.started\n'
        spent = '  if first then seen.started=true end\n'
        self.assertEqual(text.count(first), 1)
        self.assertEqual(text.count(spent), 1)
        undone = text.replace(spent, '').replace(first, first + spent)
        with self.assertRaises(AssertionError):
            self.retried(undone)


# The Starter's scan (vehicle_station.lua refresh()), with one replicated hull. The same file as the host's.
STATION_FIXTURE = r"""
local function object(t) t=t or {};function t:GetAddress() return self end;return t end
world=object()
local sys={IsStandalone=function() return false end,IsServer=function() return false end}
yaw,readable=40,true
pawn=object({CharacterMovement={}})
function pawn:K2_GetActorRotation() if not readable then error('no rotation') end return {Pitch=0,Yaw=yaw,Roll=0} end
local body=object();function body:K2_SetRelativeRotation() end
row=object({pawn=pawn,role='grav_cycle',team=1,actor=object({RootComponent={RelativeRotation={Pitch=0,Yaw=0,Roll=0}}})})
local env={valid=function(o) return o~=nil and not o.dead end,scope=function() return sys end,host=false,
  worldMatches=function() return true end,shapes={},rows={},signature=function() end,report=function() end,
  motion={limits=function() end},
  fleet={prepare=function() end,refresh=function() return {[row.id or 1]=row} end,lookup=function() end},
  spawnFactory=function() return {bind_replica=function() return {body=body,boxes={{}}} end,
                                  unbind_replica=function() return true end} end}
view=station(env)(world)
"""


def scan(source=None):
    vm = LuaRuntime()
    vm.globals().station = vm.execute(source or STATION.read_text('utf-8'))
    vm.execute(STATION_FIXTURE)
    return vm


class StarterHeadingScanTests(unittest.TestCase):
    """The heading a Starter seats its player at is the one the host gave the hull while nobody here held it."""

    def held(self, source=None):
        scan(source).execute("""
            view.refresh(0);assert(row.heading==40,'no heading for an empty hull')
            yaw=130;view.refresh(.2);assert(row.heading==130,'the host turned the empty hull')
            pawn.Controller={}  -- this player's own controller holds it now
            yaw=290;view.refresh(.4);assert(row.heading==130,'the view on foot taken for the heading')
            row.heading=nil;view.refresh(.6);assert(row.heading==nil,'a heading written while held')
            pawn.Controller=nil;yaw=10;view.refresh(.8);assert(row.heading==10,'none after the ride')
            readable=false;view.refresh(1);assert(row.heading==nil,'an unreadable rotation kept a heading')
        """)

    def test_guard_the_heading_is_written_only_while_no_controller_here_holds_the_hull(self):
        self.held()

    def test_undo_proof_writing_it_while_held_fails_the_guard(self):
        text = STATION.read_text('utf-8')
        old = '    if not valid(r.pawn.Controller) then\n'
        self.assertEqual(text.count(old), 1)
        with self.assertRaises(LuaError):
            self.held(text.replace(old, '    if true then\n'))


if __name__ == '__main__':
    unittest.main()
