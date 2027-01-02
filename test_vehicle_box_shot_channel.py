"""FIX(vehicle-box-shot-channel) T3BackEndServer#1645: hull boxes block each projectile class's own channel.

vehicle_spawn.lua is the same file on the host and in every Starter (shared-contracts.json), and both build their
boxes in build(), so these guards hold for both sides.
"""

from pathlib import Path
import re
import unittest

from lupa.lua54 import LuaError, LuaRuntime


SPAWN = Path(__file__).parent / 'runtime-fixes/vehicle_spawn.lua'
DISC = '/Game/Topaz/Abilities/Weapons/Spinfusor/BP_Projectile_Topaz_Spinfusor.BP_Projectile_Topaz_Spinfusor_C'
CHARACTER = '/Game/Common/Character/BP_ValChar_Master.BP_ValChar_Master_C'

FIXTURE = r"""
local function object(name)
 local o={}
 function o:GetAddress() return self end
 function o:GetFullName() return name end
 return o
end
function FName(name) return name end
reports,typeLines,capsuleChanges={},{},0
local world=object('world')
local classes={}
local function class(name)
 classes[name]=classes[name] or object('Class /Script/Engine.'..name)
 return classes[name]
end
-- The capsule's own answers: it blocks Pawn (2), overlaps the character mesh's channel (18), ignores the rest.
local function capsuleAnswer(ch) if ch==2 then return 2 elseif ch==18 then return 1 end return 0 end
local function component(owner,capsule)
 local c=object('component')
 c.mode,c.responses=1,{}
 function c:GetOwner() return owner end
 function c:SetCollisionEnabled(mode) self.mode=mode end
 function c:GetCollisionEnabled() return self.mode end
 function c:GetCollisionObjectType() return self.type or 2 end
 function c:GetCollisionResponseToChannel(ch)
  if self.responses[ch]~=nil then return self.responses[ch] end
  return capsuleAnswer(ch)
 end
 function c:K2_AttachToComponent(parent) self.parent=parent;return true end
 function c:K2_DestroyComponent() self.dead=true end
 -- The first box of a hull is its hull box, the second its shot box (one shape).
 function c:SetBoxExtent(e)
  self.extent=e
  if owner.box and not owner.box.dead then owner.shot=self else owner.box=self end
 end
 function c:SetGenerateOverlapEvents(v) if failShot then error('overlap setting refused',0) end self.overlaps=v end
 function c:SetCollisionResponseToAllChannels(v) for ch=0,31 do self.responses[ch]=v end end
 function c:SetMobility() end
 function c:K2_SetRelativeRotation() end
 function c:K2_SetRelativeTransform(t) self.place=t end
 function c:SetCollisionObjectType(t) self.type=t end
 function c:SetCollisionResponseToChannel(ch,v)
  if capsule then capsuleChanges=capsuleChanges+1 end
  self.responses[ch]=v
 end
 return c
end
function replica()
 local a=object('replica')
 local capsule=component(a,true)
 capsule.mode=3
 a.CapsuleComponent,a.RootComponent,a.bReplicates=capsule,capsule,true
 function a:HasAuthority() return false end
 function a:GetWorld() return world end
 function a:GetClass() return class('Character') end
 function a:AddComponentByClass() return component(self) end
 return a
end
-- The game's classes in memory: each projectile class's channel (nil: not in memory). Nothing may load one.
channels,meshChannel,loads={},18,0
-- The body mesh's answer to each channel: block, unless a test says otherwise.
meshAnswers={}
-- vehicle-shot-box: each class's answer to a type: overlap Pawn (2) and, as all 20 read classes did on .002, the
-- body mesh's type; block to any other, unless a test says otherwise (partAnswers[path][type]).
partAnswers={}
function classAnswer(path,n)
 local o=partAnswers[path]
 if o and o[n]~=nil then return o[n] end
 if n==2 or n==meshChannel then return 1 end
 return 2
end
function LoadAsset(path) loads=loads+1;error('loading stalls the frame') end
function StaticFindObject(path)
 local base=path:gsub('%.Default__([%w_]+)$','.%1')
 if base==CHARACTER then
  if meshChannel==nil then return nil end
  return {Mesh={GetCollisionObjectType=function() return meshChannel end,
   GetCollisionResponseToChannel=function(_,ch) local a=meshAnswers[ch];if a==nil then return 2 end;return a end}}
 end
 local ch=channels[base]
 if ch==nil then return nil end
 return {GetCollisionComp=function() return {GetCollisionObjectType=function() return ch end,
  GetCollisionResponseToChannel=function(_,n) return classAnswer(base,n) end} end}
end
local box={kind='box',location={X=0,Y=0,Z=0},extent={X=80,Y=40,Z=20}}
local role={pack='TA-VEH',shapes={box}}
function start()
 service=factory{
  world=world,replica=true,scope=function()end,
  valid=function(o) return o~=nil and not o.dead end,
  destroyed=function(o) return o==nil or o.dead end,
  paired=function(w) return w==world end,
  sys={IsStandalone=function() return false end,IsServer=function() return false end},
  load_class=class,
  rows={roles={grav_cycle=role,assault_tank=role,scout_flier=role},cm_per_unit=1},
  shapes={world_shapes=function(row) return row.shapes end},
  -- vehicle-shot-types: its lines kept apart (typeLines), so reports holds VEHICLE_BOX_SHOT and the rest.
  report=function(line)
   if line:sub(1,19)=='VEHICLE_SHOT_TYPES|' then typeLines[#typeLines+1]=line else reports[#reports+1]=line end
  end,
 }
end
built={}
local function row(a)
 local got={}
 for ch=0,31 do got[ch+1]=tostring(a.box:GetCollisionResponseToChannel(ch)) end
 return table.concat(got)
end
function answers()
 local a=replica()
 a.record=service.bind_replica(a,'grav_cycle')
 assert(a.record)
 built[#built+1]=a
 return row(a)
end
-- Every box built so far, as it answers now.
_G.row=row
function all() local got={};for i,a in ipairs(built) do got[i]=row(a) end;return table.concat(got,' ') end
"""


def classes_in(source):
    return re.findall(r"^ '(/Game/[^']+)',$", source, re.M)


