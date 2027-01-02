"""Seated riders on the pack's rider place, sitting in the pack's clips (T3BackEndServer#1452, #1121).

FIX(vehicle-rider-pose): the contract's rider block, the shared vehicle_model.lua's capsule for it and every Starter's
clip (vehicle_station.lua), with fake engine objects. The host's seat (vehicle_seat.lua) is tested in the backend.
"""
import copy
from pathlib import Path
import re
import unittest
from unittest import mock

from lupa.lua54 import LuaError, LuaRuntime

import asset_pack_contract as apc
import test_asset_packs as packs
import test_vehicle_rider_look as look

ROOT = Path(__file__).resolve().parent
MODEL = ROOT / 'runtime-fixes/vehicle_model.lua'
STATION = ROOT / 'runtime-fixes/vehicle_station.lua'
SHAPES = ROOT / 'runtime-fixes/asset_pack_shapes.lua'

REST = [{'bone': 'pelvis', 'position': [0.0, 0.0, 100.0]}, {'bone': 'spine', 'position': [0.0, 0.0, 120.0]},
        {'bone': 'head', 'position': [0.0, 0.0, 170.0]}]
SKELETON = [{'name': 'Root', 'parent': None, 'location': [0.0, 0.0, 0.0], 'rotation': [0.0, 0.0, 0.0]},
            {'name': 'Passenger', 'parent': 'Root', 'location': [0.0, -50.0, 100.0], 'rotation': [0.0, 0.0, 0.0]}]
# The Grav Cycle's rear socket: its own offset (340 up) and half turn are what lift today's rider (#1121).
SOCKET = {'name': 'Seat_Rear', 'bone': 'Passenger', 'location': [0.0, 0.0, 340.0], 'rotation': [0.0, 180.0, 0.0]}


def rear_row():
    return {'socket': 'Seat_Rear', 'visible': True, 'offset': [1.0, 2.0, 3.0], 'pose': {
        'format': 'milf-rider-1', 'place': {'on': 'bone', 'origin': 'mesh', 'offset': [5.0, 6.0, 7.0]},
        'sets': [{'armor_type': 2, 'team_type': None, 'clips': [
                     {'asset': '/Game/V/A_Rider_Heavy_Back', 'at': {'flat': .5}, 'when': {'input': 'forward_speed',
                                                                                         'lt': -10}},
                     {'asset': '/Game/V/A_Rider_Heavy_Fwd', 'at': {'left': 0, 'flat': .5, 'right': 1}}]},
                 {'armor_type': None, 'team_type': None, 'clips': [
                     {'asset': '/Game/V/A_Rider_Fwd', 'at': {'flat': 0}}]}]}}


def rider_model():
    return {'rider': {'format': 'milf-rider-1', 'faces': '+Y', 'cm_per_unit': 1.92, 'rest': copy.deepcopy(REST)}}


class ContractRiderTests(unittest.TestCase):
    def rider(self, row=None, model=None):
        return apc._rider({'skeleton': SKELETON}, rider_model() if model is None else model, SOCKET,
                          rear_row() if row is None else row)

    def test_guard_the_rider_place_is_the_seat_bone_and_the_pose_offset_never_the_socket(self):
        """FIX(vehicle-rider-pose) #1452, #1121: bone chain, then pose.place.offset; the socket's 340 up and half turn
        stay out. Today's seat place keeps them."""
        rider = self.rider()
        self.assertEqual(rider['location'], [5.0, -44.0, 107.0])
        # vehicle-rider-facing: the +Y player mesh turned back onto the bone's +X.
        self.assertEqual(rider['rotation'], [0.0, -90.0, 0.0])
        today = apc._seat_place({'skeleton': SKELETON}, SOCKET, rear_row())
        self.assertGreater(today['location'][2] - rider['location'][2], 300)
        self.assertEqual([c['asset'] for c in rider['sets'][0]['clips']],
                         ['/Game/V/A_Rider_Heavy_Back', '/Game/V/A_Rider_Heavy_Fwd'])
        self.assertEqual(rider['sets'][0]['clips'][0]['when'], {'input': 'forward_speed', 'lt': -10})
        self.assertEqual((rider['sets'][0]['armor'], rider['sets'][1]['armor']), (2, None))
        self.assertEqual(rider['sets'][0]['clips'][1]['at'], .5)
        self.assertEqual(rider['check'], {'scale': 1.92, 'rest': REST})

    def test_guard_a_seat_without_the_format_or_out_of_shape_keeps_todays_place_and_no_rider(self):
        """FIX(vehicle-rider-pose) #1452: no rider block, so place and pose both stay as today."""
        def row(change):
            r = rear_row()
            change(r)
            return r
        cases = {
            'pack before #886': row(lambda r: r.pop('pose')),
            'another format': row(lambda r: r['pose'].update(format='milf-rider-2')),
            'hidden seat': row(lambda r: r.update(visible=False)),
            'place on the socket': row(lambda r: r['pose']['place'].update(on='socket')),
            'no offset': row(lambda r: r['pose']['place'].pop('offset')),
            'clip outside /Game': row(lambda r: r['pose']['sets'][1]['clips'][0].update(asset='/Engine/X')),
            'no flat frame': row(lambda r: r['pose']['sets'][1]['clips'][0].update(at={'left': 0})),
            'no clip without when': row(lambda r: r['pose']['sets'][1]['clips'][0].update(when={'input': 'boost'})),
            'unknown armor': row(lambda r: r['pose']['sets'][0].update(armor_type=3)),
            'no sets': row(lambda r: r['pose'].update(sets=[])),
        }
        for name, r in cases.items():
            with self.subTest(name):
                self.assertIsNone(self.rider(row=r))
        for name, model in {'no model.rider': {}, 'faces +X': {'rider': dict(rider_model()['rider'], faces='+X')},
                            'two bones': {'rider': dict(rider_model()['rider'], rest=REST[:2])},
                            'no scale': {'rider': dict(rider_model()['rider'], cm_per_unit=0)}}.items():
            with self.subTest(name):
                self.assertIsNone(self.rider(model=model))


    # FIX(vehicle-rider-facing) #1452: the rider's mesh faces +Y; its front goes on the seat bone's front (+X), on a
    # tilted and turned bone too, and its up on the bone's up.
    def facing(self):
        tilted = copy.deepcopy(SKELETON)
        tilted[1]['rotation'] = [12.0, 35.0, -7.0]
        rider = apc._rider({'skeleton': tilted}, rider_model(), SOCKET, rear_row())
        mesh, bone = apc._rotator_quat(rider['rotation']), apc._rotator_quat(tilted[1]['rotation'])
        return ([apc._rotate(mesh, v) for v in ((0, 1, 0), (0, 0, 1))],
                [apc._rotate(bone, v) for v in ((1, 0, 0), (0, 0, 1))])

    def test_guard_the_riders_front_is_the_seat_bones_front(self):
        """FIX(vehicle-rider-facing) #1452: .005 sat every rider turned 90 degrees to the right."""
        got, want = self.facing()
        for g, w in zip(got, want):
            for a, b in zip(g, w):
                self.assertAlmostEqual(a, b, places=3)

    def test_undo_proof_the_facing_guard_fails_on_the_bones_plain_turn(self):
        with mock.patch.dict(apc.RIDER_FACES, {'+Y': (0.0, 0.0, 0.0)}):
            got, want = self.facing()
        self.assertGreater(max(abs(a - b) for a, b in zip(got[0], want[0])), 1)

    def test_guard_the_vehicle_rows_carry_the_rider_block(self):
        """FIX(vehicle-rider-pose) #1452: _vehicle_options hands each gated seat its rider block, the seat bone's
        frame (5, 0, 20, turned 90) plus the pose offset, and leaves place and visible as they were."""
        extra = {'pose': rear_row()['pose']}
        plain = packs.SeatFieldsContractTest().choices({})
        with mock.patch.object(apc, '_rider_check', return_value={'scale': 2.0, 'rest': REST}):
            seats = packs.SeatFieldsContractTest().choices(extra)
        for role in apc.VEHICLE_SEATS:
            with self.subTest(role):
                seat = seats[role]['Seat_Driver']
                for got, want in zip(seat['rider']['location'], (-1.0, 5.0, 27.0)):
                    self.assertAlmostEqual(got, want, places=3)
                self.assertEqual((seat['place'], seat['visible']),
                                 (plain[role]['Seat_Driver']['place'], plain[role]['Seat_Driver']['visible']))
                self.assertNotIn('rider', plain[role]['Seat_Driver'])
                for name in apc.VEHICLE_SEATS[role][1:]:
                    self.assertNotIn('rider', seats[role][name])


