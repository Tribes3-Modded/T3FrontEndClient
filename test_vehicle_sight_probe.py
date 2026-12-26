import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
"""FIX(vehicle-sight-probe) T3BackEndServer#1205: the Starter answers the host's ask with the probe roll for HOLD seconds,
its stick and boost released, and keeps the host's answer.
FIX(vehicle-sight-pack) T3BackEndServer#1205: after the host's 'on', and only then, the roll carries the stick, the boost
and the look's yaw beside the heading (vehicle_flight.lua pack2()).
FIX(vehicle-sight-pack-limits) T3BackEndServer#1205: the Starter probes PROBE2 and packs with PACK2, within the engine's
view-roll limits, only when its own camera manager's limits hold them; otherwise it sends no probe and says so once."""
import unittest

import test_vehicle_client as client

DRIVER = client.RUNTIME / 'vehicle_driver.lua'
# The camera manager's view-roll limits as this game's constructor sets them (-89.9 and 89.9).
LIMITS = "pc.PlayerCameraManager=object();pc.PlayerCameraManager.ViewRollMin=-89.9;pc.PlayerCameraManager.ViewRollMax=89.9\n"
SETUP = client.WEAPON_FIXTURE + LIMITS + """env.vehicle_rules={handling='full'}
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
PROBING = ' '.join(['13.37/false'] * 10)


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
        old = '  if probing then s.sent,s.boosted=probing.probe2,false;word.frames=(word.frames or 0)+1\n'
        self.assertIn(old, source)
        self.assertNotEqual(self.sent(source.replace(old, '  if false then\n'))[1], PROBING)

    def test_guard_an_old_host_never_gets_a_probe(self):
        run = self.start(SETUP)
        run('ride();seen=frames(60)')
        self.assertNotIn('13.37', self.lua.globals().seen)
        self.assertNotIn('12.37', self.lua.globals().seen)

    def test_guard_only_this_rides_well_formed_word_counts(self):
        for text in ('sight|43|ask', 'sight|042|ask', 'sight|42|ASK', 'sight|42|ask|1', 'sight|42|go',
                     'sight|123456789|ask', 'sight|42|', 'xsight|42|ask'):
            with self.subTest(text=text):
                run = self.start(SETUP)
                run(f"ride();service.stationReply(pc,'{text}');seen=frames(10)")
                self.assertNotIn('13.37', self.lua.globals().seen)
        run = self.start(SETUP)
        run("ride();service.stationReply(object(),'sight|42|ask');seen=frames(10)")
        self.assertNotIn('13.37', self.lua.globals().seen, 'another controller')

    def test_guard_the_answer_is_kept_per_ride_and_an_ask_starts_over(self):
        run = self.start(SETUP)
        run("""ride();a=D.sighted(42)
            service.stationReply(pc,'sight|42|ask');frames(12);service.stationReply(pc,'sight|42|on');b=D.sighted(42)
            service.stationReply(pc,'sight|42|ask');c=D.sighted(42);again=frames(1)
            service.stationReply(pc,'sight|42|off');frames(12);d=D.sighted(42)""")
        g = self.lua.globals()
        self.assertEqual((g.a, g.b, g.c, g.again, g.d), (None, True, None, '13.37/false', False))


# After the probe and the host's word: the rolls sent, each unpacked ('-' for one that is not packed).
PACKED = """
function unpacked(n,keys)
 local t={}
 for i=1,n do
  tick(keys or {W=true,LeftShift=true},.05)
  local st,on,yaw=env.flight.unpack2(pc.rotation.Roll)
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
        old = 'elseif word and word.on and word.two and env.flight and env.flight.pack2 then'
        self.assertEqual(source.count(old), 1)
        g = self.packed(';a=unpacked(10)', source.replace(old, 'elseif word and word.two and env.flight and env.flight.pack2 then'))
        self.assertNotEqual(g.a, ' '.join(['-'] * 10))



