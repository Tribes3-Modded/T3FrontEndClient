"""Optional SoundPack tests through the real vehicle runtime and local input."""
import unittest

from lupa.lua54 import LuaRuntime

from test_vehicle_client import FIXTURE, MODULES, RUNTIME


SOUND = r"""
local audio,att,find=object(),object(),StaticFindObject
function StaticFindObject(name)
 if name=='/Script/Engine.SoundBase' then return audio end
 if name=='/Script/Engine.SoundAttenuation' then return att end
 return find(name)
end
pc.PlayerCameraManager=object()
function pc.PlayerCameraManager:GetCameraLocation() return {X=dist or 0,Y=0,Z=0} end
function env.resolveSound(event)
 return {{asset='missing'},{asset='wrong'},{asset=event,pitch=.8,volume=.5}}
end
function env.load(path)
 if path=='missing' then error('no local wave') end
 local o=object()
 function o:IsA(cls) return cls==audio and path~='wrong' end
 o.name,o.event='SoundWave '..path,path
 return o
end
voices={}
local function play(wave,gain,pitch)
 local c=object()
 c.gain,c.pitch=gain,pitch
 function c:IsPlaying() return not self.stopped end
 function c:Stop() self.stopped=true end
 function c:SetVolumeMultiplier(volume) self.gain=volume end
 function c:SetPitchMultiplier(scale) self.pitch=scale end
 local list=voices[wave.event] or {}
 voices[wave.event]=list;list[#list+1]=c
 return c
end
function clock:SpawnSoundAttached(wave,root,name,pos,rot,relative,owner,gain,pitch,at,atten,conc,destroy)
 assert(name=='None' and rot.Yaw==0 and owner and destroy)
 local shot=wave.event:match('%.fire$') or wave.event=='AUD_WEP_Light_Spinfusor_Fire'
 if shot then assert(relative==1) else assert(pos.Z==0 and relative==0) end
 assert(not atten and not conc and at==0)
 local c=play(wave,gain,pitch)
 c.root,c.at,c.relative=root,pos,relative
 return c
end
function clock:SpawnSoundAtLocation(w,wave,pos,rot,gain,pitch,at,atten,conc,destroy)
 assert(w==world and pos.X==100 and rot.Pitch==0 and not atten and destroy)
 return play(wave,gain,pitch)
end
function clock:SpawnSound2D(w,wave,gain,pitch,at,conc,persist,destroy)
 assert(w==world and not persist and destroy and not conc)
 return play(wave,gain,pitch)
end
"""


RETAIL = r"""
env.resolveSound=nil
env.load=function() error("no asset loads expected") end
local original=StaticFindObject
lookups={}
function StaticFindObject(path)
 if path:find('/Game/Audio/SFX/',1,true)~=1 then return original(path) end
 local name=path:match('%.([%w_]+)$')
 assert(path:match('/([^/%.]+)%.')==name)
 lookups[name]=(lookups[name] or 0)+1
 if absent then return nil end
 local wave=object()
 wave.name='SoundWave '..path..(foreignWave and '2' or '')
 wave.event=name
 wave.Duration=duration or .5
 wave.bLooping=looping or false
 function wave:IsA(cls) return cls==audio end
 return wave
end
"""