# The shared vehicle_model.lua's rider capsule. A body whose mesh sits 90 cm down, nudged (3, 4) and turned -90 (the
# usual third-person mesh), and three player bones in reference pose.
MODEL_FIXTURE = r"""
function FName(n) return {ToString=function() return n end} end
local function obj(name)
 local o={name=name}
 function o:GetAddress() return self end
 function o:GetFullName() return self.name end
 return o
end
function mesh(moved)
 local m=obj('Mesh')
 local index={pelvis=0,spine=1,head=2}
 local parent={spine='pelvis',head='spine'}
 local local_={[0]={0,0,100},[1]={0,0,20},[2]={0,0,moved and 52 or 50}}
 function m:GetBoneIndex(n) return index[n:ToString()] or -1 end
 function m:GetParentBone(n) return FName(parent[n:ToString()] or 'None') end
 function m:GetRefPoseTransform(i)
  local t=local_[i]
  return {Translation={X=t[1],Y=t[2],Z=t[3]},Rotation={X=0,Y=0,Z=0,W=1}}
 end
 return m
end
function walker(m)
 local b=obj('Body');b.Mesh=m or mesh()
 function b:GetMesh3P() return self.Mesh end
 function b:GetBaseTranslationOffset() return {X=3,Y=4,Z=-90} end
 function b:GetBaseRotationOffsetRotator() return {Pitch=0,Yaw=-90,Roll=0} end
 return b
end
rest={{bone='pelvis',position={0,0,100}},{bone='spine',position={0,0,120}},{bone='head',position={0,0,170}}}
choice={spec={role='grav_cycle',scale=1.92},seats={
 Seat_Driver={name='Seat_Driver',bone='Driver',visible=true,place={location={0,0,40},rotation={0,0,0}},
  rider={location={10,20,50},rotation={0,90,0},sets={},check={scale=1.92,rest=rest}}},
 Seat_Rear={name='Seat_Rear',bone='Passenger',visible=true,place={location={0,-60,200},rotation={0,180,0}}}}}
model=factory({choice=choice,valid=function(o) return o~=nil end})
-- Unreal's yaw turn of a vector, independent of the model's own maths.
function yawed(yaw,v)
 local a=math.rad(yaw)
 return {v[1]*math.cos(a)-v[2]*math.sin(a),v[1]*math.sin(a)+v[2]*math.cos(a),v[3]}
end
function near(a,b) return math.abs(a-b)<1e-6 end
"""


class ModelRiderTests(unittest.TestCase):
    def lua(self, source=None):
        vm = LuaRuntime()
        vm.globals().factory = vm.execute(source or MODEL.read_text('utf-8'))
        vm.execute(MODEL_FIXTURE)
        return vm.execute

    HIT_IS_DRAWN = """
        local at=model.seatPlace(false)
        assert(at.location[1]==0 and at.location[3]==40*1.92,"today's place changed")
        local r=at.rider
        assert(near(r.location[1],20*1.92) and near(r.location[2],-10*1.92) and near(r.location[3],50*1.92))
        assert(near(r.rotation[2],0),'rider turn')
        local capsule,why=model.riderCapsule(false,walker())
        assert(capsule,why)
        -- The place hit (the capsule) carries the drawn mesh: capsule, then the body's own mesh offset and turn.
        local mo=yawed(capsule.rotation[2],{3,4,-90})
        for i=1,3 do assert(near(capsule.location[i]+mo[i],r.location[i]),'mesh origin off the rider place') end
        assert(near(capsule.rotation[1],0) and near(capsule.rotation[3],0) and near(capsule.rotation[2]-90,r.rotation[2]))
        assert(model.seatPlace(true).rider==nil and select(2,model.riderCapsule(true,walker()))=='no_rider')
    """

    def test_guard_the_capsule_puts_the_drawn_mesh_origin_on_the_rider_place(self):
        """FIX(vehicle-rider-pose) #1452: for each visible seat with a rider, the place hit and the place drawn are
        the same: the capsule composed with the body's mesh offset lands on the rider place, turned as it."""
        self.lua()(self.HIT_IS_DRAWN)

    def test_guard_a_failed_check_gives_no_capsule_and_says_why(self):
        """FIX(vehicle-rider-pose) #1452: a moved or missing bone, another scale or a 3P mesh that isn't the body's
        Mesh gives no capsule: the host keeps today's place, so every Starter keeps today's pose."""
        self.lua()("""
            local function why(b) local c,w=model.riderCapsule(false,b);assert(c==nil);return w end
            assert(why(walker(mesh(true)))=='bone_moved')
            local m=mesh();local get=m.GetBoneIndex
            function m:GetBoneIndex(n) if n:ToString()=='head' then return -1 end return get(self,n) end
            assert(why(walker(m))=='bone_missing')
            local b=walker();function b:GetMesh3P() return mesh() end
            assert(why(b)=='mesh')
            b=walker();function b:GetBaseRotationOffsetRotator() error('unreadable') end
            assert(why(b)=='unread')
            choice.spec.scale=2.5;model=factory({choice=choice,valid=function(o) return o~=nil end})
            assert(why(walker())=='scale')
        """)

    def test_undo_proof_the_model_guard_fails_without_the_rider(self):
        source = MODEL.read_text('utf-8')
        undone = source.replace("rider=seat.visible==true and rider or nil}", "rider=nil}", 1)
        self.assertNotEqual(source, undone)
        with self.assertRaises(Exception):
            self.lua(undone)(self.HIT_IS_DRAWN)


