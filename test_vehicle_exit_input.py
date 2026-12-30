"""#859. Use the real vehicle tick with a small model of UE 5.3's player input stack."""
from pathlib import Path
from types import SimpleNamespace
import unittest

from client_entry import render_vehicle_key
import test_vehicle_client as client


# UPlayerInput::PostInitProperties copies default mappings. A consuming unmodified action
# consumes this key's events before the pawn/controller components. IsInputKeyDown remains raw.
INPUT = """
local find=StaticFindObject
local widgets=FindAllOf('UI_Game_Overlays_C')
other,overlay=widgets[1],widgets[2]
settings=object()
function StaticFindObject(path)
 if path=='/Script/Engine.InputSettings:RemoveActionMapping' then return not absent and settings end
 if path=='/Script/Engine.Default__InputSettings' then return settings end
 return find(path)
end
function name(s) return {ToString=function()return s end} end
original={ActionName=name('ThrowFlag'), Key={KeyName=name(selected)}}
defaults={original,GetArrayNum=function(t)return #t end}
settings.ActionMappings=defaults
function settings:AddActionMapping(m,rebuild)
 assert(rebuild==false);defaults[#defaults+1]=m
 if addFault then error('late') end
end
function settings:RemoveActionMapping(m,rebuild)
 assert(rebuild==false and defaults[#defaults]==m)
 if dropFault then dropFault=false;error('retry') end
 defaults[#defaults]=nil
end
local standalone=true
function sys:IsStandalone()return standalone end
function clock:GetNumLocalPlayerControllers(controller) assert(controller==pc);return players or 1 end
function travel()
 standalone=false
 pc.PlayerInput=object()
 copied=defaults[2]
end
function FindAllOf(cls)
 if cls=='ValPlayerController' then return {pc} end
 return noHud and {} or widgets
end
overlay.bStopAction=false
listeners={Other=true}
function overlay:IsListeningForInputAction(n)return listeners[n]~=nil end
function overlay:ListenForInputAction(n,event,consume,callback)
 assert(consume==true and callback==nil)
 listeners[n]=listeners[n] or {}
 listeners[n][event]=true
 if noDelegate and event==1 then error('unsupported') end
end
function overlay:StopListeningForInputAction(n,event)
 if listeners[n] then
  listeners[n][event]=nil
  if not next(listeners[n]) then listeners[n]=nil end
 end
end
function other:ListenForInputAction() foreignWrite=true end
function ExecuteInGameThreadAfterFrames(n,f)assert(n==1);pending=f;return 1 end
function blocked(key)
 return copied and copied.Key.KeyName==key and listeners[copied.ActionName]~=nil or false
end
function event(key,down)
 local swallowed=blocked(key) and listeners[copied.ActionName][down and 0 or 1]
 tick({[key]=down})
 assert(not foreignWrite and listeners.Other)
 return swallowed
end
"""

ROOT = Path(__file__).parent
SOURCE = (ROOT/'lua/client.lua').read_text('utf-8')