class VehicleBoxShotChannelTests(unittest.TestCase):
    def boxes(self, channels, source=None, mesh=18, binds=1):
        vm = LuaRuntime()
        vm.globals().factory = vm.execute(source or SPAWN.read_text(encoding='utf-8'))
        vm.globals().CHARACTER = CHARACTER
        vm.execute(FIXTURE)
        table = vm.globals().channels
        for path, channel in channels.items():
            table[path] = channel
        vm.globals().meshChannel = mesh
        vm.execute('start()')
        got = [vm.execute('return answers()') for _ in range(binds)]
        self.assertEqual(vm.globals().loads, 0, 'a class was loaded')
        self.vm = vm
        return got, list(vm.globals().reports.values()), vm.globals().capsuleChanges

    def every(self, channel=14, **special):
        listed = classes_in(SPAWN.read_text(encoding='utf-8'))
        return {path: special.get(path.rsplit('.', 1)[1], channel) for path in listed}

    @staticmethod
    def expected(blocked):
        row = ['2' if ch == 2 else '1' if ch == 18 else '0' for ch in range(32)]
        for ch in (1, 15, 23, *blocked):
            row[ch] = '2'
        return ''.join(row)

    def test_guard_a_hull_box_blocks_each_projectile_classes_own_channel(self):
        got, reports, capsule = self.boxes(self.every(
            BP_Projectile_GrenadeLauncher_C=1, BP_Projectile_FusionMortar_C=23, BP_Projectile_Topaz_Thumper_C=27))
        self.assertEqual(got, [self.expected((14, 27))])
        self.assertEqual(capsule, 0, "the capsule's own answers were changed")
        # The grenade's own type is WorldDynamic, which the shot box never answers: it passes (partial, 29/30).
        self.assertEqual(reports, ['VEHICLE_BOX_SHOT|partial|blocked=1,14,23,27|read=30|unread=-|box_channel=2'
                                   '|meets=block:0,overlap:30,ignore:0'
                                   '|shot_box=6|shot_answers=14:2,23:2,27:2|shot_meets=block:30,overlap:0,ignore:0'
                                   '|stops=29/30|tried=6:block30|passes=BP_Projectile_GrenadeLauncher_C'])

    def test_guard_a_player_bodys_channels_are_never_changed(self):
        # A class on the capsule's own channel (Pawn) or the character mesh's leaves both answers as they were.
        got, _, capsule = self.boxes(self.every(BP_Projectile_Topaz_Chaingun_C=2, BP_Projectile_Topaz_NovaColt_C=18))
        self.assertEqual(got, [self.expected((14,))])
        self.assertEqual(got[0][2], '2')
        self.assertEqual(got[0][18], '1')
        self.assertEqual(capsule, 0)

    def test_guard_a_class_not_in_memory_adds_nothing_until_it_is(self):
        channels = self.every(channel=20)
        channels[DISC] = None
        got, reports, _ = self.boxes(channels, binds=2)
        self.assertEqual(got, [self.expected((20,))] * 2, 'the disc class not in memory added a channel')
        self.assertEqual(reports, ['VEHICLE_BOX_SHOT|ready|blocked=20|read=29|unread=BP_Projectile_Topaz_Spinfusor_C'
                                   '|box_channel=2|meets=block:0,overlap:29,ignore:0'
                                   '|shot_box=6|shot_answers=20:2|shot_meets=block:29,overlap:0,ignore:0'
                                   '|stops=29/29|tried=6:block29|passes=-'])
        # The disc's class arrives: the next build reads it, and the boxes built before block it too.
        self.vm.globals().channels[DISC] = 14
        self.vm.execute('answers()')
        self.assertEqual(self.vm.eval('all()'), ' '.join([self.expected((14, 20))] * 3))
        self.assertEqual(list(self.vm.globals().reports.values())[1:],
                         ['VEHICLE_BOX_SHOT|added|blocked=14,20|read=30|unread=-|box_channel=2'
                          '|meets=block:0,overlap:30,ignore:0'
                          '|shot_box=6|shot_answers=14:2,20:2|shot_meets=block:30,overlap:0,ignore:0'
                          '|stops=30/30|tried=6:block30|passes=-'])
        self.assertEqual(self.vm.globals().capsuleChanges, 0)

    def gone_and_foreign(self, source=None):
        """Three hulls built while the disc class is not in memory. The first is unbound, then its hull and box read
        valid again (addresses reused); the second's box now answers for another owner. Then the disc arrives."""
        channels = self.every(channel=20)
        channels[DISC] = None
        self.boxes(channels, source, binds=3)
        vm = self.vm
        vm.execute('''
         gone,foreign,kept=built[1],built[2],built[3]
         assert(service.unbind_replica(gone))
         gone.dead,gone.box.dead=nil,nil
         local stranger={}
         function foreign.box:GetOwner() return stranger end
        ''')
        vm.globals().channels[DISC] = 14
        vm.execute('answers()')
        return [vm.eval('row(%s)' % name) for name in ('gone', 'foreign', 'kept')]

    def test_guard_a_late_channel_reaches_only_boxes_a_live_hull_still_owns(self):
        gone, foreign, kept = self.gone_and_foreign()
        self.assertEqual(kept, self.expected((14, 20)), 'a live hull missed the late channel')
        self.assertEqual(gone, self.expected((20,)), 'a late channel reached a hull taken off its ledger')
        self.assertEqual(foreign, self.expected((20,)), 'a late channel reached a box its hull no longer owns')

    def test_guard_without_the_character_mesh_channel_nothing_is_added_until_it_is_read(self):
        got, reports, _ = self.boxes(self.every(), mesh=None)
        self.assertEqual(got, [self.expected(())])
        self.assertTrue(reports[0].startswith('VEHICLE_BOX_SHOT|unavailable|blocked=-|'), reports)
        # Read again at the next build; then every box blocks, the first one too.
        self.vm.globals().meshChannel = 18
        self.vm.execute('answers()')
        self.assertEqual(self.vm.eval('all()'), ' '.join([self.expected((14,))] * 2))
        self.assertTrue(list(self.vm.globals().reports.values())[1].startswith('VEHICLE_BOX_SHOT|added|blocked=14|'))
        self.assertEqual(self.vm.globals().capsuleChanges, 0)

    def test_guard_host_and_starter_build_their_boxes_in_the_same_place(self):
        source = SPAWN.read_text(encoding='utf-8')
        self.assertEqual(source.count('  for _,ch in ipairs(shotUpdate(kept)) do\n'), 1)
        self.assertNotIn('LoadAsset(', source)
        self.assertEqual(source.count('build(pawn,record,shapes,{},owned[key])'), 1)       # spawn(), the host
        self.assertEqual(source.count('pcall(build,pawn,record,shapes,made,replicas[key])'), 1)  # bind_replica(), every Starter
        self.assertNotIn('env.replica', source[source.index(' local function shotChannels()'):
                                               source.index(' local function prepare(')])

    def test_undo_proof_the_guards_fail_without_the_block(self):
        source = SPAWN.read_text(encoding='utf-8')
        line = '   responses[ch]=2\n'
        self.assertEqual(source.count(line), 1)
        got, _, _ = self.boxes(self.every(), source.replace(line, ''))
        self.assertNotEqual(got, [self.expected((14,))])
        keep = 'if ch~=kept and ch~=shots.mesh then'
        self.assertEqual(source.count(keep), 1)
        got, _, _ = self.boxes(self.every(BP_Projectile_Topaz_NovaColt_C=18), source.replace(keep, 'if true then'))
        self.assertNotEqual(got[0][18], '1')
        late = '         for _,ch in ipairs(blocks) do c:SetCollisionResponseToChannel(ch,2) end\n'
        self.assertEqual(source.count(late), 1)
        with self.assertRaises(AssertionError):
            self.boxes_late(source.replace(late, ''))

    def test_undo_proof_the_ledger_and_owner_checks(self):
        source = SPAWN.read_text(encoding='utf-8')
        owner = 'if valid(c) and same(c:GetOwner(),p) then'
        self.assertEqual(source.count(owner), 1)
        gone, foreign, kept = self.gone_and_foreign(source.replace(owner, 'if valid(c) then'))
        self.assertNotEqual(foreign, self.expected((20,)), 'the owner check was not what kept the box out')
        ledger = '  replicas[key],bindings[pawn]=nil,nil\n  return true\n'
        self.assertEqual(source.count(ledger), 1)
        gone, foreign, kept = self.gone_and_foreign(source.replace(ledger, '  bindings[pawn]=nil\n  return true\n'))
        self.assertNotEqual(gone, self.expected((20,)), 'leaving the ledger entry was not what kept the hull out')

    def boxes_late(self, source):
        channels = self.every(channel=20)
        channels[DISC] = None
        self.boxes(channels, source)
        self.vm.globals().channels[DISC] = 14
        self.vm.execute('answers()')
        self.assertEqual(self.vm.eval('all()'), ' '.join([self.expected((14, 20))] * 2))