# Every Starter: the shared vehicle_station.lua with test_vehicle_rider_look.py's fixture, a Grav Cycle whose driver
# seat has a rider block, and a heavy walker whose mesh passes the checks.
STARTER = r"""
function FName(n) return {ToString=function() return n end} end
rest={{bone='pelvis',position={0,0,100}},{bone='spine',position={0,0,120}},{bone='head',position={0,0,170}}}
local c=row('grav_cycle',30,40)
-- The fixture's scale is 2: today's driver place is (60, 0, 0) on the capsule, the rider place too, 90 cm higher
-- for the capsule once the mesh offset is taken off.
c.seats.Seat_Driver.rider={location={0,30,0},rotation={0,90,0},check={scale=2,rest=rest},sets={
 {armor=2,clips={{asset='/Game/V/A_Rider_Heavy_Back',at=.25,when={input='forward_speed',lt=-10}},
                 {asset='/Game/V/A_Rider_Heavy_Fwd',at=.5}}},
 {clips={{asset='/Game/V/A_Rider_Fwd',at=0}}}}}
local native=make_model
make_model=function(e) e.valid=env.valid;return native(e) end
setup({c})
heavy=true
function walker:GetClass()
 local k=heavy and 'Heavy' or 'Light'
 return {GetFullName=function() return 'BlueprintGeneratedClass /Game/P/BP_TopazCharacter_'..k..'.BP_TopazCharacter_'..k..'_C' end}
end
function walker:GetBaseTranslationOffset() return {X=0,Y=0,Z=-90} end
function walker:GetBaseRotationOffsetRotator() return {Pitch=0,Yaw=-90,Roll=0} end
local index={pelvis=0,spine=1,head=2}
local parent={spine='pelvis',head='spine'}
local bones={[0]={0,0,100},[1]={0,0,20},[2]={0,0,50}}
function mesh:GetBoneIndex(n) return index[n:ToString()] or -1 end
function mesh:GetParentBone(n) return FName(parent[n:ToString()] or 'None') end
function mesh:GetRefPoseTransform(i)
 local t=bones[i];return {Translation={X=t[1],Y=t[2],Z=t[3]},Rotation={X=0,Y=0,Z=0,W=1}}
end
mesh.mode=0
function mesh:GetAnimationMode() return self.mode end
function mesh:SetAnimationMode(m,init) assert(init==true);self.mode=m;self.modes=(self.modes or 0)+1 end
function mesh:SetAnimation(a) self.anim=a end
function mesh:Stop() self.stopped=true end
function mesh:SetPosition(p,notify) assert(notify==false);self.at=p end
clips={}
function env.load(full)
 local a={name='AnimSequence '..full}
 function a:GetFullName() return self.name end
 function a:GetAddress() return self end
 clips[#clips+1]=full
 return a
end
local find=StaticFindObject
function StaticFindObject(path) if path:find('^/Game/') then return nil end return find(path) end
function g:GetVelocity() return {X=speed or 0,Y=0,Z=0} end
function g:K2_GetActorRotation() return {Pitch=0,Yaw=0,Roll=0} end
-- The capsule offset the host gives this body: the rider place (60, 0, 0 on the capsule) less the turned mesh offset.
function seated() aboard('Driver',0);walker.RootComponent.RelativeLocation={X=60,Y=0,Z=90} end
function sitting(asset,at)
 return mesh.mode==1 and mesh.anim and mesh.anim.name=='AnimSequence '..asset and mesh.at==at and mesh.stopped
end
"""


# How a body can fail its first read: each fails while `ready` is false.
NOT_READY = {
    'mesh': "local m3=walker.GetMesh3P;local other=component(walker,true)\n"
            "function walker:GetMesh3P() if not ready then return other end;return m3(self) end",
    'unread': "local r=walker.GetBaseRotationOffsetRotator\n"
              "function walker:GetBaseRotationOffsetRotator(...) if not ready then error('busy') end"
              ";return r(self,...) end",
    'bone_moved': "local get=mesh.GetRefPoseTransform\n"
                  "function mesh:GetRefPoseTransform(i) local t=get(self,i)\n"
                  " if not ready and i==2 then t.Translation.Z=55 end;return t end",
    'bone_missing': "local gb=mesh.GetBoneIndex\n"
                    "function mesh:GetBoneIndex(n) if not ready and n:ToString()=='head' then"
                    " return -1 end;return gb(self,n) end",
}
# Counts riderCapsule() reads; set before the first scan builds the seat rows.
COUNT_READS = """reads=0;ready=false
local mk=make_model
make_model=function(o) local m=mk(o);local rc=m.riderCapsule
 m.riderCapsule=function(...) reads=reads+1;return rc(...) end;return m end
"""


