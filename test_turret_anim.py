"""TA base turret aim and recoil on the pack model (#648, T3BackEndServer#872): the real turret_anim.lua math."""
import json
import math
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

ROOT = Path(__file__).resolve().parent
MODULE = ROOT / 'runtime-fixes/turret_anim.lua'
SHAPES = ROOT / 'runtime-fixes/asset_pack_shapes.lua'

# TA's heavy turret controls as Tribes3MapTool#427 reads them (model.aim), on a two-bone stand-in skeleton: the yaw
# bone at the origin and the pitch bone above it, both in the reference pose.
FIXTURE = r"""
function look(control,bone,limit,enabled,invert)
 return {control=control,bone=bone,look_at_axis='AXIS_X',up_axis='AXIS_Z',invert_look_at_axis=invert,
  allow_rotation={false,false,true},allow_rotation_space='BCS_BoneSpace',
  limit={enabled=enabled,max_angle=limit,outer_max_angle=90,from_ref_pose=false},
  interp_speed=0,blend_in=0.33,blend_out=0.33,strength=1}
end
spec={look_at={look('YawLookAt','Yaw',0,false,false),look('PitchLookAt','Pitch',40,true,false)},
 recoil={{control='GunBarrelRecoil',bone='Barrel',bone_space=true,duration=1.5,
  rotation={amplitude={0,0,0},frequency={0,0,0},phase={0,0,0},phase_start={'ERS_Zero','ERS_Zero','ERS_Zero'}},
  location={amplitude={0,-7,0},frequency={0,10,0},phase={0,7.3825,0},phase_start={'ERS_Zero','ERS_Zero','ERS_Zero'}},
  blend_in=0,blend_out=0,blend_type='ABT_EaseInOutExponent2',strength=1}}}
-- The pitch bone turns about its own Z, so it lies on its side: its Z is the yaw bone's Y.
local side={X=-math.sqrt(.5),Y=0,Z=0,W=math.sqrt(.5)}
function item()
 return {spec=spec,look={{angle=0},{angle=0}},kicks={},
  ref={Yaw={q={X=0,Y=0,Z=0,W=1},p={0,0,0}},Pitch={q=side,p={0,0,18}},Barrel={q=side,p={30,0,18}}},
  below={Yaw={'Yaw','Pitch','Barrel'},Pitch={'Pitch','Barrel'},Barrel={'Barrel'}}}
end
"""


class TurretAimTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        shapes = self.lua.execute(SHAPES.read_text(encoding='utf-8'))
        self.lua.execute(FIXTURE + "\nevents={}")
        env = self.lua.table_from({'valid': self.lua.eval('function(x) return x~=nil end'),
                                   'report': self.lua.eval('function(line) events[#events+1]=line end'),
                                   'rotator_quat': shapes.rotator_quat, 'quat_mul': shapes.quat_mul,
                                   'rotate': shapes.rotate})
        self.module = self.lua.execute(MODULE.read_text(encoding='utf-8'))(env)
        self.identity = self.lua.table_from({'X': 0, 'Y': 0, 'Z': 0, 'W': 1})

    def direction(self, yaw, pitch_byte):
        d, _ = self.module.aim_direction(self.identity, yaw, pitch_byte)
        return [d[1], d[2], d[3]]

    def pose(self, yaw, pitch_byte, item=None, dt=0.016):
        item = item or self.lua.globals().item()
        d, _ = self.module.aim_direction(self.identity, yaw, pitch_byte)
        return item, self.module.solve(item, d, dt)

    def test_remote_view_pitch_is_a_signed_byte_of_360_over_256(self):
        _, up = self.module.aim_direction(self.identity, 0, 32)
        _, down = self.module.aim_direction(self.identity, 0, 224)
        self.assertAlmostEqual(up, 45.0)
        self.assertAlmostEqual(down, -45.0)

    def test_the_yaw_bone_turns_to_the_actor_yaw(self):
        # FIX(turret-model-aim) guard: the yaw bone follows the replicated actor yaw.
        _, pose = self.pose(90, 0)
        barrel = pose['Barrel'].p
        self.assertAlmostEqual(barrel[1], 0.0, places=4)
        self.assertAlmostEqual(barrel[2], 30.0, places=4)

    def test_the_pitch_bone_stops_at_tas_limit(self):
        # FIX(turret-model-aim) guard: TA's PitchLookAt MaxAngle (40) limits the barrel's elevation.
        _, pose = self.pose(0, 64)  # 90 degrees up
        barrel, pivot = pose['Barrel'].p, pose['Pitch'].p
        rise = math.degrees(math.atan2(barrel[3] - pivot[3], barrel[1] - pivot[1]))
        self.assertAlmostEqual(abs(rise), 40.0, places=3)

    def test_a_fire_cue_kicks_the_barrel_with_tas_recoil(self):
        item = self.lua.globals().item()
        item.kicks[1] = self.lua.table_from({'left': 1.5, 'phase': self.lua.table_from({
            'rotation': self.lua.table_from([0, 0, 0]), 'location': self.lua.table_from([0, 7.3825, 0])})})
        _, still = self.pose(0, 0)
        _, kicked = self.pose(0, 0, item=item, dt=0.5)
        left = 1.0
        shift = -7 * math.sin(7.3825 + left * 10) * (left / 1.5)
        moved = [kicked['Barrel'].p[i] - still['Barrel'].p[i] for i in (1, 2, 3)]
        self.assertAlmostEqual(math.sqrt(sum(v * v for v in moved)), abs(shift), places=4)

    def test_sentry_world_yaw_and_split_pitch_use_their_own_frames(self):
        self.lua.globals().anim = self.module
        self.lua.execute("""
            local i=item()
            local h=math.sqrt(.5)
            i.frame={X=0,Y=0,Z=0,W=1}
            -- The shared lower joint is rolled. Its own Z cannot be used for world yaw.
            i.ref.Yaw.q={X=-h,Y=0,Z=0,W=h}
            i.spec.look_at[1].allow_rotation_space='BCS_WorldSpace'
            local lower=look('LowerPitch','Yaw',30,true,false)
            table.insert(i.spec.look_at,2,lower)
            i.look[3]={angle=0}
            local d=anim.aim_direction(i.frame,90,32)
            anim.solve(i,d,.025)
            assert(math.abs(math.deg(i.look[1].angle)-90)<.0001)
            assert(math.abs(math.deg(i.look[2].angle)+30)<.0001)
            assert(math.abs(math.deg(i.look[3].angle)+15)<.0001)
        """)

    def test_recoil_eases_on_the_source_timing_while_the_barrel_follows_aim(self):
        self.lua.globals().anim = self.module
        self.lua.execute("""
            local i=item()
            local control=i.spec.recoil[1]
            control.blend_in,control.blend_out=.075,.45
            control.location.amplitude={-8,0,0}
            control.location.frequency={0,0,0}
            local function check(left,ease)
             i.kicks[1]={left=left,phase={rotation={0,0,0},location={math.pi/2,0,0}}}
             local p=anim.solve(i,{0,1,0},0)
             assert(math.abs(p.Barrel.p[2]-(30-8*left/1.5*ease))<.0001,p.Barrel.p[2])
            end
            check(1.5-.075/4,.125)
            check(1.5-.075,1)
            check(.45/4,.125)
            control.blend_type='ABT_Linear'
            check(.45/4,.25)
        """)

    def test_the_kick_ends_after_its_duration(self):
        item = self.lua.globals().item()
        item.kicks[1] = self.lua.table_from({'left': 0.1, 'phase': self.lua.table_from({
            'rotation': self.lua.table_from([0, 0, 0]), 'location': self.lua.table_from([0, 0, 0])})})
        self.pose(0, 0, item=item, dt=0.2)
        self.assertIsNone(item.kicks[1])


    def test_part_control_never_targets_a_body_bone(self):
        self.lua.globals().anim = self.module
        for field in ('look_at', 'recoil'):
            with self.subTest(field=field):
                self.lua.globals().spec[field][1].part = 'barrel'
                self.lua.execute("""
                    events={}
                    local owner={GetAddress=function() return 42 end}
                    local source={SetVisibility=function()end}
                    anim.bind('a',source,owner,spec,'base_turret')
                    assert(not anim.active())
                    assert(events[1]:find('mounted_control=barrel',1,true),events[1])
                """)
                self.lua.globals().spec[field][1].part = None

    def test_sentry_uses_placement_role_and_moves_the_pose(self):
        self.run_sentry_pose()

    def test_independent_barrel_restores_once_when_recoil_expires_between_frames(self):
        self.run_sentry_pose(independent=True)

    def test_aim_without_recoil_keeps_tracking_after_fire(self):
        self.run_sentry_pose(aim_only=True)

    def run_sentry_pose(self, *, independent=False, aim_only=False):
        client = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        start = client.index('     -- FIX(turret-role-animation)')
        dispatch = client[start:client.index("     if item.scenery", start)]
        self.lua.globals().anim = self.module
        self.lua.globals().independent = independent
        self.lua.globals().aim_only = aim_only
        self.lua.execute("""
            FName=function(n) return n end
            local function name(n) return {ToString=function() return n end} end
            StaticFindObject=function() return {GetFullName=function() return 'Class /Script/Engine.PoseableMeshComponent' end} end
            if aim_only then spec.recoil=nil end
            local owner={RemoteViewPitch=0,GetAddress=function() return 42 end,
                         K2_GetActorRotation=function() return {Yaw=45} end}
            local ref=item().ref
            local function socket(_,n)
                local b=ref[n]
                return {Rotation=b.q,Translation={X=b.p[1],Y=b.p[2],Z=b.p[3]}}
            end
            local function visible(self,v) self.visible=v end
            local function noop() end
            local pose={GetOwner=function() return owner end, SetVisibility=visible,
                SetCollisionEnabled=noop,K2_AttachToComponent=function() return true end,
                SetSkinnedAssetAndUpdate=noop,CopyPoseFromSkeletalComponent=noop,
                GetSocketTransform=socket,SetBoneTransformByName=function(self,n,t) self[n]=t end}
            function owner:AddComponentByClass() return pose end
            local source={GetSkeletalMeshAsset=noop,GetNumMaterials=function() return 0 end,
                K2_GetComponentRotation=function() return {Pitch=0,Yaw=0,Roll=0} end,
                GetNumBones=function() return 3 end,GetBoneName=function(_,i) return name(({'Yaw','Pitch','Barrel'})[i+1]) end,
                GetParentBone=function(_,n)
                    if n=='Barrel' and independent then return name('None') end
                    return name(({Pitch='Yaw',Barrel='Pitch'})[n] or 'None')
                end,
                GetSocketTransform=socket,SetVisibility=visible}
            local function turret_aim() return anim end
            local item={role='sentry_turret',id='s1',component=source,owner=owner,model={aim=spec,turret=true}}
            """ + dispatch + """
            anim.tick(.1)
            assert(pose.visible and not source.visible and pose.Yaw and math.abs(pose.Yaw.Rotation.Z)>0)
            assert(events[1]:find('|role=sentry_turret',1,true) and events[2]:find('|role=sentry_turret',1,true))
            assert(anim.active())
            local rest=independent and ref.Barrel.p[3] or pose.Barrel.Translation.Z
            local dt=independent and .032 or .025
            anim.fired(owner)
            anim.tick(dt)
            if aim_only then
                owner.K2_GetActorRotation=function() return {Yaw=-45} end
                local before=pose.Yaw.Rotation.Z
                anim.tick(dt)
                assert(anim.active() and pose.Yaw.Rotation.Z*before<0)
            else
                assert(math.abs(pose.Barrel.Translation.Z-rest)>.01)
                for i=1,60 do anim.tick(dt) end
                assert(math.abs(pose.Barrel.Translation.Z-rest)<.001)
                if independent then
                    local settled=pose.Barrel
                    anim.tick(dt)
                    assert(pose.Barrel==settled)
                end
            end
            anim.stop()
            assert(not anim.active())
        """)

    def test_no_aim_keeps_the_checked_turret_static(self):
        client = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        start = client.index('     -- FIX(turret-role-animation)')
        dispatch = client[start:client.index("     if item.scenery", start)]
        self.lua.execute("""
            local item={role='sentry_turret',id='s2',model={turret=true}}
            local function report(line) events[#events+1]=line end
            """ + dispatch + """
            assert(#events==1 and events[1]:find('|role=sentry_turret|reason=missing_aim',1,true))
        """)


