"""Exercise local wreck audio through the replicated vehicle and observer paths."""
import unittest
from unittest.mock import patch

import test_vehicle_client as client
from test_vehicle_audio import SOUND
from test_vehicle_blast import EFFECT
from test_vehicle_debris import SETUP


# The audio fixture's pawn is at X=100. The displayed replica and observer
# pose in the debris and blast fixtures are at X=5100 and X=1200.
PACK = SOUND.replace('pos.X==100', '(pos.X==100 or pos.X==5100 or pos.X==1200)')


MEDIA = r"""
local find,add=StaticFindObject,owner.AddComponentByClass
local playerPath='/Script/MediaAssets.MediaPlayer'
local componentPath='/Script/MediaAssets.MediaSoundComponent'
local settingsPath='/Script/WmfMediaFactory.Default__WmfMediaSettings'
local playerClass,componentClass=object(),object()
settings=object()
playerClass.name,componentClass.name='Class '..playerPath,'Class '..componentPath
settings.name,settings.NativeAudioOut='WmfMediaSettings '..settingsPath,false
local shot='/Game/Audio/SFX/Weapons/Guns/LightSpinfusor/Waves/AUD_WEP_Light_Spinfusor_Fire.AUD_WEP_Light_Spinfusor_Fire'
local wave=object()
wave.name,wave.SoundClassObject,wave.Duration,wave.bLooping='SoundWave '..shot,object(),.5,false
function wave:IsA(k)return k==audio end
media,files,plays={},{},0
function StaticFindObject(path)
 if path==shot then return wave end
 if path==playerPath then if not missing then return playerClass end;return end
 if path==componentPath then return componentClass end
 if path==settingsPath then return settings end
 return find(path)
end
function owner:AddComponentByClass(kind,manual,tr,defer)
 if kind~=componentClass then return add(self,kind,manual,tr,defer) end
 assert(manual and defer and self.bReplicates==false)
 local c=object()
 media[#media+1]=c
 c.name='MediaSoundComponent /Engine/Transient.BlastSound'..#media
 c.bReplicates=false
 c.AttenuationOverrides={AttenuationShapeExtents={}}
 function c:GetOwner()return self.foreign or owner end
 function c:SetMediaPlayer(p)self.bound=p end
 function c:SetAbsolute(x,y,z)self.absolute=x and y and z end
 function c:K2_SetWorldTransform(t,sweep,_,teleport)
  assert(not sweep and teleport)
  self.pos=t.Translation
 end
 function c:Activate(reset)self.activated=reset and self.finished and self.absolute end
 function c:SetVolumeMultiplier(level)self.gain=level end
 function c:IsPlaying()return self.activated and not inactive end
 function c:Deactivate()self.stops=(self.stops or 0)+1 end
 function c:K2_DestroyComponent(a)
  self.destroys=(self.destroys or 0)+1
  assert(self:GetOwner()==a and a==owner)
  self.dead=true
 end
 return c
end
function owner:FinishAddComponent(c,manual,tr)
 c.finished=manual and c.bAutoActivate==false and c.Channels==0 and tr.Scale3D.X==1
end
function StaticConstructObject(kind,c)
 assert(kind==playerClass)
 local p=object()
 c.player=p
 p.name='MediaPlayer /Engine/Transient.Player'..#media
 function p:GetOuter()return c end
 function p:SetDesiredPlayerName(name)self.backend=name end
 function p:SetLooping(value)self.loop=value;return true end
 function p:OpenFile(file)
  files[#files+1]=file
  self.file=file
  self.manual=self.PlayOnOpen==false and self.loop==false
  return not rejected
 end
 function p:HasError()return failed or false end
 function p:IsReady()return not waiting end
 function p:GetNumTracks(k)assert(k==0);return noTrack and 0 or 1 end
 function p:GetSelectedTrack(k)assert(k==0);return unselected and -1 or 0 end
 function p:Play()
  self.attempts=(self.attempts or 0)+1
  if denied then return false end
  plays=plays+1
  return true
 end
 function p:Close()self.closes=(self.closes or 0)+1 end
 return p
end
function packCount()
 local n=0
 for key,list in pairs(voices) do
  assert(key:match('^vehicle%.'),key)
  if key:match('%.explode$') then n=n+#list end
 end
 return n
end
function spatial(c,id,x,y,z)
 local p,a=c.player,c.AttenuationOverrides
 assert(c.activated and c.MediaPlayer==p and c.bound==p and p.manual)
 assert(c.SoundClass==wave.SoundClassObject and p.backend=='WmfMedia')
 assert(c.pos.X==x and c.pos.Y==y and c.pos.Z==z and math.abs(c.gain-.9)<.001)
 assert(c.bAllowSpatialization and c.bOverrideAttenuation and a.bSpatialize and a.bAttenuate)
 assert(a.AttenuationShapeExtents.X==1500 and a.FalloffDistance==12500)
 assert(p.file=='fixture/vehicle_blast_'..(1+id%3)..'.wav' and p.attempts==1)
end
function released(c)
 assert(c.dead and c.destroys==1 and c.stops==1 and c.player.closes==1)
end
function checkAudio()
 healthy()
 for _,line in ipairs(events) do assert(not line:find('VEHICLE_AUDIO_UNAVAILABLE|',1,true),line) end
 for _,file in ipairs(files) do assert(file:match('^fixture/vehicle_blast_[123]%.wav$'),file) end
end
"""