class StarterRiderTests(unittest.TestCase):
    PLAYS = """
        seated();scan()
        assert(sitting('/Game/V/A_Rider_Heavy_Fwd.A_Rider_Heavy_Fwd',.5),'not sitting')
        local modes=mesh.modes;scan();scan();assert(mesh.modes==modes,'played again without a change')
        speed=-30*2;scan();assert(sitting('/Game/V/A_Rider_Heavy_Back.A_Rider_Heavy_Back',.25),'when')
        unhang(walker.RootComponent);scan()
        assert(mesh.mode==0,'the anim blueprint is not back')
    """

    # DeadManWalking on #1452: a seated body must not take its animation from the bike's speed.
    SPEEDS = """
        seated();scan()
        for _,v in ipairs({0,60,-60,600,-600,6000,-6000,30,0}) do
         speed=v;scan()
         assert(mesh.mode==1,'the anim blueprint (the run) is back at speed '..v)
         if v<=-60 then assert(sitting('/Game/V/A_Rider_Heavy_Back.A_Rider_Heavy_Back',.25),'not held at '..v)
         else assert(sitting('/Game/V/A_Rider_Heavy_Fwd.A_Rider_Heavy_Fwd',.5),'not held at '..v) end
        end
    """

    def load(self, source=None):
        case = look.RiderLookTests()
        case.override = source
        run = case.rider_fixture()
        run(STARTER)
        return run

    def test_guard_a_rider_on_the_rider_place_sits_in_its_clip_until_it_leaves(self):
        """FIX(vehicle-rider-pose) #1452: armor's set, when, held at the flat frame; played only on a change; the
        mesh's own mode back when the rider leaves."""
        self.load()(self.PLAYS)

    def test_guard_every_way_out_puts_the_mesh_mode_back(self):
        """FIX(vehicle-rider-pose) #1452: leaving, the hull gone, the own body back, an error, close, a new mesh."""
        for name, how in {'exit': "unhang(walker.RootComponent);scan()", 'hull gone': "g.dead=true;scan()",
                          'own body back': "pc.Pawn=walker;frame()", 'close': "station.close()",
                          'error': "mesh.SetAnimation=function() error('busy') end;speed=-30*2;scan()",
                          'light body, then a new mesh': "heavy=false;scan();assert(mesh.mode==1 and mesh.at==0);"
                                                         "walker.Mesh=component(walker,true);scan()"}.items():
            with self.subTest(name):
                self.load()("seated();scan();assert(mesh.mode==1)\n" + how + "\nassert(mesh.mode==0,'mode kept')")

    def test_guard_a_rider_at_todays_place_keeps_todays_pose(self):
        """FIX(vehicle-rider-pose) #1452: the host fell back (today's place): no clip, the pose stays as today."""
        self.load()("""
            aboard('Driver',60);scan();scan()
            assert(mesh.mode==0 and not mesh.anim and not mesh.modes and #clips==0)
        """)

    def test_guard_a_rider_the_host_moves_to_the_rider_place_is_matched_and_posed(self):
        """FIX(vehicle-rider-pose) #1452: the host seats a body that isn't ready at today's place and moves it to the
        rider place once it passes (vehicle_seat.lua riderRecheck()): the next scan matches the rider row and poses it."""
        self.load()("""
            aboard('Driver',60);scan();scan()
            assert(mesh.mode==0,'posed at the old place')
            walker.RootComponent.RelativeLocation={X=60,Y=0,Z=90}
            scan()
            assert(mesh.mode==1,'not matched again after the host moved the body')
        """)

    def test_undo_proof_the_moved_rider_guard_fails_without_the_rider_row_match(self):
        source = STATION.read_text('utf-8')
        undone = source.replace("     at=capsule and capsule.location\n", "     at=nil\n", 1)
        self.assertNotEqual(source, undone)
        with self.assertRaisesRegex(Exception, 'not matched again'):
            self.load(undone)("aboard('Driver',60);scan();scan()\n"
                              "walker.RootComponent.RelativeLocation={X=60,Y=0,Z=90};scan()\n"
                              "assert(mesh.mode==1,'not matched again')")

    def test_guard_a_starter_whose_check_fails_keeps_todays_pose_with_one_line(self):
        """FIX(vehicle-rider-pose) #1452: a moved bone on this Starter: no clip, one line."""
        self.load()("""
            local get=mesh.GetRefPoseTransform
            function mesh:GetRefPoseTransform(i) local t=get(self,i);if i==2 then t.Translation.Z=55 end;return t end
            seated();scan();scan()
            local n=0
            for _,s in ipairs(reports) do if s=='VEHICLE_RIDER_POSE|fallback|Seat_Driver|bone_moved' then n=n+1 end end
            assert(mesh.mode==0 and not mesh.anim and n==1)
        """)

    def test_guard_a_body_not_ready_at_its_first_read_is_posed_once_it_is(self):
        """FIX(vehicle-rider-pose) #1452: a 3P mesh that isn't the body's Mesh yet, a skeleton whose seat bone is
        missing or moved, or a part not ready to read can be how the body is now, not its class: no pose that scan;
        matched to its rider seat and posed within about a second of the body being ready."""
        for why, early in NOT_READY.items():
            with self.subTest(why):
                self.load()("ready=false\n" + early + """
                    seated();scan()
                    assert(mesh.mode==0,'posed on a body that was not ready')
                    ready=true
                    for i=1,6 do scan() end
                    assert(mesh.mode==1,'one early read kept the rider unposed')
                """)

    def test_guard_a_body_that_fails_is_read_at_most_once_a_second_and_kept_after_ten(self):
        """FIX(vehicle-rider-pose) #1452: a failed read walks the skeleton, so a body is read at most once per scan
        however many callers ask, then at most once a second; a bone still moved after about 10 s is kept for that
        body; a body that becomes ready is posed and then not read again."""
        self.load()(COUNT_READS + NOT_READY['bone_moved'] + """
            seated();scan()
            assert(reads==1,'read '..reads..' times in one scan')
            for i=1,4 do scan() end
            assert(reads==1,'read again within a second: '..reads)
            for i=1,55 do scan() end
            assert(reads>=10 and reads<=12,'not read about once a second: '..reads)
            local kept=reads
            for i=1,50 do scan() end
            assert(reads==kept,'a bone moved for 10 s was still read: '..kept..' then '..reads)
            assert(mesh.mode==0,'posed a body that never passed')
        """)
        self.load()(COUNT_READS + NOT_READY['bone_moved'] + """
            seated()
            for i=1,10 do scan() end
            ready=true
            for i=1,6 do scan() end
            assert(mesh.mode==1,'not posed once ready')
            assert(reads<=4,'read too often before it passed: '..reads)
            local after=reads
            for i=1,20 do scan() end
            assert(reads==after,'a body that passed was read again')
        """)

    # A body kept after 10 s of a moved bone leaves the seat, is ready, and boards again.
    LEAVES_AND_BOARDS = """
        seated()
        for i=1,60 do scan() end
        local kept=reads
        for i=1,10 do scan() end
        assert(reads==kept,'not kept while seated')
        unhang(walker.RootComponent);for i=1,8 do scan() end
        ready=true
        seated();for i=1,3 do scan() end
        assert(reads==kept+1,'the body that boarded again was not read again: '..kept..' then '..reads)
        assert(mesh.mode==1,'a body that boarded again ready was not posed')
    """

    def test_guard_a_body_that_leaves_the_seat_is_read_again_when_it_boards(self):
        """FIX(vehicle-rider-pose) #1452, #1635 review: a failed read, even one kept after 10 s, is forgotten when the
        body leaves the seat; boarding again reads it once more."""
        self.load()(COUNT_READS + NOT_READY['bone_moved'] + self.LEAVES_AND_BOARDS)

    def test_undo_proof_the_not_ready_guards_fail_without_the_retry_rules(self):
        source = STATION.read_text('utf-8')
        kept = "        if capsule or why=='scale' then\n"
        moved = ("ready=false\n" + NOT_READY['bone_moved'] +
                 "\nseated();scan();ready=true;for i=1,6 do scan() end;assert(mesh.mode==1,'unposed')")
        # af34acb9's rule: a moved bone kept for the class.
        narrower = source.replace(kept, "        if capsule or (why~='mesh' and why~='unread') then\n", 1)
        self.assertNotEqual(source, narrower)
        with self.assertRaisesRegex(Exception, 'unposed'):
            self.load(narrower)(moved)
        undone = source.replace(kept, "        if true then\n", 1)
        self.assertNotEqual(source, undone)
        with self.assertRaisesRegex(Exception, 'unposed'):
            self.load(undone)("ready=false\n" + NOT_READY['unread'] +
                              "\nseated();scan();ready=true;for i=1,6 do scan() end;assert(mesh.mode==1,'unposed')")
        every = source.replace("        if f and (f.kept or now-f.at<1) then return nil end\n", "", 1)
        self.assertNotEqual(source, every)
        with self.assertRaisesRegex(Exception, 'within a second'):
            self.load(every)(COUNT_READS + NOT_READY['bone_moved'] +
                             "\nseated();for i=1,5 do scan() end;assert(reads==1,'read again within a second')")
        # Both places that forget it: the read's own check and the once-a-second sweep.
        stays = source.replace(" or now<f.seen or now-f.seen>1) then f=nil end -- left the seat\n", ") then f=nil end\n", 1)
        stays = stays.replace(" or now<f.seen or now-f.seen>1 then failed[key]=nil end", " then failed[key]=nil end", 1)
        self.assertEqual((source.count("now-f.seen>1"), stays.count("now-f.seen>1")), (2, 0))
        with self.assertRaisesRegex(Exception, 'not read again'):
            self.load(stays)(COUNT_READS + NOT_READY['bone_moved'] + self.LEAVES_AND_BOARDS)
        forever = source.replace("and now-f.first>=10\n", "and false\n", 1)
        self.assertNotEqual(source, forever)
        with self.assertRaisesRegex(Exception, 'still read'):
            self.load(forever)(COUNT_READS + NOT_READY['bone_moved'] + """
                seated();for i=1,60 do scan() end;local kept=reads
                for i=1,50 do scan() end;assert(reads==kept,'still read')""")

    def test_guard_a_seated_rider_never_runs_at_any_hull_speed(self):
        """FIX(vehicle-rider-pose) #1452: the hull's speed only picks between the pack's held clips. The body's own
        anim blueprint, which plays the run from speed, stays off for the whole ride."""
        self.load()(self.SPEEDS)

    def test_undo_proof_the_speed_guard_fails_when_the_anim_blueprint_stays(self):
        source = STATION.read_text('utf-8')
        undone = source.replace("mesh:SetAnimationMode(1,true) -- EAnimationMode 1 = AnimationSingleNode", "", 1)
        self.assertNotEqual(source, undone)
        with self.assertRaises(Exception):
            self.load(undone)(self.SPEEDS)

    def test_undo_proof_the_starter_guard_fails_without_the_clip(self):
        source = STATION.read_text('utf-8')
        undone = source.replace("    poseSync() -- vehicle-rider-pose\n", "", 1)
        self.assertNotEqual(source, undone)
        with self.assertRaises(Exception):
            self.load(undone)(self.PLAYS)


