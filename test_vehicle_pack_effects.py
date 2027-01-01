"""Optional installed pack effects through the real pad animation and shot players."""
import json
import math
from pathlib import Path
import types
import unittest

import asset_packs
import client_entry
import test_vehicle_anim as anim
import test_vehicle_shot as shot


ROOT = '/Game/Community/AssetPacks/TA/BASE'
DATA = Path(__file__).resolve().parent / 'testdata/asset_packs'
# The published TA-BASE 2026.12.29.004 pad: its cue, its socket row and its effect, verbatim (T3BackEndServer#1255).
REAL_PAD = json.loads((DATA / 'ta-base-2026.12.29.004-vehicle-pad.json').read_text(encoding='utf-8'))
REAL_FILES = {row['path'] for row in json.loads(
    (DATA / 'ta-base-2026.12.29.004-manifest.json').read_text(encoding='utf-8'))['files']}
IDENTITY = dict(name='FX_Spawner', bone='Root', location=[0.0, 0.0, 0.0], rotation=[0.0, 0.0, 0.0, 1.0])


def lua(value):
    """A Lua table constructor for JSON-shaped data."""
    if isinstance(value, dict):
        return '{' + ','.join(f'[{lua(k)}]={lua(v)}' for k, v in value.items()) + '}'
    if isinstance(value, list):
        return '{' + ','.join(lua(v) for v in value) + '}'
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, str):
        return json.dumps(value)
    return repr(float(value))