class VehicleExitInputTest(unittest.TestCase):
    start = client.VehicleClientTests.start
    assert_healthy = client.VehicleClientTests.assert_healthy

    def setup_player(self, key='G', before='', init=True):
        args = SimpleNamespace(headless=False, spectate=False, vehicle_key=key)
        script = render_vehicle_key(SOURCE, args)
        # The new guard should exercise the same vehicle tick without the added travel setup too.
        setup = script.partition('-- BEGIN vehicle exit input\n')[2].partition('-- END vehicle exit input')[0]
        run = self.start(client.WEAPON_FIXTURE + f"\nselected='{key}';env.vehicle_key=selected\n" + INPUT + """
            local SPECTATOR_ROLE='player'
            local mapDefinitions={map={asset_pack_gameplay={vehicles={}}}}
            local valid,scope=env.valid,env.scope
        """ + before + '\n' + setup + """
            input=vehicleExit
            if input then input.prepare(pc) end
            local vehicleEnv={""" + next((line for line in script.splitlines() if 'vehicle_exit=vehicleExit,' in line), '') + """}
            env.vehicle_exit=vehicleEnv.vehicle_exit;standalone=false
        """)
        if init:
            run("travel();if input then input.arrival() end;assert(#defaults==1 and defaults[1]==original)")
        return run

    def test_driver_and_passenger_consume_only_exit_through_infantry_release(self):
        for key in ('G', 'E', 'ThumbMouseButton'):
            for seat in ('false', 'true'):
                with self.subTest(key=key, passenger=seat):
                    run = self.setup_player(key)
                    run("assert(not event(selected,true));tick();mount(13,'assault_tank'," + seat + ")")
                    run("""
                        assert(not event('J',true)) -- second binding of the same retail action
                        assert(not event('W',true))
                        assert(event(selected,true),'seat press reached gameplay')
                        assert(actions[#actions]=='VEHICLE_ACTION|exit|13')
                        assert(event(selected,true))
                        possess(p);assert(event(selected,true),'held across possession')
                        pc.bShowMouseCursor=true
                        assert(event(selected,false),'release outside focus')
                        pc.bShowMouseCursor=false
                        assert(not event(selected,true),'next on-foot press')
                    """)

    def test_reacquire_after_hud_load_and_clean_stop_during_hold(self):
        run = self.setup_player('H')
        run("""
            noHud=true;mount(13,'grav_cycle');assert(not blocked(selected))
            noHud=false;tick();assert(event(selected,true))
            service.stop();assert(blocked(selected))
            pending();assert(blocked(selected))
            keys={};pending();assert(not blocked(selected))
        """)

    def test_failure_and_ineligible_travel_leave_defaults_and_other_inputs_intact(self):
        for case in ("SPECTATOR_ROLE='spectator'", 'mapDefinitions={}', 'players=2',
                     'pc.remote=true', 'addFault=true', 'absent=true',
                     "defaults[1].ActionName=name('T3StarterSeat_G')"):
            with self.subTest(case=case):
                run = self.setup_player(before=case)
                run("assert(not copied and listeners.Other)")
        run = self.setup_player(init=False)
        run("assert(#defaults==2);input.stop();assert(#defaults==1 and defaults[1]==original)")
        run = self.setup_player(init=False)
        run("dropFault=true;travel();input.arrival();input.arrival();assert(#defaults==1)")

    def test_unavailable_delegate_rolls_back_only_our_action(self):
        run = self.setup_player(before='noDelegate=true')
        run("""
            mount(13,'grav_cycle');tick();assert(not blocked(selected) and listeners.Other)
            tick({G=true});assert(actions[#actions]=='VEHICLE_ACTION|exit|13')
            assert(table.concat(events,';'):find('VEHICLE_EXIT_INPUT_UNAVAILABLE',1,true))
        """)

    def test_travel_and_cancel_remove_the_temporary_default(self):
        import test_retail_match_callbacks as retail

        args = SimpleNamespace(headless=False, spectate=False, vehicle_key='E')
        source = render_vehicle_key(SOURCE, args)
        prepare = source.split('-- BEGIN vehicle exit input\n')[1].split('-- END vehicle exit input')[0]
        setup = """
            valid,scope=env.valid,env.scope
            SPECTATOR_ROLE,selected='player','E'
            mapDefinitions={map={asset_pack_gameplay={vehicles={}}}}
            function noop()end
            function loaded() return clock end
            function clock:OpenLevel() assert(#defaults==2);travel() end
        """
        run = self.start()
        run(setup + INPUT)
        direct = source[source.index('local function client_tick(sys)'):source.index('    local gs=state();if not gs or gs:HasAuthority() then return suspend_match_services() end')]
        run(prepare + """
            observe_launchers,observe_movement_limits,observe_lift_zones,update_match_music,signature,apply_saved_sound_settings=noop,noop,noop,noop,noop,noop
            lightning_client={observe=noop}
            DESTINATION='fixture'
            local name=FName
            function FName(v)if v~=DESTINATION then return name(v) end;return {ToString=function()return v end} end
            gm=object();gm.authority=true;gm.name='/Game/Maps/Active/Drydock/Arena_Drydock_P.Arena_Drydock_P:GM'
            function gm:GetClass()return self end
            MODE=gm.name
            function same_object(a,b)return a==b end
            local find=FindAllOf
            function FindAllOf(cls)if cls=='TopGameMode_Topaz' then return {gm} end;return find(cls) end
        """ + direct + """
            end
            client_tick(sys)
            assert(copied and copied.Key.KeyName=='E')
            client_tick(sys);assert(#defaults==1)
        """)
        run = self.start()
        run(setup + INPUT)
        self.lua.globals().runtime = 'local externalTravel=true\n' + prepare
        run(retail.bridge('fixture') + r"""
            reports={}
            menu=object();menu.RemoveFromParent=noop
            restore_display,menu_graphics,match_display,select_page=noop,noop,noop,noop
            widgets={SetInputMode_GameOnly=noop};pages={}
            gameplay=clock
            local id=string.rep('a',32)
            function loadfile(_,_,sandbox)return assert(load(runtime,'fixture','t',sandbox)) end
            function read(name)
             if name=='match-request.txt' then return id..'|127.0.0.1:12345|0\n' end
             if name=='match-cancel.txt' then return id..'\n' end
            end
            function open_menu() assert(#defaults==1);returned=true end
            poll(true,pc)
            assert(copied and copied.Key.KeyName=='E')
            poll(false,pc);assert(returned)
            poll(true,pc);assert(#defaults==1)
        """)

    def test_held_boarding_key_and_other_world_do_not_claim_input(self):
        run = self.setup_player()
        run("""
            possess(vehicle(13,'grav_cycle'));tick({G=true})
            assert(not blocked('G'))
            tick();assert(blocked('G'))
            overlay.world=object();tick();assert(not blocked('G'))
            overlay.world=world;tick();tick();assert(blocked('G'))
            input.stop();assert(not blocked('G'))
        """)

    def test_remove_failed_event_only_before_next_ride_and_on_shutdown(self):
        for event in (0, 1):
            for close in (False, True):
                with self.subTest(event=event, close=close):
                    run = self.setup_player('E')
                    run(f"bad={event}")
                    run("""
                        calls={[0]=0,[1]=0}
                        local stop=overlay.StopListeningForInputAction
                        function overlay:StopListeningForInputAction(n,e)
                         assert(n==copied.ActionName)
                         calls[e]=calls[e]+1
                         if e==bad and calls[e]==1 then error('transient') end
                         stop(self,n,e)
                        end
                        mount(13,'assault_tank');assert(event(selected,true))
                        possess(p)
                    """)
                    if close:
                        run("service.stop();keys={};pending()")
                    else:
                        run("for i=1,20 do tick() end")
                    run("""
                        assert(not blocked(selected) and listeners.Other)
                        assert(calls[bad]==2 and calls[1-bad]==1)
                    """)
                    if not close:
                        run("""
                            assert(not event(selected,true));assert(not event(selected,false))
                            mount(14,'grav_cycle');tick();assert(event(selected,true))
                            keys={};service.stop();assert(not blocked(selected))
                        """)

    def test_stopped_runtime_hands_held_press_to_same_local_player(self):
        for passenger in ('false', 'true'):
            for dismount in ('possess(p)', ''):
                with self.subTest(passenger=passenger, dismount=dismount):
                    run = self.setup_player('H')
                    run(f"mount(13,'assault_tank',{passenger});assert(event(selected,true));service.stop()")
                    run(dismount + """
                        tick({[selected]=true});pending();assert(blocked(selected))
                        local previous=pending
                        service=modules.runtime(env);assert(blocked(selected))
                        previous();assert(blocked(selected))
                        possess(p);assert(event(selected,false))
                        assert(not event(selected,true));assert(listeners.Other)
                    """)

    def test_persistent_remove_failure_is_bounded_and_retried_at_close(self):
        run = self.setup_player()
        run("""
            local stop=overlay.StopListeningForInputAction
            local count=0
            function overlay:StopListeningForInputAction(n,e)
             if e==0 then count=count+1;if not recovered then error('busy') end end
             stop(self,n,e)
            end
            mount(13,'grav_cycle');possess(p)
            for i=1,20 do tick() end
            assert(count==3 and blocked(selected) and listeners.Other)
            recovered=true;service.stop()
            assert(count==4 and not blocked(selected) and listeners.Other)
        """)
