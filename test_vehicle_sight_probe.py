import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
"""FIX(vehicle-sight-probe) T3BackEndServer#1205: the Starter answers the host's ask with the probe roll for HOLD seconds,
its stick and boost released, and keeps the host's answer.
FIX(vehicle-sight-pack) T3BackEndServer#1205: after the host's 'on', and only then, the roll carries the stick, the boost
and the look's yaw beside the heading (vehicle_flight.lua pack())."""
import unittest

import test_vehicle_client as client

DRIVER = client.RUNTIME / 'vehicle_driver.lua'
SETUP = client.WEAPON_FIXTURE + """env.vehicle_rules={handling='full'}
local make=modules.driver
modules.driver=function(...)
 local d=make(...);D=d
 local tick=d.tick
 d.tick=function(...) local a,b,boost=tick(...);last=boost;return a,b,boost end
 return d
end
-- frames of 0.05 s with the throttle and boost held: the roll sent and whether the drive boosted, each frame
function frames(n)
 local t={}
 for i=1,n do tick({W=true,LeftShift=true},.05);t[#t+1]=('%.2f/%s'):format(pc.rotation.Roll,tostring(last)) end
 return table.concat(t,' ')
end
function ride() mount(42,'grav_cycle',false);tick();for i=1,5 do tick({W=true},.05) end
 service.stationReply(pc,'boost|42|1000|still') end
"""
BOOSTING = ' '.join(['3.00/true'] * 4)
PROBING = ' '.join(['12.37/false'] * 10)


class SightProbeTests(unittest.TestCase):
    start = client.VehicleClientTests.start
    actions = client.VehicleClientTests.actions
    assert_healthy = client.VehicleClientTests.assert_healthy

    def sent(self, driver=None):
        saved = client.RUNTIME_SOURCE_OVERRIDE.get('vehicle_driver.lua')
        if driver is not None:
            client.RUNTIME_SOURCE_OVERRIDE['vehicle_driver.lua'] = driver
        try:
            run = self.start(SETUP)
            run("ride();before=frames(4);service.stationReply(pc,'sight|42|ask');during=frames(10);after=frames(4)")
            g = self.lua.globals()
            return g.before, g.during, g.after
        finally:
            if saved is None:
                client.RUNTIME_SOURCE_OVERRIDE.pop('vehicle_driver.lua', None)
            else:
                client.RUNTIME_SOURCE_OVERRIDE['vehicle_driver.lua'] = saved

    def test_guard_the_ask_gets_the_probe_for_half_a_second_without_stick_or_boost(self):
        self.assertEqual(self.sent(), (BOOSTING, PROBING, BOOSTING))

    def test_undo_proof_a_boost_kept_in_the_probe_fails_the_guard(self):
        source = DRIVER.read_text('utf-8')
        old = 'command.key==true and not probing,'
        self.assertIn(old, source)
        self.assertNotEqual(self.sent(source.replace(old, 'command.key==true,'))[1], PROBING)

    def test_undo_proof_no_probe_sent_fails_the_guard(self):
        source = DRIVER.read_text('utf-8')
        old = '  if probing then s.sent,s.boosted=probing.probe,false\n'
        self.assertIn(old, source)
        self.assertNotEqual(self.sent(source.replace(old, '  if false then\n'))[1], PROBING)

    def test_guard_an_old_host_never_gets_a_probe(self):
        run = self.start(SETUP)
        run('ride();seen=frames(60)')
        self.assertNotIn('12.37', self.lua.globals().seen)

    def test_guard_only_this_rides_well_formed_word_counts(self):
        for text in ('sight|43|ask', 'sight|042|ask', 'sight|42|ASK', 'sight|42|ask|1', 'sight|42|go',
                     'sight|123456789|ask', 'sight|42|', 'xsight|42|ask'):
            with self.subTest(text=text):
                run = self.start(SETUP)
                run(f"ride();service.stationReply(pc,'{text}');seen=frames(10)")
                self.assertNotIn('12.37', self.lua.globals().seen)
        run = self.start(SETUP)
        run("ride();service.stationReply(object(),'sight|42|ask');seen=frames(10)")
        self.assertNotIn('12.37', self.lua.globals().seen, 'another controller')

    def test_guard_the_answer_is_kept_per_ride_and_an_ask_starts_over(self):
        run = self.start(SETUP)
        run("""ride();a=D.sighted(42)
            service.stationReply(pc,'sight|42|ask');frames(12);service.stationReply(pc,'sight|42|on');b=D.sighted(42)
            service.stationReply(pc,'sight|42|ask');c=D.sighted(42);again=frames(1)
            service.stationReply(pc,'sight|42|off');frames(12);d=D.sighted(42)""")
        g = self.lua.globals()
        self.assertEqual((g.a, g.b, g.c, g.again, g.d), (None, True, None, '12.37/false', False))


