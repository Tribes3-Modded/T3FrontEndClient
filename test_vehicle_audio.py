"""Optional SoundPack tests through the real vehicle runtime and local input."""
import unittest

from lupa.lua54 import LuaRuntime

from test_vehicle_client import FIXTURE, MODULES, RUNTIME


SOUND = r"""
local audio,att,find=object(),object(),StaticFindObject
actorClass,audioComponentClass=object(),object()
function StaticFindObject(name)
 if name=='/Script/Engine.SoundBase' then return audio end
 if name=='/Script/Engine.SoundAttenuation' then return att end
 if name=='/Script/Engine.Actor' then return actorClass end
 if name=='/Script/Engine.AudioComponent' then return audioComponentClass end
 return find(name)
end
-- The holder: our own local actor whose silent AudioComponents hold each chosen sound (UPROPERTY Sound).
holders={}
local spawnActor=world.SpawnActor
function world:SpawnActor(cls,...)
 if cls~=actorClass then return spawnActor(self,cls,...) end
 local a=object();a.parts={};holders[#holders+1]=a
 a.name='Actor /Game/Fixture.Fixture:PersistentLevel.Actor_'..#holders
 function a:AddComponentByClass(k,manual,tr,defer)
  assert(k==audioComponentClass and manual==true and defer==false and tr.Scale3D.X==1)
  local c=object();self.parts[#self.parts+1]=c
  c.name='AudioComponent '..self.name:match(' (.+)$')..'.AudioComponent_'..#self.parts
  function c:GetOwner() return a end
  function c:K2_DestroyComponent(o) assert(o==self and not self.dead);self.dead=true;rawset(self,'Sound',nil) end
  -- Every property write is logged in order, so a test can see what came first.
  local fields,writes={},{}
  c.writes=writes
  return setmetatable(c,{__index=fields,__newindex=function(_,k,v) writes[#writes+1]=k;fields[k]=v end})
 end
 function a:K2_DestroyActor() assert(not self.dead);self.dead=true end
 return a
end
pc.PlayerCameraManager=object()
function pc.PlayerCameraManager:GetCameraLocation() return {X=dist or 0,Y=0,Z=0} end
function env.resolveSound(event)
 return {{asset='missing'},{asset='wrong'},{asset=event,pitch=.8,volume=.5}}
end
loaded={}
function env.load(path)
 if path=='missing' then error('no local wave') end
 local o=object();loaded[#loaded+1]=o
 function o:IsA(cls) return cls==audio and path~='wrong' end
 o.name,o.event='SoundWave '..path,path
 return o
end
voices={}
local voiceCount=0
local function play(wave,gain,pitch)
 assert(type(wave)=='table' and not wave.dead and wave.collected==nil,'a collected sound reached the engine')
 local c=object()
 voiceCount=voiceCount+1
 c.wave=wave
 c.name='AudioComponent /Engine/Transient.AudioComponent_'..voiceCount
 c.gain,c.pitch=gain,pitch
 function c:IsPlaying() return not self.stopped end
 function c:Stop() self.stopped=true end
 function c:SetVolumeMultiplier(volume) self.gain=volume end
 function c:SetPitchMultiplier(scale) self.pitch=scale end
 local list=voices[wave.event] or {}
 voices[wave.event]=list;list[#list+1]=c
 return c
end
-- The engine's collector: a loaded sound that no UPROPERTY holds (a live holder's Sound, or a voice still playing)
-- is freed, and its slot comes back as another object that IsValid() still accepts.
function collect()
 local kept={}
 for _,a in ipairs(holders) do
  if not a.dead then for _,c in ipairs(a.parts) do if c.Sound and not c.dead then kept[c.Sound]=true end end end
 end
 for _,list in pairs(voices) do for _,c in ipairs(list) do if not c.stopped then kept[c.wave]=true end end end
 for _,o in ipairs(loaded) do
  if not kept[o] and not o.collected then
   o.collected=true;o.name='SoundWave /Game/Reused.Reused'
   function o:IsA() return false end
  end
 end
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
    def start(self, setup='', audio=None):
        lua = LuaRuntime()
        lua.globals().modules = lua.table()
        for name in MODULES:
            source = audio if name == 'audio' and audio is not None else (RUNTIME / f'vehicle_{name}.lua').read_text('utf-8')
            lua.globals().modules[name] = lua.execute(source)
        lua.execute(FIXTURE + SOUND + setup)
        lua.execute('service=modules.runtime(env)')
        self.addCleanup(self.check_events, lua)
        self.last = lua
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
            tick({},6);tick({G=true});tick({},6)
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


class WeaponAudioTests(unittest.TestCase):
    """The effect caller supplies only host-accepted shots and checked model weapon rows."""
    start = VehicleAudioTests.start
    check_events = VehicleAudioTests.check_events

    SETUP = """
        pilot={id=19,role='fixture'}
        craft=object()
        craft.name='Actor Pilot'
        craft.RootComponent=object()
        view={shotSource=function(id) if id==19 then return pilot,craft end end,eachReplica=function() end}
        w={refire_s=.1,sounds={fire='Fire',tail='Tail',impact='Hit',flight='Flight',flyby='By',reload='Reload'}}
        local load,spawn,attach=env.load,clock.SpawnSoundAtLocation,clock.SpawnSoundAttached
        local loops={Fire=true,Flight=true}
        function env.load(path)
         local o=load(path)
         o.bLooping=loops[path] or false
         return o
        end
        function env.resolveSound(event,variation,source)
         if source then
          assert(event:match('^vehicle%.fixture%.'))
          return {{asset=source}}
         end
        end
        function clock:SpawnSoundAtLocation(world,wave,pos,...)
         local c=spawn(self,world,wave,{X=100},...)
         c.at=pos
         function c:K2_SetWorldLocation(at) self.at=at end
         return c
        end
        function clock:SpawnSoundAttached(wave,root,name,at,rot,relative,...)
         assert(relative==1 and root==craft.RootComponent)
         local c=attach(self,wave,root,name,{X=0,Y=0,Z=0},rot,0,...)
         c.at=at
         return c
        end
        function point(x) return {X=x,Y=0,Z=0} end
        function fire(t) serviceFx.shot(pilot,point(10),1,w,t,t) end
        function fly(key,x,t) serviceFx.flight(pilot,point(x),1,w,key,t) end
        function finish(key) serviceFx.endFlight(pilot,nil,1,w,key) end
        serviceFx=modules.audio(env,view)
    """

    def test_fire_renewal_timeout_and_source_replacement(self):
        # FIX(vehicle-weapon-audio) guard
        self.start(self.SETUP)("""
            fire(0);fire(.1);fire(.2)
            local c=voices.Fire[1]
            assert(#voices.Fire==1 and not c.stopped and c.at.X==10)
            serviceFx.tick(.39,nil,{})
            assert(not c.stopped and not voices.Tail)
            serviceFx.tick(.41,nil,{});serviceFx.tick(.5,nil,{})
            assert(c.stopped and #voices.Tail==1)
            fire(.6)
            assert(#voices.Fire==2)
            craft.name='Actor Replacement'
            serviceFx.tick(.61,nil,{})
            assert(voices.Fire[2].stopped and #voices.Tail==1)
            serviceFx.close()
            assert(voices.Tail[1].stopped)
        """)

    def test_flight_follows_each_shot_and_stops_on_cancel_rewind_and_close(self):
        # FIX(vehicle-weapon-audio) guard
        self.start(self.SETUP)("""
            fly('a',-100,0);fly('b',300,0)
            local a,b=voices.Flight[1],voices.Flight[2]
            fly('a',200,.05);fly('b',400,.05);fly('a',400,.1)
            assert(#voices.Flight==2 and a.at.X==400 and b.at.X==400)
            assert(#voices.By==1 and voices.By[1].at.X==0)
            finish('b');finish('b')
            assert(b.stopped and not a.stopped)
            serviceFx.tick(.1,nil,{});serviceFx.tick(.05,nil,{})
            assert(a.stopped and voices.By[1].stopped)
            fly('a',500,.15);serviceFx.close();fly('b',100,.2)
            assert(#voices.Flight==3 and voices.Flight[3].stopped)
        """)

    def test_flight_budget_and_reentrant_stop(self):
        # FIX(vehicle-weapon-audio) guard
        self.start(self.SETUP)("""
            for n=1,32 do fly(n,10,0) end
            assert(#voices.Flight==16)
            finish(8);fly(20,20,.1)
            assert(#voices.Flight==17 and voices.Flight[8].stopped)
            serviceFx.tick(2,nil,{})
            for _,v in ipairs(voices.Flight) do assert(v.stopped) end
            local spawn=clock.SpawnSoundAtLocation
            function clock:SpawnSoundAtLocation(...)
             local c=spawn(self,...)
             serviceFx.close()
             return c
            end
            fly(33,10,2.1)
            assert(#voices.Flight==18 and voices.Flight[18].stopped)
        """)

    def test_one_shot_cues_and_reused_voices(self):
        # FIX(vehicle-weapon-audio) guard
        self.start(self.SETUP)("""
            w.sounds.fire='Single'
            fire(0);fire(.1)
            assert(#voices.Single==2)
            serviceFx.impact(pilot,point(900),1,w)
            serviceFx.reload(pilot,point(17),1,w)
            assert(#voices.Hit==1 and voices.Hit[1].at.X==900)
            assert(#voices.Reload==1 and voices.Reload[1].at.X==17)
            w.sounds.impact='Flight';w.sounds.explosion='Blast'
            serviceFx.impact(pilot,point(1000),1,w)
            assert(voices.Blast[1].at.X==1000 and not voices.Flight)
            fly('a',100,0)
            local original=voices.Flight[1]
            original.name='AudioComponent Foreign'
            fly('a',300,.1);finish('a');serviceFx.close()
            assert(original.at.X==100 and not original.stopped)
        """)

    def test_source_loop_resolution_keeps_map_binding_first(self):
        # FIX(vehicle-weapon-audio) guard
        import client_entry
        lua = LuaRuntime()
        text = client_entry._MAP_WEATHER_LUA
        resolve = lua.execute(text[text.index('local function pack_candidates'):text.index('-- TA map music')]
                              + 'return pack_candidates')
        name = 'Cue.Weapon.Flight'
        event = 'vehicle.fixture.flight'
        path = '/Game/Community/SoundPacks/TA/ENV/SW_Flight'
        graph = dict(kind='looping', children=[dict(kind='wave', asset=path)])
        pack = dict(events={name: client_entry.pack_event_sound(graph)}, bindings={})
        override = dict(events={}, bindings={event: dict(asset='Map')})
        layers = lua.execute('return ' + client_entry.pack_lua([[override, pack], [pack]]))
        self.assertEqual([x.asset for x in resolve(layers, event, None, name).values()], ['Map', path+'.SW_Flight'])
        self.assertIsNone(resolve(layers, 'vehicle.fixture.fire', None, 'Missing'))
        self.assertIsNone(resolve(layers, 'liquid.water.exit', None, name))


class VehicleSoundHeldTests(unittest.TestCase):
    """FIX(vehicle-sound-held) T3BackEndServer#1248: a sound kept between rides can't reach the engine after a collection."""
    LOOP = """
        local car=vehicle(3,'grav_cycle');possess(car);tick()
        local first=voices['vehicle.grav_cycle.engine'][1]
        assert(first and not first.stopped)
        possess(p);tick()
        dist=20000;tick({},1.1)
        assert(first.stopped,'the loop did not stop out of hearing')
        collect()
        dist=0;possess(car);tick({},1.1);tick()
        local list=voices['vehicle.grav_cycle.engine']
        assert(#list==2 and not list[2].stopped and not list[2].wave.collected,'no fresh engine loop after the exit')
        service.stop()
    """
    ONESHOT = """
        local car=vehicle(3,'grav_cycle');possess(car);tick()
        local enter=voices['ui.vehicle.enter'][1]
        assert(enter)
        enter.stopped=true;enter.dead=true  -- a one-shot ends and destroys itself
        possess(p);tick();dist=20000;tick({},1.1)
        for _,list in pairs(voices) do for _,c in ipairs(list) do c.stopped=true;c.dead=true end end
        collect()
        dist=0;possess(car);tick()
        local list=voices['ui.vehicle.enter']
        assert(#list==2 and not list[2].wave.collected,'no fresh enter cue on the second ride')
        service.stop()
    """
    LOG = """
        local car=vehicle(3,'grav_cycle');possess(car);tick();tick()
        possess(p);tick();possess(car);tick();tick()
        local said={}
        for _,line in ipairs(events) do
         if line:find('VEHICLE_SOUND|',1,true)==1 then said[line]=(said[line] or 0)+1 end
        end
        assert(said['VEHICLE_SOUND|ui.vehicle.enter|pack']==2,'the enter cue is not named once per ride')
        assert(said['VEHICLE_SOUND|vehicle.grav_cycle.engine|pack']==1,'the engine loop is not named before it starts')
        service.stop()
    """

    def test_guard_an_engine_loop_after_an_exit_is_never_a_collected_sound(self):
        self.start()(self.LOOP)

    def test_guard_a_one_shot_on_the_next_ride_is_never_a_collected_sound(self):
        self.start()(self.ONESHOT)

    def test_guard_each_sound_is_named_before_it_starts(self):
        self.start()(self.LOG)

    UNDO = (
        # the identity check: a kept object is used whenever IsValid() accepts it
        ("  if type(k)=='table' and valid(k.o) and named(k.o)==k.name then return k.o end",
         "  if type(k)=='table' and valid(k.o) then return k.o end"),
        # the engine reference: the holder keeps the sound in a plain field, not its Sound UPROPERTY
        ("  c.Sound=sound\n", "  c.Kept=sound\n"),
        ("  assert(same(c.Sound,sound) and", "  assert(same(c.Kept,sound) and"),
        ("  if not (sound and same(c.Sound,sound))", "  if not (sound and same(c.Kept,sound))"),
    )

    QUIET = """
        local car=vehicle(3,'grav_cycle');possess(car);tick();tick()
        -- Live holder components, and how many different sounds they hold (a renamed one counts as itself).
        local function parts()
         local n,sounds,distinct=0,{},0
         for _,a in ipairs(holders) do for _,c in ipairs(a.parts) do
          if not c.dead then
           n=n+1
           assert(c.writes[1]=='bAutoActivate' and c.bAutoActivate==false,'a holder may auto-activate')
           local key=c.Sound and c.Sound.name:gsub('_moved$','') or c
           if not sounds[key] then sounds[key]=true;distinct=distinct+1 end
          end
         end end
         return n,distinct
        end
        assert(parts()>0)
        -- Each held sound is renamed (a held() miss): every one is held again, by its own component.
        for _,a in ipairs(holders) do for _,c in ipairs(a.parts) do if c.Sound then c.Sound.name=c.Sound.name..'_moved' end end end
        possess(p);tick();possess(car);tick();tick()
        local n,distinct=parts()
        assert(n==distinct,'a re-hold added a holder component: '..n..' for '..distinct..' sounds')
        service.stop()
    """

    def test_guard_a_holder_is_quiet_and_reused_on_a_re_hold(self):
        """FIX(vehicle-sound-holder-quiet) T3FrontEndClient#896."""
        self.start()(self.QUIET)

    def test_undo_proof_the_quiet_holder_guard_fails_without_each_part(self):
        from lupa.lua54 import LuaError
        source = (RUNTIME / 'vehicle_audio.lua').read_text('utf8')
        for fixed, undone, reason in (
                ("  local c=held(old)\n", "  local c=nil\n", 'a re-hold added a holder component'),
                ("   c.bAutoActivate=false\n   assert(c.bAutoActivate==false,'sound_holder_quiet')\n", "",
                 'a holder may auto-activate')):
            with self.subTest(reason=reason):
                self.assertEqual(source.count(fixed), 1)
                with self.assertRaisesRegex(LuaError, reason):
                    self.start(audio=source.replace(fixed, undone))(self.QUIET)

    def test_undo_proof_the_held_sound_guards_fail_without_the_fix(self):
        from lupa.lua54 import LuaError
        source = (RUNTIME / 'vehicle_audio.lua').read_text('utf-8')
        for old, new in self.UNDO:
            self.assertEqual(source.count(old), 1, old)
            source = source.replace(old, new)
        for script in (self.LOOP, self.ONESHOT):
            with self.subTest(script=script.split('\n')[1].strip()):
                with self.assertRaises(LuaError):
                    self.start('', source)(script)
                self.assertTrue(any('a collected sound reached the engine' in line for line in self.lua_events()),
                                'the guard failed for another reason')
                self._cleanups.clear()

    def test_undo_proof_the_log_guard_fails_without_its_line(self):
        from lupa.lua54 import LuaError
        source = (RUNTIME / 'vehicle_audio.lua').read_text('utf-8')
        line = "   env.report('VEHICLE_SOUND|'..s.event..'|'..tostring(s.from))\n"
        self.assertEqual(source.count(line), 1)
        with self.assertRaisesRegex(LuaError, 'not named'):
            self.start('', source.replace(line, ''))(self.LOG)

    start = VehicleAudioTests.start
    check_events = VehicleAudioTests.check_events

    def lua_events(self):
        return list(self.last.globals().events.values())
