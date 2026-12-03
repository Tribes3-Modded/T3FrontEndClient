"""Check flag marker projection into the full-screen HUD canvas."""

from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


SOURCE = (Path(__file__).with_name('lua') / 'client.lua').read_text(encoding='utf-8')

FIXTURE = r"""
local f={viewport={X=1920,Y=1080},dpi=1.5,front=true}
local function valid(o) return type(o)=='table' end
local function same_object(a,b) return valid(a) and a==b end
local layout={}
function layout:GetViewportSize() return f.viewport end
function layout:GetViewportScale() return f.dpi end
local function StaticFindObject(path)
 if path=='/Script/UMG.Default__WidgetLayoutLibrary' then return layout end
end
f.pc={PlayerCameraManager={
 GetCameraLocation=function()return {X=0,Y=0,Z=0}end,
 GetCameraRotation=function()return {Yaw=0,Pitch=0}end,
}}
function f.pc:ProjectWorldLocationToScreen(target,out,relative)
 assert(relative==false)
 out.ScreenLocation={X=target.X,Y=target.Y}
 return f.front
end
function f.newSlot()
 return {
  SetAutoSize=function(self,value) assert(value);self.configured=true end,
  SetAlignment=function(_,value) assert(value.X==0.5 and value.Y==0.5) end,
  SetAnchors=function(self,value)
   assert(value.Minimum.X==value.Maximum.X and value.Minimum.Y==value.Maximum.Y)
   self.anchor=value.Minimum
  end,
  SetPosition=function(self,pos) assert(self.configured);self.position=pos end,
 }
end
local parent={}
f.entry={scale=0.25,widget={Slot=f.newSlot(),GetParent=function()return parent end,
 GetDesiredSize=function()return {X=80,Y=60}end}}
"""


