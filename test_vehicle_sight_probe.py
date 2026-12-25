import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
"""FIX(vehicle-sight-probe) T3BackEndServer#1205: the Starter answers the host's ask with the probe roll for HOLD seconds,
its stick and boost released, and keeps the host's answer. Nothing packs the look's yaw yet."""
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
        old = '  if probing then s.sent,s.boosted=probing.probe,false end\n'
        self.assertIn(old, source)
        self.assertNotEqual(self.sent(source.replace(old, ''))[1], PROBING)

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


if __name__ == '__main__':
    unittest.main()