# vehicle-rider-lean: the same Starter, with both riders of a listed Grav Cycle (hull 1) posed, and the copy's lean
# given by a stand-in for vehicle_nozzles.lua's view.cycleLean: which lean (side, copy) and read(), counted.
LEAN = r"""
local c=env.rows.vehicles.choices[1]
c.seats.Seat_Rear.rider={location={0,40,0},rotation={0,90,0},check={scale=2,rest=rest},
                         sets={{clips={{asset='/Game/V/A_Rider_Rear',at=0}}}}}
h.bReplicates=true
function h:GetClass() return {GetFullName=function() return 'Class /Script/Engine.Character' end} end
-- Unreal's FQuat to FRotator, for the fake's RelativeRotation after a transform is written.
local function rotator(q)
 local x,y,z,w=q.X,q.Y,q.Z,q.W
 local test=z*x-w*y
 local yaw=math.deg(math.atan(2*(w*z+x*y),1-2*(y*y+z*z)))
 return {Pitch=math.deg(math.asin(math.max(-1,math.min(1,2*test)))),Yaw=yaw,
         Roll=math.deg(math.atan(-2*(w*x+y*z),1-2*(x*x+y*y)))}
end
writes=0
local function leanable(m)
 m.RelativeRotation={Pitch=0,Yaw=-90,Roll=0}
 m.RelativeScale3D={X=1,Y=1,Z=1}
 function m:K2_SetRelativeTransform(t,sweep,hit,teleport)
  assert(not sweep and teleport and t.Scale3D.X==1)
  writes=writes+1;self.writes=(self.writes or 0)+1
  self.RelativeLocation={X=t.Translation.X,Y=t.Translation.Y,Z=t.Translation.Z}
  self.RelativeRotation=rotator(t.Rotation)
 end
 function m:K2_SetRelativeRotation(r,sweep,hit,teleport)
  assert(not sweep and teleport);self.RelativeRotation={Pitch=r.Pitch,Yaw=r.Yaw,Roll=r.Roll}
 end
end
leanable(mesh)
-- The second rider: q, already on hull 1's Passenger socket, made a heavy walker like the first.
for _,k in ipairs({'GetClass','GetBaseTranslationOffset','GetBaseRotationOffsetRotator'}) do q[k]=walker[k] end
for _,k in ipairs({'GetBoneIndex','GetParentBone','GetRefPoseTransform','GetAnimationMode','SetAnimationMode',
                   'SetAnimation','Stop','SetPosition','GetCollisionEnabled','K2_SetRelativeLocation'}) do
 q.Mesh[k]=mesh[k]
end
q.Mesh.mode,q.Mesh.RelativeLocation=0,{X=3,Y=-2,Z=-83}
leanable(q.Mesh)
function FindAllOf(name) assert(name=='ValCharacter');return {walker,q} end
-- Each capsule's world place: hull 1 at (1000, 500, 200) turned Yaw 90; the capsules' offsets turned with it.
function place(cap)
 function cap:K2_GetComponentRotation() return {Pitch=0,Yaw=90,Roll=0} end
 function cap:K2_GetComponentLocation()
  local r=self.RelativeLocation
  return {X=1000-r.Y,Y=500+r.X,Z=200+r.Z}
 end
end
function ride()
 walker.PlayerState=nil
 seat(walker,h,'Driver');walker.RootComponent.RelativeLocation={X=60,Y=0,Z=90}
 q.RootComponent.RelativeLocation={X=80,Y=0,Z=90}
 place(walker.RootComponent);place(q.RootComponent)
 scan()
 assert(mesh.mode==1 and q.Mesh.mode==1,'not posed')
end
-- The shown part's tilt: Roll 10 per side about the world X, about a pivot 40 cm under the hull's capsule.
calls,reads,side,copyId=0,0,1,'copy-1'
function station.riderLean(id)
 calls=calls+1
 if id~=1 or not side then return end
 local part=copyId
 return {part=part,shown=function() return side~=nil and copyId==part end,read=function()
  reads=reads+1
  return {turn=env.shapes.rotator_quat({0,0,10*side}),pivot={1000,500,160},pitch=0,roll=10*side}
 end}
end
-- Where a rider's mesh must be drawn: its place at rest, in the world, turned about the pivot (and the turn).
function expected(cap,rel,relRot,s)
 local sh=env.shapes
 local at,qb=cap:K2_GetComponentLocation(),sh.rotator_quat({0,90,0})
 local w=sh.rotate(qb,{rel.X,rel.Y,rel.Z})
 local turn=sh.rotator_quat({0,0,10*s})
 local d=sh.rotate(turn,{at.X+w[1]-1000,at.Y+w[2]-500,at.Z+w[3]-160})
 return {1000+d[1],500+d[2],160+d[3]},sh.quat_mul(turn,sh.quat_mul(qb,sh.rotator_quat({relRot.Pitch,relRot.Yaw,relRot.Roll})))
end
function drawn(cap,m)
 local sh=env.shapes
 local at,qb=cap:K2_GetComponentLocation(),sh.rotator_quat({0,90,0})
 local r=m.RelativeLocation
 local w=sh.rotate(qb,{r.X,r.Y,r.Z})
 local rr=m.RelativeRotation
 return {at.X+w[1],at.Y+w[2],at.Z+w[3]},sh.quat_mul(qb,sh.rotator_quat({rr.Pitch,rr.Yaw,rr.Roll}))
end
function leaning(cap,m,s,rel,relRot)
 local wantAt,wantQ=expected(cap,rel or {X=3,Y=-2,Z=-83},relRot or {Pitch=0,Yaw=-90,Roll=0},s)
 local at,qq=drawn(cap,m)
 for i=1,3 do if math.abs(at[i]-wantAt[i])>1e-3 then return false end end
 return math.abs(math.abs(qq.X*wantQ.X+qq.Y*wantQ.Y+qq.Z*wantQ.Z+qq.W*wantQ.W)-1)<1e-9
end
function atRest(m,rel)
 rel=rel or {X=3,Y=-2,Z=-83}
 local r,rr=m.RelativeLocation,m.RelativeRotation
 return math.abs(r.X-rel.X)<1e-6 and math.abs(r.Y-rel.Y)<1e-6 and math.abs(r.Z-rel.Z)<1e-6
    and math.abs(rr.Pitch)<1e-6 and math.abs(rr.Yaw+90)<1e-6 and math.abs(rr.Roll)<1e-6
end
function frame() t=t+.01;station.tick(pc,t) end
"""