# FIX(vehicle-sight-pack-limits): APlayerCameraManager::LimitViewRoll (FMath::ClampAngle, then ClampAxis) with this
# game's limits, and the 16 bits a move carries.
ENGINE = """
function clampAxis(a) a=a%360;if a<0 then a=a+360 end;return a end
function normalizeAxis(a) a=clampAxis(a);if a>180 then a=a-360 end;return a end
function clampAngle(a,lo,hi)
 local most=clampAxis(hi-lo)*.5
 local centre=clampAxis(lo+most)
 local d=normalizeAxis(a-centre)
 if d>most then return normalizeAxis(centre+most) elseif d<-most then return normalizeAxis(centre-most) end
 return normalizeAxis(a)
end
function short(a) local q=360/65536;return (math.floor(a/q+.5)%65536)*q end
-- Each roll sent, as the host gets it after the limit: stick/boost/offset, or '-' for one PACK2 does not carry.
function arrived(n,keys)
 local t={}
 for i=1,n do
  tick(keys or {W=true,LeftShift=true},.05)
  local sent=pc.rotation.Roll
  local held=short(clampAxis(clampAngle(sent,-89.9,89.9)))
  assert(math.abs(normalizeAxis(held-sent))<.003,'the limit moved '..sent..' to '..held)
  local st,on,yaw=env.flight.unpack2(held)
  t[#t+1]=st and ('%.2f/%s/%.2f'):format(st,tostring(on),yaw) or '-'
 end
 return table.concat(t,' ')
end
"""


