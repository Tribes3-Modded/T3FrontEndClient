"""Starter #860. Real runtime, station, fleet and pilot checks. No game or replicas."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime
from test_vehicle_client import FIXTURE, MODULES, RUNTIME, WEAPON_FIXTURE


RIDE = """
env.rows.vehicles.choices={{spec={role='grav_cycle'}}}
function p:GetClass()return {GetFullName=function()return 'Soldier' end}end
local find=FindAllOf
function FindAllOf(name)
 if name=='SkeletalMeshActor' or name=='ValCharacter' then return {} end
 return find(name)
end
draws,removed,attempts=0,0,0
modules.model=function(opts)
 local actor
 return {
  localPilot=function(pawn,team)
   assert(pawn==car and team==2 and opts.id==42 and opts.choice.spec.role=='grav_cycle')
   if refuse then
    if lost then pc.AcknowledgedPawn=p end
    return nil,'no mesh'
   end
   actor=object();actor.bReplicates=false;actor.RootComponent=object()
   function actor:GetOwner()return pawn end
   actor.RootComponent.RelativeRotation={Pitch=0,Yaw=-90,Roll=0}
   draws=draws+1
   return actor
  end,
  find=function(pawn,a) if a==actor and pawn==car then return a.RootComponent end end,
  team=function() return 2 end,
  release=function() actor.dead=true;removed=removed+1;return true end,
  pilotPose=function()end
 }
end
local fleet=modules.fleet
modules.fleet=function(...)
 local out=fleet(...)
 local pilot=out.pilot
 out.pilot=function(...)attempts=attempts+1;return pilot(...)end
 return out
end
service=modules.runtime(env)
if onFoot then onFoot() end
car=vehicle(42,'grav_cycle')
car.name='Character_42'
car.bReplicates=true;car.CapsuleComponent=car.RootComponent
function car:GetLocalRole()return 2 end
function car:GetClass()return {GetFullName=function()return 'Class /Script/Engine.Character' end}end
function car.RootComponent:GetAttachParent()end
function car.RootComponent:GetOwner()return car end
possess(car)
pc.AcknowledgedPawn,ps.PawnPrivate=car,car
assert(env.fleet.pilot(pc,car,42,2,'grav_cycle',now+1))
tick();tick()
row=assert(env.fleet.lookup(car))
function count(line)
 local n=0
 for _,e in ipairs(events) do if e==line then n=n+1 end end
 return n
end
assert(draws==1 and count('VEHICLE_BOUND|42')==1,table.concat(events,','))
function fail()
 local read=env.fleet.refresh
 function env.fleet.refresh()error('test fleet stop')end
 tick()
 env.fleet.refresh=read
 assert(service.failed and removed==1,table.concat(events,','))