class VehicleBlastAudioTests(unittest.TestCase):
    def boot(self, extra=''):
        case = client.VehicleClientTests()
        self.addCleanup(case.doCleanups)
        run = case.start("version='local';role='grav_cycle'\n" + SETUP + PACK + EFFECT + MEDIA + extra)
        self.addCleanup(lambda: self.assertEqual(case.actions(), []))
        self.addCleanup(run, 'checkAudio()')
        run('tick()')
        return run

    def test_replica_and_observer_positions_for_players_and_spectators(self):
        for player in (True, False):
            with self.subTest(player=player):
                run = self.boot('env.player=true;ps.bOnlySpectator=false' if player else '')
                run("""
                    local engine=voices['vehicle.grav_cycle.engine.fast'][1]
                    observe(37);observe(44)
                    assert(#files==0)
                    confirm(37);confirm(44);vanish();tick(nil,.12)
                    observe(44);confirm(44);confirm(37);tick(nil,.12)
                    assert(engine.stopped and #bursts==2 and #files==2)
                    assert(plays==2 and packCount()==0,'expected one spatial report per wreck')
                    spatial(media[1],37,5100,-4210,60)
                    spatial(media[2],44,1200,-140,700)
                    service.stop();service.stop()
                    released(media[1]);released(media[2])
                """)

    def test_undo_proof_spatial_guard_fails_when_play_is_removed(self):
        name = 'vehicle_audio.lua'
        source = (client.RUNTIME / name).read_text('utf-8')
        self.assertEqual(source.count('p:Play()'), 1)
        result = unittest.TestResult()
        with patch.dict(client.RUNTIME_SOURCE_OVERRIDE, {name: source.replace('p:Play()', 'false')}):
            VehicleBlastAudioTests('test_replica_and_observer_positions_for_players_and_spectators').run(result)
        self.assertEqual(len(result.errors), 2, result.errors)
        for _, error in result.errors:
            self.assertIn('expected one spatial report per wreck', error)

    def test_missing_or_rejected_audio_falls_back_to_one_pack_cue(self):
        for mode in ('missing=true', 'settings.NativeAudioOut=true', 'rejected=true', 'denied=true'):
            with self.subTest(mode=mode):
                self.boot(mode)("""
                    death();vanish();tick(nil,.12);death();tick(nil,.5)
                    assert(plays==0 and packCount()==1 and #bursts==1)
                    if missing or settings.NativeAudioOut then assert(#files==0) end
                    service.stop()
                    for _,c in ipairs(media) do released(c) end
                """)

    def test_open_error_and_timeout_do_not_race_the_pack_cue(self):
        for failure in ('failed=true;tick(nil,.12)', 'tick(nil,.36)'):
            with self.subTest(failure=failure):
                run = self.boot('waiting=true')
                run("""
                    death();vanish();tick(nil,.15);death()
                    assert(#files==1 and plays==0 and packCount()==0)
                """)
                run(failure)
                run("""
                    assert(packCount()==1)
                    waiting=false;failed=false;tick();death();tick()
                    assert(plays==0 and packCount()==1)
                    released(media[1])
                """)

    def test_wait_for_both_an_audio_track_and_an_active_synth(self):
        for mode in ('inactive=true', 'noTrack=true', 'unselected=true'):
            for recover in (True, False):
                with self.subTest(mode=mode, recover=recover):
                    run = self.boot(mode)
                    run('death();tick(nil,.08);assert(plays==0 and packCount()==0)')
                    if recover:
                        run('inactive=false;noTrack=false;unselected=false;tick(nil,.05);assert(plays==1 and packCount()==0)')
                    else:
                        run('tick(nil,.4);assert(plays==0 and packCount()==1);released(media[1])')

    def test_accepted_play_never_retries_and_expires_before_the_smoke(self):
        self.boot('waiting=true')("""
            death();vanish();tick(nil,.12);assert(plays==0 and packCount()==0)
            waiting=false;tick(nil,.12);assert(plays==1)
            failed=true;tick();death();tick(nil,3.1)
            assert(plays==1 and packCount()==0 and bursts[1].shown)
            released(media[1])
        """)

    def test_cap_and_replay_past_the_recent_wreck_window_without_a_pack(self):
        self.boot('env.resolveSound=nil')("""
            for id=100,169 do
             observe(id);confirm(id);tick(nil,.032)
             local n=0
             for _,c in ipairs(media) do if not c.dead then n=n+1 end end
             assert(n==math.min(4,id-99))
            end
            assert(plays==70 and packCount()==0)
            local opened=#files
            tick(nil,3.2)
            for _,c in ipairs(media) do released(c) end
            observe(100);confirm(100);tick()
            assert(#files==opened)
        """)

    def test_foreign_controller_missing_position_and_out_of_range_are_silent(self):
        self.boot()("""
            service.wreck(object(),'37');service.wreck(pc,'037')
            confirm(96);tick()
            eye.X=20000;death();vanish();tick()
            assert(#files==0 and packCount()==0)
        """)

    def test_stop_while_loading_cannot_start_a_late_sound(self):
        for stop in ('service.stop();service.stop()', 'ended=true;tick()', 'now=0;tick(nil,.01)'):
            with self.subTest(stop=stop):
                run = self.boot('waiting=true')
                run('death();tick(nil,.12);' + stop)
                run('released(media[1]);assert(plays==0 and packCount()==0)')

    def test_never_stop_a_foreign_or_recycled_component(self):
        for change in ("c.foreign=object()", "c.name='Texture2D /Engine/Transient.Reused'", "c.bReplicates=true"):
            with self.subTest(change=change):
                run = self.boot()
                run("death();tick(nil,.12);assert(plays==1);c=media[1];" + change)
                run("tick(nil,4);service.stop();assert(not c.stops and not c.destroys)")

    def test_recycled_media_player_is_never_closed(self):
        self.boot()("""
            death();tick(nil,.12);assert(plays==1)
            local c=media[1]
            c.player.name='Texture2D /Engine/Transient.Reused'
            tick(nil,4);service.stop()
            assert(c.dead and c.stops==1 and not c.player.closes)
        """)


if __name__ == '__main__':
    unittest.main()
