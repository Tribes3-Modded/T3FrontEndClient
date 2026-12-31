"""FIX(vehicle-own-hull-sight) T3BackEndServer#1138: in the Starter only, the hull this player rides lets the
Visibility channel through from the seat's confirmation until the ride ends, and every part gets back exactly the
response it had. Offline: the vehicle_client test fixture with fake hull parts."""
import json
from pathlib import Path
import unittest
import unittest.mock

import test_vehicle_client as base  # not imported by name: unittest would run its tests here again


ROOT = Path(__file__).resolve().parent
FIX = 'vehicle-own-hull-sight'

# Each part answers one channel only: a read or write of any other channel fails the test.
SIGHT = r"""
primitiveClass=object()
local find=StaticFindObject
function StaticFindObject(path)
 if path=='/Script/Engine.PrimitiveComponent' then return primitiveClass end
 return find(path)
end
function parts(actor,...)
 actor.parts={}
 for i,response in ipairs({...}) do
  local c=object();c.owner=actor;c.response=response;c.writes=0
  function c:GetOwner() return self.owner end
  function c:GetCollisionResponseToChannel(ch) assert(ch==3,'another channel read');return self.response end
  function c:SetCollisionResponseToChannel(ch,v)
   assert(ch==3,'another channel written');self.writes=self.writes+1
   if not self.stuck then self.response=v end
  end
  actor.parts[i]=c
 end
 -- UE4SS hands a native array back as remote params, each read with :get().
 function actor:K2_GetComponentsByClass(cls)
  assert(cls==primitiveClass)
  local out={}
  for i,c in ipairs(self.parts) do out[i]={get=function() return c end} end
  return out
 end
end
-- A hull whose parts block, overlap and already ignore Visibility; its model blocks it.
function dressed(v)
 parts(v,2,1,0)
 for _,row in pairs(visible) do if row.pawn==v then parts(row.actor,2);v.model=row.actor end end
 return v
end
function state(v)
 local out={}
 for _,c in ipairs(v.parts) do out[#out+1]=c.response end
 for _,c in ipairs(v.model.parts) do out[#out+1]=c.response end
 return table.concat(out,',')
end
function writes(v)
 local n=0
 for _,c in ipairs(v.parts) do n=n+c.writes end
 for _,c in ipairs(v.model.parts) do n=n+c.writes end
 return n
end
function drive(id,role)
 local car=dressed(vehicle(id,role or 'scout_flier'))
 possess(car);tick();tick();tick()
 return car
end
ORIGINAL,THROUGH='2,1,0,2','0,0,0,0'
"""

# Every way a ride ends, from a driven hull at THROUGH.
WAYS_OUT = {
    'exit': "possess(p);tick();tick()",
    'wreck': "service.wreck(pc,'13');tick();tick()",
    'wrecked_hull': "service.health(pc,'13|1|0|900');tick();tick()",
    'death': "ps.r_bDead=true;tick();tick()",
    'another_hull': "other=dressed(vehicle(14,'grav_cycle'));possess(other);tick();tick();tick()"
                    ";assert(state(other)==THROUGH,'the new hull: '..state(other))",
    'stop': "service.stop()",
    'match_over': "live=false;tick()",
    'map_change': "world.name='World /Game/fixture.next';tick()",
}


