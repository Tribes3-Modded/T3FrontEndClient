"""Turret state, cue and mount checks. The synthetic poses have explicit trigger rows."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import asset_packs
from test_turret_turns import WORLD, T2_TURRET, PACK_ROOT

ROOT = Path(__file__).resolve().parent
BONES = ['Root', 'DumTurn', 'DumElevate', 'Tip']


def turret():
    names = {'powered': 'Raised', 'unpowered': 'Folded', 'destroyed': 'Broken'}
    clips = [{'name': name, 'frames': 1, 'asset': PACK_ROOT + '/Turret/A_' + name,
              'poses': {'first': [[0, 0, z] for _ in BONES]}}
             for name, z in zip(names.values(), [10, 0, -10])]
    animation = {'bones': BONES, 'states': {'children': list(names.values()), 'rest': 'Raised'},
                 'sequences': clips, 'triggers': [{'play': name, 'event': event, 'blend': 1}
                                                for event, name in names.items()]}
    look = dict(bone='DumTurn', allow_rotation=[False, False, True], look_at_axis='AXIS_X',
                limit={'enabled': False}, interp_speed=0, strength=1)
    return dict(mesh=PACK_ROOT + '/Turret/SK_Pose', mesh_kind='skeletal',
                aim={'look_at': [look]}, animation=animation)


def model(data):
    return asset_packs._model({'roles': {'base_turret': {'model': data}}}, 'base_turret', PACK_ROOT)


def objective_state_source():
    """client.lua's own objective_state (objective-state-reading), cut out by its first and last line."""
    text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
    start = text.index(' local function objective_state(actor)\n')
    end = text.index('\n end\n', start) + len('\n end\n')
    return text[start:end]


def objective_state(lua, valid):
    return lua.execute('local valid=...\n' + objective_state_source() + ' return objective_state', valid)