class FlagMarkerProjectionTest(unittest.TestCase):
    def fixture(self):
        start = SOURCE.index('local function flag_marker_projection(valid)')
        end = SOURCE.index('-- Use the original overlay widgets', start)
        return LuaRuntime().execute(FIXTURE + SOURCE[start:end] + """
            local project=flag_marker_projection(valid)
            function f.project(x,y,z,lift,sampleTime)
                return project(f.entry,f.pc,{X=x,Y=y,Z=z or 0},lift,sampleTime)
            end
            return f
        """)

    def assert_on_screen(self, fixture, x, y):
        self.assertTrue(fixture.project(x, y))
        slot = fixture.entry.widget.Slot
        self.assertEqual((slot.position.X, slot.position.Y), (0, 0))
        self.assertAlmostEqual(slot.anchor.X * fixture.viewport.X, x)
        self.assertAlmostEqual(slot.anchor.Y * fixture.viewport.Y, y)

    def test_marker_follows_projected_target(self):
        fixture = self.fixture()
        for target in ((560, 83), (912, 341), (1194, 616)):
            self.assert_on_screen(fixture, *target)

    def test_resize_dpi_change_and_recreated_slot(self):
        fixture = self.fixture()
        self.assert_on_screen(fixture, 800, 500)
        fixture.viewport.X, fixture.viewport.Y = 960, 540
        fixture.dpi = 0.75
        fixture.entry.widget.Slot = fixture.newSlot()
        self.assert_on_screen(fixture, 400, 250)

    def test_carrier_filter_reduces_jitter_and_bounds_tracking_error(self):
        fixture = self.fixture()
        positions = []
        for frame, x in enumerate((960, 966, 954, 966, 954, 966, 954)):
            self.assertTrue(fixture.project(x, 540, 0, 8, frame / 60))
            positions.append(fixture.entry.widget.Slot.anchor.X * fixture.viewport.X)
        self.assertEqual(positions[0], 960)
        self.assertLess(max(positions[1:]) - min(positions[1:]), 4)

        self.assertTrue(fixture.project(1380, 540, 0, 8, 7 / 60))
        marker_x = fixture.entry.widget.Slot.anchor.X * fixture.viewport.X
        self.assertAlmostEqual(1380 - marker_x, 8 * fixture.dpi)
        for frame in range(8, 38):
            fixture.project(1380, 540, 0, 8, frame / 60)
        self.assertAlmostEqual(fixture.entry.widget.Slot.anchor.X * fixture.viewport.X,
                               1380, places=2)

    def test_carrier_filter_resets_at_viewport_and_tracking_transitions(self):
        fixture = self.fixture()
        fixture.project(800, 540, 0, 8, 1.0)
        fixture.project(5000, 540, 0, 8, 1.02)
        self.assertAlmostEqual(fixture.entry.widget.Slot.anchor.X * fixture.viewport.X,
                               fixture.viewport.X - (10 + 8) * fixture.dpi)
        fixture.project(1190, 540, 0, 8, 1.04)
        self.assertAlmostEqual(fixture.entry.widget.Slot.anchor.X * fixture.viewport.X, 1190)

        fixture.project(1110, 540, 0, 8)
        self.assertAlmostEqual(fixture.entry.widget.Slot.anchor.X * fixture.viewport.X, 1110)
        fixture.project(1180, 540, 0, 8, 1.06)
        self.assertAlmostEqual(fixture.entry.widget.Slot.anchor.X * fixture.viewport.X, 1180)
        fixture.project(1240, 540, 0, 8, 2.0)
        self.assertAlmostEqual(fixture.entry.widget.Slot.anchor.X * fixture.viewport.X, 1240)

        fixture.viewport.X, fixture.viewport.Y = 960, 540
        fixture.dpi = 0.75
        fixture.project(610, 300, 0, 8, 2.02)
        self.assertAlmostEqual(fixture.entry.widget.Slot.anchor.X * fixture.viewport.X, 610)
        fixture.entry.widget.Slot = fixture.newSlot()
        fixture.project(640, 300, 0, 8, 2.04)
        self.assertAlmostEqual(fixture.entry.widget.Slot.anchor.X * fixture.viewport.X, 640)

    def test_offscreen_and_behind_camera_targets_stay_inside_viewport(self):
        fixture = self.fixture()
        for front, target in ((True, (5000, 540)), (False, (-40, 800))):
            fixture.front = front
            self.assertTrue(fixture.project(*target, 0, 40))
            anchor = fixture.entry.widget.Slot.anchor
            self.assertAlmostEqual(anchor.X * 1920, 1920 - (10+8)*1.5)
            self.assertAlmostEqual(anchor.Y * 1080, 540)

    def test_clamp_setting_pins_vertical_offscreen_targets_to_the_sides(self):
        fixture = self.fixture()
        margin_x, margin_y = (10 + 8) * fixture.dpi, (7.5 + 8) * fixture.dpi
        for front, target, expected in (
                (True, (1100, -600), (1920 - margin_x, margin_y)),
                (True, (820, 1600), (margin_x, 1080 - margin_y)),
                (False, (-40, 1, 800), (1920 - margin_x, margin_y)),
                (False, (-40, -1, -800), (margin_x, 1080 - margin_y))):
            with self.subTest(front=front, target=target):
                fixture = self.fixture()
                widget = fixture.entry.widget
                fixture.front = front
                widget.CachedCanBeClamped = True
                self.assertTrue(fixture.project(*target))
                point = widget.Slot.anchor
                self.assertAlmostEqual(point.X * 1920, expected[0])
                self.assertAlmostEqual(point.Y * 1080, expected[1])

        fixture = self.fixture()
        widget = fixture.entry.widget
        widget.CachedCanBeClamped = False
        self.assertTrue(fixture.project(1100, -600))
        point = widget.Slot.anchor
        self.assertGreater(point.X * 1920, 960)
        self.assertLess(point.X * 1920, 1920 - margin_x)
        self.assertAlmostEqual(point.Y * 1080, margin_y)

        widget.CachedCanBeClamped = True
        self.assert_on_screen(fixture, 1100, 400)

    def test_side_clamp_holds_its_edge_through_small_direction_changes(self):
        fixture = self.fixture()
        widget = fixture.entry.widget
        widget.CachedCanBeClamped = True
        margin = (10 + 8) * fixture.dpi

        for x in (820, 959, 961, 958, 963):
            self.assertTrue(fixture.project(x, -600))
            self.assertAlmostEqual(widget.Slot.anchor.X * 1920, margin)

        self.assertTrue(fixture.project(1020, -600))
        self.assertAlmostEqual(widget.Slot.anchor.X * 1920, 1920 - margin)
        self.assertTrue(fixture.project(959, -600))
        self.assertAlmostEqual(widget.Slot.anchor.X * 1920, 1920 - margin)

        self.assert_on_screen(fixture, 960, 400)
        self.assertTrue(fixture.project(959, -600))
        self.assertAlmostEqual(widget.Slot.anchor.X * 1920, margin)

        fixture.front = False
        for target_y in (-1, 1, -2, 2):
            self.assertTrue(fixture.project(-40, target_y, 800))
            self.assertAlmostEqual(widget.Slot.anchor.X * 1920, margin)
        self.assertTrue(fixture.project(-40, 100, 800))
        self.assertAlmostEqual(widget.Slot.anchor.X * 1920, 1920 - margin)

    def test_projected_edge_padding_grows_with_marker_size(self):
        fixture = self.fixture()
        for scale in (0.25, 0.5, 0.75, 1.0):
            with self.subTest(scale=scale):
                fixture.entry.scale = scale
                self.assertTrue(fixture.project(5000, 540, 0, 32 * scale))
                self.assertAlmostEqual(fixture.entry.widget.Slot.anchor.X * 1920,
                                       1920 - (40 * scale + 8) * fixture.dpi)

    def test_vertical_lift_keeps_horizontal_alignment_and_respects_the_top_edge(self):
        fixture = self.fixture()
        for lift, screen_y, expected_y in ((8, 500, 476.75), (40, 500, 428.75), (40, 70, 23.25)):
            with self.subTest(lift=lift, screen_y=screen_y):
                self.assertTrue(fixture.project(800, screen_y, 0, lift))
                anchor = fixture.entry.widget.Slot.anchor
                self.assertAlmostEqual(anchor.X * 1920, 800)
                self.assertAlmostEqual(anchor.Y * 1080, expected_y)

    def test_hud_pulse_updates_pickup_toss_and_return_without_a_native_widget_tick(self):
        for scale in (0.25, 0.5, 0.75, 1.0):
            with self.subTest(scale=scale):
                self.check_hud_pulse(scale)

    def check_hud_pulse(self, scale):
        start = SOURCE.index('local function enabled_flag_markers(env)')
        end = SOURCE.index('local shockLanceVisualFailed', start)
        holder = SOURCE[SOURCE.index('local function flag_hud_holder'):SOURCE.index('local ctfFlagHud=')]
        runtime = SOURCE[start:end].replace('local markerScale=0.25', f'local markerScale={scale}', 1)
        result = LuaRuntime().execute(f'local chosenScale={scale}\n' + r"""
            local function valid(o) return type(o)=='table' and not o.destroyed end
            local function same_object(a,b) return valid(a) and valid(b) and a==b end
            local world={GetAddress=function(self)return self end}
            local function actor(x)
                local a={x=x}
                function a:GetWorld() return world end
                function a:GetAddress() return self end
                function a:GetFullName() return tostring(self) end
                function a:SetRenderTransformPivot(v) self.pivot=v end
                function a:SetRenderScale(v) self.scale=v end
                function a:K2_GetActorLocation() return {X=self.x,Y=0,Z=0} end
                return a
            end
            local pc,ps,gs,pawn=actor(0),actor(0),actor(0),actor(0)
            ps.r_TeamId=1
            function gs:GetServerWorldTimeSeconds() return 1 end
            pc.PlayerState,pc.Pawn=ps,pawn
            function pc:IsLocalPlayerController() return true end
            function pc:HasAuthority() return false end
            pawn.bInitialized=true
            function pawn:GetHealth() return 1000 end
            function pawn:IsAlive() return true end
            local flags={actor(500),actor(1500)}
            for i,flag in ipairs(flags) do
                flag.r_TeamId,flag.mode=i,1
                flag.holderInfo={bReturned=false}
                flag.Mesh={owner=flag,centerZ=20}
                function flag:GetHeldBy() return self.holderInfo end
                function flag:GetOwner() return self.owner end
                function flag:GetFlagState() return self.mode end
            end
            local parent,widgets={visibility=1},{}
            function parent:GetWorld() return world end
            function parent:GetAddress() return self end
            function parent:GetVisibility() return self.visibility end
            function parent:SetVisibility(value) self.visibility=value end
            function parent:GetChildrenCount() return #widgets end
            function parent:GetChildAt(i) return widgets[i+1] end
            function parent:RemoveChildAt(i) table.remove(widgets,i+1) end
            function parent:AddChildToCanvas(widget) table.insert(widgets,widget) end
            local overlay={Flags=parent,GetWorld=parent.GetWorld,GetFullName=function()return '/Engine/Transient.test' end}
            local bases={actor(500),actor(1500),actor(2500)}
            bases[1].CachedFlag,bases[2].CachedFlag=flags[1],flags[2]
            for _,base in ipairs(bases) do
                base.returned={}
                function base:GetOwningPlayer() return pc end
                function base:OnFlagHeldChanged(flag,info,lastInfo)
                    assert(flag and info and lastInfo, 'native base callback requires three arguments')
                    self.returned[flag.r_TeamId]=info.bReturned
                    self.stateUpdates=(self.stateUpdates or 0)+1
                end
            end
            bases[3].GetOwningPlayer=function() return pawn end
            local library={}
            function library:Create()
                local w=actor(0)
                function w:GetParent() return parent end
                function w:UpdateFlagActor(flag) self.CachedActor=flag end
                function w:SetVisibility(value) self.visibility=value end
                function w:ShowOverlay(value) self.shown=value end
                function w:IsA() return true end
                function w:StopAllAnimations() self.stoppedAnimations=true end
                function w:OnFlagHeldChanged(flag,info,lastInfo)
                    assert(flag==self.CachedActor and info and lastInfo, 'native objective callback requires three arguments')
                    self.cachedReturned=info.bReturned
                    self.stateUpdates=(self.stateUpdates or 0)+1
                    if info.bReturned then
                        self.timerActive=false
                        self.timerShown=false
                        self.shown=false
                    end
                end
                w.BackgroundSwitcher={SetActiveWidget=function() end}
                w.ActionLabelGroup={SetVisibility=function() end}
                w.ActionText={SetText=function(self,v) self.text=v end}
                w.DistanceText={SetText=function() end}
                local container,content=actor(0),actor(0)
                container.Slot={SetAlignment=function(self,v) self.alignment=v end,
                    SetAnchors=function(self,v) self.anchors=v end}
                content.Slot={SetAlignment=function(self,v) self.alignment=v end}
                function content:GetParent() return container end
                function content:SetRenderTranslation(v) self.translation=v end
                function w:SetRenderTranslation(v) self.translation=v end
                w.Content=content
                return w
            end
            local system={}
            function system:GetComponentBounds(mesh,origin,extent)
                origin.X,origin.Y,origin.Z=mesh.owner.x,15,mesh.centerZ
                extent.Z=100
            end
            local function StaticFindObject(path)
                if path:find('KismetSystemLibrary',1,true) then return system end
                return path:find('Library',1,true) and library or {}
            end
            local function FindAllOf(name)
                if name=='TopPickup_Flag' then return flags end
                if name=='UI_Game_Overlay_FlagBase_C' then return bases end
                return {overlay}
            end
            local function FText(value) return value end
            local nextPulse
            local function ExecuteInGameThreadWithDelay(_,fn) nextPulse=fn end
            local function flag_marker_projection() return function(entry,_,target,lift,carrierTime)
                entry.widget.carrierTime=carrierTime
                entry.widget.projectedX=target.X
                entry.widget.projectedY=target.Y
                entry.widget.projectedZ=target.Z
                entry.widget.lift=lift
                return true
            end end
        """ + holder + runtime + r"""
            local noop=function()end
            local tick=enabled_flag_markers({valid=valid,signature=noop,report=noop,scope=noop})
            flags[2].holderInfo.bReturned=true
            tick(pc,ps,gs)
            nextPulse()
            local home,enemy=widgets[1],widgets[2]
            local duplicate=library:Create()
            duplicate:UpdateFlagActor(flags[2])
            parent:AddChildToCanvas(duplicate)
            tick(pc,ps,gs)
            assert(#widgets==2 and widgets[2]==enemy)
            assert(not enemy.shown and enemy.cachedReturned)
            assert(enemy.TickFrequency==0 and enemy.stoppedAnimations)
            assert(enemy.scale.X==chosenScale and enemy.scale.Y==chosenScale)
            assert(enemy.pivot.X==0.5 and enemy.pivot.Y==0.5)
            assert(bases[2].scale.X==chosenScale)
            assert(enemy.Content:GetParent().Slot.anchors.Minimum.X==0.5)
            assert(enemy.Content.Slot.alignment.Y==0.5)
            assert(enemy.Content.translation.X==0 and enemy.Content.translation.Y==0)
            flags[2].holderInfo={bReturned=false}
            nextPulse()
            assert(parent.visibility==4 and enemy.shown and enemy.projectedX==1500)
            assert(enemy.projectedY==15 and enemy.projectedZ==120 and enemy.lift==8 and enemy.carrierTime==nil)
            local carrier=actor(1300)
            carrier.Mesh={K2_GetComponentLocation=function()return {X=carrier.x,Y=-35,Z=100}end}
            carrier.CapsuleComponent={
                K2_GetComponentLocation=function()return {X=carrier.x,Y=5,Z=208}end,
                GetScaledCapsuleHalfHeight=function()return 100 end,
            }
            flags[2].holderInfo.Holder=carrier
            flags[2].owner=carrier
            flags[2].mode=2
            flags[2].x=900
            nextPulse()
            assert(enemy.shown and enemy.projectedX==1300 and enemy.projectedY==5)
            assert(enemy.projectedZ==332 and enemy.lift==32*chosenScale and enemy.carrierTime==1)
            carrier.x=1400
            flags[2].x=13000
            nextPulse()
            assert(enemy.projectedX==1400 and enemy.projectedZ==332 and enemy.lift==32*chosenScale)
            carrier.CapsuleComponent=nil
            nextPulse()
            assert(enemy.projectedX==1400 and enemy.projectedY==-35 and enemy.projectedZ==290)
            carrier.Mesh=nil
            nextPulse()
            assert(enemy.projectedX==1400 and enemy.projectedY==0 and enemy.projectedZ==190)
            carrier.bInitialized,carrier.alive=true,true
            function carrier:IsAlive() return self.alive end
            local attachment={GetOwner=function() return carrier end}
            local root={GetAttachParent=function(self) return self.parent end,parent=attachment}
            flags[2].RootComponent=root
            nextPulse()
            root.parent=nil -- Detachment can precede the replicated owner and state.
            flags[2].x=1000
            nextPulse()
            assert(enemy.projectedX==1000 and enemy.projectedY==15 and enemy.projectedZ==120 and enemy.lift==8)
            root.parent=attachment
            nextPulse()
            assert(enemy.projectedX==1400)
            carrier.alive=false -- Death can arrive even before the attachment clears.
            nextPulse()
            assert(enemy.projectedX==1000 and enemy.lift==8)
            flags[2].RootComponent,flags[2].owner=nil,nil
            flags[2].mode=4
            local flagMesh=flags[2].Mesh
            flags[2].Mesh=nil
            nextPulse()
            assert(enemy.projectedX==1000 and enemy.projectedY==0 and enemy.projectedZ==150)
            flags[2].Mesh=flagMesh
            flags[2].r_HeldBy=flags[2].holderInfo
            flags[2].holderInfo.Holder=pawn
            flags[2].owner=pawn
            flags[2].mode=2
            nextPulse()
            assert(not enemy.shown and home.ActionText.text=='GO HERE')
            flags[2].owner=nil
            flags[2].x=900
            flags[2].mode=4
            nextPulse()
            assert(enemy.shown and enemy.projectedX==900 and home.ActionText.text=='DEFEND')
            enemy.projectedX=-1
            flags[2].Mesh.centerZ=75
            nextPulse()
            assert(enemy.projectedX==900 and enemy.projectedZ==175)
            assert(enemy.translation.X==0 and enemy.translation.Y==0)
            assert(enemy.Content.translation.X==0 and enemy.Content.translation.Y==0)
            enemy.timerActive,enemy.timerShown=true,true
            flags[2].holderInfo={Holder=pawn,bReturned=true}
            -- Return can arrive before movement and the old owner are cleared.
            flags[2].owner=pawn
            flags[2].mode=1
            nextPulse()
            assert(not enemy.shown and enemy.visibility==1)
            assert(enemy.cachedReturned and not enemy.timerActive and not enemy.timerShown)
            assert(home.ActionText.text=='DEFEND' and enemy.projectedX==900)
            assert(bases[1].returned[2] and bases[2].returned[2] and not bases[3].stateUpdates)
            local updates=enemy.stateUpdates
            local baseUpdates=bases[1].stateUpdates
            nextPulse()
            assert(not enemy.shown and enemy.stateUpdates==updates and bases[1].stateUpdates==baseUpdates)
            -- Picking up and dropping again must reactivate this same widget.
            flags[2].holderInfo={Holder=pawn,bReturned=false}
            flags[2].mode=2
            nextPulse()
            assert(not enemy.shown and not enemy.cachedReturned and home.ActionText.text=='GO HERE')
            assert(not bases[1].returned[2] and not bases[2].returned[2])
            flags[2].owner=nil
            flags[2].mode=4
            flags[2].x=1100
            nextPulse()
            assert(enemy.shown and enemy.projectedX==1100 and home.ActionText.text=='DEFEND')
            -- The same native reset must apply to a friendly returned flag.
            flags[1].mode=4
            flags[1].x=700
            nextPulse()
            assert(home.shown and home.ActionText.text=='RETURN' and home.projectedX==700)
            home.timerActive,home.timerShown=true,true
            flags[1].holderInfo={bReturned=true}
            flags[1].mode=1
            nextPulse()
            assert(not home.shown and home.visibility==1 and home.cachedReturned)
            assert(not home.timerActive and not home.timerShown and home.projectedX==700)
            assert(bases[1].returned[1] and bases[2].returned[1])
            bases[2].destroyed=true
            flags[2].holderInfo={Holder=pawn,bReturned=true}
            flags[2].owner=pawn
            flags[2].mode=1
            enemy.timerActive,enemy.timerShown=true,true
            nextPulse()
            assert(enemy.shown and enemy.visibility==4 and enemy.cachedReturned)
            assert(not enemy.timerActive and not enemy.timerShown and enemy.projectedX==1500)
            assert(enemy.projectedZ==120 and enemy.lift==8)
            return true
        """)
        self.assertTrue(result)