class StarterRiderLeanTests(unittest.TestCase):
    """FIX(vehicle-rider-lean) #1452 #1119: both posed riders lean with the copy drawn here, locally."""

    LEANS = """
        ride();local n=writes
        local r=reads;frame()
        assert(leaning(walker.RootComponent,mesh,1) and leaning(q.RootComponent,q.Mesh,1),'not leaning with the copy')
        assert(reads==r+1,'the part was read '..(reads-r)..' times in a frame for both riders')
        local w=writes;frame();frame();scan();assert(writes==w and reads==r+4,'written again without a change')
        side=-1;frame()
        assert(leaning(walker.RootComponent,mesh,-1) and leaning(q.RootComponent,q.Mesh,-1),'not the other side')
        assert(reads==r+5)
        side=nil;frame()
        assert(atRest(mesh) and atRest(q.Mesh),'not back at neutral')
        assert(mesh.mode==1 and q.Mesh.mode==1,'the pose went with the lean')
    """

    def load(self, source=None):
        case = look.RiderLookTests()
        case.override = source
        run = case.rider_fixture()
        run(STARTER)
        case.lua.globals().env.shapes = case.lua.execute(SHAPES.read_text('utf-8'))
        run(LEAN)
        return run

    def test_guard_both_riders_lean_with_the_copy_and_come_back_at_neutral(self):
        """The copy's lean, read once a frame for both riders, turns each rider's own mesh about the copy's pivot;
        written only on a change; put back exactly at neutral, the pose kept."""
        self.load()(self.LEANS)

    def test_guard_every_way_out_puts_the_mesh_place_back(self):
        """A lost copy, another copy, leaving, the hull gone, the own body back, a new mesh, an error and close."""
        for name, how in {'copy lost': "copyId=nil;side=nil;frame()",
                          'exit': "unhang(walker.RootComponent);scan()",
                          'hull gone': "h.dead=true;scan()",
                          'own body back': "pc.Pawn=walker;frame()",
                          'new mesh': "local old=mesh;walker.Mesh=component(walker,true);scan();mesh=old",
                          'close': "station.close()",
                          'read error': "side=-1;copyId='copy-2';station.riderLean=function() return {part='copy-2',"
                                        "shown=function() return false end,read=function() error('busy') end} end;frame()",
                          'a write that fails after taking effect':
                              "local set=mesh.K2_SetRelativeTransform;side=-1;"
                              "function mesh:K2_SetRelativeTransform(...) set(self,...);error('busy') end;frame()"}.items():
            with self.subTest(name):
                run = self.load()
                run("ride();frame();assert(leaning(walker.RootComponent,mesh,1))\n" + how +
                    "\nassert(atRest(mesh),'the lean stayed')")

    def test_guard_a_stale_seat_or_mesh_is_never_leaned(self):
        """Ownership is checked before each write: a mesh another body owns, a mesh moved off the capsule, a
        capsule off the hull, or a hull the fleet no longer lists for that id."""
        # (what changes, the passenger's writes: the passenger on the same hull still leans, unless the hull is stale)
        for name, (how, other) in {'mesh owner': ("mesh.owner=object('Other')", 1),
                                   'mesh off the capsule': ("mesh.parent=object('Elsewhere')", 1),
                                   'hull not the fleet id': ("rows[1].pawn=object('Another hull')", 'nil'),
                                   'a controller': ("walker.Controller=object('PC2')", 1)}.items():
            with self.subTest(name):
                self.load()("side=nil;ride();" + how + ";side=1;frame()\nassert(atRest(mesh) and not mesh.writes and q.Mesh.writes==" + str(other) + ",'a stale rider leaned')")

    def test_guard_a_place_written_elsewhere_becomes_the_place_under_the_lean(self):
        """Something else puts the mesh (the seat's home): the next scan leans from there, says so once, and
        leaving puts back that place, not the old one."""
        self.load()("""
            ride();frame()
            mesh.RelativeLocation={X=3,Y=-2,Z=-90};scan();scan()
            local rel={X=3,Y=-2,Z=-90}
            assert(leaning(walker.RootComponent,mesh,1,rel),'not leaning from the new place')
            local n=0
            for _,s in ipairs(reports) do if s=='VEHICLE_RIDER_LEAN|moved' then n=n+1 end end
            assert(n==1,'said '..n..' times')
            side=nil;frame();assert(atRest(mesh,rel),'the old place came back')
        """)

    def test_guard_no_lean_without_the_copy(self):
        """The host and a Starter without a drawn copy: no lean is read or written."""
        self.load()("station.riderLean=nil;ride();frame();frame();scan();assert(writes==0 and atRest(mesh))")

    def test_undo_proof_the_lean_guard_fails_without_the_frame_sync(self):
        source = STATION.read_text('utf-8')
        undone = source.replace("   leanSync(scanned) -- vehicle-rider-lean\n", "", 1)
        self.assertNotEqual(source, undone)
        with self.assertRaises(Exception):
            self.load(undone)(self.LEANS)

    def test_undo_proof_the_way_out_guard_fails_without_unlean(self):
        source = STATION.read_text('utf-8')
        undone = source.replace("   pcall(unlean,s) -- vehicle-rider-lean\n", "", 1)
        self.assertNotEqual(source, undone)
        with self.assertRaises(Exception):
            self.load(undone)("ride();frame();unhang(walker.RootComponent);scan()\nassert(atRest(mesh),'the lean stayed')")

    def test_undo_proof_the_stale_guard_fails_without_the_owner_check(self):
        source = STATION.read_text('utf-8')
        undone = source.replace("    if not leanOwner(s) then -- the next scan sees where the rider went\n", "    if false then\n", 1)
        self.assertNotEqual(source, undone)
        with self.assertRaises(Exception):
            self.load(undone)("side=nil;ride();mesh.owner=object('Other');side=1;frame()\nassert(atRest(mesh) and not mesh.writes)")



TILT = r"""
-- Hull 1's capsule H (Yaw hullYaw) centred at (1000, 500, 200), and the model hung on it at O (Yaw offsetYaw: -90 for a
-- Y-forward mesh, 0 for X-forward, vehicle_model.lua offset()), its origin (the pivot) 40 cm under the capsule's
-- centre. A part tilted T on the capsule (its own pitch and roll) is drawn at P = H*T*O; the Grav Cycle's lean copy at
-- H*T*O*L, its bank L on the mesh (Pitch on a Y-forward mesh, Roll on X-forward: vehicle_nozzles.lua bank()).
local sh=env.shapes
hullYaw,offsetYaw=90,-90
function Q(p,y,r) return sh.rotator_quat({p,y,r}) end
function inv(q) return {X=-q.X,Y=-q.Y,Z=-q.Z,W=q.W} end
function mul(...) local q={X=0,Y=0,Z=0,W=1};for _,r in ipairs({...}) do q=sh.quat_mul(q,r) end;return q end
-- Unreal's FQuat to FRotator: what the engine hands back as the part's world rotation.
function rot(q)
 local x,y,z,w=q.X,q.Y,q.Z,q.W
 return {Pitch=math.deg(math.asin(math.max(-1,math.min(1,2*(z*x-w*y))))),Yaw=math.deg(math.atan(2*(w*z+x*y),1-2*(y*y+z*z))),
         Roll=math.deg(math.atan(-2*(w*x+y*z),1-2*(x*x+y*y)))}
end
-- Each rider's capsule hangs on the hull: it turns with H.
function place(cap)
 function cap:K2_GetComponentRotation() return {Pitch=0,Yaw=hullYaw,Roll=0} end
 function cap:K2_GetComponentLocation()
  local r=self.RelativeLocation
  local w=sh.rotate(Q(0,hullYaw,0),{r.X,r.Y,r.Z})
  return {X=1000+w[1],Y=500+w[2],Z=200+w[3]}
 end
end
function drawn(cap,m)
 local at,qb=cap:K2_GetComponentLocation(),Q(0,hullYaw,0)
 local r,rr=m.RelativeLocation,m.RelativeRotation
 local w=sh.rotate(qb,{r.X,r.Y,r.Z})
 return {at.X+w[1],at.Y+w[2],at.Z+w[3]},mul(qb,Q(rr.Pitch,rr.Yaw,rr.Roll))
end
parts={model={id='model-1',T={0,0}},copy={id='copy-1',T={0,0},L=0}}
shownPart='model'
local function tilt(p) return Q(p.T[1],0,p.T[2]) end
local function bank(p) return not p.L and Q(0,0,0) or offsetYaw==0 and Q(0,0,p.L) or Q(p.L,0,0) end
-- vehicle_nozzles.lua view.riderLean()'s read: the part's world rotation, the model's offset and the hull capsule's
-- rotation handed to the shared tilt_of().
function station.riderLean(id)
 if id~=1 or not shownPart then return end
 local p=parts[shownPart]
 return {part=p.id,shown=function() return shownPart~=nil and parts[shownPart]==p end,read=function()
  local P=rot(mul(Q(0,hullYaw,0),tilt(p),Q(0,offsetYaw,0),bank(p)))
  local turn,own=env.shapes.tilt_of(P,{Pitch=0,Yaw=offsetYaw,Roll=0},{Pitch=0,Yaw=hullYaw,Roll=0})
  return {turn=turn,pivot={1000,500,160},pitch=own.pitch,yaw=own.yaw,roll=own.roll}
 end}
end
REST={RelativeLocation={X=3,Y=-2,Z=-83},RelativeRotation={Pitch=0,Yaw=-90,Roll=0}}
-- Where the drawn seat puts a rider, from H, T, O and L alone (never from any Euler yaw): its place at rest, a point
-- fixed on the part while it stood level, turned about the part's origin by the part's tilt in the world,
-- H*T*O*L*O^-1*H^-1. Its place and its turn must both match.
function onSeat(cap,m,p)
 local H,O=Q(0,hullYaw,0),Q(0,offsetYaw,0)
 local W=mul(H,tilt(p),O,bank(p),inv(O),inv(H))
 local restAt,restQ=drawn(cap,REST)
 local d=sh.rotate(W,{restAt[1]-1000,restAt[2]-500,restAt[3]-160})
 local wantQ=mul(W,restQ)
 local at,qq=drawn(cap,m)
 for i,v in ipairs({1000+d[1],500+d[2],160+d[3]}) do
  if math.abs(at[i]-v)>1e-3 then return false end
 end
 return math.abs(math.abs(qq.X*wantQ.X+qq.Y*wantQ.Y+qq.Z*wantQ.Z+qq.W*wantQ.W)-1)<1e-9
end
function both(p,why)
 assert(onSeat(walker.RootComponent,mesh,p),why..': the driver is off the drawn seat')
 assert(onSeat(q.RootComponent,q.Mesh,p),why..': the passenger is off the drawn seat')
end
"""

