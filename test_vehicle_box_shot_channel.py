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
reports,capsuleChanges={},0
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
-- The body mesh's answer to each channel (vehicle-shot-box): block, unless a test says otherwise.
meshAnswers={}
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
  GetCollisionResponseToChannel=function(_,n) return n==2 and 1 or 2 end} end}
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
  report=function(line) reports[#reports+1]=line end,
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
        self.assertEqual(reports, ['VEHICLE_BOX_SHOT|ready|blocked=1,14,23,27|read=30|unread=-|box_channel=2'
                                   '|meets=block:0,overlap:30,ignore:0'
                                   '|shot_box=18|shot_answers=1:2,14:2,23:2,27:2|shot_meets=block:30,overlap:0,ignore:0'])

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
                                   '|shot_box=18|shot_answers=20:2|shot_meets=block:29,overlap:0,ignore:0'])
        # The disc's class arrives: the next build reads it, and the boxes built before block it too.
        self.vm.globals().channels[DISC] = 14
        self.vm.execute('answers()')
        self.assertEqual(self.vm.eval('all()'), ' '.join([self.expected((14, 20))] * 3))
        self.assertEqual(list(self.vm.globals().reports.values())[1:],
                         ['VEHICLE_BOX_SHOT|added|blocked=14,20|read=30|unread=-|box_channel=2'
                          '|meets=block:0,overlap:30,ignore:0'
                          '|shot_box=18|shot_answers=14:2,20:2|shot_meets=block:30,overlap:0,ignore:0'])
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


# FIX(vehicle-shot-box) T3BackEndServer#1645: the channels above did not stop a disc in game (GS01 .007): 14 of the 20
# read classes ignore the hull box's channel (Pawn), and the engine stops a shot only when both sides block. Each shape
# gets a shot box on the body mesh's channel, which shots do block, answering only shots, as the body mesh does.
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

    def built(self, source=None, **mesh):
        self.vm = None
        vm_channels = self.every(BP_Projectile_Topaz_Thumper_C=27)
        got, reports, capsule = self.boxes(vm_channels, source, mesh=18, binds=0)
        vm = self.vm
        for ch, answer in mesh.items():
            vm.eval('(function(ch,a) meshAnswers[ch]=a end)')(int(ch[2:]), answer)
        vm.execute('answers()')
        return vm, list(vm.globals().reports.values())

    def check_shape(self, source=None):
        vm, reports = self.built(source, ch27=1)
        self.assertTrue(vm.eval('built[1].shot~=nil'), 'no shot box was built')
        self.assertEqual(self.shot_row('built[1]'), self.answering({14: 2, 27: 1}),
                         'the shot box answers something other than the projectile channels, as the body mesh does')
        self.assertEqual(vm.eval('built[1].shot.type'), 18, "the shot box is not on the body mesh's channel")
        self.assertIs(vm.eval('built[1].shot.overlaps'), False, 'the shot box makes overlap events')
        self.assertEqual(vm.eval('built[1].shot.mode'), 1, 'the shot box is not query only')
        self.assertTrue(vm.eval('built[1].shot.extent==built[1].box.extent'), 'the shot box has another size')
        self.assertTrue(vm.eval('built[1].shot.place.Translation==built[1].box.place.Translation'
                                ' and built[1].shot.parent==built[1].box.parent'), 'the shot box is elsewhere')
        self.assertTrue(vm.eval('built[1].record.boxes[1].shot==built[1].shot'), 'the record does not name it')
        self.assertEqual(vm.eval('row(built[1])'), self.expected((14, 27)), 'the hull box changed')
        self.assertEqual(vm.globals().capsuleChanges, 0)
        self.assertTrue(reports[0].endswith('|shot_box=18|shot_answers=14:2,27:1|shot_meets=block:30,overlap:0,ignore:0'),
                        reports)

    def test_guard_each_shape_gets_a_shot_box_answering_shots_as_the_body_mesh(self):
        self.check_shape()

    def check_unread(self, source=None):
        vm, reports = self.built(source, ch14='unread')
        self.assertTrue(vm.eval('built[1].shot==nil'), 'a shot box was built on a guessed profile')
        self.assertEqual(vm.eval('row(built[1])'), self.expected((14, 27)), 'the hull box changed')
        self.assertIn('|shot_box=unavailable|shot_answers=-|', reports[0])

    def test_guard_without_the_body_mesh_profile_no_shot_box_is_built(self):
        self.check_unread()
        channels = self.every()
        self.boxes(channels, mesh=None)
        self.assertTrue(self.vm.eval('built[1].shot==nil'), 'a shot box was built without the body mesh channel')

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
            (self.check_shape, '    s:SetGenerateOverlapEvents(false)\n', ''),
            (self.check_shape, '    s:SetCollisionResponseToAllChannels(0)\n', ''),
            (self.check_shape, '    s:SetCollisionObjectType(shots.mesh)\n', ''),
            (self.check_unread, '   if not (ok and (answer==0 or answer==1 or answer==2)) then return end\n', ''),
            (self.check_late, '         for ch,a in pairs(answers) do c:SetCollisionResponseToChannel(ch,a) end\n', ''),
            (self.check_late, 'if valid(c) and same(p,c:GetOwner()) then', 'if valid(c) then'),
            (self.check_failed, '    if not fine then\n', '    if false then\n'),
        ]
        for check, line, undone in cases:
            with self.subTest(line=line.strip()):
                self.assertEqual(source.count(line), 1)
                with self.assertRaises(AssertionError):
                    check(source.replace(line, undone))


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
    'the stored body mesh': ("  if not (shots.mesh and valid(part)) then return end -- test-lines-null-reads",
                             "  if not (shots.mesh and part) then return end"),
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