# FIX(vehicle-shot-box) T3BackEndServer#1645: the channels above did not stop a disc in game (GS01 .007), and the
# shot box on the body mesh's type did not either (.002): all 20 read classes answered that type with overlap, and
# the engine stops a shot only when both sides block. The shot box is on Vehicle, taken once any read class blocks
# it (the classes that don't pass as before), never another type (no other query changes); the box answers only the projectile channels.
VEHICLE, WORLD_DYNAMIC = 6, 1


def engine_stop(class_answer_to_box_type, box_answer_to_class_type):
    """The engine's rule for a moving shot: it stops on a component only when both block; the weaker answer
    decides (0 ignore, 1 overlap, 2 block)."""
    return min(class_answer_to_box_type, box_answer_to_class_type) == 2


class VehicleShotBoxTests(unittest.TestCase):
    boxes = VehicleBoxShotChannelTests.boxes
    every = VehicleBoxShotChannelTests.every
    expected = staticmethod(VehicleBoxShotChannelTests.expected)

    def shot_row(self, name):
        return self.vm.eval('''(function(a)
         local got={}
         for ch=0,31 do got[ch+1]=tostring(a.shot:GetCollisionResponseToChannel(ch)) end
         return table.concat(got) end)(%s)''' % name)

    @staticmethod
    def answering(pairs):
        row = ['0'] * 32
        for ch, answer in pairs.items():
            row[ch] = str(answer)
        return ''.join(row)

    def built(self, source=None, answers=None, **special):
        """One hull built after every class is read; answers: {class name: {type: answer}}."""
        self.vm = None
        table = self.every(BP_Projectile_Topaz_Thumper_C=27, **special)
        self.boxes(table, source, mesh=18, binds=0)
        vm = self.vm
        name_of = {path.rsplit('.', 1)[1]: path for path in table}
        put = vm.eval('function(path,ch,a) partAnswers[path]=partAnswers[path] or {};partAnswers[path][ch]=a end')
        for name, pairs in (answers or {}).items():
            for ch, answer in pairs.items():
                put(name_of[name], ch, answer)
        vm.execute('answers()')
        return vm, list(vm.globals().reports.values())

    def stops_by_the_engine(self, vm):
        """Each read class against the first hull's shot box as built, by the engine's rule, in Python."""
        kind = vm.eval('built[1].shot.type')
        answer = vm.eval('classAnswer')
        box = vm.eval('function(ch) return built[1].shot:GetCollisionResponseToChannel(ch) end')
        own = vm.globals().channels
        got = {}
        for path in classes_in(SPAWN.read_text(encoding='utf-8')):
            if own[path] is not None:
                got[path] = kind is not None and engine_stop(answer(path, kind), box(own[path]))
        return got

    def check_shape(self, source=None):
        vm, reports = self.built(source)
        self.assertTrue(vm.eval('built[1].shot~=nil'), 'no shot box was built')
        self.assertEqual(vm.eval('built[1].shot.type'), VEHICLE, 'the shot box is not on Vehicle')
        self.assertEqual(self.shot_row('built[1]'), self.answering({14: 2, 27: 2}),
                         'the shot box answers something other than the projectile channels')
        self.assertIs(vm.eval('built[1].shot.overlaps'), False, 'the shot box makes overlap events')
        self.assertEqual(vm.eval('built[1].shot.mode'), 1, 'the shot box is not query only')
        self.assertTrue(vm.eval('built[1].shot.extent==built[1].box.extent'), 'the shot box has another size')
        self.assertTrue(vm.eval('built[1].shot.place.Translation==built[1].box.place.Translation'
                                ' and built[1].shot.parent==built[1].box.parent'), 'the shot box is elsewhere')
        self.assertTrue(vm.eval('built[1].record.boxes[1].shot==built[1].shot'), 'the record does not name it')
        self.assertEqual(vm.eval('row(built[1])'), self.expected((14, 27)), 'the hull box changed')
        self.assertEqual(vm.globals().capsuleChanges, 0)
        self.assertTrue(reports[0].startswith('VEHICLE_BOX_SHOT|ready|'), reports)
        self.assertTrue(reports[0].endswith('|shot_box=6|shot_answers=14:2,27:2'
                                            '|shot_meets=block:30,overlap:0,ignore:0|stops=30/30|tried=6:block30'
                                            '|passes=-'),
                        reports)

    def test_guard_each_shape_gets_a_shot_box_on_vehicle_once_a_class_blocks_it(self):
        self.check_shape()

    def check_engine_rule(self, source=None):
        vm, reports = self.built(source)
        got = self.stops_by_the_engine(vm)
        self.assertEqual(len(got), 30)
        self.assertEqual([p.rsplit('.', 1)[1] for p, stop in got.items() if not stop], [],
                         'a class flies through the shot box')
        self.assertIn('|stops=30/30|', reports[0])
        self.assertTrue(reports[0].startswith('VEHICLE_BOX_SHOT|ready|'), reports)

    def test_guard_every_read_class_stops_on_the_shot_box_by_the_engines_rule(self):
        """The merge bar (#1645): with .002's readings (every class overlaps the body mesh's type) every class
        stops on the box by the engine's rule, computed here, and the line says stops=30/30."""
        self.check_engine_rule()

    def test_undo_proof_the_engines_rule_fails_with_the_body_meshs_type(self):
        """.002's choice, the body mesh's type: by the same rule no class stops, and the guard above fails."""
        source = SPAWN.read_text(encoding='utf-8')
        old = '  shots.kind=shotType() or was\n'
        self.assertEqual(source.count(old), 1)
        undone = source.replace(old, '  shots.kind=shots.mesh\n')
        with self.assertRaises(AssertionError):
            self.check_engine_rule(undone)
        vm, reports = self.built(undone)
        self.assertEqual(sum(self.stops_by_the_engine(vm).values()), 0)
        self.assertTrue(reports[0].startswith('VEHICLE_BOX_SHOT|fault|') and '|stops=0/30|' in reports[0], reports)

    def each(self, pairs):
        """The same answers for every read class."""
        return {path.rsplit('.', 1)[1]: dict(pairs) for path in classes_in(SPAWN.read_text(encoding='utf-8'))}

    def check_fallback(self, source=None):
        """Every class blocks WorldDynamic and none Vehicle: the box takes no other type and stays off."""
        vm, reports = self.built(source, answers=self.each({VEHICLE: 1}))
        self.assertNotEqual(vm.eval('built[1].shot.type'), WORLD_DYNAMIC, 'the shot box took WorldDynamic')
        self.assertEqual(vm.eval('built[1].shot.mode'), 0, 'a shot box is on although no class stops on it')
        self.assertTrue(reports[0].startswith('VEHICLE_BOX_SHOT|fault|'), reports)

    def test_guard_a_class_that_does_not_block_vehicle_never_gives_world_dynamic(self):
        self.check_fallback()

    def check_no_type(self, source=None):
        vm, reports = self.built(source, answers=self.each({VEHICLE: 1, WORLD_DYNAMIC: 0}))
        self.assertTrue(vm.eval('built[1].shot~=nil'))
        self.assertEqual(vm.eval('built[1].shot.mode'), 0, 'a shot box is on although no class stops on it')
        self.assertEqual(vm.eval('row(built[1])'), self.expected((14, 27)), 'the hull box changed')
        self.assertTrue(reports[0].startswith('VEHICLE_BOX_SHOT|fault|'), reports)
        self.assertTrue(reports[0].endswith('|shot_box=none|shot_answers=14:2,27:2'
                                            '|shot_meets=block:0,overlap:0,ignore:0|stops=0/30|tried=6:block0|passes=-'),
                        reports)

    def test_guard_while_no_class_blocks_vehicle_the_box_is_off_and_the_line_says_fault(self):
        self.check_no_type()

    def check_partial(self, source=None):
        """One class blocks Vehicle, the other 29 overlap it: the box is on, that class stops on it, the others pass
        exactly as before (the hull boxes unchanged), and the line says partial and names them, never ready."""
        answers = self.each({VEHICLE: 1})
        answers['BP_Projectile_Topaz_Spinfusor_C'] = {}
        vm, reports = self.built(source, answers=answers)
        self.assertEqual(vm.eval('built[1].shot.type'), VEHICLE)
        self.assertEqual(vm.eval('built[1].shot.mode'), 1, 'the shot box is off although a class stops on it')
        self.assertEqual(vm.eval('row(built[1])'), self.expected((14, 27)), 'the hull box changed')
        got = self.stops_by_the_engine(vm)
        self.assertEqual([p.rsplit('.', 1)[1] for p, stop in got.items() if stop], ['BP_Projectile_Topaz_Spinfusor_C'])
        self.assertTrue(reports[0].startswith('VEHICLE_BOX_SHOT|partial|'), reports)
        passes = reports[0].rsplit('|passes=', 1)[1].split(',')
        self.assertEqual(len(passes), 11, reports)
        self.assertEqual(passes[-1], '+19')
        self.assertNotIn('BP_Projectile_Topaz_Spinfusor_C', passes)
        self.assertIn('|stops=1/30|tried=6:block1|', reports[0])

    def test_guard_the_box_is_on_once_one_class_blocks_vehicle_and_the_rest_pass_as_before(self):
        self.check_partial()

    def check_late_fault(self, source=None):
        channels = self.every()
        channels[DISC] = None
        self.boxes(channels, source)
        vm = self.vm
        vm.eval('function(path) partAnswers[path]={[6]=1,[1]=1} end')(DISC)
        vm.globals().channels[DISC] = 14
        vm.execute('answers()')
        reports = list(vm.globals().reports.values())
        self.assertTrue(reports[0].startswith('VEHICLE_BOX_SHOT|ready|') and '|stops=29/29|' in reports[0], reports)
        self.assertEqual(len(reports), 2, reports)
        self.assertTrue(reports[1].startswith('VEHICLE_BOX_SHOT|partial|') and '|shot_box=6|' in reports[1]
                        and '|stops=29/30|' in reports[1]
                        and reports[1].endswith('|passes=BP_Projectile_Topaz_Spinfusor_C'), reports)
        self.assertEqual(vm.eval('built[2].shot.type'), VEHICLE, 'the type the other classes stop on was dropped')

    def test_guard_a_class_read_later_that_passes_makes_a_partial_line(self):
        self.check_late_fault()

    def check_world(self, source=None):
        vm, reports = self.built(source, BP_Projectile_GrenadeLauncher_C=1, BP_Projectile_FusionMortar_C=6)
        self.assertEqual(self.shot_row('built[1]'), self.answering({14: 2, 27: 2}),
                         'the shot box answers a world or vehicle type')
        self.assertIn('|stops=28/30|', reports[0])

    def test_guard_the_shot_box_never_answers_a_world_or_vehicle_type(self):
        """Movement, the vehicle shot ray, turret sight and the camera's wall check go through the box: it answers
        only projectile channels, never WorldStatic, WorldDynamic or Vehicle, even for a class that has one."""
        self.check_world()
        self.check_shape()
        vm = self.vm
        for ch, name in ((0, 'WorldStatic'), (1, 'WorldDynamic'), (2, 'Pawn'), (3, 'Visibility'), (4, 'Camera'),
                         (5, 'PhysicsBody'), (6, 'Vehicle'), (15, 'the stock blast test')):
            self.assertEqual(vm.eval('built[1].shot:GetCollisionResponseToChannel(%d)' % ch), 0, name)

    def check_unread(self, source=None):
        self.boxes(self.every(), source, mesh=None)
        reports = list(self.vm.globals().reports.values())
        self.assertTrue(self.vm.eval('built[1].shot==nil'), 'a shot box was built without the body mesh channel')
        self.assertIn('|shot_box=unavailable|shot_answers=-|', reports[0])

    def test_guard_without_the_body_mesh_profile_no_shot_box_is_built(self):
        self.check_unread()

    def check_late(self, source=None):
        channels = self.every(channel=20)
        channels[DISC] = None
        self.boxes(channels, source, binds=3)
        vm = self.vm
        vm.execute('''
         gone,foreign,kept=built[1],built[2],built[3]
         assert(service.unbind_replica(gone))
         gone.dead,gone.shot.dead=nil,nil
         local stranger={}
         function foreign.shot:GetOwner() return stranger end
        ''')
        vm.globals().channels[DISC] = 14
        vm.execute('answers()')
        self.assertEqual(self.shot_row('kept'), self.answering({14: 2, 20: 2}), 'a live hull missed the channel')
        self.assertEqual(self.shot_row('built[4]'), self.answering({14: 2, 20: 2}))
        self.assertEqual(self.shot_row('gone'), self.answering({20: 2}), 'a late channel reached a hull that went')
        self.assertEqual(self.shot_row('foreign'), self.answering({20: 2}), 'a late channel reached a foreign box')

    def test_guard_a_late_channel_reaches_the_shot_boxes_of_live_hulls_only(self):
        self.check_late()

    def test_guard_no_shot_box_is_left_after_a_hull_goes(self):
        self.boxes(self.every())
        vm = self.vm
        vm.execute('shot=built[1].shot;assert(service.unbind_replica(built[1]))')
        self.assertTrue(vm.eval('shot.dead==true'), 'the shot box outlived its hull')
        source = SPAWN.read_text(encoding='utf-8')
        self.assertEqual(source.count("     s=attach(pawn,'BoxComponent',body,made)\n"), 1,
                         'the shot box is not made as a part of the hull')

    def check_failed(self, source=None):
        channels = self.every()
        self.vm = None
        self.boxes(channels, source, binds=0)
        vm = self.vm
        vm.execute('failShot=true')
        vm.execute('answers()')
        vm.execute('answers()')
        self.assertTrue(vm.eval('built[1].record.boxes[1].shot==nil'), 'the record names a failed shot box')
        self.assertTrue(vm.eval('built[1].shot.dead==true'), 'a failed shot box was left on the hull')
        self.assertEqual(vm.eval('row(built[1])'), self.expected((14,)), 'the hull box changed')
        lines = [l for l in vm.globals().reports.values() if l.startswith('VEHICLE_SHOT_BOX|')]
        self.assertEqual(lines, ['VEHICLE_SHOT_BOX|unavailable|overlap setting refused'], 'not one line')

    def test_guard_a_shot_box_that_cant_be_made_never_costs_the_hull(self):
        self.check_failed()

    def test_undo_proof_the_shot_box_guards_fail_without_the_fix(self):
        source = SPAWN.read_text(encoding='utf-8')
        cases = [
            (self.check_shape, '   if answers then -- vehicle-shot-box\n', '   if false then\n'),
            (self.check_shape, '     s:SetGenerateOverlapEvents(false)\n', ''),
            (self.check_shape, '     s:SetCollisionResponseToAllChannels(0)\n', ''),
            (self.check_shape, '      s:SetCollisionObjectType(shots.kind)\n', ''),
            (self.check_shape, ' local SHOT_TYPES={6}', ' local SHOT_TYPES={1}'),
            (self.check_fallback, ' local SHOT_TYPES={6}', ' local SHOT_TYPES={6,1}'),
            (self.check_no_type, '    if answer(part,ch)==2 then return ch end', '    do return ch end'),
            (self.check_no_type, "  if answers and stops==0 and #shots.parts>0 then state='fault'\n", '  if false then\n'),
            (self.check_partial, "  elseif answers and stops<#shots.parts then state='partial' end\n", '  end\n'),
            (self.check_late_fault, "  elseif answers and stops<#shots.parts then state='partial' end\n", '  end\n'),
            (self.check_partial, '    if not (mine and math.min(mine,answers[shots.own[i]] or 0)==2) then passes', '    if false then passes'),
            # All or nothing, as before: one class that does not block Vehicle kept the box off for every class.
            (self.check_partial, '    if answer(part,ch)==2 then return ch end -- vehicle-shot-box: one class that blocks it is enough\n',
             '    if answer(part,ch)~=2 then return end\n   end\n   do return ch end\n   for _=1,0 do\n'),
            (self.check_world, '   if not WORLD[ch] then list[ch]=2 end\n', '   list[ch]=2\n'),
            (self.check_late, '         for ch,a in pairs(answers) do c:SetCollisionResponseToChannel(ch,a) end\n', ''),
            (self.check_late, 'if valid(c) and same(p,c:GetOwner()) then', 'if valid(c) then'),
            (self.check_failed, '    if not fine then\n', '    if false then\n'),
        ]
        for check, line, undone in cases:
            with self.subTest(line=line.strip()):
                self.assertEqual(source.count(line), 1)
                with self.assertRaises((AssertionError, LuaError)):
                    check(source.replace(line, undone))