class TurretClockTest(unittest.TestCase):
    def setUp(self):
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        start = text.index(' local function tick_turrets(')
        self.assertIn('tick_turrets()', text[text.index('   check_pose()'):])
        self.assertIn('turretTimer=nil', text[text.index(' local function reset()'):text.index(' local function directory()')])
        self.lua = LuaRuntime()
        self.lua.execute("""
            now=0; queue={}; elapsed=0; ticks=0; active=true; owned=true
            os.clock=function() return now end
            function scope() assert(owned) end
            function ExecuteInGameThreadWithDelay(ms,fn)
                assert(ms==25)
                if rejected then return nil end
                queue[#queue+1]=fn
                return #queue
            end
            function pump()
                now=now+.025
                table.remove(queue,1)()
            end
            local turretClock,turretTimer
            local turrets={active=function() return active end,
                tick=function(dt) elapsed=elapsed+dt;ticks=ticks+1 end}
            function resetTimer() turretTimer=nil;turretClock=nil end
        """ + text[start:text.index(' local function check_pose()', start)] + """
            heartbeat=tick_turrets
        """)

    def test_recoil_advances_between_heartbeats_without_duplicate_timers(self):
        self.lua.execute("""
            heartbeat()
            for i=1,60 do
                if i==40 then heartbeat() end
                assert(#queue==1)
                pump()
            end
            assert(math.abs(elapsed-1.5)<.001 and ticks==61)
            active=false; pump(); assert(#queue==0)
            heartbeat(); assert(#queue==0)
        """)

    def test_stale_callbacks_never_drive_a_new_world(self):
        self.lua.execute("""
            heartbeat(); resetTimer(); heartbeat()
            local before=ticks
            pump(); assert(ticks==before and #queue==1)
            owned=false; pump(); assert(ticks==before and #queue==0)
        """)

    def test_dropped_timer_recovers_and_abandoned_loop_expires(self):
        self.lua.execute("""
            heartbeat(); queue={}; now=1; heartbeat(); assert(#queue==1)
            pump(); now=5; local before=ticks; pump()
            assert(#queue==0 and ticks==before)
            rejected=true; heartbeat(); assert(#queue==0 and ticks==before+1)
            rejected=false; heartbeat(); assert(#queue==1)
        """)


