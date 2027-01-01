"""FIX(vehicle-turret-smooth) T3BackEndServer#944: the drawn turret turns every frame (vehicle_nozzles.lua shown()).

These guards feed shown() aim records 0.1 s apart (one of them missing) and draw 120 frames a second: no frame
may turn a seat further than its own turn rate allows (TA's, from the real vehicle_hover.lua turns()). The
driver's own seat follows the look at once by the host's law (the real vehicle_mounts.lua step()), and a lasting
difference from the host's aim is turned out at the seat's rate.
"""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

from asset_pack_contract import TA_VEHICLE_PACK

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / 'runtime-fixes'
FRAME = 1 / 120
SNAP_FROM = ' if own and own.id==id and k==\'driver\' then predict(e,s,r,own,now,dt) else follow(s,r,now,dt) end\n'


class TurretSmoothTests(unittest.TestCase):
    nozzles_source = None

    def setUp(self):
        lua = LuaRuntime(unpack_returned_tuples=True)
        self.lua = lua
        source = self.nozzles_source or (RUNTIME / 'vehicle_nozzles.lua').read_text('utf-8')
        lua.globals().makeNozzles = lua.execute(source)
        lua.globals().makeHover = lua.execute((RUNTIME / 'vehicle_hover.lua').read_text('utf-8'))
        lua.globals().flight = lua.execute((RUNTIME / 'vehicle_flight.lua').read_text('utf-8'))
        lua.globals().shapes = lua.execute((RUNTIME / 'asset_pack_shapes.lua').read_text('utf-8'))
        lua.globals().makeMounts = lua.execute((RUNTIME / 'vehicle_mounts.lua').read_text('utf-8'))
        lua.execute(f"""
N=makeNozzles({{valid=function(o) return o~=nil end,world={{}},report=function() end,shapes=shapes}},
              {{eachReplica=function() end,replica=function() end}})
H=makeHover('assault_tank',nil,1.92,nil,nil,nil,flight,nil)
rate=function(id,seat) return H.turns(seat=='driver' and 'driver' or 'gunner:1') end
local _,step=makeMounts({{rows={{packs={{{{id='TA-VEH',sha256='{TA_VEHICLE_PACK[1]}'}}}},roles={{}}}},shapes=shapes}})
turnStep=step
body={{}}
function body:K2_GetComponentRotation() return {{Pitch=0,Yaw=0,Roll=0}} end
aims={{}}
function record(id,dy,dp,gy,gp) aims[id]={{driver={{yaw=dy,pitch=dp}},gunner={{yaw=gy,pitch=gp}}}} end
-- The driver's own seat as vehicle_client.lua ownTurret() builds it: the host's law on the look this Starter sends.
-- With the hull's body at rest, a look whose yaw is 90 + a turns the turret to a.
function own(id,lookYaw)
 local profile=H.turns('driver')
 local p={{low=-90,high=90,yawRate=profile.yawRate,pitchRate=profile.pitchRate}}
 local v={{Pitch=0,Yaw=lookYaw}}
 return {{id=id,step=function(state,dt) return turnStep(p,state,body,v,dt) end,
         target=function(state) return turnStep(p,state,body,v,1000) end}}
end
function frame(now,mine)
 local out=N.shown(now,aims,rate,mine)
 local a=out[42]
 return a.driver.yaw,a.driver.pitch,a.gunner.yaw,a.gunner.pitch
end
""")
        self.rates = {k: self.lua.eval(f"H.turns('{k}')") for k in ('driver', 'gunner:1')}

    def run_frames(self, until, step_at, own=None):
        """Draw frames up to `until` s; step_at(now) may send records. Returns [(now, dy, dp, gy, gp)]."""
        out, now = [], 0.0
        while now <= until + 1e-9:
            step_at(now)
            mine = self.lua.eval(f'own(42,{own(now)})') if own and own(now) is not None else None
            out.append((now, *self.lua.globals().frame(now, mine)))
            now = round(now + FRAME, 9)
        return out

    def assert_no_step(self, frames, seat_index, rate, msg):
        worst = 0.0
        for (t0, *a), (t1, *b) in zip(frames, frames[1:]):
            d = abs((b[seat_index] - a[seat_index] + 180) % 360 - 180)
            worst = max(worst, d - rate * (t1 - t0))
        self.assertLessEqual(worst, 1e-6, f'{msg}: a frame turned {worst:.3f} degrees past the seat\'s rate')

    def host_turning(self, speed, gunner_speed, missing=(4,)):
        """The host's records every 0.1 s of a turret turning at `speed` (driver) and `gunner_speed` degrees a second,
        for 1 s; record numbers in `missing` never arrive."""
        sent = set()

        def step_at(now):
            k = int(round(now * 1000)) // 100
            if abs(now - k * .1) < FRAME / 2 and k not in sent and k <= 10:
                sent.add(k)
                if k not in missing:
                    self.lua.globals().record(42, speed * k * .1, 2 * k * .1, gunner_speed * k * .1, -k * .1)
        return step_at

    # The guard: records 0.1 s apart and one missing, at TA's full turn rates and at a slow turn.
    def test_guard_records_a_tenth_apart_turn_the_drawn_turret_without_a_step(self):
        driver, gunner = self.rates['driver'], self.rates['gunner:1']
        self.assertEqual((driver.yawRate, gunner.yawRate), (75, 210))
        for speed, gunner_speed in ((75, 210), (30, 90)):
            with self.subTest(speed=speed):
                self.setUp()
                frames = self.run_frames(1.6, self.host_turning(speed, gunner_speed))
                self.assert_no_step(frames, 0, driver.yawRate, 'driver yaw')
                self.assert_no_step(frames, 1, driver.pitchRate, 'driver pitch')
                self.assert_no_step(frames, 2, gunner.yawRate, 'gunner yaw')
                self.assert_no_step(frames, 3, gunner.pitchRate, 'gunner pitch')
                _, dy, dp, gy, gp = frames[-1]
                self.assertAlmostEqual(dy, (speed * 1.0 + 180) % 360 - 180, places=6, msg='ends at the host aim')
                self.assertAlmostEqual(gy, (gunner_speed * 1.0 + 180) % 360 - 180, places=6)
                self.assertAlmostEqual(dp, 2.0, places=6)
                self.assertAlmostEqual(gp, -1.0, places=6)
                # With every record there, the drawn turret turns on through each one, never standing a frame.
                self.setUp()
                frames = self.run_frames(1.6, self.host_turning(speed, gunner_speed, missing=()))
                moving = [f for f in frames if .15 <= f[0] <= .95]
                still = sum(1 for a, b in zip(moving, moving[1:]) if abs(b[1] - a[1]) < 1e-9)
                self.assertEqual(still, 0, 'the turret stopped between records while the host turned it')

    # The driver's own seat: a flick of the look turns the drawn turret at once, at the seat's rate, and never back
    # toward the host's records that lag behind it.
    def flick(self, host_end=60.0):
        g = self.lua.globals()
        g.record(42, 0, 0, 0, 0)
        sent = set()

        def step_at(now):
            # The host takes the flick 0.15 s late and turns at 75 a second, records every 0.1 s, ending at host_end.
            k = int(round(now * 1000)) // 100
            if abs(now - k * .1) < FRAME / 2 and k not in sent and now > .3:
                sent.add(k)
                g.record(42, min(host_end, max(0.0, 75 * (now - .35))), 0, 0, 0)
        return self.run_frames(3.0, step_at, own=lambda now: 90 if now < .2 else 150)

    def test_guard_the_drivers_own_turret_follows_the_look_at_once(self):
        frames = self.flick()
        self.assert_no_step(frames, 0, self.rates['driver'].yawRate, 'own driver yaw')
        after = [f for f in frames if f[0] > .2]
        self.assertGreater(after[0][1], 0, 'the own turret waited for the host')
        yaws = [f[1] for f in frames]
        self.assertTrue(all(b >= a - 1e-9 for a, b in zip(yaws, yaws[1:])), 'the own turret turned back')
        reached = next(f[0] for f in frames if f[1] >= 60 - 1e-6)
        self.assertLess(reached, 1.05, 'the own turret turned slower than its seat')

    def test_guard_a_lasting_difference_from_the_host_is_turned_out(self):
        frames = self.flick(host_end=55.0)
        self.assert_no_step(frames, 0, self.rates['driver'].yawRate, 'own driver yaw')
        self.assertAlmostEqual(frames[-1][1], 55.0, places=6, msg='the host aim counts once both held still')
        self.assertTrue(any(abs(f[1] - 60) < 1e-6 for f in frames), 'the own turret never followed the look')

    def test_guard_the_drawn_turret_is_what_the_shot_and_the_drawing_take(self):
        client = (RUNTIME / 'vehicle_client.lua').read_text('utf-8')
        self.assertIn("turretShown=nozzles('shown',now,aims,turnRate,read and mine or nil) or aims", client)
        self.assertIn("nozzles('tick',now,turretShown,poses,row,bank)", client)
        self.assertIn('barrel-1,1,turretShown[row.id] or aims[row.id])', client)
        # The aiming guide follows the turret as drawn too, computed before it in the same frame.
        self.assertIn('now,row and (turretShown[row.id] or aims[row.id]))', client)
        self.assertLess(client.index("turretShown=nozzles('shown'"), client.index('  if guide then\n'))
        self.assertIn('local loaded,ray,turnStep,', client)
        self.assertIn('view.turretLook=turretLook', (RUNTIME / 'vehicle_driver.lua').read_text('utf-8'))
        nozzles = (RUNTIME / 'vehicle_nozzles.lua').read_text('utf-8')
        self.assertIn('return {tick=tick,close=close,shown=shown,fire=fire}', nozzles)
        self.assertIn('if (t.cycle or t.tank and t.hidden or t.model) and '
                      '(view.replica(id)==t.row or (poses and poses[id]==t.row)) then', nozzles)

    # Undo proofs: each guard fails with its part of the fix taken out.
    def undone(self, old, new, test):
        source = (RUNTIME / 'vehicle_nozzles.lua').read_text('utf-8')
        self.assertEqual(source.count(old), 1, old)
        TurretSmoothTests.nozzles_source = source.replace(old, new)
        try:
            result = unittest.TestResult()
            TurretSmoothTests(test).run(result)
        finally:
            TurretSmoothTests.nozzles_source = None
        self.assertTrue(result.failures and not result.errors, (test, result.errors))

    def test_undo_proof_snapping_to_each_record_fails_the_guard(self):
        self.undone(SNAP_FROM, ' s=e[k];s.yaw,s.pitch=s.to.yaw,s.to.pitch\n',
                    'test_guard_records_a_tenth_apart_turn_the_drawn_turret_without_a_step')

    def test_undo_proof_waiting_for_the_host_fails_the_own_turret_guard(self):
        self.undone(SNAP_FROM, ' follow(s,r,now,dt)\n', 'test_guard_the_drivers_own_turret_follows_the_look_at_once')

    def test_undo_proof_jumping_to_the_host_fails_the_difference_guard(self):
        self.undone('   return capped(s,r,s.to.yaw,s.to.pitch,dt)\n', '   s.yaw,s.pitch=s.to.yaw,s.to.pitch;return\n',
                    'test_guard_a_lasting_difference_from_the_host_is_turned_out')


if __name__ == '__main__':
    unittest.main()