class TurretStateTests(unittest.TestCase):
    def setUp(self):
        lua = self.lua = LuaRuntime(unpack_returned_tuples=True)
        shapes = lua.execute((ROOT / 'runtime-fixes/asset_pack_shapes.lua').read_text(encoding='utf-8'))
        lua.execute(WORLD + """
            events={}
            projectiles={}
            function find_projectiles_impl() return projectiles end
            function source:GetAddress() return 8 end
            function source:SetVisibility(on) self.visible=on end
            owner.RemoteViewPitch=0
            owner.rotation=90
            function owner:K2_GetActorRotation() return {Yaw=self.rotation} end
            power={r_bOwnerDowned=false,r_bGeneratorPowered=true,GetOwner=function() return owner end}
            owner.PoweredComp=power
            local add=owner.AddComponentByClass
            function owner:AddComponentByClass(class)
             local c=add(self,class)
             function c:GetSkeletalMeshAsset() return {} end
             function c:SetBoneTransformByName(n,t) self[n]=t end
             function c:SetAnimationMode(a,b) assert(a==1 and b==true) end
             function c:SetAnimation(anim) self.anim=anim end
             function c:SetPlayRate(r) assert(r==0 or r==1) end
             function c:SetPosition(s,f) assert(s==0 and f==false) end
             function c:Play(loop) assert(not loop) end
             if class.path=='/Script/Engine.SkeletalMeshComponent' then
              local original=c.GetSocketTransform
              function c:GetSocketTransform(n,space)
               if not self.anim then return original(self,n,space) end
               local z=({Raised=10,Folded=0,Broken=-10})[self.anim.path:match('_([%a]+)$')]
               if space==3 and n~='Root' then z=0 end
               return {Rotation={X=0,Y=0,Z=0,W=z<0 and -1 or 1},Translation={X=0,Y=0,Z=bad and 999 or z}}
              end
             end
             return c
            end
            function load(path)
             return {path=path,GetFullName=function() return 'AnimSequence '..path end}
            end
        """)
        valid = lua.eval('function(v) return v~=nil and not v.destroyed end')
        env = lua.table_from({'valid': valid,
                              'report': lua.eval('function(s) events[#events+1]=s end'),
                              'rotator_quat': shapes.rotator_quat, 'quat_mul': shapes.quat_mul,
                              'rotate': shapes.rotate, 'load_asset': lua.globals().load,
                              'objective_state': objective_state(lua, valid),
                              'find_projectiles': lua.eval('function() return find_projectiles_impl() end')})
        lua.globals().anim = lua.execute((ROOT / 'runtime-fixes/turret_anim.lua').read_text(encoding='utf-8'))(env)
        lua.globals().spec = lua.execute('return ' + asset_packs.apc.lua_value(model(turret())['aim']))
        turns = asset_packs.turret_turns(T2_TURRET, PACK_ROOT)
        lua.globals().turns = lua.execute('return ' + asset_packs.apc.lua_value(turns))

    @staticmethod
    def sentry(change=None, enabled=True):
        data = turret()
        animation = data['animation']
        clip = animation['sequences'][0]
        clip.update(length=1, frames=30, rate=2)
        clip['poses']['last'] = [[0, 0, 30] for _ in BONES]
        animation['triggers'] = [dict(event='deploy', play='Raised', blend=0, source='mock')]
        if change:
            change(animation)
        entry = dict(model=data, gameplay=dict(deployed_sentry=enabled))
        return asset_packs._drawn('sentry_turret', entry, data, PACK_ROOT)['aim']

    def test_deploy_requires_an_explicit_one_shot_and_checked_endpoints(self):
        self.assertIn('poses', self.sentry())
        self.assertNotIn('poses', self.sentry(enabled=False))
        for change in (lambda a: a['triggers'][0].update(delay=.2),
                       lambda a: a['triggers'][0].update(direction='reverse'),
                       lambda a: a['sequences'][0].update(rate=0),
                       lambda a: a['sequences'][0].update(length=float('nan')),
                       lambda a: a['states'].update(loop=True),
                       lambda a: a['sequences'][0]['poses']['last'].pop(),
                       lambda a: a['sequences'][0].update(asset=PACK_ROOT + '/Other/A_Bad')):
            row = self.sentry(change)
            self.assertNotIn('poses', row)
            self.assertTrue(row['look_at'])

    def deploy(self):
        self.lua.globals().spec = self.lua.execute('return ' + asset_packs.apc.lua_value(self.sentry()))
        self.lua.execute('''
            local add=owner.AddComponentByClass
            function owner:AddComponentByClass(class)
             local c=add(self,class)
             if class.path=='/Script/Engine.SkeletalMeshComponent' then
              function c:SetPosition(pos,notify)
               assert(not notify and pos<=1);self.position=pos
              end
              function c:GetSocketTransform(n,space)
               local height=10+20*self.position
               if space==3 and n~='Root' then height=0 end
               return {Rotation={X=0,Y=0,Z=0,W=1},Translation={X=0,Y=0,Z=bad and 999 or height}}
              end
             end
             return c
            end
            anim.bind('d',source,owner,spec,'sentry_turret')
        ''')

    def test_deploy_samples_the_source_once_under_live_aim(self):
        self.deploy()
        self.lua.execute('''
            for i=1,3 do anim.tick(.125) end
            local p=added[1]
            assert(p.Tip.Translation.Z==10 and p.DumTurn.Rotation.Z>0)
            owner.rotation=-30
            anim.tick(.125)
            assert(p.Tip.Translation.Z==15 and p.DumTurn.Rotation.Z<0)
            for i=1,10 do anim.tick(.125) end
            assert(p.Tip.Translation.Z==30 and added[2].destroyed and #added==2)
            owner.rotation=45;anim.tick(.1)
            assert(p.DumTurn.Rotation.Z>0 and p.Tip.Translation.Z==30)
        ''')

    def test_bad_deploy_endpoint_restores_reference_and_keeps_aim(self):
        self.deploy()
        self.lua.execute('''
            for i=1,6 do anim.tick(.125) end
            assert(added[1].Tip.Translation.Z==25)
            bad=true
            for i=1,42 do anim.tick(.125) end
            assert(added[2].destroyed and #added==2)
            assert(added[1].Tip.Translation.Z==0 and added[1].Root.Translation.Z==0)
            assert(added[1].DumTurn.Rotation.Z>0)
        ''')

    def mounted(self, choice, missing=False):
        import copy
        entry = copy.deepcopy(T2_TURRET)
        entry['model']['aim'] = turret()['aim']
        zero = [0, 0, 0]
        for part in entry['gameplay']['parts']:
            part['skeleton'] = [dict(name='Other' if missing else 'Tip', location=zero, rotation=zero)]
            part['child_socket'] = None
        def motion(amplitude):
            return dict(amplitude=amplitude, frequency=zero, phase=[0, 0, 1.5707963267948966],
                        phase_start=['ERS_Zero'] * 3)
        entry['model']['aim']['recoil'] = [dict(part='barrel_aa', bone='Tip', bone_space=True, duration=.5,
            rotation=motion(zero), location=motion([0, 0, -8]), blend_in=0, blend_out=0, strength=1)]
        aim = asset_packs._drawn('base_turret', entry, entry['model'], PACK_ROOT)['aim']
        self.assertEqual(aim['recoil'], [])
        self.lua.globals().spec = self.lua.execute('return ' + asset_packs.apc.lua_value(aim))
        self.lua.globals().chosen = choice
        self.lua.execute("""
            local add=owner.AddComponentByClass
            function owner:AddComponentByClass(class)
             local c=add(self,class)
             for _,n in ipairs({'GetNumMaterials','GetNumBones','GetBoneName','GetParentBone','K2_GetComponentRotation'}) do
              c[n]=source[n]
             end
             function c:GetSocketTransform(n,space)
              local z=self.anim and n=='Tip' and 2 or 0
              return {Rotation={X=0,Y=0,Z=0,W=1},Translation={X=0,Y=0,Z=z}}
             end
             return c
            end
            function turret_aim() return anim end
            function turret_choice(i) return {barrel=chosen} end
            local item={role='base_turret',id='t',component=source,owner=owner,model={aim=spec,turret=true}}
        """ + self.dispatch() + """
            anim.tick(.1)
            anim.fired(owner)
            anim.tick(.25)
            assert(anim.active() and added[1].Tip.Translation.Z==0)
        """)

    @staticmethod
    def dispatch():
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        start = text.index('     -- FIX(turret-role-animation)')
        return text[start:text.index('     if item.scenery', start)]

    def test_selected_part_recoils_over_its_fire_clip_and_restores(self):
        self.mounted('barrel_aa')
        self.lua.execute("""
            assert(#added==3 and added[3].visible and not added[2].visible)
            assert(added[2].anim.path:find('Fire1',1,true))
            assert(added[3].Tip.Translation.Z==-2)
            anim.tick(.3);assert(added[3].Tip.Translation.Z==2)
            anim.fired(owner);assert(added[2].anim.path:find('Fire2',1,true))
            anim.set_alternate(owner,source,true);assert(not added[3].visible)
            anim.set_alternate(owner,source,false);assert(added[3].visible and not added[2].visible)
            anim.stop();assert(added[2].destroyed and added[3].destroyed)
        """)

    def test_other_or_missing_part_never_kicks_a_matching_body_bone(self):
        self.mounted('barrel_plasma')
        self.lua.execute("assert(#added==2 and added[2].visible and added[2].anim.path:find('Plasma',1,true))")
        self.setUp()
        self.mounted('barrel_aa', missing=True)
        self.lua.execute("assert(#added==2 and added[2].visible and added[2].anim.path:find('Fire1',1,true))")
        self.setUp()
        self.mounted(None)
        self.lua.execute("assert(#added==1 and added[1].visible)")

    def test_trigger_mapping_is_explicit_and_confined_to_the_mesh(self):
        self.assertIn('poses', model(turret())['aim'])
        for change in (lambda a: a['triggers'].pop(),
                       lambda a: a['triggers'][0].update(event='target'),
                       lambda a: a['triggers'][0].update(delay=1),
                       lambda a: a['sequences'][1].update(asset=PACK_ROOT + '/Other/A_Bad'),
                       lambda a: a['sequences'][0].update(frames=2),
                       lambda a: a['sequences'][1]['poses']['first'].pop(),
                       lambda a: a['triggers'][1].update(blend=float('nan'))):
            data = turret()
            change(data['animation'])
            aim = model(data)['aim']
            self.assertNotIn('poses', aim)
            self.assertEqual(aim['look_at'], data['aim']['look_at'])

    def test_power_destruction_and_interrupted_repairs_keep_live_aim(self):
        self.lua.execute("""
            anim.bind('a',source,owner,spec,'sentry_turret')
            for i=1,10 do anim.tick(.1) end
            local p=added[1]
            assert(added[2].destroyed and p.Tip.Translation.Z==10)
            assert(p.DumTurn.Rotation.Z>0)
            power.r_bGeneratorPowered=false;anim.tick(.25)
            assert(p.Tip.Translation.Z==7.5)
            owner.rotation=-30;power.r_bOwnerDowned=true;anim.tick(.5)
            -- TA switches aim off when a turret is down (turret-aim-off-when-down): the clip's own turn shows.
            assert(p.DumTurn.Rotation.Z==0 and p.Tip.Translation.Z==-1.25)
            anim.tick(.5);assert(p.Tip.Translation.Z==-10)
            power.r_bOwnerDowned=false;anim.tick(1);assert(p.Tip.Translation.Z==0)
            power.r_bGeneratorPowered=true;anim.tick(1);assert(p.Tip.Translation.Z==10 and p.DumTurn.Rotation.Z<0)
            power.GetOwner=function() return source end
            power.r_bGeneratorPowered=false;anim.tick(1);assert(p.Tip.Translation.Z==10)
        """)

    # T3FrontEndClient#1002: a base turret killed in a match never folded. Its health reached -1 while the downed
    # flag the pose read did not reach the client. The pose now takes client.lua's objective_state.
    def test_guard_health_at_zero_folds_with_the_downed_flag_still_false(self):
        self.lua.execute("""
            owner.health,owner.most=5000,5000
            function owner:GetHealth() return self.health end
            function owner:GetHealthMax() return self.most end
            anim.bind('h',source,owner,spec,'base_turret')
            for i=1,10 do anim.tick(.1) end
            local p=added[1];assert(p.Tip.Translation.Z==10)
            owner.health=-1;anim.tick(1);anim.tick(1)
            assert(power.r_bOwnerDowned==false and p.Tip.Translation.Z==-10)
            local seen
            for _,line in ipairs(events) do if line:find('ASSET_PACK_TURRET_STATE|id=h|role=base_turret|state=destroyed',1,true) then seen=true end end
            assert(seen)
            owner.health=4000;anim.tick(1);anim.tick(1);assert(p.Tip.Translation.Z==10)
        """)

    def test_guard_downed_alone_still_folds_and_unpowered_keeps_its_own_pose(self):
        self.lua.execute("""
            anim.bind('d',source,owner,spec,'base_turret')
            for i=1,10 do anim.tick(.1) end
            local p=added[1]
            power.r_bOwnerDowned=true;anim.tick(1);anim.tick(1);assert(p.Tip.Translation.Z==-10)
            power.r_bOwnerDowned=false;power.r_bGeneratorPowered=false
            anim.tick(1);anim.tick(1);assert(p.Tip.Translation.Z==0)
        """)

    def test_guard_health_not_yet_replicated_never_folds(self):
        self.lua.execute("""
            owner.health,owner.most=0,0
            function owner:GetHealth() return self.health end
            function owner:GetHealthMax() return self.most end
            anim.bind('n',source,owner,spec,'base_turret')
            for i=1,10 do anim.tick(.1) end
            local p=added[1];assert(p.Tip.Translation.Z==10)
            owner.health=nil;anim.tick(1);assert(p.Tip.Translation.Z==10)
            owner.health,owner.most=5000,5000;anim.tick(1);assert(p.Tip.Translation.Z==10)
        """)

    def test_guard_the_pose_and_the_mesh_share_one_reading(self):
        anim = (ROOT / 'runtime-fixes/turret_anim.lua').read_text(encoding='utf-8')
        client = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        # One reading a frame in tick, passed to the state pose and the aim switch (turret-aim-off-when-down).
        self.assertEqual(anim.count('env.objective_state(item.owner)'), 1)
        self.assertIn('pcall(state_pose,item,dt,down,power)', anim)
        self.assertIn('item.aiming=not (down or power==false)', anim)
        self.assertNotIn('r_bOwnerDowned', anim)
        self.assertIn('objective_state=objective_state,', client)
        state_of = client[client.index(' local function state_of(item)'):]
        state_of = state_of[:state_of.index('\n end\n')]
        self.assertIn('objective_state(actor)', state_of)
        self.assertIn('health<=0', objective_state_source())

    # T3FrontEndClient#1002, second report: a destroyed turret still pointed its barrel at its target. The state clip
    # turns the very bone the look-at turns (TA's Damaged clip pitches DEP_gunPivot down), and the look-at turned it
    # back. TA's TrDeployable_Turret.UpdateAim switches its look-at controls off while it has no target, and being
    # destroyed or unpowered clears the target; each control blends out over its BlendOutTime and in over its
    # BlendInTime. This checks the barrel as finally written to the visible copy, not the state name.
    TURNED = """
        -- Each clip turns DumTurn, the look-at bone, and Tip sits 10 units out along DumTurn's X.
        local turned={Raised=0,Folded=45,Broken=-60}
        local add2=owner.AddComponentByClass
        function owner:AddComponentByClass(class)
         local c=add2(self,class)
         if class.path=='/Script/Engine.SkeletalMeshComponent' then
          local component=c.GetSocketTransform
          function c:GetSocketTransform(n,space)
           if space~=3 or not self.anim then return component(self,n,space) end
           local a=math.rad(turned[self.anim.path:match('_([%a]+)$')])
           if n=='DumTurn' then return {Rotation={X=0,Y=0,Z=math.sin(a/2),W=math.cos(a/2)},Translation={X=0,Y=0,Z=0}} end
           if n=='Tip' then return {Rotation={X=0,Y=0,Z=0,W=1},Translation={X=10,Y=0,Z=0}} end
           return {Rotation={X=0,Y=0,Z=0,W=1},Translation={X=0,Y=0,Z=0}}
          end
         end
         return c
        end
        spec.look_at[1].blend_in,spec.look_at[1].blend_out=.5,.5
        owner.health,owner.most=5000,5000
        function owner:GetHealth() return self.health end
        function owner:GetHealthMax() return self.most end
        owner.rotation=90
        anim.bind('f',source,owner,spec,'base_turret')
        for i=1,20 do anim.tick(.1) end
        pose=added[1]
        function tip_yaw() local t=pose.Tip.Translation;return math.deg(math.atan(t.Y,t.X)) end
        function near(a,b) return math.abs(a-b)<1e-6 end
    """

    def test_guard_a_destroyed_or_unpowered_turret_shows_its_clip_not_its_aim(self):
        self.lua.execute(self.TURNED + """
            assert(near(tip_yaw(),90),tip_yaw())
            owner.health=-1;anim.tick(.25)
            local half=tip_yaw();assert(half>-60+1 and half<90-1,half)
            for i=1,20 do anim.tick(.1) end
            assert(near(tip_yaw(),-60),tip_yaw())
            owner.health=5000;power.r_bGeneratorPowered=false
            for i=1,20 do anim.tick(.1) end
            assert(near(tip_yaw(),45),tip_yaw())
            power.r_bGeneratorPowered=true
            for i=1,20 do anim.tick(.1) end
            assert(near(tip_yaw(),90),tip_yaw())
        """)

    def test_guard_turret_signal_requires_current_viewer_and_actor(self):
        client = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        helpers = client[client.index(' local function remember(o)'):client.index(' local function bind_station(item)')]
        route = client[client.index(' local function observe_stations'):client.index(' local function generatorPanels')]
        self.lua.globals().dispatcher = self.lua.execute(
            (ROOT / 'runtime-fixes/mission_boundary_warning.lua').read_text(encoding='utf-8'))
        self.lua.execute(self.TURNED.replace("spec,'base_turret')", "spec,'base_turret',nil,1)") + """
            local world,viewer,descriptors='1',nil,{B={}}
            local function valid(o)return o~=nil end
            local function obj(n)
             return {name=tostring(n),GetFullName=function(s)return s.name end,GetAddress=function()return n end,
                     IsLocalPlayerController=function()return true end,HasAuthority=function()return false end,
                     GetWorld=function()return {GetAddress=function()return 1 end} end}
            end
            local pc,gs,pawn=obj(2),obj(3),obj(4)
            pc.PlayerState=obj(5)
            function gs:GetServerWorldTimeSeconds()return 10 end
            local check
            local turrets={target=function(text,clock)check=clock end}
        """ + helpers + route + """
            observe_stations(gs,pc,descriptors.B)
            turretTarget(obj(7),'x');assert(not check)
            turretTarget(pc,'x');assert(check('B',pawn)==10)
            assert(not check('C',pawn))
            pawn.name='replacement';assert(not check('B',pawn));pawn.name='4'
            pc.PlayerState=obj(6);assert(not check('B',pawn))
            viewer=nil;assert(not check('B',pawn))
            turrets=anim
            observe_stations(gs,pc,descriptors.B)
            function owner:GetTeamId()return 1 end
            function owner:GetFullName()return 'Turret' end
            function owner:GetWorld()return gs:GetWorld() end
            function pc:GetWorld()return gs:GetWorld() end
            local w=gs:GetWorld()
            function w:GetFullName()return 'World' end
            function gs:GetWorld()return w end
            function pc.PlayerState:GetWorld()return w end
         function RegisterHook(path,pre,post) receive=post;return 1,2 end
         function StaticFindObject(path)
          return {GetFullName=function()return 'Function '..path end,
           ForEachProperty=function(_,f)
            for _,field in ipairs({{'S','StrProperty',0},{'Type','NameProperty',16},{'MsgLifeTime','FloatProperty',24}}) do
             f({GetFullName=function()return field[2]..' '..path..':'..field[1] end,
                GetOffset_Internal=function()return field[3] end})
            end
           end}
         end
            local refresh=dispatcher({valid=valid,scope=function()end,report=function()end,
                                      turretTarget=turretTarget,boundary_warnings=false})
            refresh(pc,pc.PlayerState,true)
            local function deliver(tag)
             receive({get=function()return pc end},{get=function()return 'B|1|f|1|1|10000|0' end},
                     {get=function()return {ToString=function()return tag end} end})
             for i=1,20 do anim.tick(.1) end
            end
            deliver('T3TurretAimV2');assert(near(tip_yaw(),90))
            deliver('T3TurretAimV1');assert(near(tip_yaw(),0),tip_yaw())
        """)

    def test_guard_idle_notice_blends_without_moving_the_actor(self):
        self.lua.execute(self.TURNED.replace("spec,'base_turret')", "spec,'base_turret',nil,1)") + """
            local now,owned=5,true
            function owner:GetTeamId()return 1 end
            local function send(text)
             anim.target(text,function(map,pawn)
              if owned and map=='B' and pawn==owner then return now end
             end)
            end
            local function check(angle)
             for i=1,20 do anim.tick(.1) end
             assert(owner.rotation==90 and near(tip_yaw(),angle),tip_yaw())
            end
            check(90)
            send('B|1|f|1|1|5000|0')
            anim.tick(.25)
            assert(tip_yaw()>1 and tip_yaw()<89,tip_yaw())
            check(0)
            for _,bad in ipairs({'B|1|f|1|1|5000|1','B|1|f|2|2|5000|1','B|1|f|1|2|5000|1|x',
                                 'B|1|f|1|2|1000|1','C|1|f|1|2|5000|1'}) do send(bad);check(0) end
            send('B|1|f|1|2|5000|1');check(90)
            owner.health=0;check(-60)
            owner.health=5000;power.r_bGeneratorPowered=false;check(45)
            power.r_bGeneratorPowered=true;check(90)
            send('B|1|f|1|3|5000|0');check(0)
            now=8;check(90)
            send('B|1|f|1|4|8000|0');check(0)
            owned=false;check(90)
        """)

    def test_aim_without_a_readable_state_stays_on(self):
        self.lua.execute(self.TURNED + """
            owner.PoweredComp=nil
            for i=1,20 do anim.tick(.1) end
            assert(near(tip_yaw(),90),tip_yaw())
        """)

    def test_a_failed_state_reading_keeps_aim_and_is_reported_once(self):
        self.lua.execute(self.TURNED + """
            function owner:GetAddress() error('reading failed') end
            for i=1,20 do anim.tick(.1) end
            assert(near(tip_yaw(),90),tip_yaw())
            local n=0
            for _,line in ipairs(events) do if line:find('ASSET_PACK_TURRET_STATE_UNREAD|id=f|',1,true) then n=n+1 end end
            assert(n==1,n)
        """)

    # T3BackEndServer#1439: the turret's model faced the player while its shot left at the led angle. The barrel
    # now aims along the lead its own projectiles show (turret-shot-lead). Each shot is the fire cue, then the
    # projectile turning up in the world a tick or two later, as replication can deliver it.
    LEAD = """
        function yaw_of(q) return math.deg(2*math.atan(q.Z,q.W)) end
        shots=0
        function projectile(degrees,pawn,still)
         shots=shots+1
         local r,id=math.rad(degrees),1000+shots
         return {Instigator=pawn,GetAddress=function() return id end,
                 GetVelocity=function() if still then return {X=0,Y=0,Z=0} end
                                        return {X=9000*math.cos(r),Y=9000*math.sin(r),Z=0} end,
                 K2_GetActorRotation=function() return {Pitch=0,Yaw=degrees,Roll=0} end}
        end
        function shoot(degrees,pawn,still,late)
         anim.fired(owner)
         for i=1,late or 1 do anim.tick(.0) end
         projectiles[#projectiles+1]=projectile(degrees,pawn==nil and owner or pawn,still)
        end
        function turn(rate,seconds)
         for i=1,math.floor(seconds/.1+.5) do owner.rotation=owner.rotation+rate*.1;anim.tick(.1) end
        end
        owner.rotation=0
        anim.bind('l',source,owner,spec,'base_turret')
        for i=1,10 do anim.tick(.1) end
        pose=added[1]
        function off() return yaw_of(pose.DumTurn.Rotation)-owner.rotation end
        function leads()
         local n=0
         for _,line in ipairs(events) do if line:find('ASSET_PACK_TURRET_LEAD|id=l|',1,true) then n=n+1 end end
         return n
        end
    """

    def lead(self, script):
        self.lua.execute(self.LEAD + script)

    def test_guard_a_crossing_target_is_led_both_ways(self):
        self.lead("""
            turn(10,2);shoot(owner.rotation+5,nil,nil,2)
            turn(10,.8);assert(math.abs(off()-5)<.2,off())
            anim.fired(owner);turn(-10,.8);assert(math.abs(off()+5)<.3,off())
            assert(leads()==1)
        """)

    def test_guard_a_standing_target_has_no_lead(self):
        self.lead("""
            turn(0,2);shoot(owner.rotation+.3)
            turn(0,.8);assert(math.abs(off())<.01,off())
        """)

    def test_guard_a_lost_target_returns_the_barrel_to_the_view(self):
        self.lead("""
            turn(10,2);shoot(owner.rotation+5)
            turn(0,2);assert(math.abs(off())<.05,off())
        """)

    def test_guard_a_new_target_never_keeps_the_old_side(self):
        self.lead("""
            turn(10,2);shoot(owner.rotation+5)
            turn(-30,.5);assert(off()<0,off())
        """)

    def test_guard_another_turrets_shot_is_ignored(self):
        self.lead("""
            local other={GetAddress=function() return 9 end}
            turn(10,2);shoot(owner.rotation+5,other)
            projectiles[#projectiles+1]={Instigator=nil,GetAddress=function() return 5 end}
            turn(10,.8);assert(math.abs(off())<.2,off())
        """)

    def test_guard_an_old_projectile_is_not_read_again(self):
        self.lead("""
            turn(10,2);shoot(owner.rotation+5)
            turn(10,.5);anim.fired(owner)
            turn(20,.5);assert(math.abs(off()-10)<.5,off())
        """)

    def test_guard_the_look_ends_when_no_projectile_arrives(self):
        self.lead("""
            local looks=0
            local find=find_projectiles_impl
            find_projectiles_impl=function() looks=looks+1;return find() end
            turn(10,2);anim.fired(owner)
            for i=1,60 do anim.tick(1/30) end
            assert(looks==3,looks)
            local before=looks;turn(10,1);assert(looks==before)
        """)

    def test_guard_scans_are_shared_and_capped_when_turrets_fire_at_once(self):
        # Many turrets firing in one fight: a cue every tick keeps a look due every tick, yet one scan serves all
        # waiting turrets and no more than six run in any second.
        self.lead("""
            local looks=0
            local find=find_projectiles_impl
            find_projectiles_impl=function() looks=looks+1;return find() end
            turn(10,1)
            for i=1,30 do anim.fired(owner);owner.rotation=owner.rotation+1;anim.tick(.1) end
            assert(looks<=18 and looks>=12,looks)
            local before=looks
            for i=1,3 do anim.fired(owner);anim.fired(owner);anim.tick(.01) end
            assert(looks-before<=1,looks-before)
        """)

    def test_guard_the_look_lasts_as_long_at_500_fps(self):
        # The user plays at up to 500 fps: three scans spaced 30, 100 and 250 ms after the cue, not three frames.
        self.lead("""
            local looks,at=0,{}
            local find=find_projectiles_impl
            local clock=0
            find_projectiles_impl=function() looks=looks+1;at[#at+1]=clock;return find() end
            turn(10,2);anim.fired(owner)
            for i=1,500 do clock=clock+1/500;anim.tick(1/500) end
            assert(looks==3,looks)
            assert(math.abs(at[1]-.03)<.003 and math.abs(at[2]-.1)<.003 and math.abs(at[3]-.25)<.003,
                   at[1]..' '..at[2]..' '..at[3])
        """)

    def test_guard_a_shot_replicated_200_ms_late_is_found_at_500_fps(self):
        self.lead("""
            for i=1,20 do owner.rotation=owner.rotation+1;anim.tick(.1) end
            anim.fired(owner);local cue=owner.rotation
            for i=1,100 do owner.rotation=owner.rotation+10/500;anim.tick(1/500) end
            projectiles[#projectiles+1]=projectile(cue+5,owner)
            -- The offset then eases in at its slew (turret-lead-smoothing).
            for i=1,200 do owner.rotation=owner.rotation+10/500;anim.tick(1/500) end
            assert(leads()==1,leads())
            assert(math.abs(off()-5)<.2,off())
        """)

    def test_guard_a_late_projectile_is_compared_with_the_view_at_its_cue(self):
        self.lead("""
            turn(10,2);anim.fired(owner);local cue=owner.rotation
            turn(10,.2);projectiles[#projectiles+1]=projectile(cue+5,owner)
            turn(10,.5);assert(math.abs(off()-5)<.2,off())
        """)

    def test_a_shot_without_velocity_reads_its_rotation(self):
        self.lead("""
            turn(10,2);shoot(owner.rotation+5,nil,true)
            turn(10,.8);assert(math.abs(off()-5)<.2,off())
        """)

    def test_guard_the_lead_angle_is_capped(self):
        self.lead("""
            turn(10,2);shoot(owner.rotation+19)
            turn(90,.8);shoot(owner.rotation+19)
            turn(90,.8);local o=(off()+180)%360-180;assert(o<=30.01 and o>25,o)
        """)

    def test_guard_a_turret_that_stops_firing_drops_its_lead(self):
        self.lead("""
            turn(10,2);shoot(owner.rotation+5)
            turn(10,.8);assert(math.abs(off()-5)<.2,off())
            turn(10,1.5);assert(math.abs(off())<.01,off())
            shoot(owner.rotation+5);turn(10,.5);assert(leads()==2)
        """)

    # T3BackEndServer#1439, .003 match: the barrel pointed where it shot but was "jerky". A target crosses at 30
    # degrees a second while the turret fires twice a second. The view reaches the client every frame, or in 10 Hz
    # steps as replication can deliver it. Each shot's projectile turns up two frames after its cue, with the lead
    # the host gave it. Phase one has no shots: the look-at following the view alone (TA's own interp speed). Phase
    # two fires with leads that jump from shot to shot, as the match's estimates did.
    CROSSING = """
        spec.look_at[1].interp_speed=10
        local fps,net,aheads,shoot_from=...
        local list={}
        for a in aheads:gmatch('[^,]+') do list[#list+1]=tonumber(a) end
        owner.rotation=0
        anim.bind('c',source,owner,spec,'base_turret')
        for i=1,10 do anim.tick(.1) end
        local pose=added[1]
        local function yaw() return math.deg(2*math.atan(pose.DumTurn.Rotation.Z,pose.DumTurn.Rotation.W)) end
        local function wrapd(a) return (a+180)%360-180 end
        local dt,rate=1/fps,30
        local time,target,since_net,shot,next_fire=0,0,0,0,shoot_from
        local last,pending=yaw(),nil
        local alone,led,off_at_fire=0,0,0
        while time<shoot_from+6 do
         time=time+dt
         target=target+rate*dt
         since_net=since_net+dt
         if net==0 or since_net>=1/net-1e-9 then since_net=0;owner.rotation=target end
         local fire_dir
         if time>=next_fire then
          next_fire=next_fire+.5
          shot=shot+1
          anim.fired(owner)
          fire_dir=owner.rotation+list[(shot-1)%#list+1]*rate
          pending={dir=fire_dir,frames=2,id=7000+shot}
         end
         anim.tick(dt)
         local y=yaw()
         local speed=math.abs(wrapd(y-last))/dt
         last=y
         if time>1 and time<shoot_from then alone=math.max(alone,speed) end
         if time>shoot_from then led=math.max(led,speed) end
         if fire_dir and time>shoot_from+3 then off_at_fire=math.max(off_at_fire,math.abs(wrapd(y-fire_dir))) end
         if pending then
          pending.frames=pending.frames-1
          if pending.frames==0 then
           local r,id=math.rad(pending.dir),pending.id
           projectiles[#projectiles+1]={Instigator=owner,GetAddress=function() return id end,
             GetVelocity=function() return {X=9000*math.cos(r),Y=9000*math.sin(r),Z=0} end}
           pending=nil
          end
         end
        end
        return alone,led,off_at_fire
    """

    def crossing(self, fps, net, aheads):
        self.setUp()
        return self.lua.execute(self.CROSSING, fps, net, aheads, 4)

    def test_guard_jumping_lead_estimates_never_turn_the_barrel_faster_than_aim_plus_the_lead_slew(self):
        slew = 20  # LEAD_SLEW, degrees a second
        for fps in (60, 500):
            for net in (0, 10):
                with self.subTest(fps=fps, net=net):
                    alone, led, _ = self.crossing(fps, net, '.4,.7,.2,.6,0,.9')
                    self.assertLessEqual(led, alone + slew + 1, (alone, led))

    def test_guard_the_barrel_points_along_the_shot_when_it_fires(self):
        for fps in (60, 500):
            for net in (0, 10):
                with self.subTest(fps=fps, net=net):
                    _, _, off = self.crossing(fps, net, '.5')
                    self.assertLessEqual(off, 6, off)

    def test_an_old_shot_still_in_flight_is_never_read_as_the_new_one(self):
        # A missed scan leaves an earlier projectile unseen; the next cue takes the youngest, this shot's.
        self.lead("""
            turn(10,2)
            local old=projectile(owner.rotation-20,owner)
            old.GetGameTimeSinceCreation=function() return 2 end
            projectiles[#projectiles+1]=old
            anim.fired(owner);anim.tick(0)
            local new=projectile(owner.rotation+5,owner)
            new.GetGameTimeSinceCreation=function() return .01 end
            projectiles[#projectiles+1]=new
            turn(10,.8);assert(math.abs(off()-5)<.2,off())
        """)

    def test_an_unreadable_age_never_beats_a_readable_younger_shot(self):
        self.lead("""
            turn(10,2)
            local old=projectile(owner.rotation-20,owner)
            old.GetGameTimeSinceCreation=function() error('no age') end
            projectiles[#projectiles+1]=old
            anim.fired(owner);anim.tick(0)
            local new=projectile(owner.rotation+5,owner)
            new.GetGameTimeSinceCreation=function() return .01 end
            projectiles[#projectiles+1]=new
            turn(10,.8);assert(math.abs(off()-5)<.2,off())
        """)

    def test_a_new_shot_at_a_reused_address_is_still_read(self):
        self.lead("""
            turn(10,2);shoot(owner.rotation+5)
            local first=projectiles[#projectiles]
            first.GetFullName=function() return 'ValProjectile A' end
            turn(10,.5)
            anim.fired(owner);anim.tick(0)
            local again=projectile(owner.rotation+10,owner)
            again.GetAddress=first.GetAddress
            again.GetFullName=function() return 'ValProjectile B' end
            projectiles={again}
            turn(10,.8);assert(off()>6,off())
        """)

    def test_a_slow_far_target_still_teaches_the_lead(self):
        # About 4 degrees a second: a far target crossing slowly. Its first estimate is taken.
        self.lead("""
            turn(4,2);shoot(owner.rotation+8)
            turn(4,.8);assert(math.abs(off()-8)<.5,off())
        """)

    def test_guard_no_begin_play_hook_and_projectiles_come_from_the_tick_look(self):
        client = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        anim = (ROOT / 'runtime-fixes/turret_anim.lua').read_text(encoding='utf-8')
        self.assertNotIn('RegisterBeginPlay', anim)
        self.assertNotIn('turrets.shot', client)
        start = client.index('-- FIX(turret-shot-lead-source)')
        self.assertIn("local function find_projectiles() return FindAllOf('ValProjectile') or {} end",
                      client[start:start + 600])
        self.assertIn('find_projectiles=find_projectiles})', client)
        self.assertIn('local looked,why=pcall(find_shots,dt)', anim)

    def test_state_sampler_takes_the_mesh_from_the_model_not_the_poseable_copy(self):
        # T3FrontEndClient#1002: in UE 5.3 a poseable mesh component has no GetSkeletalMeshAsset, so reading the mesh
        # from the copy skipped every base turret's state animation.
        self.lua.execute("""
            local mesh={name='model mesh'}
            function source:GetSkeletalMeshAsset() return mesh end
            local add=owner.AddComponentByClass
            function owner:AddComponentByClass(class)
             local c=add(self,class)
             if class.path=='/Script/Engine.PoseableMeshComponent' then c.GetSkeletalMeshAsset=nil end
             function c:SetSkinnedAssetAndUpdate(m) self.mesh=m end
             return c
            end
            anim.bind('s',source,owner,spec,'base_turret')
            for i=1,10 do anim.tick(.1) end
            for _,line in ipairs(events) do assert(not line:find('ASSET_PACK_TURRET_STATE_SKIPPED',1,true),line) end
            assert(added[2].mesh==mesh and added[2].destroyed)
            assert(added[1].Tip.Translation.Z==10)
        """)

    def test_bad_animation_is_discarded_without_disabling_aim(self):
        self.lua.execute("""
            bad=true;anim.bind('b',source,owner,spec,'base_turret')
            for i=1,50 do anim.tick(.025) end
            assert(added[2].destroyed and events[3]:find('ASSET_PACK_TURRET_STATE_SKIPPED',1,true))
            owner.rotation=-45;anim.tick(.1);assert(added[1].DumTurn.Rotation.Z<0)
        """)

    def test_stop_releases_incomplete_sample(self):
        self.lua.execute("""
            anim.bind('c',source,owner,spec,'base_turret')
            anim.tick(.01);anim.stop()
            assert(added[1].destroyed and added[2].destroyed and source.visible)
        """)

    def test_turning_back_to_rest_writes_the_whole_chain_once(self):
        self.lua.execute("""
            anim.bind_turns('t',source,owner,turns,'base_turret')
            anim.tick(1);local pose=added[1]
            assert(pose.Tip.Rotation.Z>.5)
            owner.rotation=0;anim.tick(1)
            assert(pose.DumTurn.Rotation.Z==0 and pose.Tip.Rotation.Z==0)
            local written=pose.Tip;anim.tick(1);assert(written==pose.Tip)
        """)

    def test_pending_and_active_alternates_hide_the_pose_and_barrel(self):
        self.lua.execute("""
            source.visible=true
            anim.bind_turns('t',source,owner,turns,'base_turret',{barrel='barrel_aa'})
            assert(not anim.set_alternate(owner,source,true))
            anim.tick(.1)
            assert(source.visible and not added[1].visible and not added[2].visible)
            assert(anim.set_alternate(owner,source,false))
            assert(not source.visible and added[1].visible and added[2].visible)
            assert(not anim.set_alternate(owner,owner,true) and not source.visible)
            assert(anim.set_alternate(owner,source,true))
            anim.tick(.1)
            assert(source.visible and not added[1].visible and not added[2].visible)
            anim.stop()
            assert(not anim.set_alternate(owner,source,false))
        """)

    def test_recycled_owner_does_not_lose_or_redirect_fire(self):
        self.lua.execute("""
            local function mount()
             anim.bind_turns('t',source,owner,turns,'base_turret',{barrel='barrel_aa'})
             anim.tick(.1)
            end
            mount()
            local old=owner
            owner=setmetatable({},{__index=old})
            mount()
            local barrel=added[4]
            old.destroyed=true
            owner.destroyed=false
            anim.tick(.1)
            anim.fired(owner)
            assert(barrel.anim and barrel.anim.path:find('A_AA_Fire1',1,true))
            anim.set_alternate(owner,source,true)
            anim.fired(owner)
            assert(barrel.anim.path:find('A_AA_Fire1',1,true))
        """)