class OwnHullSightTests(unittest.TestCase):
    start = base.VehicleClientTests.start

    def assert_healthy(self, lua):
        base.VehicleClientTests.assert_healthy(self, lua)
        self.assertEqual([e for e in lua.globals().events.values() if e.startswith('VEHICLE_HULL_SIGHT|error')], [])

    def lines(self):
        return [e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_HULL_SIGHT')]

    def test_guard_the_driven_hull_lets_visibility_through_and_nothing_else(self):
        run = self.start(SIGHT)
        run("""
            car=drive(13)
            assert(state(car)==THROUGH,state(car))
            assert(car.parts[3].writes==0,'a part that already ignored the channel was written')
            for i=1,5 do tick() end
            assert(writes(car)==3,'parts written again: '..writes(car))
        """)
        # A ride that works logs nothing: no success lines.
        self.assertEqual(self.lines(), [])

    def test_guard_a_part_that_does_not_take_the_setting_is_a_fault_once(self):
        run = self.start(SIGHT)
        run("""
            car=dressed(vehicle(13,'scout_flier'))
            car.parts[1].stuck=true
            possess(car);tick();tick();tick()
            for i=1,10 do tick() end
            assert(car.parts[2].response==0,'the other parts still let the channel through')
            possess(p);tick();tick()
        """)
        lines = self.lines()
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith('VEHICLE_HULL_SIGHT|unset|'), lines)

    def test_guard_the_ridden_hull_of_a_passenger_lets_visibility_through(self):
        run = self.start(SIGHT)
        run("""
            car=dressed(crewVehicle(13,'assault_tank'))
            seat=ride(13);parts(seat,2)
            tick();tick();tick()
            assert(state(car)==THROUGH,state(car))
            assert(seat.parts[1].response==2 and seat.parts[1].writes==0,'the seat is not the hull')
            possess(p);tick();tick()
            assert(state(car)==ORIGINAL,state(car))
        """)

    def test_guard_each_way_out_gives_back_exactly_what_was_there(self):
        for way, script in WAYS_OUT.items():
            with self.subTest(way=way):
                run = self.start(SIGHT)
                run("car=drive(13);assert(state(car)==THROUGH,state(car))")
                run(script)
                run("assert(state(car)==ORIGINAL,state(car));assert(car.parts[3].writes==0)")
                self.assertEqual(self.lines(), [])

    def test_guard_a_new_hull_never_gets_the_old_ones_responses(self):
        # The vehicle spawned again: a new actor, even at the old one's address. The dead one is never written.
        for same_address in (False, True):
            with self.subTest(same_address=same_address):
                run = self.start(SIGHT)
                run(f"""
                    car=drive(13);local before=writes(car)
                    car.dead=true;car.model.dead=true
                    local new=vehicle(13,'scout_flier')
                    if {'true' if same_address else 'false'} then
                     function new:GetAddress() return car end
                     new.name='Character /Game/fixture.spawned_again'
                    end
                    dressed(new);possess(new);tick();tick();tick()
                    assert(writes(car)==before,'the dead hull was written')
                    assert(state(new)==THROUGH,state(new))
                    possess(p);tick();tick()
                    assert(state(new)==ORIGINAL and writes(car)==before)
                """)

    def test_guard_a_part_that_left_or_changed_keeps_what_it_has(self):
        run = self.start(SIGHT)
        run("""
            car=drive(13)
            local moved,gone,reset,changed=car.parts[1],car.model.parts[1],car.parts[2],nil
            moved.owner=object()                 -- now another actor's
            gone.world=object()                  -- in another world
            reset.response=2;tick()              -- the game blocked it again: through again, its first value kept
            assert(reset.response==0,'a part the game reset was not let through again')
            possess(p);tick();tick()
            assert(moved.response==0 and moved.writes==1,'a part of another actor was written')
            assert(gone.response==0 and gone.writes==1,'a part in another world was written')
            assert(reset.response==1,'not the first response: '..reset.response)
        """)
        run("""
            car=drive(14)
            car.parts[1].response=1              -- the game set its own value while riding
            possess(p);tick();tick()
            assert(car.parts[1].response==1,'a value the game set was overwritten')
        """)

    def test_guard_a_seat_change_in_the_same_hull_keeps_the_originals(self):
        run = self.start(SIGHT)
        run("""
            car=dressed(crewVehicle(13,'assault_tank'))
            car.PlayerState,car.Controller=ps,pc
            possess(car);tick();tick();tick()
            assert(state(car)==THROUGH,'driver: '..state(car))
            car.PlayerState,car.Controller=object(),object();car.PlayerState.r_TeamId=2
            ride(13);tick();tick();tick()
            assert(state(car)==THROUGH,'passenger: '..state(car))
            possess(p);tick();tick()
            assert(state(car)==ORIGINAL,state(car))
        """)

    def test_guard_other_hulls_and_players_are_untouched(self):
        run = self.start(SIGHT)
        run("""
            other=dressed(vehicle(14,'grav_cycle'));parts(p,2)
            car=drive(13)
            possess(p);tick();tick()
            car=drive(15);service.stop()
            assert(writes(other)==0 and state(other)==ORIGINAL,'another hull was written')
            assert(p.parts[1].writes==0,'the body was written')
        """)

    def test_guard_no_host_file_carries_the_hull_sight(self):
        # The fix lives in vehicle_client.lua, which only a Starter loads, and in no file the host shares.
        runtime = (base.RUNTIME / 'vehicle_runtime.lua').read_text('utf-8')
        self.assertIn("module(env.host and 'host' or 'client')", runtime)
        shared = json.loads((ROOT / 'shared-contracts.json').read_text('utf-8'))['files']
        self.assertNotIn('runtime-fixes/vehicle_client.lua', shared)
        for name in shared:
            path = ROOT / name
            if path.suffix in ('.lua', '.py', '.json') and path.is_file():
                self.assertNotIn(FIX, path.read_text('utf-8', errors='replace'), name)
        carriers = sorted(p.relative_to(ROOT).as_posix() for folder in ('runtime-fixes', 'lua', 'experimental')
                          for p in (ROOT / folder).rglob('*.lua') if f'FIX({FIX})' in p.read_text('utf-8'))
        self.assertEqual(carriers, ['runtime-fixes/vehicle_client.lua'])

    # Each undo, and the guards it must fail.
    UNDO = {
        'no_hook': (("  hullSight(riding and row or nil,now)\n", ""),
                    ['test_guard_the_driven_hull_lets_visibility_through_and_nothing_else',
                     'test_guard_the_ridden_hull_of_a_passenger_lets_visibility_through']),
        'kept_after_the_ride': (("   if sight.address~=nil or #sight.parts>0 then giveSightBack() end\n", ""),
                                ['test_guard_each_way_out_gives_back_exactly_what_was_there']),
        'a_default_back': (("r.part:SetCollisionResponseToChannel(VISIBILITY,r.before)",
                            "r.part:SetCollisionResponseToChannel(VISIBILITY,2)"),
                           ['test_guard_each_way_out_gives_back_exactly_what_was_there',
                            'test_guard_a_part_that_left_or_changed_keeps_what_it_has']),
        'any_actor_back': (("   if not (still(r.actor,r.actorAddress,r.actorName) and still(r.part,r.address,r.name)\n"
                            "           and same(r.part:GetWorld(),world) and still(r.part:GetOwner(),r.actorAddress,"
                            "r.actorName)) then return false end\n", ""),
                           ['test_guard_a_new_hull_never_gets_the_old_ones_responses',
                            'test_guard_a_part_that_left_or_changed_keeps_what_it_has']),
        'no_stop_step': (("  step('sight',giveSightBack)\n", ""),
                         ['test_guard_each_way_out_gives_back_exactly_what_was_there']),
        'every_hull': (("  for _,actor in ipairs({hull,model}) do\n",
                        "  local all={hull,model}\n  for _,r in pairs(visible) do all[#all+1]=r.pawn end\n"
                        "  for _,actor in ipairs(all) do\n"),
                       ['test_guard_other_hulls_and_players_are_untouched']),
    }

    def test_undo_proof_the_hull_sight_guards_fail_without_their_fix(self):
        source = (base.RUNTIME / 'vehicle_client.lua').read_text('utf-8')
        real = Path.read_text
        for name, ((old, new), guards) in self.UNDO.items():
            self.assertEqual(source.count(old), 1, name)

            def undone(path, *args, old=old, new=new, **kwargs):
                text = real(path, *args, **kwargs)
                return text.replace(old, new) if path.name == 'vehicle_client.lua' else text
            for guard in guards:
                with self.subTest(undo=name, guard=guard), unittest.mock.patch.object(Path, 'read_text', undone):
                    result = unittest.TestResult()
                    OwnHullSightTests(guard).run(result)
                    self.assertTrue(result.failures or result.errors, f'{guard} passed with {name}')


if __name__ == '__main__':
    unittest.main()