# vehicle-rider-lean: both model shapes (Y-forward, X-forward) and hull headings either side of and across +-180.
MODELS = (-90, 0)
HEADINGS = (0, 90, 179.5, -179.5, 180, -135)
SHAPES_SOURCE = SHAPES.read_text('utf-8')
TILT_OF_BODY = SHAPES_SOURCE[SHAPES_SOURCE.index(' local function inverse(q) return {X=-q.X'):
                             SHAPES_SOURCE.index('\nend\n', SHAPES_SOURCE.index('local function tilt_of('))]
# The earlier reading, for the undo proof: the part's own Euler yaw taken out, its Euler pitch and roll handed on.
EULER_BODY = """ local heading=rotator_quat({0,part.Yaw,0})
 return quat_mul(rotator_quat({part.Pitch,part.Yaw,part.Roll}),{X=-heading.X,Y=-heading.Y,Z=-heading.Z,W=heading.W}),
        {pitch=part.Pitch,yaw=0,roll=part.Roll}"""


class StarterRiderTiltTests(unittest.TestCase):
    """FIX(vehicle-rider-lean) T3BackEndServer#1654: each rider takes the shown part's whole tilt, as TA's rider hangs on
    the seat socket: its seat point stays on the drawn seat at any bank and pitch, on every part switch, in and out.
    The tilt is the part's from level on its hull, P*O^-1*H^-1, with its own pitch and roll: never the part's Euler
    yaw or Euler pitch and roll, which mix once pitch and roll combine (Grok's review of #1192 / #1655)."""

    STRONG = """
        parts.model.T={25,25}
        ride();both(parts.model,'getting in tilted')
        for _,t in ipairs({{25,10},{25,-10},{-25,10},{-25,-10},{25,-25},{-25,25},{-25,-25},{32,-32},{12,7}}) do
         parts.model.T=t;frame();both(parts.model,'tilt '..t[1]..' '..t[2])
        end
        -- The Grav Cycle's lean copy on the 25 degree nose, both sides, and on a combined tilt.
        parts.copy.T,parts.copy.L={25,0},10;shownPart='copy';frame();both(parts.copy,'the copy, 25 nose, lean 10')
        parts.copy.L=-10;frame();both(parts.copy,'the copy, 25 nose, lean -10')
        parts.copy.T={25,25};frame();both(parts.copy,'the copy on 25/25')
        parts.copy.T={-25,-10};parts.copy.L=10;frame();both(parts.copy,'the copy on -25/-10')
        shownPart='model';frame();both(parts.model,'the model again')
        unhang(walker.RootComponent);scan()
        assert(atRest(mesh),'the tilt stayed on getting out')
        assert(onSeat(q.RootComponent,q.Mesh,parts.model),'the passenger left the seat')
        parts.model.T={0,0};frame();assert(atRest(q.Mesh),'not back at level')
    """
    SWITCH = """
        parts.model.T={4,6};parts.copy.T,parts.copy.L={4,6},10
        ride();frame();both(parts.model,'the model')
        shownPart='copy';frame();both(parts.copy,'the copy shown')
        shownPart='model';frame();both(parts.model,'the model again')
        shownPart='copy';parts.copy.T,parts.copy.L={-8,-4},-10;frame();both(parts.copy,'the copy, the other side')
        shownPart=nil;frame();assert(atRest(mesh) and atRest(q.Mesh),'not back at rest without a part')
    """
    GROUND = """
        parts.model.T={0,10}
        ride();frame()
        for i=1,10 do parts.model.T={i*3,10};frame();both(parts.model,'slope '..i) end
        local w=writes;frame();frame();assert(writes==w,'written again without a change')
    """
    HEADING = """
        parts.model.T={0,0}
        ride();frame();frame();scan()
        assert(writes==0 and atRest(mesh) and atRest(q.Mesh),'a turn alone moved a rider')
        -- A held tilt turned with the hull, across +-180: the tilt is the same, so nothing is written, and both
        -- riders are still on the drawn seat.
        parts.model.T={25,10};frame();local w=writes
        hullYaw=hullYaw+170;frame();frame()
        assert(writes==w,'a turn with a held tilt wrote again')
        both(parts.model,'the held tilt, turned')
    """
    SEATED = """
        parts.model.T={10,10}
        ride();frame();local n=mesh.writes
        mesh.parent=object('Elsewhere');parts.model.T={12,10};frame()
        assert(mesh.writes==n,'a rider off the seat was written between scans')
    """

    def load(self, source=None, shapes=None, offset=-90, heading=90):
        run = StarterRiderLeanTests.load(self, source)
        if shapes is not None:
            run('env.shapes=assert(load([==[' + shapes + ']==]))()')
        run(TILT)
        run('hullYaw,offsetYaw=%r,%r' % (heading, offset))
        return run

    def every(self, script, source=None, shapes=None):
        """The script on both model shapes at every heading; the first failure is raised."""
        for offset in MODELS:
            for heading in HEADINGS:
                with self.subTest(offset=offset, heading=heading):
                    self.load(source, shapes, offset, heading)(script)

    def undone(self, old, new):
        source = STATION.read_text('utf-8')
        self.assertEqual(source.count(old), 1)
        return source.replace(old, new, 1)

    def fails(self, script, source=None, shapes=None):
        """An undo proof: the script fails on at least one model shape and heading."""
        failed = []
        for offset in MODELS:
            for heading in HEADINGS:
                try:
                    self.load(source, shapes, offset, heading)(script)
                except Exception as e:  # noqa: BLE001 - a Lua error or a failed assert both fail the guard
                    failed.append((offset, heading, str(e).splitlines()[0]))
        self.assertTrue(failed, 'the guard still passed without the fix')
        return failed

    def test_guard_the_seat_point_stays_on_the_drawn_seat_at_strong_tilt_in_and_out(self):
        """Up to 32 degrees of bank and pitch, combined both ways (25/25, 25 nose with 10 either side): both riders'
        place and turn are the drawn seat's, from H, T, O and the copy's bank alone, on a Y-forward and an X-forward
        model, at headings across +-180, model and copy; getting out puts the place at rest back; level exactly."""
        self.every(self.STRONG)

    def test_guard_a_switch_between_the_model_and_the_copy_never_jumps(self):
        """The Grav Cycle's lean copy shown or retired between scans: the riders are on the shown part's seat in
        that same frame, with no frame on the other part."""
        self.every(self.SWITCH)

    def test_guard_a_held_tilt_follows_a_change_of_ground(self):
        """#1640: the tilt changes while the same part is shown: each change is written; no change, no write."""
        self.every(self.GROUND)

    def test_guard_a_turn_alone_never_moves_a_rider(self):
        """The heading is never taken: a part turned but level writes nothing, and a held tilt turned with the hull
        writes nothing again and keeps both riders on the seat."""
        self.every(self.HEADING)

    def test_guard_a_rider_off_the_seat_is_not_written_between_scans(self):
        """Between the full checks, a mesh that no longer hangs on its capsule is not written."""
        self.load()(self.SEATED)

    def test_undo_proof_the_seat_guard_fails_when_the_parts_euler_yaw_is_taken_out(self):
        self.assertEqual(SHAPES_SOURCE.count(TILT_OF_BODY), 1)
        failed = self.fails(self.STRONG, shapes=SHAPES_SOURCE.replace(TILT_OF_BODY, EULER_BODY, 1))
        self.assertTrue(any('off the drawn seat' in why for _, _, why in failed), failed[:3])

    def test_undo_proof_the_seat_guard_fails_about_the_wrong_pivot(self):
        undone = self.undone("   local pivot=sh.rotate(back,{f.pivot[1]-at.X,f.pivot[2]-at.Y,f.pivot[3]-at.Z})",
                             "   local pivot={0,0,0}")
        with self.assertRaises(Exception):
            self.load(undone)(self.STRONG)

    def test_undo_proof_the_switch_guard_fails_without_the_shown_check(self):
        undone = self.undone("      if scanned or not (h and h.shown()) then", "      if scanned or not h then")
        with self.assertRaises(Exception):
            self.load(undone)(self.SWITCH)

    def test_undo_proof_the_ground_guard_fails_without_the_tilt_compare(self):
        undone = self.undone("     if l and still(l,f) and", "     if l and l.part==f.part and")
        with self.assertRaises(Exception):
            self.load(undone)(self.GROUND)

    def test_undo_proof_the_heading_guard_fails_without_the_level_check(self):
        undone = self.undone(" or (math.abs(f.pitch)<TILT and math.abs(f.roll)<TILT)", "")
        with self.assertRaises(Exception):
            self.load(undone)(self.HEADING)

    def test_undo_proof_the_seated_guard_fails_without_the_check(self):
        undone = self.undone("   elseif not leanSeated(s) then\n"
                             "    tiltNote('seated|'..tostring(s.id),'refused|not_seated|id='..tostring(s.id))\n"
                             "    return unlean(s)\n   end", "   end")
        with self.assertRaises(Exception):
            self.load(undone)(self.SEATED)