class TurretWiringTest(unittest.TestCase):
    def test_client_binds_the_turret_model_and_routes_the_fire_cue(self):
        # FIX(turret-model-aim) guard: client.lua starts the aim on a checked turret and hooks the fire cue.
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertIn("turret_anim.lua", text)
        self.assertIn('GameplayCue.Shoot.Fire', text)
        self.assertIn('NetMulticast_InvokeGameplayCueExecuted_WithParams', text)


class TurretModelRowTest(unittest.TestCase):
    def document(self, aim=True):
        model = {'mesh': '/Game/Community/AssetPacks/TA/BASE/BaseTurret/SK_DEP_TurretHeavy_3p', 'mesh_kind': 'skeletal'}
        if aim:
            model['aim'] = {'anim_tree': 'a', 'look_at': [{'control': 'YawLookAt', 'bone': 'DEP_gunRotate'}],
                            'recoil': [{'control': 'GunBarrelRecoil', 'bone': 'DEP_recoil'}]}
        return {'roles': {'base_turret': {'model': model}, 'generator': {'model': dict(model)}}}

    def test_sentry_model_is_identified_even_without_controls(self):
        import asset_packs
        for aim in (True, False):
            doc = self.document(aim)
            doc['roles']['sentry_turret'] = doc['roles'].pop('base_turret')
            root = '/Game/Community/AssetPacks/TA/BASE'
            row = asset_packs._model(doc, 'sentry_turret', root)
            self.assertTrue(row['turret'])
            self.assertEqual('aim' in row, aim)
            other = asset_packs._model(doc, 'generator', root)
            self.assertFalse({'turret', 'aim'} & other.keys())

    def test_a_turret_model_row_carries_tas_aim(self):
        # FIX(turret-model-aim) guard: the Lua model row carries model.aim for the turret.
        import asset_packs
        row = asset_packs._model(self.document(), 'base_turret', '/Game/Community/AssetPacks/TA/BASE')
        self.assertEqual([r['control'] for r in row['aim']['look_at']], ['YawLookAt'])
        self.assertEqual([r['control'] for r in row['aim']['recoil']], ['GunBarrelRecoil'])
        self.assertNotIn('aim', asset_packs._model(self.document(), 'generator', '/Game/Community/AssetPacks/TA/BASE'))
        self.assertNotIn('aim', asset_packs._model(self.document(aim=False), 'base_turret',
                                                   '/Game/Community/AssetPacks/TA/BASE'))

    def test_the_client_builds_base_turrets(self):
        # FIX(asset-pack-turret-collision) guard: base_turret is a client role and client.lua places turrets.
        import asset_packs
        self.assertIn('base_turret', asset_packs.CLIENT_ROLES)
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertIn("entry_for(row,turret,'turret',team)", text)
        self.assertIn("CLIENT_LAYOUT_ROLES={generator=true,turret=true,radar=true}", text)
        # Every other pack-built layout role (anything new) still stops the client (role_unsupported).
        self.assertIn("assert(CLIENT_LAYOUT_ROLES[entry.role],'role_unsupported='..tostring(entry.role))", text)
        self.assertIn("if type(packRoles)=='table' and packRoles.base_turret then", text)