class VehicleShotTypesLineTests(unittest.TestCase):
    """FIX(vehicle-shot-types) T3BackEndServer#1645: one line with every read class's answers to every object type,
    so one match says which type shots stop on, even if Vehicle is not it."""
    built = VehicleShotBoxTests.built
    boxes = VehicleBoxShotChannelTests.boxes
    every = VehicleBoxShotChannelTests.every
    each = VehicleShotBoxTests.each

    def check_line(self, source=None):
        answers = {'BP_Projectile_Topaz_Spinfusor_C': {0: 0, VEHICLE: 1}, 'BP_Projectile_Topaz_Chaingun_C': {1: 1}}
        vm, _ = self.built(source, answers=answers)
        lines = list(vm.globals().typeLines.values())
        self.assertEqual(len(lines), 1, lines)
        cols = lines[0].split('|')
        self.assertEqual(cols[:2], ['VEHICLE_SHOT_TYPES', 'read=30'])
        by = dict(c.split(':', 1) for c in cols[2:34])
        self.assertEqual(sorted(by, key=int), [str(n) for n in range(32)])
        self.assertEqual(by['0'], 'b29,i1')
        self.assertEqual(by['1'], 'b29,o1')
        self.assertEqual(by['2'], 'o30')
        self.assertEqual(by['6'], 'b29,o1')
        self.assertEqual(by['18'], 'o30')
        self.assertEqual(cols[34:], ['no_block_0=BP_Projectile_Topaz_Spinfusor_C', 'no_block_1=BP_Projectile_Topaz_Chaingun_C',
                                     'no_block_6=BP_Projectile_Topaz_Spinfusor_C'])
        # The next build, no class read since: no new line.
        vm.execute('answers()')
        self.assertEqual(len(list(vm.globals().typeLines.values())), 1)
        return vm

    def test_guard_one_line_gives_every_read_classs_answer_to_every_type(self):
        self.check_line()

    def check_changes(self, source=None):
        """A class read later gives one more line; a build with no class read since builds none (its ~960 reads
        would be thrown away); at most 8 a match."""
        channels = self.every()
        late = [path for path in channels if path != DISC][:12]
        for path in late:
            channels[path] = None
        self.boxes(channels, source)
        vm = self.vm
        self.assertEqual(len(list(vm.globals().typeLines.values())), 1)
        self.assertIn('|read=18|', vm.globals().typeLines[1])
        vm.eval('function(path) partAnswers[path]={[0]=0} end')(DISC)
        vm.execute('answers()')
        self.assertEqual(len(list(vm.globals().typeLines.values())), 1, 'a build with no class read since wrote a line')
        vm.globals().channels[late[0]] = 14
        vm.execute('answers()')
        lines = list(vm.globals().typeLines.values())
        self.assertEqual(len(lines), 2, lines)
        self.assertIn('|read=19|', lines[1])
        for path in late[1:]:
            vm.globals().channels[path] = 14
            vm.execute('answers()')
        self.assertEqual(len(list(vm.globals().typeLines.values())), 8, 'the types lines are not capped at 8')

    def test_guard_a_later_read_gives_one_more_line_and_a_build_without_one_none_capped(self):
        self.check_changes()

    def test_guard_more_than_ten_names_are_counted_not_listed(self):
        vm, _ = self.built(answers=self.each({VEHICLE: 1}))
        line = vm.globals().typeLines[1]
        self.assertTrue(line.split('|')[-1].startswith('no_block_6='), line)
        self.assertTrue(line.endswith(',+20'), line)
        self.assertEqual(len(line.split('|')[-1].split(',')), 11, line)

    def test_undo_proof_the_types_line_guards_fail_without_the_fix(self):
        source = SPAWN.read_text(encoding='utf-8')
        cases = [
            (self.check_line, '  pcall(env.report,typesLine())\n', ''),
            (self.check_line, '    if names[ch] and a~=2 then names[ch][#names[ch]+1]=shots.names[i] end\n', ''),
            (self.check_changes, '  if #shots.parts==(shots.typesRead or 0) then return end -- no class read since the last line\n', ''),
            (self.check_line, '  typesNote() -- vehicle-shot-types\n', ''),
            (self.check_changes, "  if not env.report or #shots.parts==0 or (shots.typeLines or 0)>=TYPE_LINES then return end\n",
             '  if not env.report or #shots.parts==0 then return end\n'),
        ]
        for check, line, undone in cases:
            with self.subTest(line=line.strip()):
                self.assertEqual(source.count(line), 1)
                with self.assertRaises((AssertionError, LuaError)):
                    check(source.replace(line, undone))


