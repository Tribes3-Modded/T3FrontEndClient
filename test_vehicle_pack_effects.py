"""Optional installed pack effects through the real pad animation and shot players."""
import unittest

import asset_packs
import client_entry
import test_vehicle_anim as anim
import test_vehicle_shot as shot


ROOT = '/Game/Community/AssetPacks/TA/BASE'


def layer():
    return dict(mesh=ROOT + '/Effects/SM_X.SM_X', material=ROOT + '/Effects/M_X.M_X')


class VehicleEffectsTest(unittest.TestCase):
    run_lua = anim.VehicleAnimationTests.run_lua
    scene = shot.ShotVisualTests.scene

    def test_notify_only_for_installed_layer_paths_and_finite_clip_time(self):
        # FIX(vehicle-pack-notifies) guard
        row = dict(duration_s=3.15, units_per_metre=52, one_shot=True, start_parameter='Effect start',
                   layers=[layer()] * 12)
        note = dict(kind='AnimNotify_PlayParticleEffect', time=1.5, effect='P', socket='FX_Spawner', attach=True)
        seq = dict(name='Deploy', asset='A', length=2, rate=1)
        model = dict(effects={'P': row}, animation=dict(sequences=[dict(seq, notifies=[note])]))
        document = dict(asset_root=ROOT, roles=dict(vehicle_pad=dict(model=model)))
        spec = dict(animation=dict(sequences=[seq]))
        asset_packs._pad_notifies(spec, document)
        self.assertEqual(seq.pop('effects'), [dict(time=1.5, effect=row, socket='FX_Spawner', attach=True)])
        for fault in (dict(time=2.1), dict(attach=1), dict(socket='../path'), dict(effect='wrong')):
            model['animation']['sequences'][0]['notifies'] = [dict(note, **fault)]
            asset_packs._pad_notifies(spec, document)
            self.assertNotIn('effects', seq)
        for fault in (dict(one_shot=False), dict(duration_s=0), dict(units_per_metre=float('nan')),
                      dict(layers=[dict(layer(), mesh=ROOT + '/Effects/SM_X.SM_Y')]),
                      dict(layers=[dict(layer(), material=ROOT.replace('BASE', 'VEH') + '/Effects/M_X.M_X')]),
                      dict(layers=[layer()] * 33)):
            self.assertIsNone(asset_packs.notify_effect(dict(row, **fault), ROOT))

    SETUP = """
        env.world=object('World')
        function padActor:GetWorld() return env.world end
        env.rows.vehicles.scenery.vehicle_pad.scale=4
        pad.spins={}
        row={duration_s=3.15,units_per_metre=50,start_parameter='Effect start',
             layers={{mesh='SM',material='M'},{mesh='SM',material='M'}}}
        note={time=1.5,attach=true,socket='FX_Spawner',effect=row}
        pad.sequences[2].effects={note}
        assets.SM=object('StaticMesh SM')
        assets.M=object('Material M')
        assets['/Script/Engine.StaticMeshComponent']=object('Class /Script/Engine.StaticMeshComponent')
        fx={}
        function padActor:AddComponentByClass(class,manual,t,defer)
         assert(class==assets['/Script/Engine.StaticMeshComponent'] and manual and not defer)
         assert(t.Scale3D.X==1 and t.Rotation.W==1 and t.Rotation.Z==0)
         local c=object('Layer')
         function c:GetOwner() return padActor end
         function c:SetVisibility(v,propagate) assert(not propagate);self.visible=v end
         function c:SetMobility(m) assert(m==2) end
         function c:SetCastShadow(v) assert(not v) end
         function c:SetGenerateOverlapEvents(v) assert(not v) end
         function c:SetCollisionEnabled(v) assert(v==0) end
         function c:SetStaticMesh(m) assert(m==assets.SM);return true end
         function c:K2_SetWorldLocation(v) self.pos=v.X end
         function c:K2_DestroyComponent(a) assert(a==padActor);self.dead=true end
         function c:CreateDynamicMaterialInstance(i,m,n)
          assert(i==0 and m==assets.M and n=='None')
          if fail and #fx==2 then return nil end
          self.mid=object('MID')
          function self.mid:SetScalarParameterValue(name,v) self[name]=v end
          function self.mid:SetVectorParameterValue(name,v) self[name]=v end
          return self.mid
         end
         fx[#fx+1]=c
         return c
        end
        x=42
        function padMesh:DoesSocketExist(n) return n=='FX_Spawner' end
        local old=padMesh.GetSocketTransform
        function padMesh:GetSocketTransform(n,space)
         if space~=0 then return old(self,n,space) end
         assert(n=='FX_Spawner')
         return {Translation={X=x,Y=0,Z=0},Rotation={X=0,Y=0,Z=.6,W=.8}}
        end
    """

    def test_pad_notify_material_clock_follow_and_expiry(self):
        # FIX(vehicle-pack-notifies) guard
        self.run_lua("""
            ready();service.pad('pad1',1,false,now)
            step(1.49);assert(#fx==0)
            step(.02);assert(#fx==2 and fx[1].visible and fx[1].pos==42)
            local m=fx[1].mid
            assert(m['Effect start']==now and m['Effect scale']==2)
            assert(m['Effect rotation'].B==.6 and m['Effect rotation w']==.8)
            x=53;step(.02);assert(fx[1].pos==53 and #fx==2)
            step(3.15);assert(fx[1].dead and fx[2].dead)
            note.attach=false;service.pad('pad1',2,false,now);step(1.51)
            x=60;step(.05);assert(fx[3].pos==53)
            service.close();assert(fx[3].dead and fx[4].dead)
        """, self.SETUP)

    def test_pad_resume_does_not_replay_a_past_notify(self):
        # FIX(vehicle-pack-notifies) guard
        for at in (1.5, 1.6):
            with self.subTest(at=at):
                self.run_lua("""
                    ready();now=.55;service.pad('pad1',1,false,now)
                    step(resumeAt);assert(#fx==2)
                    service.pad('pad1',2,false,now)
                    step(1.51);assert(#fx==2,'replayed the earlier cue')
                """, self.SETUP + f"pad.triggers[1].resume=true;resumeAt={at}")

    def test_pad_resume_uses_the_remaining_time_to_a_future_notify(self):
        # FIX(vehicle-pack-notifies) guard
        self.run_lua("""
            ready();service.pad('pad1',1,false,now)
            step(.01);assert(#fx==2,'first play lost a zero-time cue')
            step(1.59);service.pad('pad1',2,false,now)
            step(.29);assert(#fx==2,'early cue or repeated zero-time cue')
            step(.02);assert(#fx==4,'future cue missed its original time')
            step(2);assert(#fx==4)
        """, self.SETUP + """
            pad.triggers[1].resume=true
            note.time=0
            pad.sequences[2].effects[2]={time=1.9,attach=false,socket='FX_Spawner',effect=row}
        """)

    def test_pad_notify_cancel_and_partial_failure(self):
        self.run_lua("""
            ready();service.pad('pad1',1,false,now)
            step(.2);service.pad('pad1',1,true,now);step(2);assert(#fx==0)
            fail=true;service.pad('pad1',2,false,now);step(1.51)
            assert(#fx==2 and fx[1].dead and fx[2].dead and seen('EFFECT_UNAVAILABLE'))
            service.pad('pad1',3,false,now);step(1.51)
            assert(#fx==4 and fx[3].visible)
        """, self.SETUP)

    def test_verified_one_shot_cues_only(self):
        # FIX(vehicle-weapon-cues) guard
        asset = '/Game/Community/SoundPacks/TA/ENV/AUD_VEH_Shrike/SW_X'
        wave = dict(kind='wave', asset=asset)
        def bindings(graph, **changes):
            document = dict(waves=[dict(object_path='AUD_VEH_Shrike.X', asset=asset)],
                            events=[dict(id=name, graph=graph) for name in client_entry.TA_SHOT_CUES.values()])
            document.update(changes)
            out = {}
            client_entry.apply_ta_vehicle_sounds(out, document)
            return out
        self.assertEqual(len(bindings(wave)), 7)
        self.assertEqual(bindings(wave, waves=[]), {})
        self.assertEqual(bindings(dict(kind='looping', children=[wave])), {})
        self.assertNotIn('vehicle.scout_flier.fire', bindings(wave, bindings={'vehicle.scout_flier.fire': {}}))

    def test_impact_once_at_hit_and_never_on_withdrawal(self):
        # FIX(vehicle-weapon-cues) guard
        self.scene("""
            local event='vehicle.scout_flier.impact'
            receipt('L|6|1|0|1|100|0|0|0|0|0|0|0')
            receipt();receipt();assert(not voices[event]);tick({},.12)
            assert(voices[event] and #voices[event]==1 and hitX==2100)
            receipt();tick({},.12);assert(#voices[event]==1)
            receipt('L|6|2|0|1|100|0|0|0|0|0|0|0')
            receipt('X|6|2');receipt('6|2|100|0|0|2100|0|0');tick({},.12)
            assert(#voices[event]==1)
        """, audio="""
            local load=env.load
            function env.load(path) local o=load(path);o.bLooping=false;return o end
            local at=clock.SpawnSoundAtLocation
            function clock:SpawnSoundAtLocation(w,wave,pos,...)
             hitX=pos.X
             return at(self,w,wave,{X=100},...)
            end
        """)