def turret_rows():
    """The fixture plus TA's heavy turret collision as the Map Tool writes it (TA-BASE, Dec 20)."""
    import asset_pack_contract as apc
    document = json.loads((ROOT / 'testdata/asset_packs/TA-BASE.fixture.json').read_bytes())
    document['roles']['base_turret'] = {'source_scale': 3.25, 'pivot': {'translation': [0, 0, 0]}, 'gameplay': {
        'collision': [
            {'kind': 'box', 'centre': [0, 0, 13.75], 'half_extent': [18.37, 20.18, 15.15], 'rotation': [0, 0, 0],
             'source': 'PhysicsAsset R_WEP_root'},
            {'kind': 'cylinder', 'centre': [0, 0, 15.38], 'radius': 18.46, 'half_height': 15.38,
             'rotation': [0, 0, 0], 'source': 'Default__TrDeployable_BaseTurret.CollisionCylinder'}]}}
    document['roles']['sentry_turret'] = json.loads(json.dumps(document['roles']['base_turret']))
    return apc.runtime_rows([('TA-BASE', document['version'], 'a' * 64, document)], 52.0833)


# BP_Topaz_BaseTurret_C as the P1 match logged it on the client (Dec 20): the root capsule and the skeletal mesh.
TURRET_MOCK = """
local classes,addresses={},0
local function component(kind,enabled,object,base)
 addresses=addresses+1
 local self={kind=kind,enabled=enabled,base_object=object,base=base,responses={},address=addresses}
 function self:GetAddress() return self.address end
 function self:GetFullName() return 'Component '..self.kind end
 function self:GetCollisionEnabled() return self.enabled end
 function self:GetCollisionObjectType() return self.object or self.base_object end
 function self:GetCollisionResponseToChannel(c)
  if self.responses[c]~=nil then return self.responses[c] end
  return tonumber(self.base:sub(c+1,c+1))
 end
 function self:SetCollisionEnabled(v) self.enabled=v end
 function self:SetCollisionObjectType(v) self.object=v end
 function self:SetCollisionResponseToChannel(c,v) self.responses[c]=v end
 function self:SetAbsolute() end
 function self:SetMobility(m) self.mobility=m end
 function self:K2_SetWorldTransform(t) self.transform=t end
 function self:SetBoxExtent(e) self.extent=e end
 function self:SetVisibility(v) self.visible=v end
 function self:SetHiddenInGame(h) self.hidden_in_game=h end
 function self:SetCastShadow(s) self.shadow=s end
 function self:SetStaticMesh(m) self.mesh=m;return true end
 function self:IsA(class) return class=='/Script/Engine.CapsuleComponent' and self.kind=='CollisionCylinder' end
 function self:K2_DestroyComponent() self.destroyed=true end
 return self
end
local turret={added={}}
turret.parts={component('CollisionCylinder',3,2,'22222222022222002022002100222222'),
              component('CharacterMesh0',1,16,'00002000022222120002201200222222')}
function turret:K2_GetComponentsByClass()
 local list={};for i,c in ipairs(self.parts) do list[i]={get=function() return c end} end;return list
end
-- UE4SS gives every call its own wrapper of the native object (asset-pack-root-identity).
function turret:K2_GetRootComponent() return setmetatable({},{__index=self.parts[1]}) end
function turret:AddComponentByClass(class)
 local made=component(class,0,0,'00000000000000000000000000000000');self.added[#self.added+1]=made;return made
end
local ue={valid=function(v) return v~=nil end,report=function() end,load_class=function(path) return path end}
return turret,ue
"""