class SightProbeHeldKeyTests(unittest.TestCase):
    """FIX(vehicle-sight-probe-held-keys) T3BackEndServer#1205: a driver still holding a key from boarding (the drive arms
    only once every key is up) sends the probe all the same, for the whole HOLD. The Starter logs only what failed: an
    ask a gate turned away (VEHICLE_SIGHT_ASK) and a probe with fewer frames than the host reads (VEHICLE_SIGHT_PROBE)."""
    start = client.VehicleClientTests.start
    actions = client.VehicleClientTests.actions
    assert_healthy = client.VehicleClientTests.assert_healthy

    def run_with(self, body):
        run = self.start(SETUP)
        run(body)
        g = self.lua.globals()
        return g, list(g.events.values())

    # W held from boarding through the whole ask: the drive never arms. dt: one frame's length.
    BOARD = """function pc:GetControlRotation() return self.rotation or {Pitch=0,Yaw=0,Roll=0} end
        held={W=true};mount(42,'grav_cycle',false);tick({W=true},%s)
        function roll() return ('%%.2f'):format(pc.rotation and pc.rotation.Roll or 0) end
        """
    HELD = BOARD + """service.stationReply(pc,'sight|42|ask')
        local t={};for i=1,%d do tick({W=true},%s);t[#t+1]=roll() end;seen=table.concat(t,' ')"""

    def held(self, dt='.05', n=12):
        return self.run_with(self.HELD % (dt, n, dt))

    @staticmethod
    def probes(events):
        return [e for e in events if e.startswith('VEHICLE_SIGHT_PROBE|')]

    def test_guard_keys_held_through_the_ask_still_send_the_probe(self):
        g, events = self.held()
        self.assertEqual(g.seen, ' '.join(['13.37'] * 10 + ['0.00'] * 2))
        self.assertEqual(self.probes(events), [], 'a full probe logs nothing')
        # At 30 frames a second: the whole HOLD, never fewer than 3 frames.
        g, events = self.held('1/30', 20)
        rolls = g.seen.split()
        self.assertGreaterEqual(rolls.count('13.37'), 3)
        self.assertEqual(rolls[:rolls.count('13.37')], ['13.37'] * rolls.count('13.37'))
        self.assertEqual(self.probes(events), [], 'a full probe logs nothing')

    def test_guard_a_probe_the_host_could_not_read_is_logged_once(self):
        # At about 3 frames a second the HOLD carries 2 frames; an ask that replaces a probe after 2 frames ends it.
        g, events = self.held('.3', 4)
        self.assertEqual(self.probes(events), ['VEHICLE_SIGHT_PROBE|42|2'])
        g, events = self.run_with(self.BOARD % '.05' + """service.stationReply(pc,'sight|42|ask')
            tick({W=true},.05);tick({W=true},.05)
            service.stationReply(pc,'sight|42|ask');for i=1,12 do tick({W=true},.05) end""")
        self.assertEqual(self.probes(events), ['VEHICLE_SIGHT_PROBE|42|2'])

    def test_guard_a_refused_ask_names_its_gate_once_per_ride_and_a_taken_one_logs_nothing(self):
        g, events = self.run_with("""service.stationReply(pc,'sight|42|ask');ride()
            service.stationReply(pc,'sight|43|ask');service.stationReply(pc,'sight|43|ask')
            service.stationReply(pc,'sight|42|ask');frames(12)""")
        asks = [e for e in events if e.startswith('VEHICLE_SIGHT_ASK|')]
        self.assertEqual(asks, ['VEHICLE_SIGHT_ASK|42|not_bound', 'VEHICLE_SIGHT_ASK|43|other_ride'])

    def test_undo_proof_the_held_key_guards_fail_without_their_fixes(self):
        driver = DRIVER.read_text('utf-8')
        station = (client.RUNTIME / 'vehicle_client.lua').read_text('utf-8')
        probe = '   if probing and not wrecked then\n'
        line = "  if word and word.from and not word.ask and not word.told then starved(s.id,word) end\n"
        short = "  if (w.frames or 0)<need then env.report("
        ask = "     env.report('VEHICLE_SIGHT_ASK|'..id..'|'..why)\n"
        refused = "    if why~='taken' and askSaid[id]~=ride then\n"
        for text, source in ((probe, driver), (line, driver), (short, driver), (ask, station), (refused, station)):
            self.assertEqual(source.count(text), 1, text)
        held = 'test_guard_keys_held_through_the_ask_still_send_the_probe'
        starved = 'test_guard_a_probe_the_host_could_not_read_is_logged_once'
        asked = 'test_guard_a_refused_ask_names_its_gate_once_per_ride_and_a_taken_one_logs_nothing'
        for name, broken, guard in (
                ('vehicle_driver.lua', driver.replace(probe, '   if false then\n'), held),
                ('vehicle_driver.lua', driver.replace(line, ''), starved),
                ('vehicle_driver.lua', driver.replace(short, '  if false then env.report('), starved),
                ('vehicle_driver.lua', driver.replace(short, '  if true then env.report('), held),
                ('vehicle_client.lua', station.replace(ask, ''), asked),
                ('vehicle_client.lua', station.replace(refused, "    if askSaid[id]~=ride then\n"), asked)):
            saved = client.RUNTIME_SOURCE_OVERRIDE.get(name)
            client.RUNTIME_SOURCE_OVERRIDE[name] = broken
            try:
                with self.subTest(name=name, guard=guard), self.assertRaises(AssertionError):
                    getattr(self, guard)()
            finally:
                if saved is None:
                    client.RUNTIME_SOURCE_OVERRIDE.pop(name, None)
                else:
                    client.RUNTIME_SOURCE_OVERRIDE[name] = saved