# FIX(vehicle-shot-box) T3BackEndServer#1645: what else meets the shot box. Every object query in host and Starter
# was read for this (the list on #1645): a query by type finds a component whatever it answers, so only the types a
# query lists matter. These guards keep the readings that make the box harmless true.
HOST_LUA = Path(__file__).parent / 'host/lua'
GROUND = Path(__file__).parent / 'runtime-fixes/vehicle_ground.lua'
WEAPON = Path(__file__).parent / 'runtime-fixes/vehicle_weapon.lua'
DAMAGE = Path(__file__).parent / 'runtime-fixes/vehicle_damage.lua'
OBJECT_CALL = re.compile(r'(?:ForObjects|OverlapActors|OverlapComponents)\((.*)$')
# Object-type lists held in a variable, and lists built in a loop (Game modes' review of #1659).
HELD_LIST = re.compile(r'\blocal (\w+)=\{([0-9 ,]+)\}')
BUILT_LIST = re.compile(r'for (\w+)=(\d+),(\d+) do (\w+)\[#\4\+1\]=\1 end')
# The one list known to cover Vehicle: network.lua report_refused_move() overlaps every type for its
# BASE_PLACEMENT_TELEPORT_REFUSAL report lines only (a refused base move, no play), so meeting the box there is harmless.
KNOWN_BUILT = {('network.lua', 'channels')}


