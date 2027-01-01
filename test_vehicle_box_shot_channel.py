"""FIX(vehicle-box-shot-channel) T3BackEndServer#1645: hull boxes block each projectile class's own channel.

vehicle_spawn.lua is the same file on the host and in every Starter (shared-contracts.json), and both build their
boxes in build(), so these guards hold for both sides.
"""

from pathlib import Path
import re
import unittest

from lupa.lua54 import LuaRuntime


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
 function c:GetCollisionObjectType() return 2 end
 function c:GetCollisionResponseToChannel(ch)
  if self.responses[ch]~=nil then return self.responses[ch] end
  return capsuleAnswer(ch)
 end
 function c:K2_AttachToComponent(parent) self.parent=parent;return true end
 function c:K2_DestroyComponent() self.dead=true end
 function c:SetBoxExtent() owner.box=self end
 function c:SetMobility() end
 function c:K2_SetRelativeRotation() end
 function c:K2_SetRelativeTransform() end
 function c:SetCollisionObjectType() end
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
function LoadAsset(path) loads=loads+1;error('loading stalls the frame') end
function StaticFindObject(path)
 local base=path:gsub('%.Default__([%w_]+)$','.%1')
 if base==CHARACTER then
  if meshChannel==nil then return nil end
  return {Mesh={GetCollisionObjectType=function() return meshChannel end}}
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
 assert(service.bind_replica(a,'grav_cycle'))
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
                                   '|meets=block:0,overlap:30,ignore:0'])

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
                                   '|box_channel=2|meets=block:0,overlap:29,ignore:0'])
        # The disc's class arrives: the next build reads it, and the boxes built before block it too.
        self.vm.globals().channels[DISC] = 14
        self.vm.execute('answers()')
        self.assertEqual(self.vm.eval('all()'), ' '.join([self.expected((14, 20))] * 3))
        self.assertEqual(list(self.vm.globals().reports.values())[1:],
                         ['VEHICLE_BOX_SHOT|added|blocked=14,20|read=30|unread=-|box_channel=2'
                          '|meets=block:0,overlap:30,ignore:0'])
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