class TurretCollisionClientTest(unittest.TestCase):
    """The client builds TA's base turret collision as the host does (T3BackEndServer#872)."""

    def test_the_base_turret_builds_its_cylinder_and_the_client_accepts_it(self):
        # FIX(asset-pack-turret-cylinder) guard: base_turret is built with its cylinder; a cylinder on sentry_turret stays retail.
        import asset_packs
        rows = turret_rows()
        self.assertEqual([s['kind'] for s in rows['roles']['base_turret']['shapes']], ['box', 'cylinder'])
        self.assertEqual(rows['retail']['sentry_turret'], 'turret gameplay is not built yet')
        self.assertTrue(set(rows['roles']) <= asset_packs.CLIENT_ROLES)

    def apply(self):
        import asset_pack_contract as apc
        lua = LuaRuntime(unpack_returned_tuples=True)
        api = lua.execute((ROOT / 'runtime-fixes/asset_pack_shapes.lua').read_text(encoding='utf-8'))
        turret, ue = lua.execute(TURRET_MOCK)
        rows = lua.execute('return ' + apc.lua_value(turret_rows()))
        placement = lua.execute('return {position_cm={0,0,0},rotation_xyzw={0,0,0,1}}')
        made, why = api.placement_shapes(rows, 'turret', placement, lua.execute('return {0,0,0}'))
        self.assertIsNone(why)
        components, problem = api.apply(ue, turret, made)
        self.assertIsNone(problem)
        return turret, components

    def test_the_cylinder_is_the_hidden_engine_cylinder(self):
        turret, components = self.apply()
        cylinders = [c for c in components.values() if c.kind == '/Script/Engine.StaticMeshComponent']
        self.assertEqual(len(cylinders), 2)
        for cylinder in cylinders:
            self.assertEqual(cylinder.mesh, '/Engine/BasicShapes/Cylinder.Cylinder')
            self.assertEqual((cylinder.visible, cylinder.hidden_in_game), (False, True))

    def test_the_retail_capsule_keeps_only_its_floor(self):
        # FIX(asset-pack-movement-root) guard: the turret's movement still finds the floor.
        turret, _ = self.apply()
        capsule = turret.parts[1]
        self.assertEqual(capsule.enabled, 3)
        self.assertEqual(''.join(str(capsule.GetCollisionResponseToChannel(capsule, c)) for c in range(32)),
                         '2' + '0' * 31)

    def test_the_root_is_found_through_a_new_wrapper(self):
        # FIX(asset-pack-root-identity) guard (T3BackEndServer#945): == between two UE4SS wrappers of the root
        # capsule is false, so every turret logged floor_kept=0 on the test server (Dec 21) and lost its capsule.
        turret, _ = self.apply()
        self.assertIsNot(turret.K2_GetRootComponent(turret), turret.parts[1])
        self.assertEqual(turret.parts[1].enabled, 3)

    def test_the_root_capsule_keeps_an_explosion_block(self):
        # FIX(asset-pack-root-explosion) guard (T3BackEndServer#945): a root capsule that Blocks the explosion
        # channel (15) keeps it, so both sides agree with the host, where splash lands on that capsule.
        import asset_pack_contract as apc
        lua = LuaRuntime(unpack_returned_tuples=True)
        api = lua.execute((ROOT / 'runtime-fixes/asset_pack_shapes.lua').read_text(encoding='utf-8'))
        turret, ue = lua.execute(TURRET_MOCK)
        capsule = turret.parts[1]
        capsule.SetCollisionResponseToChannel(capsule, 15, 2)
        rows = lua.execute('return ' + apc.lua_value(turret_rows()))
        placement = lua.execute('return {position_cm={0,0,0},rotation_xyzw={0,0,0,1}}')
        made, _ = api.placement_shapes(rows, 'turret', placement, lua.execute('return {0,0,0}'))
        api.apply(ue, turret, made)
        self.assertEqual(''.join(str(capsule.GetCollisionResponseToChannel(capsule, c)) for c in range(32)),
                         '2' + '0' * 14 + '2' + '0' * 16)

    def test_a_turret_waits_for_its_team(self):
        # FIX(turret-team-wait) guard: no turret is matched before its team reads 1 or 2 (P1 saw -1 at 15 s).
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        loop = text[text.index("for _,turret in ipairs(FindAllOf('BP_Topaz_BaseTurret_C')"):]
        loop = loop[:loop.index("show_model(row,turret")]
        self.assertIn("if team~=1 and team~=2 then pcall(function() team=turret.PlayerState.r_TeamId end) end", loop)
        self.assertIn("if not built[address] and (team==1 or team==2) then", loop)
        self.assertIn("entry_for(row,turret,'turret',team)", loop)
        self.assertNotIn("turret:GetTeamId())", loop)