class VehicleAudioTests(unittest.TestCase):
    def start(self, setup=''):
        lua = LuaRuntime()
        lua.globals().modules = lua.table()
        for name in MODULES:
            lua.globals().modules[name] = lua.execute((RUNTIME / f'vehicle_{name}.lua').read_text('utf-8'))
        lua.execute(FIXTURE + SOUND + setup)
        lua.execute('service=modules.runtime(env)')
        self.addCleanup(self.check_events, lua)
        return lua.execute

    def check_events(self, lua):
        failures = [line for line in lua.globals().events.values()
                    if line.startswith(('VEHICLE_UNAVAILABLE|', 'VEHICLE_AUDIO_UNAVAILABLE|'))]
        self.assertEqual(failures, [])

    def test_retail_only_station_wake_and_local_ride_without_resolver(self):
        self.start(RETAIL)("""
            tick();tick({F7=true})
            service.stationReply(pc,'scout_flier|deploy')
            service.stationReply(pc,'scout_flier|deploy')
            assert(#voices.VendingMachine_Interact==1)
            local car=vehicle(19,'scout_flier')
            service.spawned(pc,'19');tick()
            assert(#voices.BuffStation_Place==1 and not voices.PortalAbility_Activate_UI)
            possess(car);tick();tick({W=true})
            assert(car.input.X>0 and #voices.PortalAbility_Activate_UI==1)
            tick({},6);tick({Home=true});tick({},6)
            assert(#voices.PortalAbility_Activate_UI==1 and #voices.VendingMachine_Interact==1)
            possess(p);tick();tick()
            assert(#voices.VendingMachine_Interact==2 and voices.VendingMachine_Interact[2].pitch<1)
            service.stop()
            for _,list in pairs(voices) do for _,c in ipairs(list) do assert(c.stopped) end end
        """)

    def test_passenger_and_observer_seat_cues_follow_local_ownership(self):
        self.start(RETAIL)("""
            crewVehicle(3,'grav_cycle');tick()
            assert(not next(voices))
            ride(3);tick();tick()
            assert(#voices.PortalAbility_Activate_UI==1)
            env.player=false;tick();possess(p);tick()
            assert(not voices.VendingMachine_Interact)
            service.stop()
        """)

    def test_no_persistent_or_unmatched_retail_sound_and_no_retries_each_tick(self):
        for fault in ('absent=true', 'looping=true', 'foreignWave=true', 'duration=8', 'duration=0'):
            with self.subTest(fault=fault):
                self.start(RETAIL + fault)("""
                    local car=vehicle(2,'scout_flier');possess(car)
                    for i=1,12 do tick() end
                    tick({W=true})
                    assert(not next(voices) and lookups.PortalAbility_Activate_UI==1 and car.input.X>0)
                    service.stop()
                """)

    def test_configured_seat_sounds_take_priority_over_retail(self):
        setup = "local resolve,savedLoad=env.resolveSound,env.load;" + RETAIL
        self.start(setup + "env.resolveSound=resolve;env.load=savedLoad")("""
            possess(vehicle(3,'assault_tank'));tick();possess(p);tick()
            assert(#voices['ui.vehicle.enter']==1 and #voices['ui.vehicle.exit']==1 and not next(lookups))
            service.stop()
        """)

    def test_real_input_boost_edges_idle_fast_and_cleanup(self):
        self.start()("""
            local car=vehicle(19,'scout_flier')
            possess(car);tick()
            local prefix='vehicle.scout_flier.'
            local idle=voices[prefix..'engine'][1]
            assert(idle.root==car.RootComponent and idle.gain>0 and idle.pitch<.8)
            function car:GetVelocity() return {X=self.speed or 2500,Y=0,Z=0} end
            tick({W=true,LeftShift=true})
            local fast=voices[prefix..'engine.fast'][1]
            local boost=voices[prefix..'boost'][1]
            assert(idle.gain>0 and idle.gain<.175 and fast.gain>0 and not boost.stopped)
            car.speed=5200
            for i=1,12 do tick({W=true,LeftShift=true}) end
            assert(#voices[prefix..'boost']==1 and idle.stopped and not fast.stopped)
            pc.ignoreMove=true;tick({W=true,LeftShift=true})
            assert(boost.stopped and not fast.stopped)
            fast.stopped=true;tick()
            assert(#voices[prefix..'engine.fast']==2)
            service.stop()
            assert(voices[prefix..'engine.fast'][2].stopped and not voices[prefix..'explode'])
        """)

    def test_two_remote_hulls_replica_loss_and_late_fatal_notice(self):
        self.start("env.player=false;ps.bOnlySpectator=true")("""
            local cycle=vehicle(3,'grav_cycle')
            local tank=vehicle(4,'assault_tank')
            service.spawned(pc,'4');tick();service.spawned(pc,'4');tick()
            local a,b='vehicle.grav_cycle.','vehicle.assault_tank.'
            assert(#voices[b..'wake']==1 and not voices[a..'wake'])
            tick({W=true,LeftShift=true})
            assert(not voices[b..'boost'] and not voices[a..'boost'])
            local idle=voices[b..'engine'][1]
            assert(idle.root==tank.RootComponent)
            visible[4]=nil;tick()
            assert(idle.stopped and not voices[a..'engine'][1].stopped)
            service.wreck(object(),'4');service.wreck(pc,'04');service.wreck(pc,'4|other')
            assert(not voices[b..'explode'])
            service.wreck(pc,'4');service.wreck(pc,'4')
            assert(#voices[b..'explode']==1)
            visible[3]=nil;tick({},1.1);service.wreck(pc,'3')
            assert(not voices[a..'explode'])
            service.stop();assert(voices[b..'explode'][1].stopped)
        """)

    def test_wreck_before_replication_suppresses_spawn_and_engine_for_that_hull_only(self):
        self.start("env.player=false;ps.bOnlySpectator=true")("""
            service.spawned(pc,'15')
            service.wreck(pc,'15');service.wreck(pc,'16')
            service.spawned(pc,'16')
            vehicle(15,'grav_cycle');vehicle(16,'assault_tank');tick()
            assert(not next(voices))
            service.spawned(pc,'17')
            local nextCar=vehicle(17,'grav_cycle');tick()
            local engine=voices['vehicle.grav_cycle.engine']
            assert(#engine==1 and engine[1].root==nextCar.RootComponent)
            assert(#voices['vehicle.grav_cycle.wake']==1 and not voices['vehicle.assault_tank.engine'])
            visible[17]=nil;tick({},1.2)
            assert(engine[1].stopped and #engine==1)
            service.stop()
        """)

    def test_station_uses_local_receipt_and_cannot_play_for_a_foreign_request(self):
        self.start()("""
            tick();tick({F7=true})
            service.stationReply(object(),'scout_flier|deploy')
            service.stationReply(pc,'assault_tank|deploy')
            assert(not next(voices))
            service.stationReply(pc,'scout_flier|deploy')
            service.stationReply(pc,'scout_flier|deploy')
            service.stationReply(pc,'scout_flier|blocked')
            service.stationReply(pc,'scout_flier|blocked')
            assert(#voices['ui.vehicle.request']==1 and #voices['ui.vehicle.denied']==1)
            service.stop()
        """)

    def test_distance_and_early_destruction_silence_without_restarting_engine(self):
        self.start("dist=20000")("""
            vehicle(9,'grav_cycle');tick()
            assert(not next(voices))
            dist=5000;tick()
            local idle=voices['vehicle.grav_cycle.engine'][1]
            assert(idle.gain>0 and idle.gain<.175)
            service.wreck(pc,'9');tick({},2)
            assert(idle.stopped and #voices['vehicle.grav_cycle.engine']==1)
            assert(#voices['vehicle.grav_cycle.explode']==1)
            service.stop()
        """)

    def test_missing_sounds_do_not_block_driving(self):
        self.start("env.load=function()error('no sound asset')end")("""
            local car=vehicle(3,'scout_flier');possess(car);tick();tick({W=true})
            assert(not next(voices) and car.input.X>0 and delay==1)
            service.stop()
        """)