def real_deploy_cues(packs=asset_packs, socket=None):
    """The Deploy clip's projected cues from the real pad slice; ``socket`` replaces the pack's socket row."""
    model = json.loads(json.dumps(REAL_PAD['model']))
    if socket is not None:
        model['sockets'] = [dict(model['sockets'][0], **socket)]
    spec = dict(animation=dict(sequences=[{k: s[k] for k in ('name', 'asset', 'length', 'rate')}
                                          for s in model['animation']['sequences']]))
    packs._pad_notifies(spec, dict(asset_root=REAL_PAD['asset_root'], roles=dict(vehicle_pad=dict(model=model))))
    return next(s for s in spec['animation']['sequences'] if s['name'] == 'Deploy').get('effects', [])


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
        socket = dict(name='FX_Spawner', bone='Root', location=[0.0, 0.0, 0.0], rotation=[0.0, 0.0, 0.0])
        model = dict(effects={'P': row}, animation=dict(sequences=[dict(seq, notifies=[note])]), sockets=[socket])
        document = dict(asset_root=ROOT, roles=dict(vehicle_pad=dict(model=model)))
        spec = dict(animation=dict(sequences=[seq]))
        asset_packs._pad_notifies(spec, document)
        self.assertEqual(seq.pop('effects'), [dict(time=1.5, effect=row, socket=IDENTITY, attach=True)])
        for fault in (dict(time=2.1), dict(attach=1), dict(socket='../path'), dict(effect='wrong')):
            model['animation']['sequences'][0]['notifies'] = [dict(note, **fault)]
            asset_packs._pad_notifies(spec, document)
            self.assertNotIn('effects', seq)
        model['animation']['sequences'][0]['notifies'] = [note]
        # FIX(vehicle-pad-socket-data) guard: a cue whose socket the pack does not list, or lists badly, is left out.
        for sockets in ([], [dict(socket, name='Other')], [socket, socket], [dict(socket, bone='../x')],
                        [dict(socket, location=[0.0, float('nan'), 0.0])], [dict(socket, rotation=[0.0, 400.0, 0.0])]):
            model['sockets'] = sockets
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
        note={time=1.5,attach=true,socket={name='FX_Spawner',bone='Root',location={0,0,0},rotation={0,0,0,1}},effect=row}
        pad.sequences[2].effects={note}
        assets.SM=object('StaticMesh SM')
        assets.M=object('Material M')
        assets['/Script/Engine.StaticMeshComponent']=object('Class /Script/Engine.StaticMeshComponent')
        fx,held={},{}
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
         -- effect-assets-held (#1158): only a played layer is placed in the world, so only it is counted in fx; a
         -- holder takes a material slot instead.
         function c:SetMaterial(i,m) assert(i==0);self.holds=m;held[#held+1]=c end
         function c:K2_SetWorldLocation(v) self.pos=v.X;if not self.counted then self.counted=true;fx[#fx+1]=self end end
         function c:K2_DestroyComponent(a) assert(a==padActor);self.dead=true end
         function c:CreateDynamicMaterialInstance(i,m,n)
          assert(i==0 and m==assets.M and n=='None')
          if fail and #fx==2 then return nil end
          self.mid=object('MID')
          function self.mid:SetScalarParameterValue(name,v) self[name]=v end
          function self.mid:SetVectorParameterValue(name,v) self[name]=v end
          return self.mid
         end
         return c
        end
        x=42
        -- As the cooked mesh: no sockets, only bones (T3BackEndServer#1255).
        function padMesh:GetBoneIndex(n) return n=='Root' and 0 or -1 end
        local old=padMesh.GetSocketTransform
        function padMesh:GetSocketTransform(n,space)
         if space~=0 then return old(self,n,space) end
         assert(n=='Root')
         return {Translation={X=x,Y=0,Z=0},Rotation={X=0,Y=0,Z=.6,W=.8}}
        end
    """

    def test_first_order_during_binding_keeps_both_clocks(self):
        # FIX(vehicle-opening-ready) #1157
        for ticks in range(4):
            with self.subTest(ticks=ticks):
                self.run_lua("""
                    env.sceneryMeshes.st1,env.sceneryMeshes.pad1=stationMesh,padMesh
                    for i=1,ticks do step(.125) end
                    local at=now
                    service.pad('pad1',1,false,at)
                    for i=ticks+1,3 do step(.125) end
                    assert(padMesh.plays[2]=='A_STN_VehicleSpawner_Deploy' and padMesh.time==now-at)
                    assert(stationMesh.plays[2]=='A_STN_Vehicle_Collapse' and stationMesh.time==now-at)
                    service.pad('pad1',1,false,now)
                    step(at+1.49-now);assert(#fx==0)
                    step(.02);assert(#fx==2)
                    step(.5);assert(#fx==2 and #padMesh.plays==2 and #stationMesh.plays==2)
                    step(at+15-now);assert(padMesh.plays[3]=='A_STN_VehicleSpawner_Collapse')
                """, self.SETUP + f"ticks={ticks}")

    def test_opening_waits_for_each_model_and_ignores_older_orders(self):
        self.run_lua("""
            service.pad('pad1',1,false,now)
            env.sceneryMeshes.st1=stationMesh
            step();step();step()
            assert(#stationMesh.plays==2 and #padMesh.plays==0)
            local at=now
            service.pad('pad1',2,false,at)
            step(.25)
            service.pad('pad1',1,true,now);service.board('pad1',1,now)
            env.sceneryMeshes.pad1=padMesh
            step(.125);step(.125);step(.125)
            assert(#padMesh.plays==2 and math.abs(padMesh.time-(now-at))<1e-6)
            step(at+1.49-now);assert(#fx==0)
            step(.02);step(.5);assert(#fx==2 and #stationMesh.plays==3)
        """, self.SETUP)

    def test_late_opening_skips_past_cues_and_expired_clips(self):
        for age in (1.625, 2, 15):
            with self.subTest(age=age):
                self.run_lua("""
                    service.pad('pad1',1,false,now)
                    env.sceneryMeshes.st1,env.sceneryMeshes.pad1=stationMesh,padMesh
                    step(.125);step(.125);step(age-.25)
                    assert(#stationMesh.plays==1)
                    if age<2 then
                     assert(#padMesh.plays==2 and padMesh.time==age)
                     step(.125);assert(#fx==0)
                     step(.125);assert(#fx==2)
                    else
                     step(16);assert(#padMesh.plays==1 and #fx==0)
                    end
                """, self.SETUP + """
                    pad.sequences[2].effects={note,{time=1.875,socket=note.socket,effect=row}}
                """ + f"age={age}")

    def test_opening_retains_trigger_delay(self):
        for delay in (.125, .5):
            with self.subTest(delay=delay):
                self.run_lua("""
                    service.pad('pad1',1,false,now)
                    env.sceneryMeshes.pad1=padMesh
                    step(.125);step(.125);step(.125)
                    if now<delay then assert(#padMesh.plays==1);step(delay-now+.125) end
                    assert(#padMesh.plays==2 and padMesh.time==now-delay)
                    step(delay+1.49-now);assert(#fx==0)
                    step(.02);assert(#fx==2)
                """, self.SETUP + f"delay={delay};pad.triggers[1].delay=delay")

    def test_pending_opening_cannot_survive_end_or_changed_model(self):
        for action, station_plays in (("service.pad('pad1',1,true,now)", 1), ("service.board('pad1',1,now)", 1),
                                      ("service.close()", 1), ("now=-1", 1),
                                      ("env.sceneryMeshes.pad1=mesh(padActor)", 2),
                                      ("function padMesh:GetOwner() return enemyPad end", 2)):
            with self.subTest(action=action):
                self.run_lua("""
                    env.sceneryMeshes.st1,env.sceneryMeshes.pad1=stationMesh,padMesh
                    step();service.pad('pad1',1,false,now);step()
                    endOrder()
                    step();step();step(1.6)
                    assert(#padMesh.plays==1 and #fx==0)
                    assert(#stationMesh.plays==expected)
                """, self.SETUP + f"function endOrder() {action} end;expected={station_plays}")

    def test_superseded_order_during_ready_callback(self):
        self.run_lua("""
            service.pad('pad1',1,false,now)
            ready()
            assert(#stationMesh.plays==2 and #padMesh.plays==2 and padMesh.time==0)
            step(1.4);assert(#fx==0)
            step(.2);assert(#fx==2)
        """, self.SETUP + """
            local report=env.report
            function env.report(event)
             report(event)
             if event:find('ANIM_READY|id=st1',1,true) then service.pad('pad1',2,false,now) end
            end
        """)

    def test_legacy_order_keeps_its_unnumbered_opening(self):
        self.run_lua("""
            service.pad('pad1',nil,false,now)
            ready()
            assert(#stationMesh.plays==2 and #padMesh.plays==2 and padMesh.time==now)
            service.pad('pad1',nil,false,now)
            assert(#stationMesh.plays==3 and #padMesh.plays==3 and padMesh.time==0)
            step(1.4);assert(#fx==0)
            step(.2);assert(#fx==2)
        """, self.SETUP)

    def test_opening_expires_at_the_existing_order_limit(self):
        self.run_lua("""
            service.pad('pad1',1,false,now)
            step(15);ready();step(1.5);step(2)
            assert(#stationMesh.plays==1 and #padMesh.plays==1 and #fx==0)
            service.pad('pad1',2,false,now)
            step(16);assert(#padMesh.plays==3)
        """, self.SETUP + """
            pad.triggers[1].delay=16
        """)

    def test_first_order_starts_the_spin_after_pose_verification(self):
        self.run_lua("""
            service.pad('pad1',1,false,now);ready()
            step();step();assert(padActor.added[1].set.Rotation.Z~=0)
        """)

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
            pad.sequences[2].effects[2]={time=1.9,attach=false,socket=note.socket,effect=row}
        """)

    def test_cancel_stops_all_live_pad_cues_and_no_more_start(self):
        self.run_lua("""
            ready();service.pad('pad1',1,false,now);step(1.61)
            assert(#fx==4 and fx[1].visible and fx[4].visible)
            service.pad('pad1',1,true,now)
            for _,c in ipairs(fx) do assert(c.dead) end
            step(.4);assert(#fx==4)
        """, self.SETUP + """
            pad.sequences[2].effects[2]={time=1.6,attach=false,socket=note.socket,effect=row}
            pad.sequences[2].effects[3]={time=1.9,attach=true,socket=note.socket,effect=row}
        """)

    def test_successful_fold_and_stale_cancel_preserve_other_pad_effects(self):
        self.run_lua("""
            ready();service.pad('pad1',1,false,now);step(1.51)
            service.board('pad1',1,now);step(.05)
            assert(#fx==2 and not fx[1].dead and not fx[2].dead)
            service.pad('pad1',2,false,now);step(1.51)
            service.pad('pad1',1,true,now)
            assert(#fx==4 and not fx[1].dead and not fx[3].dead)
            service.pad('pad1',2,true,now)
            assert(fx[3].dead and fx[4].dead and not fx[1].dead and not fx[2].dead)
            step(1.6);assert(fx[1].dead and fx[2].dead)
        """, self.SETUP)

    def test_cancelled_delayed_pad_clip_still_plays_without_its_effect(self):
        self.run_lua("""
            ready();service.pad('pad1',1,false,now);step(.2)
            service.pad('pad1',1,true,now);step(2)
            assert(padMesh.plays[#padMesh.plays]:find('Deploy'))
            step(1.51);assert(#fx==0)
        """, self.SETUP + """
            pad.triggers={{event='request',play='Deploy',delay=2},{event='boarded',play='Collapse'}}
        """)

    def test_cancel_during_layer_creation_retires_the_inflight_effect(self):
        self.run_lua("""
            ready()
            local add=padActor.AddComponentByClass
            function padActor:AddComponentByClass(...)
                local component=add(self,...)
                self.AddComponentByClass=add
                service.pad('pad1',1,true,now)
                return component
            end
            service.pad('pad1',1,false,now);step(1.51);step(.4)
            assert(#fx==2 and fx[1].dead and fx[2].dead)
            service.pad('pad1',2,false,now);step(1.51)
            assert(#fx==4 and fx[3].visible)
        """, self.SETUP + """
            pad.sequences[2].effects[2]={time=1.8,attach=false,socket=note.socket,effect=row}
        """)

    def test_auto_fold_keeps_order_cancellable_until_actual_boarding(self):
        for when in ("before", "during", "boarded"):
            with self.subTest(when=when):
                self.run_lua("""
                    ready();service.pad('pad1',1,false,now);step(15.1)
                    if when=='before' then service.pad('pad1',1,true,now) end
                    step(.9);step(1.51)
                    if when=='before' then assert(#fx==0);return end
                    assert(#fx==2 and fx[1].visible)
                    if when=='boarded' then service.board('pad1',1,now) end
                    service.pad('pad1',1,true,now)
                    for _,c in ipairs(fx) do assert((not c.dead)==(when=='boarded')) end
                """, self.SETUP + """
                    pad.triggers={{event='request',play='Deploy',delay=16},{event='boarded',play='Collapse'}}
                """ + f"when='{when}'")

    def test_pad_notify_cancel_and_partial_failure(self):
        self.run_lua("""
            ready();service.pad('pad1',1,false,now)
            step(.2);service.pad('pad1',1,true,now);step(2);assert(#fx==0)
            fail=true;service.pad('pad1',2,false,now);step(1.51)
            assert(#fx==2 and fx[1].dead and fx[2].dead and seen('EFFECT_UNAVAILABLE'))
            service.pad('pad1',3,false,now);step(1.51)
            assert(#fx==4 and fx[3].visible)
        """, self.SETUP)

    # The real pad: the cooked mesh has bones and no sockets, and the pad spins, so the cue reads the poseable copy.
    REAL_SETUP = """
        env.world=object('World')
        function padActor:GetWorld() return env.world end
        env.rows.vehicles.scenery.vehicle_pad.scale=4
        assets['/Script/Engine.StaticMeshComponent']=object('Class /Script/Engine.StaticMeshComponent')
        for _,cue in ipairs(cues) do
         for _,l in ipairs(cue.effect.layers) do
          assets[l.mesh]=object('StaticMesh '..l.mesh);assets[l.material]=object('Material '..l.material)
         end
        end
        pad.sequences[2].effects=cues
        fx,held={},{}
        bones={Root=0}
        bone={Translation={X=1000,Y=0,Z=0},Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=4,Y=4,Z=4}}
        local add=padActor.AddComponentByClass
        function padActor:AddComponentByClass(class,manual,t,defer)
         if class~=assets['/Script/Engine.StaticMeshComponent'] then
          local p=add(self,class,manual,t,defer)
          function p:GetBoneIndex(n) return self.parent:GetBoneIndex(n) end
          return p
         end
         local c=object('Layer')
         function c:GetOwner() return padActor end
         function c:SetVisibility(v) self.visible=v end
         function c:SetMobility() end
         function c:SetCastShadow() end
         function c:SetGenerateOverlapEvents() end
         function c:SetCollisionEnabled() end
         function c:SetStaticMesh(m) self.mesh=m;return true end
         -- effect-assets-held (#1158): only a played layer is placed in the world, so only it is counted in fx; a
         -- holder takes a material slot instead.
         function c:SetMaterial(i,m) assert(i==0);self.holds=m;held[#held+1]=c end
         function c:K2_SetWorldLocation(v) self.pos=v;if not self.counted then self.counted=true;fx[#fx+1]=self end end
         function c:K2_DestroyComponent() self.dead=true end
         function c:CreateDynamicMaterialInstance(i,m)
          self.mid=object('MID');self.mid.material=m
          function self.mid:SetScalarParameterValue(name,v) self[name]=v end
          function self.mid:SetVectorParameterValue(name,v) self[name]=v end
          return self.mid
         end
         return c
        end
        function padMesh:GetBoneIndex(n) return bones[n] or -1 end
        local old=padMesh.GetSocketTransform
        function padMesh:GetSocketTransform(n,space)
         if space~=0 then return old(self,n,space) end
         assert(n=='Root');return bone
        end
    """
    REAL_PLAY = """
        ready();assert(padActor.added[1],'the pad has no spin copy')
        service.pad('pad1',1,false,now)
        step(1.49);early=#fx
        step(.02);played=#fx
        local f=fx[1]
        if f then
         at={f.pos.X,f.pos.Y,f.pos.Z}
         local m=f.mid
         turn={m['Effect rotation'].R,m['Effect rotation'].G,m['Effect rotation'].B,m['Effect rotation w']}
         scale=m['Effect scale'];started=m['Effect start']==now
         visible=f.visible
        end
        unavailable=table.concat(events,'\\n'):match('EFFECT_UNAVAILABLE[^\\n]*')
    """

    def play_real(self, cues, setup='', module=None):
        """Globals after the real cues play on the real pad's shape; ``module`` replaces vehicle_anim's source."""
        run = anim.LuaRuntime(unpack_returned_tuples=True)
        run.execute(anim.FIXTURE)
        run.execute('cues=' + lua(cues))
        run.execute(self.REAL_SETUP + setup)
        source = anim.MODULE.read_text(encoding='utf-8') if module is None else module
        run.globals().service = run.execute(source)(run.globals().env)
        run.execute(self.REAL_PLAY)
        return run.globals()

    def check_real_projection(self, packs):
        cues = real_deploy_cues(packs)
        self.assertEqual(len(cues), 1, 'the published Deploy cue was not projected')
        cue = cues[0]
        self.assertEqual((cue['time'], cue['attach'], cue['socket']), (1.5, True, IDENTITY))
        return cue

    def check_real_play(self, module=None):
        g = self.play_real(real_deploy_cues(), module=module)
        self.assertEqual(g.unavailable, None)
        self.assertEqual((g.early, g.played), (0, 12))
        self.assertEqual([g.at[i] for i in (1, 2, 3)], [1000, 0, 0])
        self.assertEqual([g.turn[i] for i in (1, 2, 3, 4)], [0, 0, 0, 1])
        self.assertTrue(g.started and g.visible)
        self.assertAlmostEqual(g.scale, 4 * 52.083333333333336 / 100)

    def test_real_pack_cue_carries_its_socket_row_and_installed_layers(self):
        # FIX(vehicle-pad-socket-data) guard on the published TA-BASE 2026.12.29.004 pad (T3BackEndServer#1255).
        self.assertEqual((REAL_PAD['pack'], REAL_PAD['version']), ('TA-BASE', '2026.12.29.004'))
        cue = self.check_real_projection(asset_packs)
        row = cue['effect']
        self.assertEqual((row['start_parameter'], row['duration_s'], len(row['layers'])), ('Effect start', 3.15, 12))
        def cooked(path):
            folder, name = path.split('.')[0], path.split('.')[1]
            self.assertTrue(folder.endswith('/' + name), path)
            return 'content/' + folder[len('/Game/'):] + '.uasset'
        for layer in row['layers']:
            self.assertIn(cooked(layer['mesh']), REAL_FILES)
            self.assertIn(cooked(layer['material']), REAL_FILES)
        self.assertIn('content' + REAL_PAD['model']['mesh'][len('/Game'):] + '.uasset', REAL_FILES)

    def test_real_pack_cue_plays_from_its_bone_on_a_mesh_without_sockets(self):
        # FIX(vehicle-pad-socket-data) guard: no DoesSocketExist on the fake, as no socket in the cooked mesh.
        self.check_real_play()

    def test_socket_offset_and_turn_follow_the_bone(self):
        # FIX(vehicle-pad-socket-data) guard: offset 10 along X turned 90 degrees, on a bone turned 90 at scale 2.
        cues = real_deploy_cues(socket=dict(location=[10.0, 0.0, 0.0], rotation=[0.0, 90.0, 0.0]))
        h = math.sqrt(.5)
        g = self.play_real(cues, f"bone.Rotation={{X=0,Y=0,Z={h!r},W={h!r}}};bone.Scale3D={{X=2,Y=2,Z=2}}")
        self.assertEqual(g.played, 12)
        for have, want in zip([g.at[i] for i in (1, 2, 3)], (1000, 20, 0)):
            self.assertAlmostEqual(have, want, places=6)
        for have, want in zip([g.turn[i] for i in (1, 2, 3, 4)], (0, 0, 1, 0)):
            self.assertAlmostEqual(abs(have), want, places=6)

    def test_a_missing_bone_is_named(self):
        # FIX(vehicle-pad-socket-data) guard: a bone the mesh lacks is named in the report, not a bare effect_socket.
        g = self.play_real(real_deploy_cues(), 'bones={}')
        self.assertEqual(g.played, 0)
        self.assertIn('effect_bone=Root', g.unavailable)

    def test_guards_fail_without_the_socket_row_fix(self):
        # Undo proof for vehicle-pad-socket-data: each half put back as it was makes its guard fail.
        source = Path(asset_packs.__file__).read_text(encoding='utf-8')
        undone = source.replace('place = _note_socket(model, socket)', 'place = socket')
        self.assertNotEqual(undone, source)
        old = types.ModuleType('asset_packs_undone')
        old.__file__ = asset_packs.__file__
        exec(compile(undone, asset_packs.__file__, 'exec'), old.__dict__)
        with self.assertRaises(AssertionError):
            self.check_real_projection(old)
        module = anim.MODULE.read_text(encoding='utf-8')
        undone = module.replace(""" local bone=FName(row.bone)
 if c:GetBoneIndex(bone)<0 then return nil,'bone='..row.bone end""", """ local bone=FName(row.name)
 if not c:DoesSocketExist(bone) then return nil,'socket' end""")
        self.assertNotEqual(undone, module)
        with self.assertRaises(AssertionError):
            self.check_real_play(undone)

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