class SightLimitTests(unittest.TestCase):
    """FIX(vehicle-sight-pack-limits): what the Starter sends, held by the engine's view-roll limits."""

    start = client.VehicleClientTests.start
    actions = client.VehicleClientTests.actions
    assert_healthy = client.VehicleClientTests.assert_healthy
    packed = SightPackTests.packed

    def lines(self):
        return [line for line in self.lua.globals().events.values() if line.startswith('VEHICLE_SIGHT_LIMIT|')]

    def test_guard_every_packed_roll_passes_the_limit_unchanged(self):
        g = self.packed(ENGINE + "service.stationReply(pc,'sight|42|on');a=arrived(3);b=arrived(2,{W=true});c=arrived(3,{})")
        self.assertEqual(g.a, ' '.join(['-1.00/true/0.00'] * 3))
        self.assertTrue(all(w.startswith('-1.00/') and w.endswith('/0.00') for w in g.b.split()), g.b)
        # The throttle let go: stick 0, which PACK put beyond the limits (held at 89.9 on GS01 test .007).
        self.assertEqual(g.c, ' '.join(['0.00/false/0.00'] * 3))
        g = self.packed(ENGINE + "service.stationReply(pc,'sight|42|on');mx=40;a=arrived(4);mx=0;b=arrived(80)",
                        rules="{handling='full',grav_cycle_turn_control='view'}")
        self.assertTrue(all(abs(float(w.split('/')[2])) >= .25 for w in g.a.split()), g.a)
        self.assertEqual(g.b.split()[-1].split('/')[2], '0.00')
        self.assertEqual(self.lines(), [])

    def test_undo_proof_the_old_packing_is_held_at_the_limit(self):
        source = DRIVER.read_text('utf-8')
        old = 'local packed=env.flight.pack2('
        self.assertEqual(source.count(old), 1)
        with self.assertRaisesRegex(Exception, 'the limit moved'):
            self.packed(ENGINE + "service.stationReply(pc,'sight|42|on');a=arrived(3,{})",
                        source.replace(old, 'local packed=env.flight.pack('))

    NARROW = ("pc.PlayerCameraManager.ViewRollMin=-80;pc.PlayerCameraManager.ViewRollMax=80",
              "pc.PlayerCameraManager.ViewRollMax=nil",
              "pc.PlayerCameraManager.ViewRollMin='-89.9'",
              "pc.PlayerCameraManager.ViewRollMin=0;pc.PlayerCameraManager.ViewRollMax=0",
              "pc.PlayerCameraManager.dead=true",
              "pc.PlayerCameraManager=nil")
    SAID = ('VEHICLE_SIGHT_LIMIT|-80.000|80.000', 'VEHICLE_SIGHT_LIMIT|-89.900|-', 'VEHICLE_SIGHT_LIMIT|-|89.900',
            'VEHICLE_SIGHT_LIMIT|0.000|0.000', 'VEHICLE_SIGHT_LIMIT|-|-', 'VEHICLE_SIGHT_LIMIT|-|-')

    def narrow(self, limits, driver=None):
        saved = client.RUNTIME_SOURCE_OVERRIDE.get('vehicle_driver.lua')
        if driver is not None:
            client.RUNTIME_SOURCE_OVERRIDE['vehicle_driver.lua'] = driver
        try:
            run = self.start(SETUP + limits + '\n' + PACKED)
            run("ride();service.stationReply(pc,'sight|42|ask');during=frames(10)"
                ";service.stationReply(pc,'sight|42|on');after=unpacked(3);s=D.sighted(42)"
                ";service.stationReply(pc,'sight|42|ask');again=frames(10)")
            return self.lua.globals()
        finally:
            if saved is None:
                client.RUNTIME_SOURCE_OVERRIDE.pop('vehicle_driver.lua', None)
            else:
                client.RUNTIME_SOURCE_OVERRIDE['vehicle_driver.lua'] = saved

    def test_guard_limits_that_do_not_hold_pack2_send_no_probe_and_say_so_once(self):
        for limits, said in zip(self.NARROW, self.SAID):
            with self.subTest(limits=limits):
                g = self.narrow(limits)
                self.assertEqual((g.during, g.again), (BOOSTING + ' ' + ' '.join(['3.00/true'] * 6),) * 2,
                                 'no probe: the stick and the boost go on')
                self.assertEqual(g.after, '- - -', 'nothing packed, whatever the host says')
                self.assertFalse(g.s)
                self.assertEqual(self.lines(), [said])

    def test_undo_proof_probing_whatever_the_limits_fails_the_guard(self):
        source = DRIVER.read_text('utf-8')
        old = 'env.flight.fits~=nil and env.flight.fits(lo,hi)'
        self.assertEqual(source.count(old), 1)
        g = self.narrow(self.NARROW[0], source.replace(old, 'true'))
        self.assertIn('13.37', g.during)


if __name__ == '__main__':
    unittest.main()
