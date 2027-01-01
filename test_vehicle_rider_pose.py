"""Seated riders on the pack's rider place, sitting in the pack's clips (T3BackEndServer#1452, #1121).

FIX(vehicle-rider-pose): the contract's rider block, the shared vehicle_model.lua's capsule for it and every Starter's
clip (vehicle_station.lua), with fake engine objects. The host's seat (vehicle_seat.lua) is tested in the backend.
"""
import copy
from pathlib import Path
import re
import unittest
from unittest import mock

from lupa.lua54 import LuaRuntime

import asset_pack_contract as apc
import test_asset_packs as packs
import test_vehicle_rider_look as look

ROOT = Path(__file__).resolve().parent
MODEL = ROOT / 'runtime-fixes/vehicle_model.lua'
STATION = ROOT / 'runtime-fixes/vehicle_station.lua'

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
        self.assertEqual(rider['rotation'], [0.0, 0.0, 0.0])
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


if __name__ == '__main__':
    unittest.main()