class StarterRiderLeanIdTests(unittest.TestCase):
    """FIX(vehicle-rider-lean-id) T3BackEndServer#1654: a rider posed before the ride was bound leans once it is."""

    # The hull is not in the fleet yet when the riders are posed (the clip loads first); the binding comes with the
    # next scan, with the same clip: both riders must lean on the next frame.
    LATE = """
        local saved=rows[1];rows[1]=nil
        ride()
        frame();assert(atRest(mesh) and atRest(q.Mesh),'leaned without a ride')
        rows[1]=saved;scan();frame()
        assert(leaning(walker.RootComponent,mesh,1) and leaning(q.RootComponent,q.Mesh,1),
               'a rider posed before the ride was bound never leans')
    """

    def test_guard_a_rider_posed_before_the_ride_was_bound_leans_once_it_is(self):
        StarterRiderLeanTests.load(self)(self.LATE)

    def test_undo_proof_the_late_binding_guard_fails_without_the_refresh(self):
        source = STATION.read_text('utf-8')
        old = "      s.hull,s.id=w.hull,w.id\n"
        self.assertEqual(source.count(old), 1)
        with self.assertRaises(Exception):
            StarterRiderLeanTests.load(self, source.replace(old, ''))(self.LATE)


class StarterRiderTiltLineTests(unittest.TestCase):
    """FIX(vehicle-rider-tilt-lines) T3BackEndServer#1654: a test-channel Starter says where a rider's tilt stops."""

    SCENE = """
        env.test_logging=@LOGGING@
        local saved=rows[1];rows[1]=nil
        ride();frame();frame()
        rows[1]=saved;scan();frame();frame()
        mesh.owner=object('Other');side=-1;scan() -- the full owner check runs at a scan
        local got={}
        for _,s in ipairs(reports) do if s:find('^VEHICLE_RIDER_TILT|') then got[#got+1]=s end end
        return table.concat(got,';')
    """

    def lines(self, logging, source=None):
        return StarterRiderLeanTests.load(self, source)(self.SCENE.replace('@LOGGING@', logging))

    def test_guard_a_test_starter_says_where_each_riders_tilt_stops(self):
        got = self.lines('true').split(';')
        self.assertEqual(got[0], 'VEHICLE_RIDER_TILT|sync|riders=2')
        self.assertEqual(got[1], 'VEHICLE_RIDER_TILT|refused|no_id')
        self.assertIn('VEHICLE_RIDER_TILT|read|id=1|pitch=0.00|roll=10.00', got)
        wrote = [line for line in got if line.startswith('VEHICLE_RIDER_TILT|wrote|id=1|pitch=0.00|roll=10.00|place=')]
        self.assertEqual(len(wrote), 1, got)
        self.assertEqual(len([line for line in got if line.startswith('VEHICLE_RIDER_TILT|back|id=1|same=1|')]), 1, got)
        self.assertIn('VEHICLE_RIDER_TILT|refused|owner_mesh_owner|id=1', got)
        self.assertEqual(len(got), len(set(got)), 'a line said twice')
        for line in got:
            self.assertNotIn('Body', line)
            self.assertNotIn('Hull', line)

    def test_guard_a_stable_starter_says_nothing(self):
        self.assertEqual(self.lines('nil'), '')

    def test_guard_the_lines_stop_at_their_cap(self):
        source = STATION.read_text('utf-8')
        self.assertEqual(source.count('  local TILT_LINES,tiltLines,tiltSaid=64,0,{}\n'), 1)
        got = self.lines('true', source.replace('  local TILT_LINES,tiltLines,tiltSaid=64,0,{}\n',
                                                '  local TILT_LINES,tiltLines,tiltSaid=2,0,{}\n'))
        self.assertEqual(got.split(';'), ['VEHICLE_RIDER_TILT|sync|riders=2', 'VEHICLE_RIDER_TILT|refused|no_id'])

    def test_undo_proof_the_line_guards_fail_without_their_parts(self):
        source = STATION.read_text('utf-8')
        cases = (
            (" local function tiltOn() return env.test_logging==true and tiltLines<TILT_LINES end\n",
             " local function tiltOn() return tiltLines<TILT_LINES end\n", 'nil'),
            ("    s.lean.back=true\n", "", 'true'),
            ("   tiltSaid[key]=true\n", "", 'true'),
        )
        for old, new, logging in cases:
            with self.subTest(old.strip()):
                self.assertEqual(source.count(old), 1, old)
                with self.assertRaises((AssertionError, LuaError)):
                    got = self.lines(logging, source.replace(old, new))
                    if logging == 'nil':
                        self.assertEqual(got, '')
                    else:
                        lines = got.split(';')
                        self.assertEqual(len(lines), len(set(lines)))
                        self.assertEqual(len([l for l in lines if '|back|' in l]), 1)



if __name__ == '__main__':
    unittest.main()
