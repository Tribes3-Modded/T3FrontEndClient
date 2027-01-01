"""#1136. Inventory use_enter particle cues on synthetic pack models and a simulated client world."""
import hashlib
import json
import unittest
from unittest.mock import patch

import asset_packs
import test_asset_packs as packs
import test_inventory_visit as visit


def station():
    model = visit.model('Blue')
    root = visit.ROOT
    animation = model['animation']
    animation['bones'] = ['Base', 'Arm']
    animation['sequences'][0].update(
        asset=root + '/Anim_Open', source='Station.Open',
        notifies=[dict(kind='AnimNotify_PlayParticleEffect', source='Station.Open.Notifies[0]',
                       time=.25, effect='Station.Flash', socket='Emitter', attach=True)])
    model['sockets'] = [dict(name='Emitter', bone='Arm', location=[2, 3, 4], rotation=[0, 0, 0])]
    model['effects'] = {'Station.Flash': dict(
        source='Station.Flash', one_shot=True, duration_s=.5, start_parameter='Effect start', units_per_metre=100,
        layers=[dict(mesh=root + '/Effects/SM_Flash.SM_Flash', material=root + '/Effects/M_Flash.M_Flash')])}
    return model


# Exercise the real socket solver and local one-shot player. Only the engine and frame queue are simulated.
WORLD = """
 local time,pending,layers=20,{},{}
 held={}
 function scope()return true end
 function FName(name)return name end
 function ExecuteInGameThreadWithDelay(ms,fn)
  assert(ms>0);table.insert(pending,fn);return #pending
 end
 local function frame(at)
  time=20+at
  local callbacks=pending;pending={}
  for _,fn in ipairs(callbacks) do fn() end
 end
 local find=StaticFindObject
 function StaticFindObject(path)
  if path=='/Script/Engine.Default__GameplayStatics' then return {GetTimeSeconds=function()return time end} end
  if path=='/Script/Engine.StaticMeshComponent' then return path end
  if path:find('/Effects/M_Flash',1,true) then return {GetFullName=function()return 'Material '..path end} end
  return find(path)
 end
 setmetatable(spawned,{__newindex=function(t,n,owner)
  rawset(t,n,owner)
  identify(owner,n+50);owner.bReplicates=false
  function owner:AddComponentByClass(class)
   local c=component(class,0)
   function c:GetOwner()return owner end
   function c:SetGenerateOverlapEvents(value)assert(not value) end
   function c:SetCastShadow(value)assert(not value) end
   -- effect-assets-held (#1158): only a played layer is placed in the world, so only it is counted in layers; a
   -- holder takes a material slot instead.
   function c:SetMaterial(i,m)assert(i==0);self.holds=m;held[#held+1]=c end
   function c:K2_SetWorldLocation(pos)self.pos=pos;if not self.counted then self.counted=true;layers[#layers+1]=self end end
   function c:CreateDynamicMaterialInstance()
    local mid=identify({},100+#layers)
    function mid:SetVectorParameterValue(k,v)self[k]=v end
    function mid:SetScalarParameterValue(k,v)self[k]=v end
    self.mid=mid;return mid
   end
   return c
  end
 end})
 local arm=10
 function a:GetBoneIndex(name)return name=='Arm' and 1 or -1 end
 function a:GetSocketTransform(name,space)
  assert(name=='Arm' and space==0)
  return {Translation={X=arm,Y=0,Z=0},Scale3D={X=2,Y=1,Z=1},Rotation={X=0,Y=0,Z=0,W=1}}
 end
 local generator={r_TeamId=1,online=true,IsOnline=function(self)return self.online end}
 gs.r_Generators=state({generator}).r_Generators
"""