end
"""


class RestartRideTests(unittest.TestCase):
    def runtime(self):
        lua = LuaRuntime()
        lua.globals().modules = lua.table()
        for name in MODULES:
            lua.globals().modules[name] = lua.execute((RUNTIME / f'vehicle_{name}.lua').read_text('utf-8'))
        return lua

    def run_ride(self, before='', after='', during='', retry=None, on_foot=''):
        lua = self.runtime()
        if retry is not None:
            lua.globals().retry = lua.execute('return function() ' + retry + ' end')
        lua.globals().during = lua.execute('return function(refresh) ' + during + ' end')
        lua.execute(FIXTURE)
        lua.globals().modules.fleet = lua.execute((RUNTIME / 'vehicle_fleet.lua').read_text('utf-8'))
        lua.execute(WEAPON_FIXTURE + on_foot + RIDE)
        lua.execute(before + "\nexits=count('VEHICLE_ACTION|exit|42')\nfail()\n" + after)
        # Exercise the same restart decision as the placement tick. Reuse only the test's engine mocks.
        source = (Path(__file__).parent / 'lua/client.lua').read_text('utf-8')
        start = source.index('    -- FIX(vehicle-runtime-restart)')
        stop = source.index('    -- Startup immediately scans', start)
        env = source[source.index('     vehicleEnv={', stop):source.index('     vehicles=start(vehicleEnv)', stop)]
        lua.execute("""
            local vehicles,owner,vehicleState=service,pc,gs
            local restartMatch,restarts,restartAt,restartRefused
            os.clock=function()return now end
            local function advance()
        """ + source[start:stop] + """
             if not vehicles then
              local function directory()return 'fixture/' end
              local function module()return env.shapes end
              local function vehicle_report_for()return report end
              local current,valid,scope,SPECTATOR_ROLE=world,env.valid,env.scope,'player'
              local vehicleEnv,signature=nil,env.signature
        """ + env + """
              vehicleEnv.infantry=env.infantry
              vehicleEnv.actors,vehicleEnv.rows=env.actors,env.rows
              env=vehicleEnv
              service=modules.runtime(vehicleEnv)
              vehicles=service
             end
            end
            row={asset_pack_gameplay=env.rows,asset_pack_actors=env.actors}
            advance();during(advance);now=now+2.1;advance()
            if retry then
             assert(service.failed,table.concat(events,','))
             advance();retry();now=now+2.1;advance()
             assert(count('VEHICLE_RESTART|2')==1,table.concat(events,','))
            end
            assert(count('VEHICLE_RESTART|1')==1 and not service.failed,table.concat(events,','))
        """)
        return lua.execute

    def test_restarts_same_driver_without_a_replica(self):
        run = self.run_ride()
        run("""
            assert(draws==2 and attempts==2 and count('VEHICLE_BOUND|42')==2,table.concat(events,','))
            for i=1,64 do tick({},.2) end
            assert(count('VEHICLE_BOUND|42')==4 and attempts==2 and not service.failed)
            assert(count('VEHICLE_ACTION|exit|42')==0)
        """)

    def test_restart_reacquires_the_same_infantry_gun(self):
        setup = """
            function onFoot()
             function part(parent)
              local c=object();c.parent=parent;c.kids={};c.visible=true;c.writes=0
              function c:GetAttachParent()return self.parent end
              function c:GetNumChildrenComponents()return #self.kids end
              function c:GetChildComponent(i)return self.kids[i+1] end
              function c:IsVisible()return self.visible end
              function c:SetVisibility(v,propagate)
               assert(not propagate);self.writes=self.writes+1;self.visible=v
              end
              if parent then table.insert(parent.kids,c) end
              return c
             end
             gun=part();first=part(gun);socket=part(gun);arc=part(socket)
             function p:GetGunMesh1P()return gun end
             tick()
            end
        """
        for change, hide in (('', True), ('p.Controller=nil;p.PlayerState=nil', True),
                             ('p.Controller=object()', False), ('p.PlayerState=object()', False),
                             ('p.name="other"', False), ('p.RootComponent=object()', False),
                             ('function p:GetGunMesh1P() p.Controller=object();return gun end', False)):
            with self.subTest(change=change):
                run = self.run_ride(on_foot=setup, before="assert(not arc.visible and arc.writes==1)",
                                    after="assert(arc.visible and arc.writes==2);" + change)
                run("for i=1,8 do tick({},.2) end;assert(not service.failed)")
                run("assert(count('VEHICLE_VIEW|bound|42')==2 and count('VEHICLE_BOUND|42')==2)")
                self.assertEqual(run('return arc.visible,arc.writes'), (not hide, 3 if hide else 2))
                if hide:
                    run("p.Controller=pc;p.PlayerState=ps;possess(p);tick();assert(arc.visible and arc.writes==4)")

        run = self.run_ride(on_foot=setup, after='gun=part();fresh=part(gun)')
        self.assertEqual(run("tick();return arc.visible,arc.writes,fresh.visible,fresh.writes"), (True, 2, False, 1))
        run("possess(p);tick();assert(fresh.visible and fresh.writes==2)")

        # A swap before boarding leaves the previous body unowned, just like a parked one.
        new_player = setup.replace('tick()', """
             tick()
             p.Controller=nil;p.PlayerState=nil
             ps=object();ps.r_TeamId=2;ps.r_bDead=false;pc.PlayerState=ps
        """)
        run = self.run_ride(on_foot=new_player)
        run("tick();assert(arc.visible and arc.writes==2)")

    def test_refused_local_model_leaves_once(self):
        run = self.run_ride(after='refuse=true')
        run("""
            for i=1,12 do tick() end
            assert(count('VEHICLE_ACTION|exit|42')==1 and count('VEHICLE_BOUND|42')==1)
            assert(attempts==2 and draws==1 and not service.failed)
        """)

    def test_restart_exit_after_movement_mode_refusal(self):
        for setter, exits, confirmations in (('return', 1, 1), ("error('mode refused')", 1, 1),
                                            ('pc.AcknowledgedPawn=p', 0, 1),
                                            ('ps.PawnPrivate=p', 0, 1),
                                            ('self.MovementMode=mode', 0, 4)):
            with self.subTest(setter=setter):
                run = self.run_ride(after="""
                    local movement=car.CharacterMovement
                    movement.MovementMode=1
                    function movement:GetOwner()return car end
                    function movement:SetMovementMode(mode)
                     resets=(resets or 0)+1
                     """ + setter + """
                    end
                """)
                self.assertEqual(run("return count('VEHICLE_ACTION|exit|42')"), exits)
                run("for i=1,74 do tick({},.2) end;assert(not service.failed and resets==1 and draws==2)")
                self.assertEqual(run("return count('VEHICLE_ACTION|exit|42')"), exits)
                self.assertEqual(run("return count('VEHICLE_BOUND|42')"), confirmations)

    def test_second_clean_stop_during_first_scan_keeps_the_original_ride(self):
        for drawn in (False, True):
            fail_scan = """
                local fleet=modules.fleet
                modules.fleet=function(...)
                 modules.fleet=fleet
                 local f=fleet(...)
                 local refresh=f.refresh
                 f.refresh=function(now)
                  """ + ('refresh(now)' if drawn else '') + """
                  error('second clean stop')
                 end
                 return f
                end
            """
            for retry in ('', 'now=now+11', 'pc.AcknowledgedPawn=p', "service.wreck(pc,'42')"):
                with self.subTest(drawn=drawn, retry=retry):
                    run = self.run_ride(after=fail_scan, retry=retry)
                    run("for i=1,60 do tick({},.2) end;assert(not service.failed)")
                    self.assertEqual(run("return count('VEHICLE_BOUND|42')"), 1 if retry else 4)
                    self.assertEqual(run("return count('VEHICLE_ACTION|exit|42')"), 0)
                    self.assertEqual(run('return removed'), 1 + drawn)

    def test_failed_draw_after_possession_changes_never_sends_exit(self):
        run = self.run_ride(after='refuse=true;lost=true')
        run("assert(draws==1 and attempts==2 and count('VEHICLE_ACTION|exit|42')==0)")

    def test_restart_does_not_follow_another_ride(self):
        for change in ('pc.AcknowledgedPawn=p', 'ps.PawnPrivate=p', 'car.Controller=nil',
                       'ps.r_TeamId=1', 'ps.bOnlySpectator=true', 'ps.r_bDead=true',
                       'car.name="Character_43"', 'pc.remote=true', 'ended=true',
                       'pc.PlayerState=object()', 'possess(p)', 'row.role="assault_tank"',
                       'row.id=43', 'now=now+15', 'car.RootComponent=object()',
                       "service.wreck(pc,'42')", "service.stationReply(pc,'end|42|left')",
                       'tick({G=true})'):
            with self.subTest(change=change):
                run = self.run_ride(before=change)
                run("""
                    assert(attempts==1 and draws==1 and count('VEHICLE_BOUND|42')==1)
                    assert(count('VEHICLE_ACTION|exit|42')==exits)
                """)

    def test_delay_and_refresh_recheck_the_ride(self):
        for change in ("service.wreck(pc,'42')", "service.stationReply(pc,'end|42|exit')",
                       'pc.AcknowledgedPawn=p; refresh(); pc.AcknowledgedPawn=car',
                       'pc.PlayerState=object()', 'car.bReplicates=false',
                       'function car:GetLocalRole()return 1 end'):
            with self.subTest(change=change):
                run = self.run_ride(during=change)
                run("assert(attempts==1 and draws==1 and count('VEHICLE_ACTION|exit|42')==0)")

    def test_new_match_cannot_use_the_old_ride(self):
        run = self.run_ride(after='gs=setmetatable(object(),{__index=gs})')
        run("assert(attempts==1 and draws==1 and #actions==0)")

    def test_lost_row_logs_one_closed_exit_code(self):
        lua = self.runtime()
        lua.execute(FIXTURE + WEAPON_FIXTURE + """
            local driver=modules.driver
            modules.driver=function(...)
             local d=driver(...)
             local original=d.tick
             d.tick=function(...)
              local action,pawn=original(...)
              if action=='exit' then visible={} end
              return action,pawn
             end
             return d
            end
            service=modules.runtime(env)
            mount(42,'grav_cycle');tick();tick({G=true});tick()
            local n=0
            for _,line in ipairs(events) do
             if line=='VEHICLE_EXIT_NOT_SENT|no_seat' then n=n+1 end
             assert(not line:find('VEHICLE_ACTION|exit',1,true))
            end
            assert(n==1 and not service.failed,table.concat(events,','))
        """)
