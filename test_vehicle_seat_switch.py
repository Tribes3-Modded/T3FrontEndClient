"""FIX(vehicle-seat-switch) backend #1450: a seated player's request for the other seat of the same vehicle (F1, F2).
The Starter's parser keeps the ride and the seat for it, sends it last in its read, and lets the new seat's
confirmation go at once; the game script sends it only from a confirmed seat of a two-seat vehicle."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

import vehicle_actions
from vehicle_actions import VehicleActions

READY = b'REMOTE_PAWN_READY|role=client\n'
CLIENT = (Path(__file__).resolve().parent / 'runtime-fixes/vehicle_client.lua').read_text('utf-8')


class SeatWordsTest(unittest.TestCase):
    def setUp(self):
        self.run_dir = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.file = self.run_dir / 'events.txt'
        self.send = Mock(return_value=True)

    def append(self, data):
        with self.file.open('ab') as stream:
            stream.write(data)

    def test_guard_a_seat_word_keeps_the_ride_and_the_gun(self):
        self.enterContext(patch('vehicle_actions._fire_focused', return_value=True))
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|42\n')
        relay.poll(lambda: True)
        ride = relay.ride
        self.append(b'VEHICLE_ACTION|seat_driver|42\n')
        relay.poll(lambda: True)
        self.assertEqual((relay.ride, relay.bound), (ride, 42))
        # The gun still works from the seat held (a refused request changed nothing).
        self.append(b'VEHICLE_ACTION|fire|42\n')
        relay.poll(lambda: True)
        self.assertIsNotNone(relay.shot, 'the gun stopped')
        relay.shot.join(2)
        self.assertEqual(self.send.call_args_list, [call('bound', 42), call('seat_driver', 42), call('fire', 42)])

    def test_guard_the_new_seat_is_confirmed_at_once(self):
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|42\n')
        relay.poll(lambda: True)
        self.append(b'VEHICLE_ACTION|seat_passenger|42\n')
        relay.poll(lambda: True)
        # A renewal of a confirmed seat waits RENEW_SECONDS; the new seat's first confirmation doesn't.
        self.append(b'VEHICLE_BOUND|42\n')
        relay.poll(lambda: True)
        self.assertEqual(self.send.call_args_list, [call('bound', 42), call('seat_passenger', 42), call('bound', 42)])

    def test_guard_the_seat_word_goes_last_and_an_exit_or_order_wins(self):
        relay = VehicleActions(self.run_dir, self.send)
        self.append(READY + b'VEHICLE_BOUND|42\n')
        relay.poll(lambda: True)
        self.send.reset_mock()
        self.append(b'VEHICLE_ACTION|seat_driver|42\nVEHICLE_BOUND|42\n')
        relay.poll(lambda: True)
        self.assertEqual(self.send.call_args_list, [call('bound', 42), call('seat_driver', 42)])
        self.send.reset_mock()
        self.append(b'VEHICLE_BOUND|42\nVEHICLE_ACTION|seat_driver|42\nVEHICLE_ACTION|exit|42\n')
        relay.poll(lambda: True)
        self.assertEqual(self.send.call_args_list, [call('bound', 42), call('exit', 42)])

    def test_guard_only_the_bound_seat_and_valid_words_go(self):
        relay = VehicleActions(self.run_dir, self.send)
        self.append(b'VEHICLE_ACTION|seat_driver|42\n' + READY + b'VEHICLE_ACTION|seat_driver|42\n'
                    b'VEHICLE_BOUND|42\nVEHICLE_ACTION|seat_driver|43\nVEHICLE_ACTION|seat_driver|0\n'
                    b'VEHICLE_ACTION|seat_gunner|42\nVEHICLE_ACTION|seat_driver|042\n')
        relay.poll(lambda: True)
        self.assertEqual(self.send.call_args_list, [call('bound', 42)])
        self.assertFalse(vehicle_actions.valid_action('seat_driver', 0))
        self.assertTrue(vehicle_actions.valid_action('seat_passenger', 99999999))

    def test_guard_the_game_asks_only_from_a_confirmed_two_seat_ride(self):
        block = CLIENT[CLIENT.index("  local other=passenger and 'seat_driver' or 'seat_passenger'"):]
        block = block[:block.index('  keys.seatArmed=')]
        for need in ('ok and seated and twoSeats and not exiting', "row.role=='grav_cycle' or row.role=='assault_tank'",
                     "env.vehicle_rules.seat_switch=='on'",
                     'not view.destroyed(row)', 'keys.seatArmed then', "env.report('VEHICLE_ACTION|'..other..'|'..row.id)"):
            self.assertIn(need, block)
        self.assertIn('({moving="Slow down to take the driver\'s seat"})[seatWord]', CLIENT)
        # A key that is the player's vehicle key is never a seat key.
        self.assertIn("if name~=useName then keys.seats[word]={KeyName=FName(name),name=name} end", CLIENT)

    def test_undo_proof_the_seat_word_guards_fail_without_their_fix(self):
        source = Path(vehicle_actions.__file__).read_text('utf-8')
        for name, old, new, test in (
                ('seat word ends the ride', "                    if action in SEAT_WORDS:\n",
                 "                    if False:\n", 'test_guard_a_seat_word_keeps_the_ride_and_the_gun'),
                ('confirmation spaced', "                            self.confirmed = 0\n                            self.bound_sent = self.owed = None\n",
                 '', 'test_guard_the_new_seat_is_confirmed_at_once'),
                ('seat word not last', "            if all(item[0] == 'bound' for item in pending):\n                pending.append(seats[-1])\n",
                 "            pending = seats[-1:] + pending\n", 'test_guard_the_seat_word_goes_last_and_an_exit_or_order_wins')):
            with self.subTest(undo=name):
                self.assertEqual(source.count(old), 1, name)
                namespace = {'__name__': 'vehicle_actions_undone', '__file__': vehicle_actions.__file__}
                exec(compile(source.replace(old, new), vehicle_actions.__file__, 'exec'), namespace)
                namespace['_fire_focused'] = Mock(return_value=True)
                with patch.object(__import__(__name__), 'VehicleActions', namespace['VehicleActions']):
                    self.send = Mock(return_value=True)
                    self.file.unlink(missing_ok=True)
                    with self.assertRaises(AssertionError):
                        getattr(self, test)()



# The game script on the client tests' simulated player (test_vehicle_client.py); its fleet records each receipt it is
# asked to bind and the vehicle the Starter asked for.
FLEET = """
bindings={}
local make=modules.fleet
modules.fleet=function(...)
 local f=make(...)
 f.pilot=function(c,pawn,id,team,role,deadline,asked) bindings[#bindings+1]=role..'|driver|'..id..'|'..tostring(asked);return true end
 f.passenger=function(c,pawn,id,team,role,deadline,asked) bindings[#bindings+1]=role..'|passenger|'..id..'|'..tostring(asked);return true end
 return f
end
"""
SEATED = """
local car=crewVehicle(634,'assault_tank')
local seat=ride(634);pc.AcknowledgedPawn,ps.PawnPrivate=seat,seat
tick();tick()
"""


class SeatKeyTests(unittest.TestCase):
    """The game script's half (vehicle_client.lua): the key, the request, the receipt, the line and the hint."""

    def start(self, setup=''):
        import test_vehicle_client as client_tests
        return client_tests.VehicleClientTests.start(self, setup)

    def assert_healthy(self, lua):
        import test_vehicle_client as client_tests
        client_tests.VehicleClientTests.assert_healthy(self, lua)

    def test_guard_a_seat_key_asks_once_and_the_new_seat_binds_by_its_receipt(self):
        run = self.start("env.vehicle_rules={seat_switch='on'}" + FLEET)
        run(SEATED + """
        assert(label.text:find("F1 driver's seat",1,true),label.text)
        -- Held, it asks once; the own seat's key asks nothing.
        tick({F2=true});tick({F1=true});tick({F1=true});tick({F1=true})
        assert(#actions==1 and actions[1]=='VEHICLE_ACTION|seat_driver|634',tostring(actions[1]))
        -- The host moves the player to the driver's seat; its receipt binds that seat for the vehicle asked for.
        possess(car);pc.AcknowledgedPawn,ps.PawnPrivate=car,car;car.PlayerState,car.Controller=ps,pc
        service.stationReply(pc,'assault_tank|driver|634|2')
        assert(bindings[1]=='assault_tank|driver|634|634',tostring(bindings[1]))
        tick();tick()
        assert(label.text:find('F2 passenger seat',1,true),label.text)
        """)

    def test_guard_no_seat_word_unless_the_host_has_seat_changes_on(self):
        # No subTest: the undo proof needs the failure raised.
        for rules in ("env.vehicle_rules={seat_switch='off'}", 'env.vehicle_rules={}', ''):
            run = self.start(rules + FLEET)
            run(SEATED + """
            tick({F1=true});tick();tick({F1=true})
            assert(#actions==0 and not label.text:find('F1',1,true),label.text)
            """)
        # A one-seat vehicle has no other seat.
        run = self.start("env.vehicle_rules={seat_switch='on'}" + FLEET)
        run("""
        local v=vehicle(91,'scout_flier');possess(v);tick();tick()
        tick({F2=true});tick();tick({F2=true})
        assert(#actions==0 and not label.text:find('F2',1,true),label.text)
        """)

    def test_guard_the_speed_refusal_shows_on_the_seat_line(self):
        # With the Beowulf's guns, as in the game: without them "Vehicle weapon unavailable" takes the line first.
        import test_vehicle_client as client_tests
        run = self.start(client_tests.WEAPON_FIXTURE + "\nenv.vehicle_rules={seat_switch='on'}" + FLEET)
        run(SEATED + """
        service.stationReply(pc,'seat|635|moving');tick()
        assert(not label.text:find('Slow down',1,true),"another vehicle's refusal shown")
        service.stationReply(pc,'seat|634|moving');tick()
        assert(label.text:find("Slow down to take the driver's seat",1,true),label.text)
        tick(nil,2.2);tick()
        assert(not label.text:find('Slow down',1,true),label.text)
        """)

    def test_undo_proof_the_seat_key_guards_fail_without_their_fix(self):
        import test_vehicle_client as client_tests
        source = (Path(__file__).resolve().parent / 'runtime-fixes/vehicle_client.lua').read_text('utf-8')
        for name, old, new, test in (
                ('request dropped while seated', "  if row and not (asking and row.id==request.seat) then request,seatWait=nil,nil end\n",
                 "  if row then request,seatWait=nil,nil end\n",
                 'test_guard_a_seat_key_asks_once_and_the_new_seat_binds_by_its_receipt'),
                ('no host setting needed', "  local twoSeats=row and env.vehicle_rules and env.vehicle_rules.seat_switch=='on'\n",
                 "  local twoSeats=row\n", 'test_guard_no_seat_word_unless_the_host_has_seat_changes_on'),
                ('no hint', "  if seatId then id,code=seatId,nil end\n", '',
                 'test_guard_the_speed_refusal_shows_on_the_seat_line')):
            with self.subTest(undo=name):
                self.assertEqual(source.count(old), 1, name)
                client_tests.RUNTIME_SOURCE_OVERRIDE['vehicle_client.lua'] = source.replace(old, new)
                try:
                    with self.assertRaises(Exception):
                        getattr(self, test)()
                finally:
                    client_tests.RUNTIME_SOURCE_OVERRIDE.pop('vehicle_client.lua', None)


if __name__ == '__main__':
    unittest.main()