class InventoryEffectTests(unittest.TestCase):
    scene = visit.InventoryAnimationTests.scene

    def test_guard_a_different_staged_version_gets_no_cues(self):
        document = json.loads(packs.DATA)
        document['roles'][visit.ROLE] = dict(document['roles']['generator'], model=station())
        data = json.dumps(document).encode()
        pack = dict(packs.ANNOUNCEMENT['packs'][0], bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        announcement = dict(packs.ANNOUNCEMENT, packs=[pack])

        def match(version):
            return asset_packs.match_rows(announcement, packs.OBJECTIVES, None, emit=lambda _: None,
                                          staged={'TA-BASE': version})

        with patch.object(asset_packs, 'cached', return_value=data):
            current, stale = match(packs.VERSION), match('old')
        self.assertEqual(current['gameplay'], stale['gameplay'])
        self.assertNotIn(visit.ROLE, stale['models'])
        self.assertIn('effects', current['models'][visit.ROLE]['events']['use_enter'])

    def test_guard_only_the_selected_model_supplies_the_opening_cue(self):
        model = station()
        seq = model['animation']['sequences'][0]
        model['animation']['sequences'].insert(0, dict(seq, name='Idle', asset=visit.ROOT + '/Anim_Idle'))
        result = visit.read(visit.model('Neutral'), model)
        self.assertNotIn('effects', result['events']['use_enter'])
        effects = result['teams'][0]['events']['use_enter'].get('effects', ())
        self.assertEqual(len(effects), 1)
        cue = effects[0]
        self.assertEqual((cue['time'], cue['socket']['bone'], cue['attach']), (.25, 'Arm', True))
        self.assertEqual(cue['effect']['layers'], model['effects']['Station.Flash']['layers'])

    def test_guard_unsupported_cues_do_not_replace_the_opening_clip(self):
        valid = visit.read(visit.model('Neutral'), station())['teams'][0]['events']['use_enter']
        self.assertIn('effects', valid)
        for case in ('missing', 'attach', 'kind', 'time', 'negative', 'late', 'duplicate', 'bone', 'socket',
                     'open', 'outside', 'effect', 'source', 'loop', 'reverse', 'resume', 'broken',
                     'track', 'untimed', 'strip', 'ambiguous', 'foreign', 'rate', 'wrong_bone', 'unresolved'):
            with self.subTest(case=case):
                model = station()
                seq = model['animation']['sequences'][0]
                note, = seq['notifies']
                trigger = model['animation']['triggers'][0]
                fx = model['effects']['Station.Flash']
                mutations = {
                    'missing': lambda: note.pop('time'), 'attach': lambda: note.update(attach=1),
                    'kind': lambda: note.update(kind='Other'), 'time': lambda: note.update(time=True),
                    'negative': lambda: note.update(time=-.1), 'late': lambda: note.update(time=2),
                    'duplicate': lambda: seq['notifies'].append(dict(note, attach=False)),
                    'bone': lambda: model['sockets'][0].update(bone='Unknown'),
                    'socket': lambda: model['sockets'].append(dict(model['sockets'][0], name='emitter')),
                    'open': lambda: model['sockets'][0].update(open=True),
                    'outside': lambda: fx['layers'][0].update(mesh='/Game/Other/SM_Flash.SM_Flash'),
                    'effect': lambda: note.update(effect='Other.Flash'), 'source': lambda: fx.update(source='Other'),
                    'loop': lambda: fx.update(one_shot=False), 'reverse': lambda: trigger.update(direction='reverse'),
                    'resume': lambda: trigger.update(resume=True), 'broken': lambda: seq.update(notifies=[None]),
                    'track': lambda: model['animation']['bones'].append('arm'),
                    'untimed': lambda: note.update(time=float('nan')),
                    'strip': lambda: fx['layers'][0].update(strip={'kind': 'beam'}),
                    'ambiguous': lambda: seq['notifies'].append(dict(note, time=.4)),
                    'foreign': lambda: note.update(source='Other.Close.Notifies[1]'),
                    'rate': lambda: seq.update(rate=-1), 'wrong_bone': lambda: note.update(bone='Other'),
                    'unresolved': lambda: fx.update(open=True)}
                mutations[case]()
                clip = visit.read(visit.model('Neutral'), model)['teams'][0]['events']['use_enter']
                self.assertEqual(clip, dict(asset=seq['asset'], length=1.67))

    def test_guard_follows_the_bone_only_when_declared(self):
        for follow in (True, False):
            with self.subTest(follow=follow):
                model = station()
                model['animation']['sequences'][0]['notifies'][0]['attach'] = follow
                self.scene(WORLD + """
                 send('B|S2|255|2|10000');send();send()
                 assert(a.plays==1 and b.plays==1)
                 frame(.24);assert(#layers==0)
                 frame(.25);assert(#layers==1)
                 local c=layers[1]
                 assert(c.enabled==0 and c.visible and c.pos.X==14 and c.pos.Y==3 and c.pos.Z==4)
                 assert(c.mid['Effect start']==20.25 and c.mid['Effect scale']==a.transform.Scale3D.X)
                 arm=30;frame(.5)
                 assert(c.pos.X==EXPECTED)
                 frame(.75);assert(c.destroyed and #pending==0)
                 send('B|S1|1|2|10000');frame(1)
                 assert(a.plays==2 and #layers==2 and layers[2].pos.X==34)
                 runtime.reset();frame(1.1)
                 assert(layers[2].destroyed and #pending==0)
                """.replace('EXPECTED', '34' if follow else '14'), model)

    def test_guard_cancel_pending_and_live_on_power_loss_or_replacement(self):
        for change in ('generator.online=false', 'a.visible=false', 'a.SkeletalMesh=identify({},77)',
                       'pc.PlayerState=identify({},88)', 'runtime.reset()'):
            with self.subTest(change=change):
                self.scene(WORLD + """
                 send();frame(.25);assert(#layers==1)
                 CHANGE;frame(.3)
                 assert(layers[1].destroyed and #pending==0)
                """.replace('CHANGE', change), station())
                self.scene(WORLD + """
                 send();CHANGE;frame(.25)
                 assert(a.plays==1 and #layers==0 and #pending==0)
                """.replace('CHANGE', change), station())

    def test_guard_new_visit_supersedes_old_and_absent_bone_skips_only_effect(self):
        self.scene(WORLD + """
         send();frame(.125);send('B|S1|1|2|10000')
         frame(.25);assert(#layers==0)
         frame(.375);assert(#layers==1 and a.plays==2)
         function a:GetBoneIndex()return -1 end
         send('B|S1|1|3|10000');frame(.625)
         assert(a.plays==3 and #layers==1 and layers[1].destroyed and #pending==0)
        """, station())

    def test_guard_distinct_sockets_and_elapsed_visits(self):
        model = station()
        model['sockets'].append(dict(model['sockets'][0], name='Second', location=[-3, 0, 0]))
        notes = model['animation']['sequences'][0]['notifies']
        notes.extend([dict(notes[0], source='Station.Open.Notifies[1]', socket='Second'),
                      dict(notes[0], source='Station.Open.Notifies[2]', time=0),
                      dict(notes[0], source='Station.Open.Notifies[3]', socket='Missing', time=.1)])
        self.scene(WORLD + """
         send('B|S1|1|1|9500');assert(#layers==1 and layers[1].mid['Effect start']==20)
         gs.r_Generators=state({}).r_Generators
         runtime.tick(gs,pc)
         frame(.26);assert(#layers==3)
         assert(layers[2].pos.X==14 and layers[3].pos.X==4)
         assert(layers[2].mid['Effect start']==20.25 and layers[3].mid['Effect start']==20.25)
         frame(.75);assert(layers[2].destroyed and layers[3].destroyed)
         send('B|S1|1|2|10000');assert(#layers==4)
         frame(2);assert(#layers==4 and layers[4].destroyed and #pending==0)
        """, model)

    def test_guard_recheck_ownership_after_effect_asset_load(self):
        model = station()
        model['animation']['sequences'][0]['notifies'][0]['attach'] = False
        self.scene(WORLD + """
         local replaced=false
         function ON_ASSET_LOAD(path)
          if path:find('/Effects/',1,true) then a.SkeletalMesh=identify({},77);replaced=true end
         end
         send();frame(.25)
         assert(replaced and a.plays==1 and #pending==0 and (#layers==0 or layers[1].destroyed))
        """, model)