# After the probe and the host's word: the rolls sent, each unpacked ('-' for one that is not packed).
PACKED = """
function unpacked(n,keys)
 local t={}
 for i=1,n do
  tick(keys or {W=true,LeftShift=true},.05)
  local st,on,yaw=env.flight.unpack(pc.rotation.Roll)
  t[#t+1]=st and ('%.1f/%s/%.2f'):format(st,tostring(on),yaw) or '-'
 end
 return table.concat(t,' ')
end
"""


class SightPackTests(unittest.TestCase):
    start = client.VehicleClientTests.start
    actions = client.VehicleClientTests.actions
    assert_healthy = client.VehicleClientTests.assert_healthy

    def packed(self, body, driver=None, rules="{handling='full'}"):
        saved = client.RUNTIME_SOURCE_OVERRIDE.get('vehicle_driver.lua')
        if driver is not None:
            client.RUNTIME_SOURCE_OVERRIDE['vehicle_driver.lua'] = driver
        try:
            run = self.start(SETUP.replace("env.vehicle_rules={handling='full'}", 'env.vehicle_rules=' + rules) + PACKED
                             + "mx=0\nfunction pc:GetInputAnalogKeyState(key) return key.KeyName=='MouseX' and mx or 0 end\n")
            run("ride();service.stationReply(pc,'sight|42|ask');frames(12)\n" + body)
            return self.lua.globals()
        finally:
            if saved is None:
                client.RUNTIME_SOURCE_OVERRIDE.pop('vehicle_driver.lua', None)
            else:
                client.RUNTIME_SOURCE_OVERRIDE['vehicle_driver.lua'] = saved

    def test_guard_after_on_the_roll_carries_stick_boost_and_offset(self):
        g = self.packed("service.stationReply(pc,'sight|42|on');a=unpacked(3);b=unpacked(2,{W=true})")
        self.assertEqual(g.a, ' '.join(['-1.0/true/0.00'] * 3))
        self.assertTrue(all(w.startswith('-1.0/') and w.endswith('/0.00') for w in g.b.split()), g.b)

    def test_guard_the_offset_is_the_look_beside_the_heading(self):
        g = self.packed("service.stationReply(pc,'sight|42|on');mx=40;a=unpacked(4);mx=0;b=unpacked(80)",
                        rules="{handling='full',grav_cycle_turn_control='view'}")
        turning = [float(w.split('/')[2]) for w in g.a.split()]
        self.assertTrue(all(abs(y) >= .25 for y in turning), g.a)
        self.assertEqual(g.b.split()[-1].split('/')[2], '0.00', 'the hull caught up with the look')

    def test_guard_without_on_nothing_is_packed(self):
        for word in ('', "service.stationReply(pc,'sight|42|off')", "service.stationReply(pc,'sight|43|on')"):
            with self.subTest(word=word):
                g = self.packed(word + ';a=unpacked(10)')
                self.assertEqual(g.a, ' '.join(['-'] * 10))

    def test_guard_an_ask_after_on_starts_over(self):
        g = self.packed("service.stationReply(pc,'sight|42|on');a=unpacked(2);service.stationReply(pc,'sight|42|ask')"
                        ";during=frames(10);after=unpacked(3)")
        self.assertNotIn('-', g.a.split())
        self.assertEqual(g.during, PROBING)
        self.assertEqual(g.after, '- - -')

    def test_undo_proof_packing_without_on_fails_the_guard(self):
        source = DRIVER.read_text('utf-8')
        old = 'elseif word and word.on and env.flight and env.flight.pack then'
        self.assertEqual(source.count(old), 1)
        g = self.packed(';a=unpacked(10)', source.replace(old, 'elseif word and env.flight and env.flight.pack then'))
        self.assertNotEqual(g.a, ' '.join(['-'] * 10))


if __name__ == '__main__':
    unittest.main()