class FlagStandClientTest(unittest.TestCase):
    """FIX(asset-pack-flag-stand-unplaced): a TA flag stand has no collision, so it makes no row the client could
    refuse, and nothing places one. The stand is no obstacle (DeadManWalking, Dec 20)."""

    def test_a_flag_stand_without_collision_needs_no_client_role(self):
        import asset_pack_contract as apc
        import asset_packs
        document = json.loads((ROOT / 'testdata/asset_packs/TA-BASE.fixture.json').read_bytes())
        document['roles']['flag_stand'] = {'source_scale': 1.0, 'pivot': {'translation': [0, 0, 0]},
                                           'gameplay': {'collision': []}}
        rows = apc.runtime_rows([('TA-BASE', document['version'], 'a' * 64, document)], 52.0833)
        self.assertNotIn('flag_stand', rows['roles'])
        self.assertTrue(set(rows['roles']) <= asset_packs.CLIENT_ROLES)
        self.assertNotIn('flag_stand', asset_packs.CLIENT_ROLES)  # a stand must never become a collision role

    def test_nothing_places_a_flag_stand(self):
        lua = LuaRuntime(unpack_returned_tuples=True)
        api = lua.execute((ROOT / 'runtime-fixes/asset_pack_shapes.lua').read_text(encoding='utf-8'))
        self.assertNotIn('flag_stand', list(api.LAYOUT_ROLES.values()))
        self.assertNotIn('flag_stand', list(api.ACTOR_ROLES.keys()))
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        # Since T3BackEndServer#881 (flag-stand-pack-model) the stand's model is drawn as a look only: the one line that
        # names the role is that show_model call, never a collision path (pack_made, placement_shapes, apply).
        named = [line.strip() for line in text.splitlines() if "'flag_stand'" in line]
        self.assertEqual(named, ["local component=show_model(row,stand,entry.id,'flag_stand',entry.source_transform,true,team,"
                                 "nil,entry.variant)"])
        self.assertNotRegex(text, r"(pack_made|placement_shapes)\([^)]*'flag_stand'")


class PadShotsOnlyClientTest(unittest.TestCase):
    """FIX(asset-pack-shots-only-role) T3BackEndServer#872: a role TA blocks only shots with (the vehicle pad) is
    built on the client as a weapon hit box only, as on the host."""

    def rows(self, blocks):
        import asset_pack_contract as apc
        document = json.loads((ROOT / 'testdata/asset_packs/TA-BASE.fixture.json').read_bytes())
        document['roles']['generator']['gameplay']['blocks'] = blocks
        return apc.runtime_rows([('TA-BASE', document['version'], 'a' * 64, document)], 52.0833)

    def test_the_row_and_both_lua_copies_carry_players_false(self):
        rows = self.rows({'players': False, 'shots': True})
        self.assertIs(rows['roles']['generator']['players'], False)
        self.assertNotIn('players', self.rows({'players': True, 'shots': True})['roles']['generator'])
        for path in ('runtime-fixes/asset_pack_shapes.lua', 'lua/asset_pack_shapes.lua'):
            lua = LuaRuntime(unpack_returned_tuples=True)
            api = lua.execute((ROOT / path).read_text(encoding='utf-8'))
            def table(value):
                if isinstance(value, dict):
                    return lua.table_from({key: table(item) for key, item in value.items()})
                if isinstance(value, list):
                    return lua.table_from([table(item) for item in value])
                return value
            table = table(rows['roles']['generator'])
            placement = lua.execute('return {position_cm={0,0,0},rotation_xyzw={0,0,0,1}}')
            shapes, why = api.world_shapes(table, placement, 1.0)
            self.assertIsNone(why, path)
            self.assertIs(shapes.players, False, path)
            self.assertIn('if shapes.players==false then profiles={profiles[#profiles]} end',
                          (ROOT / path).read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