def vehicle_listings(name, text):
    """Each list in text that reaches an object query and covers query index 4 (Vehicle): written on the call line,
    held in a variable the file passes to one, or built by a loop over a range that includes 4."""
    found = []
    lines = text.splitlines()
    calls = [m.group(1) for m in map(OBJECT_CALL.search, lines) if m]
    for n, line in enumerate(lines, 1):
        m = OBJECT_CALL.search(line)
        for listed in re.findall(r'\{([0-9 ,]+)\}', m.group(1) if m else ''):
            if '4' in [x.strip() for x in listed.split(',')]:
                found.append(f'{name}:{n}')
        for var, listed in HELD_LIST.findall(line):
            used = any(re.search(rf'\b{var}\b', args) for args in calls) or re.search(rf'clearance\(.*\b{var}\b', text)
            if used and '4' in [x.strip() for x in listed.split(',')]:
                found.append(f'{name}:{n}:{var}')
        for _, low, high, var in BUILT_LIST.findall(line):
            if int(low) <= 4 <= int(high) and (name, var) not in KNOWN_BUILT:
                found.append(f'{name}:{n}:{var}')
    return found


class VehicleShotBoxNeighbourTests(unittest.TestCase):
    def test_guard_the_vehicle_type_is_listed_only_by_the_vehicle_shot_ray(self):
        """Object query index 4 is Vehicle (6). Only vehicle_ground.lua's shot ray lists it, and it keeps only what
        blocks WorldDynamic (channel 1), which the box ignores, with the firing hull ignored: so neither a hull's
        own gun nor another's meets the box, and no ground, drive, boarding, camera or sight query finds it."""
        found = []
        roots = [Path(__file__).parent / 'runtime-fixes'] + ([HOST_LUA] if HOST_LUA.is_dir() else [])
        lua = Path(__file__).parent / 'lua'
        if lua.is_dir():
            roots.append(lua)
        for root in roots:
            for path in sorted(root.glob('*.lua')):
                found += vehicle_listings(path.name, path.read_text(encoding='utf-8'))
        self.assertEqual(found, [], 'another object query lists the Vehicle type')
        network = HOST_LUA / 'network.lua'
        if network.is_file():
            # The known loop list: built once, passed only to world_clearance() inside report_refused_move().
            text = network.read_text(encoding='utf-8')
            self.assertEqual(text.count('local channels={};for index=0,31 do channels[#channels+1]=index end'), 1)
            body = text[text.index(' local function report_refused_move('):text.index(' local function peer_clearance(')]
            self.assertIn('return world_clearance(gm,actor,clearance.envelope,result.contact_slop_cm,capsule,channels,root)', body)
            self.assertEqual(body.count('world_clearance('), 1)
            self.assertNotIn('SetActorLocation', body)
            self.assertNotIn('Teleport', body)
        ground = GROUND.read_text(encoding='utf-8')
        self.assertEqual(ground.count('   local types={0,1,2}\n'), 1)
        ground = GROUND.read_text(encoding='utf-8')
        self.assertEqual(ground.count('trace(line,car,ray,from,to,{0,1,2,3,4,5},true,ignore,0,{},true,clear,clear,0)'), 1)
        self.assertEqual(ground.count('   local ignore={car}\n'), 1)
        self.assertEqual(ground.count('   if not blocks(c,1,true) then return end\n'), 1)
        self.assertIn("(shot and (kind==5 or kind==6 or kind==7))", ground)

    @unittest.skipUnless(WEAPON.is_file(), 'host files (T3BackEndServer): registered there')
    def test_guard_a_vehicle_gun_spawns_no_projectile_and_a_passenger_holds_no_weapon(self):
        """A hull's own guns fire rays (vehicle_ground.lua cast, above), never engine projectiles; a passenger
        possesses an empty Engine.Character with no inventory. So no shot of a hull's own crew starts inside its box."""
        weapon = WEAPON.read_text(encoding='utf-8')
        for call in ('SpawnActor', 'FinishSpawningProjectile', 'BeginDeferredActorSpawn'):
            self.assertNotIn(call, weapon)
        seat = (Path(__file__).parent / 'runtime-fixes/vehicle_seat.lua').read_text(encoding='utf-8')
        self.assertIn("local class=StaticFindObject('/Script/Engine.Character')", seat)
        self.assertIn("assert(valid(class) and class:GetFullName()=='Class /Script/Engine.Character','unknown rider class')",
                      seat)

    @unittest.skipUnless(WEAPON.is_file(), 'host files (T3BackEndServer): registered there')
    def test_guard_the_hitscan_check_and_turret_sight_never_list_the_vehicle_type(self):
        """The hitscan host check's cover trace lists WorldStatic only; the base and observation turrets' sight lines
        WorldStatic and WorldDynamic, with the target ignored; both turrets' own sight is LineOfSightTo (Visibility,
        which the box ignores). The box is on Vehicle, so none of them finds it."""
        damage = DAMAGE.read_text(encoding='utf-8')
        self.assertEqual(damage.count('kismet:LineTraceSingleForObjects(shooter,from,to,{0},true,ignored,0,{},true,'
                                      'clearColor,clearColor,0)'), 1)
        spawn = SPAWN.read_text(encoding='utf-8')
        # Vehicle only: the turrets' far head and observation lines, the slow field's step and the flag lines list
        # WorldDynamic, so a box on it would change them (the list on #1645).
        self.assertEqual(spawn.count(' local SHOT_TYPES={6} -- Vehicle only'), 1)
        self.assertNotIn('SHOT_TYPES={0', spawn)
        network = HOST_LUA / 'network.lua'
        if network.is_file():
            text = network.read_text(encoding='utf-8')
            self.assertEqual(text.count(' local objects={0,1} -- WorldStatic and WorldDynamic\n'), 1)
            self.assertEqual(text.count('sys:LineTraceSingleForObjects(turret,start,head,objects,true,{turret,target}'), 1)
            self.assertEqual(text.count('sys:LineTraceSingleForObjects(turret,start,finish,objects,true,{turret,target}'), 1)

    def test_undo_proof_held_and_built_lists_are_found(self):
        """A list covering Vehicle held in a variable or built by a loop is found like one on the call line."""
        held = "local types={0,1,4}\nlocal hit=kismet:LineTraceSingleForObjects(a,b,c,types,true,{},0,{},true)\n"
        self.assertEqual(vehicle_listings('x.lua', held), ['x.lua:1:types'])
        built = "local list={};for i=0,31 do list[#list+1]=i end\nsys:SphereOverlapActors(w,p,r,list,nil,{},out)\n"
        self.assertEqual(vehicle_listings('x.lua', built), ['x.lua:1:list'])
        self.assertEqual(vehicle_listings('x.lua', "local list={};for i=0,3 do list[#list+1]=i end\n"), [])
        self.assertEqual(vehicle_listings('network.lua', "local channels={};for index=0,31 do channels[#channels+1]=index end\n"), [])

    def test_undo_proof_the_neighbour_guards_fail_on_a_vehicle_listing(self):
        line = "   return kismet:LineTraceSingleForObjects(shooter,from,to,{0,4},true,ignored,0,{},true,clearColor,clearColor,0)"
        m = OBJECT_CALL.search(line)
        self.assertIn('4', [x.strip() for listed in re.findall(r'\{([0-9 ,]+)\}', m.group(1)) for x in listed.split(',')])


# FIX(test-lines-null-reads) T3BackEndServer#1656: engine-like fakes for vehicle_spawn.lua's shot reads. Any read on
# an invalid object is recorded (the game would crash there, pcall or not); valid() asks only whether it is there.
NULL_LUA = r'''
nullReads={}
NULLMT,nullNames={},setmetatable({},{__mode='k'})
NULLMT.__index=function(o,k)
 nullReads[#nullReads+1]=tostring(nullNames[o])..'.'..tostring(k)
 error('read on a null object: '..tostring(nullNames[o])..'.'..tostring(k),0)
end
function null(name) local o=setmetatable({},NULLMT);nullNames[o]=name;return o end
function gone(o,name) for k in pairs(o) do o[k]=nil end;nullNames[o]=name;setmetatable(o,NULLMT) end
'''
ENGINE_VALID = ("  valid=function(o) return o~=nil and not o.dead end,\n",
                "  valid=function(o) return o~=nil and getmetatable(o)~=NULLMT and not rawget(o,'dead') end,\n")
NO_MESH = r'''
local find=StaticFindObject
function StaticFindObject(path)
 if path:gsub('%.Default__([%w_]+)$','.%1')==CHARACTER then return {Mesh=null('body mesh')} end
 return find(path)
end
'''
KEEP_PARTS = r'''
made={}
local find=StaticFindObject
function StaticFindObject(path)
 local o=find(path)
 if o and o.Mesh then made[#made+1]=o.Mesh end
 if o and o.GetCollisionComp then
  local get=o.GetCollisionComp
  o.GetCollisionComp=function(self) local p=get(self);made[#made+1]=p;return p end
 end
 return o
end
'''
PARTS_GONE = "for i,p in ipairs(made) do gone(p,'class part '..i) end\nchannels[DISC]=20\nanswers()\n"
NULL_SPAWN_GUARDS = {
    'the body mesh': ("    assert(valid(part),'body mesh unavailable')\n", ""),
    # vehicle-shot-box (#1645): the stored body mesh part is no longer read after its first read (the shot box's
    # answers are its own, no copy of the mesh's), so there is no read left for that check to keep.
    'the stored class parts': ("   if valid(part) then -- test-lines-null-reads\n", "   if true then\n"),
}


class ShotReadNullTests(unittest.TestCase):
    """FIX(test-lines-null-reads) T3BackEndServer#1656 [MUST STAY ACTIVE]: the shot box's reads take nothing from a
    body mesh or a class's collision part that is not there: a default object without its mesh, and parts read at
    the first build that are gone by a later one."""

    def reads(self, before, after='', source=None):
        vm = LuaRuntime()
        vm.globals().factory = vm.execute(source or SPAWN.read_text(encoding='utf-8'))
        vm.globals().CHARACTER = CHARACTER
        vm.globals().DISC = DISC
        vm.execute(NULL_LUA)
        self.assertEqual(FIXTURE.count(ENGINE_VALID[0]), 1)
        vm.execute(FIXTURE.replace(*ENGINE_VALID))
        table = vm.globals().channels
        for path in classes_in(SPAWN.read_text(encoding='utf-8')):
            table[path] = None if path == DISC else 14
        vm.execute(before)
        try:
            vm.execute('start();answers()\n' + after)
        except LuaError as e:  # a read no pcall caught: the crash as well
            return [str(e)], vm
        return list(vm.globals().nullReads.values()), vm

    def test_guard_no_read_from_a_body_mesh_or_class_part_that_is_gone(self):
        got, vm = self.reads(NO_MESH)
        self.assertEqual(got, [])
        self.assertTrue(vm.eval('built[1].shot==nil'), 'a shot box without the body mesh')
        got, vm = self.reads(KEEP_PARTS, PARTS_GONE)
        self.assertEqual(got, [])

    def test_undo_proof_each_null_guard_fails_without_it(self):
        text = SPAWN.read_text(encoding='utf-8')
        for name, (old, new) in NULL_SPAWN_GUARDS.items():
            with self.subTest(name):
                self.assertEqual(text.count(old), 1, name)
                undone = text.replace(old, new, 1)
                got = self.reads(NO_MESH, '', undone)[0] + self.reads(KEEP_PARTS, PARTS_GONE, undone)[0]
                self.assertNotEqual(got, [], name)
