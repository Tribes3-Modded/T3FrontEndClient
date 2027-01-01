"""Exercise the production minimap binding with generated community map rows."""

from pathlib import Path
import math
import tempfile
import unittest
from unittest.mock import patch

import player_profile

from lupa.lua54 import LuaRuntime

from community_maps import MapDefinition, lua_map_definitions


ROOT = Path(__file__).resolve().parent
SOURCE = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
MAPS = (
    ('KatabaticT22026', 'KatabaticT2', 'Arena_KatabaticT2_2026_P', 146000),
    ('MinotaurT22026', 'MinotaurT2', 'Arena_MinotaurT2_2026_P', 122000),
    ('BeggarsRunTWLT22026', 'BeggarsRunTWLT2', 'Arena_BeggarsRunTWLT2_2026_P', 132000),
    ('QuagmireTWLT22026', 'QuagmireTWLT2', 'Arena_QuagmireTWLT2_2026_P', 161000),
)


FIXTURE = '''
local f={captures={},radars={},turrets={},managers={},meshes={},requests=0,spawns=0,reports={}}
local next_address=0
local function object(name)
    local actor={}
    next_address=next_address+1
    local address=next_address
    function actor:GetAddress() return address end
    function actor:GetFullName() return name end
    function actor:GetWorld() return self.world end
    return actor
end
local world, foreign=object('World'),object('Foreign world')
local gs=object(descriptor.world..'PersistentLevel.GameState');gs.world=world
function gs:GetMinimapManager() return self.r_MinimapManager end
local pc=object(descriptor.world..'PersistentLevel.PlayerController');pc.world=world
pc.PlayerState={r_TeamId=1}
function gs:HasAuthority() return false end
pc.HasAuthority=gs.HasAuthority
function pc:IsLocalPlayerController() return true end
local settings=object(descriptor.world..'PersistentLevel.WorldSettings');settings.world=world
f.settings_class='Class /Script/Valhalla.ValWorldSettings'
function settings:GetClass() return object(f.settings_class) end
setmetatable(settings,{__index=function(_,key) if key=='MapSize' then return authored end end,
    __newindex=function(t,key,value) assert(key~='MapSize','authored settings were changed');rawset(t,key,value) end})
local lib=object('UILibrary /Script/ValhallaUI.Default__UILibrary')
function lib:GetWorldSettings(context) assert(context==pc);return settings end
local target=object('TextureRenderTarget2D /Game/Maps/Game/CrossFire/Crossfire_RenderTarget2D.Crossfire_RenderTarget2D')
target.SizeX,target.SizeY=1024,1024
local api=object('GameplayStatics /Script/Engine.Default__GameplayStatics')
function api:BeginDeferredActorSpawnFromClass(context,klass,transform)
    assert(context==pc and klass:GetFullName():find('BP_MinimapCapture_C',1,true))
    f.spawns=f.spawns+1;f.height=transform.Translation.Z;f.origin=transform.Translation
    local capture=object('MinimapCapture');capture.world=world
    local component={ProjectionType=1,TextureTarget=target}
    function component:GetOwner() return capture end
    function component:CaptureScene() f.requests=f.requests+1 end
    capture.SceneCaptureComponent2D=component
    f.component=component
    f.captures[#f.captures+1]=capture
    return capture
end
function api:FinishSpawningActor(actor) return actor end
local contracts=releaseRadarBlueprintContracts
local radarWidgetClass=object('Radar widget class')
function StaticFindObject(path)
    if path=='/Game/UI/Components/Game/UI_Game_Minimap_Radar.UI_Game_Minimap_Radar_C' then return radarWidgetClass end
    if path=='/Script/UMG.Image' then return object('Image') end
    if path=='/Script/ValhallaUI.Default__UILibrary' then return lib end
    if path=='/Script/Engine.Default__GameplayStatics' then return api end
    if path=='/Script/Engine.Default__KismetRenderingLibrary' then
        local renderer=object('KismetRenderingLibrary '..path)
        function renderer:ImportFileAsTexture2D(context,name)
            assert(context==pc)
            if name=='valid.png' then f.png=object(name);return f.png end
        end
        return renderer
    end
    if path=='/Game/Common/Blueprints/Cameras/BP_MinimapCapture.BP_MinimapCapture_C' then
        return object('BlueprintGeneratedClass '..path)
    end
    for _,contract in pairs(contracts) do
        if contract.path==path then
            local fn=object('Function '..path)
            function fn:ForEachProperty(callback)
                for field,kind in pairs(contract.fields) do
                    local property=object(kind..' '..path..':'..field)
                    function property:GetFName() return {ToString=function()return field end} end
                    callback(property)
                end
            end
            return fn
        end
    end
end
local stored_find=StaticFindObject
function StaticFindObject(path)
    if path=='/Game/UI/Components/Game/UI_Game_Map.UI_Game_Map_C:BindTurrets' then
        return object('Function '..path)
    end
    return stored_find(path)
end
local widget=object('UI_Game_Map');widget.world=world
widget.visibility=0
function widget:GetVisibility() return self.visibility end
function widget:SetVisibility(value) self.visibility=value end
widget.Material=object('Map material')
local function slot()
    local s={}
    function s:SetPosition(value) self.position=value end
    function s:GetPosition() return self.position or {X=0,Y=0} end
    function s:SetSize(value) self.size=value;self.writes=(self.writes or 0)+1 end
    function s:GetSize() return self.size or {X=0,Y=0} end
    function s:GetAutoSize() return self.automatic or false end
    function s:SetAlignment(value) self.alignment=value end
    function s:SetAnchors(value) self.anchors=value end
    function s:SetAutoSize(value) self.automatic=value end
    return s
end
widget.MapTexture={Brush={ResourceObject=widget.Material},Slot=slot()}
widget.MapTexture.RenderTransform={Translation={X=0,Y=0}}
function widget.MapTexture:SetRenderTranslation(t)
    if f.fail_translation and self==f.terrain then error('terrain unavailable') end
    self.RenderTransform.Translation={X=t.X,Y=t.Y}
    self.moves=(self.moves or 0)+1
end
local rotator=object('MapRotator')
function rotator:GetOuter() return widget end
function widget.MapTexture:GetParent() return rotator end
function widget.MapTexture.Slot:GetZOrder() return -9 end
function StaticConstructObject(class,tree)
    assert(class:GetFullName()=='Image' and tree==widget)
    if f.fail_underlay then error('optional layer unavailable') end
    local img=object('Captured terrain')
    img.RenderTransform={Translation={X=0,Y=0}}
    img.SetRenderTranslation=widget.MapTexture.SetRenderTranslation
    function img:SetBrushFromMaterial(material) self.material=material end
    function img:SetVisibility(value) self.visibility=value end
    function img:GetParent() return self.parent end
    function img:RemoveFromParent() self.parent=nil; f.terrain=nil end
    return img
end
function rotator:AddChildToCanvas(img)
    assert(not f.terrain)
    f.terrain=img
    img.parent=self
    img.Slot=slot()
    function img.Slot:SetZOrder(value) self.z=value end
    return img.Slot
end
function widget.MapTexture:SetBrushFromTexture(texture,matchSize)
    if f.brush_lost then return end
    assert(not matchSize)
    self.Brush.ResourceObject=texture
end
function widget.MapTexture:SetVisibility(value) self.visibility=value end
widget.MapTexture.GetVisibility=widget.GetVisibility
widget.MapTexture.visibility=4
widget.EmptyTexture={SetVisibility=widget.MapTexture.SetVisibility,GetVisibility=widget.GetVisibility,visibility=1}
f.frame=slot()
function f.point(x,y) return {X=x,Y=y} end
local wrapper=object('minimap root')
function wrapper:GetClass()
    return object('WidgetBlueprintGeneratedClass /Game/UI/Components/Game/UI_Game_MiniMap.UI_Game_MiniMap_C')
end
wrapper.RetainerBox_0={Slot=f.frame}
function widget:GetOuter() return {GetOuter=function()return wrapper end} end
widget.CachedZoom,widget.TargetZoom=1,1
widget.DetectionRange=42500
widget.DefaultMinZoom,widget.DefaultMaxZoom,widget.DefaultZoom=1,3,1
widget.CachedMapRotationAngle=0
function widget:RotateMapToVector(v)
    self.CachedMapRotationAngle=(math.deg(math.atan(v.Y,v.X))-90)%360
end
function widget:UpdateScale(delta)
    assert(delta==0)
    self.MapScale=self.DefaultZoom*self.CachedMapScale
end
function widget:UpdateTranslation(delta,interpolate)
    assert(delta==0 and not interpolate)
    self.CachedMapTranslation=self.TargetTranslation
    -- Retail translates the image itself, not its parent canvas.
    self.MapTexture:SetRenderTranslation(self.CachedMapTranslation)
end
function widget:UpdateTexture()
    self.refreshes=(self.refreshes or 0)+1
    if f.brush_lost then return end
    self.MapTexture:SetVisibility(4)
    self.EmptyTexture:SetVisibility(1)
    self.MapTexture.Brush.ResourceObject=self.Material
end
widget.RadarSensors={children=0,GetChildrenCount=function(self) return self.children end}
function widget.RadarSensors:GetChildAt() return {GetClass=function()return radarWidgetClass end} end
function widget.RadarSensors:ClearChildren() self.children=0 end
function widget:GetOwningPlayer() return pc end
function widget:UpdateSublevel()
    -- Without ValWorldSettings the native cast fails and Kismet divides by zero.
    local size=f.settings_class=='Class /Script/Valhalla.ValWorldSettings' and settings.MapSize or 0
    self.CachedMapScale=size>0 and 1024/size or 0;self.MapScale=self.CachedMapScale
end
function widget:BindRadarSensors() self.RadarSensors.children=#f.radars;f.binds=(f.binds or 0)+1 end
widget.Turrets={children=0,GetChildrenCount=widget.RadarSensors.GetChildrenCount}
function widget:BindTurrets()
    for _,actor in ipairs(f.turrets) do
        if actor.world==world then
            assert(actor.team==1 or actor.team==2)
            self.Turrets.children=self.Turrets.children+1
        end
    end
    f.turret_binds=(f.turret_binds or 0)+1
end
function f.add_turret(team, elsewhere)
    local actor=object('Base turret')
    actor.world=elsewhere and foreign or world
    actor.team=team
    function actor:GetTeamId()return self.team end
    function actor:GetClass()
        return object('BlueprintGeneratedClass /Game/Topaz/Game/AI/BotPawns/BP_Topaz_BaseTurret.BP_Topaz_BaseTurret_C')
    end
    f.turrets[#f.turrets+1]=actor
    return actor
end
function widget:BindMinimap() assert(gs:GetMinimapManager());f.data_binds=(f.data_binds or 0)+1 end
function widget:OnMinimapData() f.data_rows=gs:GetMinimapManager().r_MinimapPlayers:GetArrayNum() end
local foreignWidget=object('Foreign map widget');foreignWidget.world=foreign
foreignWidget.GetOwningPlayer=widget.GetOwningPlayer
function foreignWidget:SetVisibility() error('foreign minimap changed') end
local otherPlayerWidget=object('Other player map widget');otherPlayerWidget.world=world
function otherPlayerWidget:GetOwningPlayer() return otherPlayerWidget end
otherPlayerWidget.SetVisibility=foreignWidget.SetVisibility
local teams={}
local radarPost
function FindAllOf(klass)
    return ({BP_MinimapCapture_C=f.captures,StaticMeshActor=f.meshes,UI_Game_Map_C={widget,foreignWidget,otherPlayerWidget},
        BP_Objective_RadarSensor_C=f.radars,BP_Topaz_BaseTurret_C=f.turrets,TeamState=teams,ValMinimapManager=f.managers})[klass]
end
function RegisterHook(path,_,post)
    assert(path=='/Script/Topaz.TopRadarSensor:SetRadarStatus' and not radarPost)
    radarPost=post
    return 1,2
end
function UnregisterHook(path,pre,post)
    assert(path=='/Script/Topaz.TopRadarSensor:SetRadarStatus' and pre==1 and post==2 and radarPost)
    radarPost=nil
end
-- The game resets the map: its own UpdateTexture, with its loading layer shown.
function f.native_texture(w)
    w=w or f.widget
    w:UpdateTexture()
    w.EmptyTexture:SetVisibility(0)
end
function f.add_teams()
    for id=1,2 do
        local team=object('TeamState')
        team.world=world;team.r_bIsRadarOnline=true;team.notifications=0
        team.HasAuthority=gs.HasAuthority
        function team:GetTeamId()return id end
        function team:IsRadarOnline()return self.r_bIsRadarOnline end
        function team:OnRep_IsRadarOnline()self.notifications=self.notifications+1 end
        teams[id]=team
    end
end
function f.deactivate_sensor(index,downed)
    local sensor=f.radars[index]
    sensor.PoweredComp.r_bOwnerDowned=downed
    teams[sensor.r_TeamId].r_bIsRadarOnline=not downed
    if radarPost then radarPost({get=function()return sensor end}) end
end
function f.add_mesh(asset,x,z,half_z,elsewhere,hidden,collision)
    local actor=object('StaticMeshActor');actor.world=elsewhere and foreign or world;actor.bHidden=hidden
    actor.StaticMeshComponent={StaticMesh=object('StaticMesh '..asset)}
    local c=actor.StaticMeshComponent;c.world=actor.world
    function c:GetWorld() return self.world end
    function c:GetOwner() return actor end
    function c:GetCollisionEnabled() return collision or 3 end
    function c:GetCollisionObjectType() return 0 end
    function actor:GetActorBounds(colliding,origin,extent)
        assert(colliding==true)
        origin.X,origin.Y,origin.Z=x,0,z
        extent.X,extent.Y,extent.Z=1000,1000,half_z
    end
    f.meshes[#f.meshes+1]=actor
end
function f.add_map_capture()
    local capture=object('authored capture');capture.world=world;f.captures[1]=capture
end
function f.add_manager(rows,elsewhere)
    local manager=object('Minimap manager')
    manager.world=elsewhere and foreign or world
    manager.HasAuthority=gs.HasAuthority
    function manager:GetClass() return object('Class /Script/Valhalla.ValMinimapManager') end
    manager.r_MinimapPlayers={GetArrayNum=function()return rows end}
    f.managers[#f.managers+1]=manager
    return manager
end
function f.add_radars()
    for team=1,2 do
        local radar=object('Radar sensor');radar.world=world;radar.r_TeamId=team
        radar.HasAuthority=gs.HasAuthority
        radar.radius=team==1 and 20000 or 30000
        function radar:GetDetectionRadius() return self.radius end
        radar.PoweredComp={r_bGeneratorPowered=true,r_bOwnerDowned=false,GetOwner=function()return radar end}
        function radar:GetClass()
            return object('BlueprintGeneratedClass /Game/Topaz/Game/Objectives/BP_Objective_RadarSensor.BP_Objective_RadarSensor_C')
        end
        f.radars[#f.radars+1]=radar
    end
end
local runtime=releaseRadarRuntimeFactory({valid=function(v) return v~=nil end,scope=function() end,
    signature=function() end,report=function(value) f.reports[#f.reports+1]=value end,
    map_descriptors={descriptor},guard_factory=releaseRadarGuardFactory,helper_factory=releaseRadarHelperFactory,
    capture_bounds_factory=releaseRadarBoundsFactory,world_settings_guard_factory=releaseNativeWorldSettingsFactory,
    blueprint_contracts=contracts})
function f.tick() return runtime.tick(pc,gs) end
function f.retire()
    function gs:GetFullName() return 'a different remote level' end
    return runtime.tick(pc,gs)
end
f.queued={}
function ExecuteInGameThreadAfterFrames(frames,fn)
    assert(frames==1)
    if f.frames_fail then error('frames refused') end
    f.queued[#f.queued+1]=fn
end
-- #1072: the HUD follow steps 15 times a second (66 ms); next_frame runs the next step.
f.delays={}
function ExecuteInGameThreadWithDelay(ms,fn)
    f.delays[#f.delays+1]=ms
    if f.frames_fail then error('frames refused') end
    f.queued[#f.queued+1]=fn
end
function f.next_frame()
    local due=f.queued;f.queued={}
    for _,fn in ipairs(due) do fn() end
    return #f.queued
end
function f.set_pawn(x,y)
    if x==nil then pc.Pawn=nil return end
    local pawn=object('Local pawn')
    function pawn:K2_GetActorLocation() return {X=x,Y=y,Z=0} end
    pc.Pawn=pawn
end
function f.layout(width,height,scale,angle,dpi)
    local slate=object('Slate')
    function StaticFindObject(path)
        if path=='/Script/UMG.Default__SlateBlueprintLibrary' then return slate end
        if path=='/Game/UI/Components/Game/UI_Game_Map.UI_Game_Map_C:BindTurrets' then
            return object('Function '..path)
        end
        return stored_find(path)
    end
    local box=wrapper.RetainerBox_0
    function box:GetCachedGeometry() return self end
    function rotator:GetCachedGeometry() return self end
    function slate:GetLocalSize(g) assert(g==box);return f.point(width,height) end
    function slate:LocalToAbsolute(g,p)
        assert(g==box);return f.point(21+p.X*dpi,66+p.Y*dpi)
    end
    function slate:AbsoluteToLocal(g,p)
        assert(g==rotator)
        local c,s=math.cos(math.rad(angle)),math.sin(math.rad(angle))
        return f.point(512+(c*p.X+s*p.Y)/(dpi*scale),512+(-s*p.X+c*p.Y)/(dpi*scale))
    end
end
function f.make_fullscreen()
    local other=object('fullscreen root')
    function other:GetClass() return object('WidgetBlueprintGeneratedClass /Game/UI/Components/Game/UI_Game_FullscreenMap.UI_Game_FullscreenMap_C') end
    function widget:GetOuter() return {GetOuter=function()return other end} end
end
f.teams=teams
f.widget=widget
f.player_state=pc.PlayerState
f.game_state=gs
return f
'''


class RadarProjectionTest(unittest.TestCase):
    def fixture(self, map_id, group, level, size, *, retail=False, radar_count=None, turret_count=None,
                hide=False, match_hide=False, minimap=None):
        lua = LuaRuntime()
        if retail:
            package = f'/Game/Maps/Active/{group}/{level}'
            row = lua.table(name=map_id, package=package, world=f'{package}.{level}:', native=True)
        else:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / 'lua').mkdir()
                (root / 'lua/community_maps.lua').write_text('return {}\n', encoding='utf-8')
                path = lua_map_definitions(root, root, MapDefinition(map_id, map_id, group, level))
                row = lua.execute(path.read_text(encoding='utf-8'))[map_id]
            self.assertTrue(row.native)
            self.assertIsNone(row.assembly_asset)
        row.radars_per_team = radar_count
        row.turrets_per_team = turret_count
        row.hide_minimap = hide
        row.match_hide_minimap = match_hide
        if minimap:
            row.minimap = lua.execute("return " + minimap)
        lua.globals().descriptor = row
        lua.globals().authored = size
        self.lua = lua
        start = SOURCE.index('local function community_radar_group(')
        end = SOURCE.index('local releaseRadarRuntime=releaseRadarRuntimeFactory(', start)
        code = SOURCE[start:end]
        if hasattr(self, 'preference'):
            lua.globals().preference = self.preference.as_posix()
            lua.execute('clock=0; os.clock=function() return clock end')
            code = code.replace('local minimapCenterFile=nil', 'local minimapCenterFile=preference')
        return lua.execute(code + FIXTURE)

    def private_settings(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch('player_profile.user_profile_root', return_value=Path(folder)))
        self.preference = player_profile.minimap_center_path()

    def test_live_hud_center_switch_keeps_icon_projection_and_restores_follow(self):
        self.private_settings()
        for layer in ('RadarSensors', 'Turrets'):
            with self.subTest(layer=layer):
                player_profile.save_minimap_center('player')
                f = self.fixture(*MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000}}")
                self.lua.eval(self.STATIC_LAYER_TREE)(f, False, False)
                f.add_teams()
                f.add_radars()
                f.set_pawn(10000, 2000)
                self.assertTrue(f.tick())
                w = f.widget
                self.assertAlmostEqual(w.CachedMapTranslation.X, -10000*w.MapScale)
                if layer == 'Turrets':
                    w.Turrets, w.RadarSensors = w.RadarSensors, None
                # #1072: the setting is read once a second; a fixed view has no follow loop, and the service
                # tick starts it again for the player.
                for now, mode, pawn, center in (
                        (1, 'playfield', (12000, 7000), (1500, -4000)),
                        (2, 'playfield', (-25000, -9000), (1500, -4000)),
                        (3, 'player', (60000, 3000), (46500, 3000))):
                    player_profile.save_minimap_center(mode)
                    self.lua.globals().clock = now
                    f.set_pawn(*pawn)
                    f.next_frame()
                    self.assertTrue(f.tick())
                    self.assertEqual(len(f.queued), 0 if mode == 'playfield' else 1, mode)
                    self.assertAlmostEqual(w.CachedMapTranslation.X, -center[0]*w.MapScale)
                    self.assertAlmostEqual(w.CachedMapTranslation.Y, -center[1]*w.MapScale)
                    self.assert_icons_on_their_sensors(f, mode)

    def test_retail_center_uses_capture_origin_or_zero_and_keeps_native_zoom(self):
        self.private_settings()
        for x, y, bound in ((2300, -8300, True), (-400, 9600, False), (0, 0, False)):
            player_profile.save_minimap_center('playfield')
            f = self.fixture('Katabatic', 'Katabatic', 'Arena_Katabatic_P', 172000,
                             retail=True, radar_count=0)
            w = f.widget
            w.UpdateSublevel(w)
            if x:
                f.add_map_capture()
                if bound:
                    w.MinimapCapture = f.captures[1]
                f.captures[1].SceneCaptureComponent2D = self.lua.table(
                    OrthoWidth=172000, K2_GetComponentLocation=lambda _: f.point(x, y))
            before = (w.MapScale, w.DefaultZoom, w.CachedZoom)
            f.set_pawn(10000, 2000)
            self.assertTrue(f.tick())
            f.set_pawn(23000, -7000)
            f.next_frame()
            self.assertIsNotNone(w.CachedMapTranslation, 'native HUD did not apply the selected center')
            self.assertAlmostEqual(w.CachedMapTranslation.X, -x*w.MapScale)
            self.assertAlmostEqual(w.CachedMapTranslation.Y, -y*w.MapScale)
            if not bound:
                self.assertIsNone(w.MinimapCapture)
            self.assertEqual(len(f.queued), 0, 'a fixed view keeps a follow loop')
            player_profile.save_minimap_center('player')
            self.lua.globals().clock = 1
            self.assertTrue(f.tick())
            self.assertAlmostEqual(w.CachedMapTranslation.X, -23000*w.MapScale)
            self.assertEqual((w.MapScale, w.DefaultZoom, w.CachedZoom), before)
            self.assertEqual((f.spawns, f.requests), (0, 0))

    def test_minimap_center_persists_and_does_not_change_fullscreen_pan(self):
        self.private_settings()
        self.assertEqual(player_profile.load_minimap_center(), 'player')
        self.preference.write_bytes(b'playfield garbage')
        self.assertEqual(player_profile.load_minimap_center(), 'player')
        player_profile.save_minimap_center('playfield')
        with self.assertRaises(player_profile.ProfileError):
            player_profile.save_minimap_center('other')
        self.assertEqual(player_profile.load_minimap_center(), 'playfield')
        f = self.fixture(*MAPS[-1], minimap="{center={1300,-500},extent={90000,60000}}")
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        self.assertAlmostEqual(f.widget.CachedMapTranslation.X, -1300*f.widget.MapScale)
        f = self.fixture(*MAPS[-1], minimap="{center={1300,-500},extent={90000,60000}}")
        f.make_fullscreen()
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        f.widget.TargetTranslation = f.point(42, 57)
        player_profile.save_minimap_center('player')
        self.lua.globals().clock = 1
        self.assertTrue(f.tick())
        self.assertEqual((f.widget.TargetTranslation.X, f.widget.TargetTranslation.Y), (42, 57))
        self.assertEqual(len(f.queued), 0)

    def test_hud_fills_uncovered_terrain_without_stretching_map_or_zoom(self):
        # Rectangular art and older square art with a frame margin, in world units.
        for width, height, art_width, art_height in (
            (30129, 36035, 30129, 36035), (110000, 110000, 100000, 100000)
        ):
            with self.subTest(width=width):
                f = self.fixture(*MAPS[-1], minimap=(
                    "{center={-2354,1164},extent={%s,%s},zoom={default=1},image_file='valid.png',"
                    "image_bounds={{%s,%s},{%s,%s}}}" % (
                        width, height, -2354-art_width/2, 1164-art_height/2,
                        -2354+art_width/2, 1164+art_height/2)
                ))
                f.widget.DefaultZoom = 1.5
                f.set_pawn(-1000, 3000)
                self.assertTrue(f.tick())
                self.assertIsNotNone(f.terrain)
                w, terrain = f.widget, f.terrain
                art, base = w.MapTexture.Slot, terrain.Slot
                self.assertEqual(terrain.material.GetAddress(terrain.material), w.Material.GetAddress(w.Material))
                self.assertEqual((terrain.visibility, base.z), (3, -11))
                self.assertAlmostEqual(w.CachedZoom * w.DefaultZoom, 1)
                self.assertIsNone(f.frame.size)
                for axis, center, span in (('X', -2354, art_width), ('Y', 1164, art_height)):
                    self.assertAlmostEqual(base.size[axis] * w.CachedZoom, 1024)
                    self.assertAlmostEqual(art.size[axis], span * w.MapScale)
                    self.assertAlmostEqual(base.position[axis], center * w.MapScale)
                    self.assertAlmostEqual(art.position[axis], base.position[axis])
                f.set_pawn(3500, -1000)
                f.next_frame()
                self.assertTrue(f.tick())
                self.assertEqual((base.writes, f.requests), (1, 1))
                self.assertAlmostEqual(w.TargetTranslation.X, -3500 * w.MapScale)

    def cropped_hud(self):
        return self.fixture(*MAPS[-1], minimap=(
            "{center={1500,-4000},extent={60000,100000},image_file='valid.png',"
            "image_bounds={{-28500,-54000},{31500,46000}}}"
        ))

    def test_fixed_hud_keeps_only_authored_background_across_switch_and_reset(self):
        self.private_settings()
        player_profile.save_minimap_center('playfield')
        f = self.cropped_hud()
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        w = f.widget
        # #1072 minimap-fixed-picture-check: the next step finds the game's reset.
        for now, mode, terrain in ((1, 'playfield', 1), (2, 'player', 3), (3, 'playfield', 1)):
            player_profile.save_minimap_center(mode)
            self.lua.globals().clock = now
            f.next_frame()
            self.assertTrue(f.tick())
            self.assertEqual(f.terrain.visibility, terrain)
            self.assertEqual(len(f.queued), 1, mode)
            if mode == 'playfield':
                f.native_texture()
                self.assertEqual(f.next_frame(), 1)
                self.assertEqual(w.EmptyTexture.visibility, 1, 'the loading layer stayed after the reset')
                image = w.MapTexture.Brush.ResourceObject
                self.assertEqual(image.GetFullName(image), 'valid.png')
                f.brush_lost = True  # a reset the game has not finished yet
                f.native_texture()
                self.assertEqual(f.next_frame(), 1)
                f.brush_lost = False
            self.assertTrue(f.tick())
            self.assertEqual(f.terrain.visibility, terrain)
            image = w.MapTexture.Brush.ResourceObject
            self.assertEqual(image.GetFullName(image), 'valid.png')

    # FIX(minimap-fixed-picture-check) guards (#1072).
    def fixed_view(self, picture=True):
        self.private_settings()
        player_profile.save_minimap_center('playfield')
        f = self.cropped_hud() if picture else self.fixture(*MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000}}")
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        f.next_frame()
        self.assertTrue(f.tick())
        return f

    COUNT_WRITES = '''
function(f)
    local w=f.widget
    f.binds,f.translation_reads=0,0
    local set=w.MapTexture.SetBrushFromTexture
    w.MapTexture.SetBrushFromTexture=function(self,...) f.binds=f.binds+1;return set(self,...) end
    local store={TargetTranslation=rawget(w,'TargetTranslation'),DefaultMapTranslation=rawget(w,'DefaultMapTranslation')}
    rawset(w,'TargetTranslation',nil);rawset(w,'DefaultMapTranslation',nil)
    setmetatable(w,{__index=function(_,k)
        if k=='TargetTranslation' or k=='DefaultMapTranslation' then f.translation_reads=f.translation_reads+1;return store[k] end
    end,__newindex=function(_,k,v)
        if k=='TargetTranslation' or k=='DefaultMapTranslation' then store[k]=v else rawset(w,k,v) end
    end})
end
'''

    def test_guard_a_fixed_view_step_only_checks_its_picture(self):
        f = self.fixed_view()
        self.lua.eval(self.COUNT_WRITES)(f)
        opens = self.lua.eval('''function(path)
            local count,open={n=0},io.open
            io.open=function(name,...) if name==path then count.n=count.n+1 end return open(name,...) end
            return count end''')(self.preference.as_posix())
        before = len(f.delays)
        for _ in range(20):
            f.set_pawn(20000, 2000)
            self.assertEqual(f.next_frame(), 1)
        self.assertEqual((f.binds, f.translation_reads, opens.n), (0, 0, 0), 'work done while the fixed view held')
        self.assertEqual(len(f.delays) - before, 20)
        self.assertEqual(set(f.delays.values()), {66})

    def test_guard_the_game_reset_is_put_right_by_the_next_step(self):
        f = self.fixed_view()
        w = f.widget
        f.native_texture()
        self.assertEqual(w.EmptyTexture.visibility, 0)
        self.assertEqual(f.next_frame(), 1)
        self.assertEqual(w.EmptyTexture.visibility, 1, 'the loading layer stayed after the game reset the map')
        image = w.MapTexture.Brush.ResourceObject
        self.assertEqual(image.GetFullName(image), 'valid.png')

    def test_undo_proof_the_reset_waits_for_the_tick_without_the_check(self):
        global SOURCE
        kept = SOURCE
        undone = SOURCE.replace('  bind_map_image(widget,record,state.texture,background,true)\n  return true\n end', '  return true\n end', 1)
        self.assertNotEqual(undone, SOURCE)
        SOURCE = undone
        try:
            f = self.fixed_view()
            f.native_texture()
            f.next_frame()
            self.assertEqual(f.widget.EmptyTexture.visibility, 0)
        finally:
            SOURCE = kept

    def test_guard_a_fixed_view_without_a_picture_runs_no_steps(self):
        f = self.fixed_view(picture=False)
        self.assertEqual(len(f.queued), 0, 'a fixed view without a picture keeps a follow loop')
        for _ in range(3):
            self.assertTrue(f.tick())
            self.assertEqual(len(f.queued), 0)

    def test_guard_the_setting_is_read_once_a_second(self):
        self.private_settings()
        player_profile.save_minimap_center('player')
        f = self.cropped_hud()
        opens = self.lua.eval('''function(path)
            local count,open={n=0},io.open
            io.open=function(name,...) if name==path then count.n=count.n+1 end return open(name,...) end
            return count end''')(self.preference.as_posix())
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        for step in range(45):  # three seconds of follow steps, one tick a second
            self.lua.globals().clock = step / 15
            f.set_pawn(10000 + 100*step, 2000)
            f.next_frame()
            if step % 15 == 14:
                self.assertTrue(f.tick())
        self.assertLessEqual(opens.n, 4, 'the setting file is read more than once a second')

    def test_visible_hud_corners_stay_on_terrain_during_follow_and_alt_tab(self):
        # Synthetic Slate geometry in local units, independent of desktop DPI.
        # A raised zoom, a rotated rectangle and an off-centre map must all work.
        for art in ("", ",image_file='valid.png',image_bounds={{-28500,-54000},{31500,46000}}"):
            with self.subTest(art=art):
                f = self.fixture(*MAPS[-1], minimap=(
                    "{center={1500,-4000},extent={60000,100000}" + art + "}"
                ))
                f.set_pawn(1500, -4000)
                self.assertTrue(f.tick())
                w = f.widget
                for width, height, scale, angle, dpi in (
                    (320, 320, .75, 0, 1), (420, 260, .90, 35, 1.5), (300, 340, 1.5, 90, 2)
                ):
                    f.layout(width, height, scale, angle, dpi)
                    self.assertTrue(f.tick())
                    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
                    for dx, dy in ((0, 0), (750, -2000), (-30000, -50000), (30000, 50000),
                                   (-30000, 50000), (30000, -50000)):
                        f.set_pawn(1500 + dx, -4000 + dy)
                        self.assertEqual(f.next_frame(), 1)
                        layer = f.terrain if art else w.MapTexture
                        for u in (-width / 2, width / 2):
                            for v in (-height / 2, height / 2):
                                for axis, pixel in (('X', c*u + s*v), ('Y', -s*u + c*v)):
                                    origin = layer.Slot.position[axis] + layer.RenderTransform.Translation[axis]
                                    self.assertLessEqual(abs(pixel / scale - origin),
                                                         layer.Slot.size[axis] / 2 + 1e-5)
                        if abs(dx) < 1000:
                            self.assertAlmostEqual(w.TargetTranslation.X, -(1500+dx)*w.MapScale)
                            self.assertAlmostEqual(w.TargetTranslation.Y, -(-4000+dy)*w.MapScale)
                    # Minimize reports zero size. Keep the last usable footprint until restore.
                    before = w.TargetTranslation.Y
                    f.layout(0, 0, scale, angle, dpi)
                    self.assertTrue(f.tick())
                    self.assertAlmostEqual(w.TargetTranslation.Y, before)
                self.assertEqual(f.requests, 1)
                self.assertAlmostEqual(w.MapScale, 1024/100000)

    def test_hud_remeasures_on_rotation_and_delayed_zoom_between_ticks(self):
        f = self.cropped_hud()
        f.layout(320, 320, 1, 0, 1)
        f.set_pawn(-28500, -54000)
        self.assertTrue(f.tick())
        w = f.widget

        def margin():
            return (f.terrain.Slot.size.Y / 2 - f.terrain.Slot.position.Y
                    - w.MapTexture.RenderTransform.Translation.Y)

        self.assertAlmostEqual(margin(), 160)
        w.CachedMapRotationAngle = 45
        f.layout(320, 320, 1, 45, 1)
        self.assertEqual(f.next_frame(), 1)
        self.assertAlmostEqual(margin(), 160 * math.sqrt(2))
        # A Slate geometry cache may trail a change by one paint.
        w.CachedZoom = .75
        f.next_frame()
        f.layout(320, 320, .75, 45, 1)
        f.next_frame()
        self.assertAlmostEqual(margin(), 160 * math.sqrt(2) / .75)

    def test_missing_terrain_keeps_the_visible_hud_inside_the_remaining_png(self):
        f = self.cropped_hud()
        f.fail_underlay = True
        f.layout(320, 320, .75, 0, 1)
        f.set_pawn(-28500, -54000)
        self.assertTrue(f.tick())
        self.assertIsNone(f.terrain)
        for x, y in ((-28500, -54000), (31500, 46000)):
            f.set_pawn(x, y)
            self.assertEqual(f.next_frame(), 1)
            image = f.widget.MapTexture
            for axis in ('X', 'Y'):
                origin = image.Slot.position[axis] + image.RenderTransform.Translation[axis]
                self.assertLessEqual(abs(origin) + 160/.75, image.Slot.size[axis]/2 + 1e-5)
        # Losing the PNG restores the full capture, including the available pan.
        f.brush_lost = True
        image.Brush.ResourceObject = None
        self.assertTrue(f.tick())
        self.assertIsNone(image.Brush.ResourceObject)
        f.brush_lost = False
        self.assertTrue(f.tick())
        self.assertEqual(image.Brush.ResourceObject.GetFullName(image.Brush.ResourceObject), 'Map material')
        f.next_frame()
        self.assertAlmostEqual(image.RenderTransform.Translation.X, -(1500*f.widget.MapScale + 512 - 160/.75))

    def test_hud_restores_reset_art_and_terrain_slots_at_the_same_scale(self):
        f = self.cropped_hud()
        f.set_pawn(0, 0)
        self.assertTrue(f.tick())
        layers = (f.widget.MapTexture, f.terrain)
        expected = [(img.Slot.size.X, img.Slot.size.Y, img.Slot.position.X) for img in layers]
        for img in layers:
            img.Slot.SetSize(img.Slot, f.point(10, 10))
            img.Slot.SetPosition(img.Slot, f.point(100, 100))
        self.assertTrue(f.tick())
        for img, old in zip(layers, expected):
            self.assertEqual((img.Slot.size.X, img.Slot.size.Y, img.Slot.position.X), old)
            self.assertEqual(img.Slot.writes, 3)
        self.assertTrue(f.tick())
        self.assertEqual(f.terrain.Slot.writes, 3)

    def test_cropped_hud_terrain_tracks_rendered_art_each_frame_and_on_respawn(self):
        f = self.cropped_hud()
        w = f.widget

        def check_layers():
            for axis in ('X', 'Y'):
                self.assertAlmostEqual(f.terrain.RenderTransform.Translation[axis],
                                       w.MapTexture.RenderTransform.Translation[axis])

        f.set_pawn(10000, -2000)
        self.assertTrue(f.tick())
        check_layers()
        for x, y in ((20000, 3600), (-12000, -5000), (80000, -80000)):
            f.set_pawn(x, y)
            self.assertEqual(f.next_frame(), 1)
            check_layers()
        moves = f.terrain.moves
        self.assertEqual(f.next_frame(), 1)
        self.assertEqual(f.terrain.moves, moves)
        f.set_pawn(None, None)
        self.assertEqual(f.next_frame(), 0)
        self.assertTrue(f.tick())
        check_layers()
        f.set_pawn(-5000, 3000)
        self.assertTrue(f.tick())
        check_layers()
        self.assertEqual(f.terrain.Slot.writes, 1)

    def test_default_radar_mirrors_native_translation_without_steering_the_map(self):
        f = self.cropped_hud()
        w = f.widget
        w.DefaultRadar = True
        f.set_pawn(4000, 1000)
        self.assertTrue(f.tick())
        w.MapTexture.RenderTransform.Translation = f.point(37, -23)
        self.assertEqual(f.next_frame(), 1)
        self.assertEqual((f.terrain.RenderTransform.Translation.X, f.terrain.RenderTransform.Translation.Y),
                         (37, -23))
        self.assertIsNone(w.MapTexture.moves)
        f.retire()
        self.assertEqual(f.next_frame(), 0)

    def test_terrain_translation_failure_keeps_the_png_and_follow_loop(self):
        f = self.cropped_hud()
        f.set_pawn(0, 0)
        self.assertTrue(f.tick())
        f.fail_translation = True
        f.set_pawn(10000, -2000)
        self.assertEqual(f.next_frame(), 1)
        self.assertIsNone(f.terrain)
        f.set_pawn(-20000, 0)
        self.assertEqual(f.next_frame(), 1)
        self.assertAlmostEqual(f.widget.MapTexture.RenderTransform.Translation.X, 20000*f.widget.MapScale)
        self.assertTrue(f.tick())
        self.assertIsNone(f.terrain)
        self.assertEqual(sum(r.startswith('MINIMAP_TERRAIN_FALLBACK|') for r in f.reports.values()), 1)

    def test_lost_brush_clears_terrain_before_native_placeholder_recovers(self):
        f = self.fixture(*MAPS[-1], minimap=(
            "{extent={100000,100000},image_file='valid.png',"
            "image_bounds={{-40000,-50000},{40000,50000}}}"
        ))
        self.assertTrue(f.tick())
        self.assertIsNotNone(f.terrain)
        f.brush_lost = True
        f.widget.MapTexture.Brush.ResourceObject = None
        f.widget.EmptyTexture.visibility = 0
        self.assertTrue(f.tick())
        self.assertIsNone(f.terrain)
        self.assertIsNone(f.widget.MapTexture.Brush.ResourceObject)
        self.assertEqual(f.widget.EmptyTexture.visibility, 0)
        f.brush_lost = False
        self.assertTrue(f.tick())
        self.assertIsNone(f.terrain)
        material = f.widget.MapTexture.Brush.ResourceObject
        self.assertEqual(material.GetFullName(material), 'Map material')

    def test_hud_underlay_skips_full_coverage_fullscreen_and_handles_missing_image_class(self):
        for case in ('covered', 'fullscreen', 'unavailable'):
            with self.subTest(case=case):
                size = 50000 if case == 'covered' else 35000
                f = self.fixture(*MAPS[-1], minimap=(
                    "{extent={100000,100000},image_file='valid.png',"
                    "image_bounds={{-%d,-50000},{%d,50000}}}" % (size, size)
                ))
                if case == 'fullscreen':
                    f.make_fullscreen()
                f.fail_underlay = case == 'unavailable'
                self.assertTrue(f.tick())
                self.assertTrue(f.tick())
                self.assertIsNone(f.terrain)
                image = f.widget.MapTexture.Brush.ResourceObject
                self.assertEqual(image.GetFullName(image), 'valid.png')
                self.assertEqual(sum(line.startswith('MINIMAP_TERRAIN_FALLBACK|')
                                     for line in f.reports.values()), int(f.fail_underlay))

    def test_authored_frame_and_png_share_the_native_world_projection(self):
        f = self.fixture(*MAPS[-1], minimap=(
            "{center={1500,-4000},extent={90000,60000},scale=1.5,rotation_deg=35,"
            "zoom={min=.5,max=2,default=1.4},frame={width=420,height=260},"
            "image_file='valid.png',image_bounds={{-1000,-3000},{60000,21000}}}"
        ))
        self.assertTrue(f.tick())
        self.assertEqual((f.origin.X, f.origin.Y), (1500, -4000))
        self.assertEqual(f.component.OrthoWidth, 60000)
        world_to_canvas = 1024 / 60000
        self.assertAlmostEqual(f.widget.MapScale, world_to_canvas)
        self.assertAlmostEqual(f.widget.CachedZoom, 1.4)
        self.assertAlmostEqual(f.widget.DefaultMinZoom, 0.5)
        self.assertAlmostEqual(f.widget.DefaultMaxZoom, 2)
        self.assertAlmostEqual(f.widget.CachedMapRotationAngle, 35)
        self.assertEqual((f.frame.size.X, f.frame.size.Y), (420, 260))
        art = f.widget.MapTexture.Slot
        self.assertAlmostEqual(art.size.X, 61000 * world_to_canvas)
        self.assertAlmostEqual(art.size.Y, 24000 * world_to_canvas)
        self.assertAlmostEqual(art.position.X, 29500 * world_to_canvas)
        self.assertAlmostEqual(art.position.Y, 9000 * world_to_canvas)
        self.assertAlmostEqual(f.widget.TargetTranslation.X, -1500 * world_to_canvas)
        self.assertEqual(f.widget.MapTexture.Brush.ResourceObject.GetFullName(f.widget.MapTexture.Brush.ResourceObject), 'valid.png')
        f.widget.TargetZoom = 1.8
        self.assertTrue(f.tick())
        self.assertAlmostEqual(f.widget.TargetZoom, 1.8)

    def test_native_reset_restores_center_and_frame_without_undoing_pan(self):
        f = self.fixture(*MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000},frame={width=420,height=260}}")
        self.assertTrue(f.tick())
        w = f.widget
        w.DefaultMapTranslation = w.TargetTranslation = f.point(0, 0)
        f.frame.SetSize(f.frame, f.point(200, 200))
        f.frame.automatic = True
        self.assertTrue(f.tick())
        self.assertAlmostEqual(w.TargetTranslation.X, -1500*w.MapScale)
        self.assertAlmostEqual(w.DefaultMapTranslation.Y, 4000*w.MapScale)
        self.assertEqual((f.frame.size.X, f.frame.size.Y, f.frame.automatic), (420, 260, False))
        writes = f.frame.writes
        w.TargetTranslation = f.point(42, 57)
        w.TargetZoom = 1.5
        self.assertTrue(f.tick())
        self.assertEqual((w.TargetTranslation["X"], w.TargetTranslation["Y"], w.TargetZoom), (42, 57, 1.5))
        self.assertEqual(f.frame.writes, writes)

    def test_hud_minimap_follows_the_local_pawn(self):
        # #556: retail never followed; the HUD minimap now centres on the player each tick.
        f = self.fixture(*MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000},rotation_deg=35,frame={width=420,height=260}}")
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        w = f.widget
        self.assertAlmostEqual(w.TargetTranslation.X, -10000*w.MapScale)
        self.assertAlmostEqual(w.TargetTranslation.Y, -2000*w.MapScale)
        self.assertAlmostEqual(w.CachedMapTranslation.X, -10000*w.MapScale)
        self.assertAlmostEqual(w.CachedMapRotationAngle, 35)
        self.assertEqual((f.frame.size.X, f.frame.size.Y), (420, 260))
        f.set_pawn(-20000, 15000)
        self.assertTrue(f.tick())
        self.assertAlmostEqual(w.TargetTranslation.X, 20000*w.MapScale)
        self.assertAlmostEqual(w.TargetTranslation.Y, -15000*w.MapScale)
        self.assertAlmostEqual(w.DefaultMapTranslation.Y, -15000*w.MapScale)

    def test_hud_follow_is_clamped_to_the_play_area(self):
        f = self.fixture(*MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000}}")
        f.set_pawn(100000, -90000)
        self.assertTrue(f.tick())
        w = f.widget
        self.assertAlmostEqual(w.TargetTranslation.X, -46500*w.MapScale)
        self.assertAlmostEqual(w.TargetTranslation.Y, 34000*w.MapScale)

    def test_hud_without_a_pawn_keeps_the_authored_center(self):
        f = self.fixture(*MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000}}")
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        f.set_pawn(None, None)
        self.assertTrue(f.tick())
        w = f.widget
        self.assertAlmostEqual(w.TargetTranslation.X, -1500*w.MapScale)
        self.assertAlmostEqual(w.TargetTranslation.Y, 4000*w.MapScale)

    def test_hud_follow_runs_every_frame_between_ticks(self):
        # #560: the client tick is 1 s; the follow loop moves the view between ticks (#1072: 15 times a second).
        f = self.fixture(*MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000}}")
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        w = f.widget
        self.assertEqual(len(f.queued), 1, 'one loop')
        self.assertTrue(f.tick())
        self.assertEqual(len(f.queued), 1, 'a later tick does not start a second loop')
        for step in range(1, 4):
            f.set_pawn(10000 + 300*step, 2000)
            self.assertEqual(f.next_frame(), 1)
            self.assertAlmostEqual(w.TargetTranslation.X, -(10000 + 300*step)*w.MapScale)
            self.assertAlmostEqual(w.CachedMapTranslation.X, -(10000 + 300*step)*w.MapScale)
        f.set_pawn(100000, -90000)
        f.next_frame()
        self.assertAlmostEqual(w.TargetTranslation.X, -46500*w.MapScale, msg='clamped each frame')

    def test_follow_loop_stops_without_a_pawn_and_restarts_on_respawn(self):
        f = self.fixture(*MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000}}")
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        f.set_pawn(None, None)
        self.assertEqual(f.next_frame(), 0, 'loop ends with the pawn')
        self.assertTrue(f.tick())
        w = f.widget
        self.assertAlmostEqual(w.TargetTranslation.X, -1500*w.MapScale)
        f.set_pawn(-5000, 0)
        self.assertTrue(f.tick())
        self.assertEqual(len(f.queued), 1, 'restarted after respawn')
        self.assertAlmostEqual(w.TargetTranslation.X, 5000*w.MapScale)

    def test_follow_loop_stops_when_the_runtime_retires(self):
        f = self.fixture(*MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000}}")
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        self.assertTrue(f.retire())
        f.set_pawn(20000, 2000)
        self.assertEqual(f.next_frame(), 0)
        self.assertAlmostEqual(f.widget.TargetTranslation.X, -10000*f.widget.MapScale)

    def test_follow_loop_error_is_reported_once_and_the_tick_still_follows(self):
        f = self.fixture(*MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000}}")
        f.frames_fail = True
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        f.set_pawn(20000, 2000)
        self.assertTrue(f.tick())
        self.assertAlmostEqual(f.widget.TargetTranslation.X, -20000*f.widget.MapScale)
        errors = [r for r in f.reports.values() if str(r).startswith('MINIMAP_FOLLOW_ERROR|')]
        self.assertEqual(len(errors), 1, errors)

    STATIC_LAYER_TREE = '''
function(f, inside, replace_on_move)
    -- #569: a native-shaped widget tree. UpdateTranslation moves a map panel; the
    -- radar sensor layer sits inside or beside it; BindRadarSensors places icons
    -- once at actor*MapScale plus whatever translation the layer does not get.
    local w,n=f.widget,0
    local canvasClass={GetFName=function() return {ToString=function() return 'CanvasPanelSlot' end} end}
    local function node(name,parent)
        n=n+1;local id=100000+n
        local o={name=name,parent=parent,RenderTransform={Translation={X=0,Y=0}}}
        function o:GetAddress() return id end
        function o:GetParent() return self.parent end
        local s={position={X=0,Y=0},writes=0}
        function s:GetClass() return canvasClass end
        function s:GetPosition() return {X=self.position.X,Y=self.position.Y} end
        function s:SetPosition(v) self.position={X=v.X,Y=v.Y};self.writes=self.writes+1 end
        o.Slot=s
        return o
    end
    local root=node('root');root.Slot=nil
    local panel=node('map panel',root)
    local art=w.MapTexture.Slot
    function w.MapTexture:GetParent() return panel end
    function art:GetClass() return canvasClass end
    function art:GetPosition() return self.position or {X=0,Y=0} end
    local layer=node('RadarSensors',inside and panel or root)
    layer.icons={}
    function layer:GetChildrenCount() return #self.icons end
    function layer:GetChildAt(i) return self.icons[i+1] end
    function layer:ClearChildren() self.icons={} end
    w.RadarSensors=layer
    f.sensor_at={{20000,0},{-20000,5000}}
    local function place(widget)
        local t=inside and {X=0,Y=0} or widget.CachedMapTranslation or {X=0,Y=0}
        for i,p in ipairs(f.sensor_at) do
            layer.icons[i].Slot:SetPosition({X=p[1]*widget.MapScale+t.X,Y=p[2]*widget.MapScale+t.Y})
        end
    end
    function w:BindRadarSensors()
        layer.icons={}
        for i in ipairs(f.sensor_at) do layer.icons[i]=node('radar icon',layer) end
        place(self)
        f.binds=(f.binds or 0)+1
    end
    local update=w.UpdateTranslation
    function w:UpdateTranslation(d,i)
        update(self,d,i)
        local t=self.CachedMapTranslation
        -- This alternate tree translates the shared panel instead of its image.
        self.MapTexture:SetRenderTranslation({X=0,Y=0})
        panel.RenderTransform.Translation={X=t.X,Y=t.Y}
        if replace_on_move and #layer.icons>0 then place(self) end
    end
    function f.visible(i)
        local o,x,y=layer.icons[i],0,0
        while o do
            local t=o.RenderTransform.Translation;x,y=x+t.X,y+t.Y
            if o.Slot then local p=o.Slot.position;x,y=x+p.X,y+p.Y end
            o=o.parent
        end
        return {X=x,Y=y}
    end
    function f.icon_writes()
        local total=0
        for _,icon in ipairs(layer.icons) do total=total+icon.Slot.writes end
        return total
    end
end
'''

    def assert_icons_on_their_sensors(self, f, msg):
        w = f.widget
        for i, (x, y) in enumerate(((20000, 0), (-20000, 5000)), start=1):
            seen = f.visible(i)
            self.assertAlmostEqual(seen.X, x*w.MapScale + w.CachedMapTranslation.X, places=6, msg=msg)
            self.assertAlmostEqual(seen.Y, y*w.MapScale + w.CachedMapTranslation.Y, places=6, msg=msg)

    def test_sensor_icons_stay_on_their_sensors_while_the_hud_minimap_follows(self):
        # #569: icons bound once stayed in the frame while the followed map slid under them.
        for inside, replace in ((False, False), (True, False), (False, True)):
            with self.subTest(layer_inside_map_panel=inside, game_replaces_icons=replace):
                f = self.fixture(*MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000}}")
                self.lua.eval(self.STATIC_LAYER_TREE)(f, inside, replace)
                f.add_teams()
                f.add_radars()
                f.set_pawn(10000, 2000)
                self.assertTrue(f.tick())
                self.assertEqual(f.binds, 1)
                self.assert_icons_on_their_sensors(f, 'bound')
                for step in range(1, 6):
                    f.set_pawn(10000 + 3000*step, 2000 - 1500*step)
                    f.next_frame()
                    self.assert_icons_on_their_sensors(f, f'frame {step}')
                self.assertTrue(f.tick())
                self.assert_icons_on_their_sensors(f, 'tick')
                f.set_pawn(None, None)
                f.next_frame()
                self.assertTrue(f.tick())
                self.assertAlmostEqual(f.widget.TargetTranslation.X, -1500*f.widget.MapScale)
                self.assert_icons_on_their_sensors(f, 'authored centre without a pawn')
                modes = [r for r in f.reports.values() if str(r).startswith('MINIMAP_STATIC_LAYER')]
                want = 'native' if inside or replace else 'pin'
                self.assertEqual(modes, [f'MINIMAP_STATIC_LAYER|layer=RadarSensors|mode={want}|map={MAPS[-1][0]}'])
                if inside:
                    self.assertEqual(f.icon_writes(), 2, 'a layer that already moves is never shifted')

    # FIX(minimap-follow-on-change) guards (#1072): 15 steps a second at most, and a still view costs one position read.
    COUNTERS = '''
function(f)
    local w=f.widget
    local store={TargetTranslation=rawget(w,'TargetTranslation'),DefaultMapTranslation=rawget(w,'DefaultMapTranslation')}
    rawset(w,'TargetTranslation',nil);rawset(w,'DefaultMapTranslation',nil)
    f.translation_reads,f.updates,f.scans=0,0,0
    f.store=store
    setmetatable(w,{__index=function(_,k)
        if k=='TargetTranslation' or k=='DefaultMapTranslation' then f.translation_reads=f.translation_reads+1;return store[k] end
    end,__newindex=function(_,k,v)
        if k=='TargetTranslation' or k=='DefaultMapTranslation' then store[k]=v else rawset(w,k,v) end
    end})
    local update=w.UpdateTranslation
    rawset(w,'UpdateTranslation',function(self,d,i) f.updates=f.updates+1;return update(self,d,i) end)
    local layer=w.RadarSensors
    local count=layer.GetChildrenCount
    layer.GetChildrenCount=function(self) f.scans=f.scans+1;return count(self) end
end
'''

    def still_follow(self):
        f = self.fixture(*MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000}}")
        self.lua.eval(self.STATIC_LAYER_TREE)(f, False, False)
        f.add_teams()
        f.add_radars()
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        for step in range(1, 4):
            f.set_pawn(10000 + 3000*step, 2000)
            self.assertEqual(f.next_frame(), 1)
        self.lua.eval(self.COUNTERS)(f)
        return f

    def test_guard_the_hud_follow_steps_at_most_fifteen_times_a_second(self):
        f = self.still_follow()
        before = len(f.delays)
        for _ in range(5):
            self.assertEqual(f.next_frame(), 1)
        self.assertEqual(len(f.delays) - before, 5, 'a step was scheduled for the next frame')
        self.assertEqual(set(f.delays.values()), {66}, 'the follow is scheduled faster than 15 times a second')

    def test_guard_a_still_view_reads_no_translation_and_scans_no_icons(self):
        f = self.still_follow()
        for _ in range(20):
            self.assertEqual(f.next_frame(), 1)
        self.assertEqual((f.translation_reads, f.updates, f.scans), (0, 0, 0), 'work done while the view stood still')
        f.set_pawn(22000, 2000)
        self.assertEqual(f.next_frame(), 1)
        self.assertEqual(f.updates, 1, 'a moved view is written once')
        self.assert_icons_on_their_sensors(f, 'after the move')

    def test_undo_proof_a_still_view_reads_the_translations_without_the_fix(self):
        global SOURCE
        kept = SOURCE
        SOURCE = SOURCE.replace('  if not moved and verify then\n', '  if not moved then\n', 1)
        try:
            f = self.still_follow()
            for _ in range(20):
                f.next_frame()
            self.assertEqual(f.translation_reads, 40)
        finally:
            SOURCE = kept

    def test_guard_a_native_reset_is_put_right_by_the_next_tick(self):
        f = self.still_follow()
        w = f.widget
        want = -19000*w.MapScale
        self.assertAlmostEqual(f.store.TargetTranslation.X, want)
        f.store.TargetTranslation = f.point(5, 5)  # the game resets the view
        f.next_frame()
        self.assertTrue(f.tick())
        self.assertAlmostEqual(f.store.TargetTranslation.X, want, msg='the reset was not put right by the tick')
        self.assert_icons_on_their_sensors(f, 'after the reset')

    def test_fullscreen_map_ignores_the_pawn_and_keeps_pan(self):
        f = self.fixture(*MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000},frame={width=420,height=260}}")
        f.make_fullscreen()
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        w = f.widget
        self.assertAlmostEqual(w.TargetTranslation.X, -1500*w.MapScale)
        self.assertIsNone(f.frame.size, 'the HUD frame size is not applied to the full-screen map')
        w.TargetTranslation = f.point(42, 57)
        self.assertTrue(f.tick())
        self.assertEqual((w.TargetTranslation["X"], w.TargetTranslation["Y"]), (42, 57))
        self.assertEqual(len(f.queued), 0, 'no follow loop for the full-screen map')

    def test_placeholder_clears_even_when_the_correct_brush_is_still_bound(self):
        for image in ("", ",image_file='valid.png'"):
            with self.subTest(image=image):
                f = self.fixture(*MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000}" + image + "}")
                self.assertTrue(f.tick())
                w = f.widget
                brush = w.MapTexture.Brush.ResourceObject
                w.EmptyTexture.visibility = 0
                w.MapTexture.visibility = 2
                self.assertTrue(f.tick())
                self.assertEqual((w.EmptyTexture.visibility, w.MapTexture.visibility), (1, 4))
                self.assertEqual(w.MapTexture.Brush.ResourceObject.GetFullName(w.MapTexture.Brush.ResourceObject), brush.GetFullName(brush))
                count = w.refreshes
                self.assertTrue(f.tick())
                self.assertEqual(w.refreshes, count)

    def test_missing_initial_brush_recovers_without_authored_settings(self):
        f = self.fixture(*MAPS[-1])
        w = f.widget
        w.MapTexture.Brush.ResourceObject = None
        w.EmptyTexture.visibility = 0
        self.assertTrue(f.tick())
        self.assertEqual((w.refreshes, w.EmptyTexture.visibility), (1, 1))
        self.assertIsNotNone(w.MapTexture.Brush.ResourceObject)
        self.assertTrue(f.tick())
        self.assertEqual(w.refreshes, 1)

    def test_map_zoom_is_relative_to_the_authored_frame(self):
        for native in (0.75, 1, 1.5):
            with self.subTest(native=native):
                f = self.fixture(*MAPS[-1], minimap=(
                    "{extent={90000,90000},zoom={min=.5,default=1,max=3}}"
                ))
                f.widget.DefaultZoom = native
                self.assertTrue(f.tick())
                self.assertAlmostEqual(f.widget.MapScale * f.widget.CachedZoom, 1024 / 90000)
                self.assertAlmostEqual(f.widget.DefaultMinZoom * native, 0.5)
                self.assertAlmostEqual(f.widget.DefaultMaxZoom * native, 3)
                # The reported bases sit at 18% and 83% of the frame.
                for fraction in (0.18, 0.83):
                    offset = (fraction - 0.5) * 90000
                    self.assertAlmostEqual(0.5 + offset * f.widget.MapScale * f.widget.CachedZoom / 1024,
                                           fraction)
                f.widget.TargetZoom = 4 / native
                self.assertTrue(f.tick())
                self.assertAlmostEqual(f.widget.TargetZoom * native, 3)

    def test_omitted_zoom_limits_allow_the_authored_default(self):
        for default in (0.5, 1, 6):
            with self.subTest(default=default):
                f = self.fixture(*MAPS[-1], minimap=(
                    "{extent={90000,90000},zoom={default=%s}}" % default
                ))
                f.widget.DefaultZoom = 1.5
                self.assertTrue(f.tick())
                self.assertAlmostEqual(f.widget.TargetZoom * 1.5, default)
                self.assertLessEqual(f.widget.DefaultMinZoom, f.widget.TargetZoom)
                self.assertGreaterEqual(f.widget.DefaultMaxZoom, f.widget.TargetZoom)

    def test_png_import_failure_uses_the_aligned_live_capture(self):
        f = self.fixture(*MAPS[-1], minimap=(
            "{center={1000,2000},extent={60000,70000},image_file='unavailable.png',"
            "image_bounds={{0,0},{1000,1000}}}"
        ))
        self.assertTrue(f.tick())
        self.assertEqual(f.requests, 1)
        self.assertEqual(f.component.OrthoWidth, 70000)
        self.assertEqual(f.widget.MapTexture.Brush.ResourceObject.GetFullName(f.widget.MapTexture.Brush.ResourceObject), 'Map material')
        self.assertAlmostEqual(f.widget.MapTexture.Slot.size.X, 1024)
        self.assertAlmostEqual(f.widget.MapTexture.Slot.position.Y, 2000 * 1024 / 70000)
        self.assertTrue(any(line.startswith('MINIMAP_PNG_FALLBACK|') for line in f.reports.values()))

    def test_generated_native_rows_use_own_cooked_meshes_and_authored_map_size(self):
        for map_id, group, level, size in MAPS:
            with self.subTest(map=map_id):
                f = self.fixture(map_id, group, level, size)
                f.add_mesh(f'/Game/Community/{group}/UnlistedAssembly.UnlistedAssembly', 0, 110000, 9000)
                f.add_mesh(f'/Game/Maps/Community/{group}/{level}.InLevelMesh', 1000, 120000, 5000)
                f.add_mesh(f'/Game/Community/{group}/OutsideTile.OutsideTile', size, 999000, 0)
                f.add_mesh(f'/Game/Community/{group}/ForeignActor.ForeignActor', 0, 998000, 0, True)
                f.add_mesh(f'/Game/Community/{group}/Hidden.H', 0, 888000, 0, False, True)
                f.add_mesh(f'/Game/Community/{group}/VisualEffect.V', 0, 889000, 0, False, False, 0)
                f.add_mesh('/Game/Community/OtherMap/Mesh.Mesh', 0, 500000, 0)
                self.assertTrue(f.tick())
                self.assertEqual(f.height, 136000)
                self.assertEqual(f.component.OrthoWidth, size)
                self.assertAlmostEqual(f.widget.CachedMapScale, 1024 / size)
                self.assertEqual((f.widget.CachedZoom, f.widget.TargetZoom), (1, 1))

    def test_background_captures_without_radars_and_late_radars_bind(self):
        f = self.fixture(*MAPS[-1])
        self.assertTrue(f.tick())
        self.assertEqual(f.widget.RadarSensors.children, 0)
        self.assertEqual(f.requests, 1)
        f.add_radars()
        self.assertTrue(f.tick())
        self.assertEqual(f.widget.RadarSensors.children, 2)
        self.assertEqual((f.requests, f.spawns), (1, 1))

    def test_single_sensor_range_uses_local_team_and_restores_native_default(self):
        f = self.fixture(*MAPS[-1])
        self.assertTrue(f.tick())
        self.assertEqual(f.widget.DetectionRange, 42500)
        f.add_radars()
        self.assertTrue(f.tick())
        self.assertEqual(f.widget.DetectionRange, 20000)
        f.player_state.r_TeamId = 2
        self.assertTrue(f.tick())
        self.assertEqual(f.widget.DetectionRange, 30000)
        f.player_state.r_TeamId = 3
        self.assertTrue(f.tick())
        self.assertEqual(f.widget.DetectionRange, 42500)

    def test_recovers_a_single_replicated_marker_feed_and_binds_once(self):
        f = self.fixture(*MAPS[-1])
        f.add_manager(2, True)
        self.assertTrue(f.tick())
        self.assertIsNone(f.game_state.r_MinimapManager)
        local_manager = f.add_manager(2)
        self.assertTrue(f.tick())
        self.assertTrue(f.tick())
        self.assertEqual(f.game_state.r_MinimapManager.GetAddress(), local_manager.GetAddress())
        self.assertEqual((f.data_binds, f.data_rows), (1, 2))

    def test_preserves_existing_manager_and_leaves_ambiguous_feed_alone(self):
        f = self.fixture(*MAPS[-1])
        f.add_manager(2)
        existing = f.add_manager(3)
        self.assertTrue(f.tick())
        self.assertIsNone(f.game_state.r_MinimapManager)
        f.game_state.r_MinimapManager = existing
        self.assertTrue(f.tick())
        self.assertEqual(f.game_state.r_MinimapManager.GetAddress(), existing.GetAddress())
        self.assertIsNone(f.data_binds)

    def test_two_radars_per_team_bind_once_after_both_pairs_arrive(self):
        f = self.fixture(*MAPS[-1], radar_count=2)
        f.add_radars()
        self.assertTrue(f.tick())
        self.assertEqual(f.widget.RadarSensors.children, 0)
        # The native widget drew the first two replicated sensors between ticks.
        f.widget.RadarSensors.children = 2
        f.add_radars()
        self.assertTrue(f.tick())
        self.assertTrue(f.tick())
        self.assertEqual((f.widget.RadarSensors.children, f.binds), (4, 1))
        self.assertEqual(f.widget.DetectionRange, 42500)

    def test_client_team_radar_recovers_from_individual_replication_updates(self):
        f = self.fixture(*MAPS[-1], radar_count=2)
        f.add_teams()
        f.add_radars()
        self.assertTrue(f.tick())
        f.deactivate_sensor(1, True)
        self.assertFalse(f.teams[1].r_bIsRadarOnline)
        self.assertEqual(f.teams[1].notifications, 0)

        f.add_radars()
        self.assertTrue(f.tick())
        self.assertTrue(f.teams[1].r_bIsRadarOnline)
        self.assertEqual(f.teams[1].notifications, 1)
        f.deactivate_sensor(3, True)
        self.assertFalse(f.teams[1].r_bIsRadarOnline)
        f.deactivate_sensor(1, False)
        self.assertTrue(f.teams[1].r_bIsRadarOnline)
        f.deactivate_sensor(3, False)
        f.deactivate_sensor(3, True)
        self.assertTrue(f.teams[1].r_bIsRadarOnline)
        self.assertTrue(f.teams[2].r_bIsRadarOnline)
        self.assertEqual(f.teams[2].notifications, 0)
        self.assertEqual(f.teams[1].notifications, 2)

        f.radars[1].PoweredComp.r_bGeneratorPowered = False
        self.assertTrue(f.tick())
        self.assertFalse(f.teams[1].r_bIsRadarOnline)
        self.assertTrue(f.retire())
        f.deactivate_sensor(1, False)
        self.assertTrue(f.teams[1].r_bIsRadarOnline)

    def test_draft_turret_canvas_recovers_after_team_replication(self):
        for map_id in ('DraftT2001', 'DMW_Confusco_T2'):
            with self.subTest(map_id=map_id):
                f = self.fixture(map_id, map_id, f'Arena_{map_id}_P', 172000, turret_count=1)
                f.add_radars()
                self.assertTrue(f.tick())
                f.add_turret(1)
                f.add_turret(2, True)
                self.assertTrue(f.tick())
                self.assertEqual(f.widget.Turrets.children, 0)
                late = f.add_turret(0)
                self.assertTrue(f.tick())
                self.assertEqual(f.widget.Turrets.children, 0)
                late.team = 2
                self.assertTrue(f.tick())
                self.assertTrue(f.tick())
                self.assertTrue(f.tick())
                self.assertEqual((f.widget.Turrets.children, f.turret_binds), (2, 1))
                self.assertEqual((f.widget.RadarSensors.children, f.binds), (2, 1))

    def test_turret_recovery_preserves_existing_retail_and_draft_canvases(self):
        for retail in (True, False):
            with self.subTest(retail=retail):
                f = self.fixture('DraftT2001', 'DraftT2001', 'Arena_DraftT2001_P', 172000,
                                 retail=retail, turret_count=1)
                f.add_turret(1)
                f.add_turret(2)
                f.widget.Turrets.children = 0 if retail else 2
                self.assertTrue(f.tick())
                self.assertTrue(f.tick())
                self.assertIsNone(f.turret_binds)
                self.assertEqual(f.widget.Turrets.children, 0 if retail else 2)

    def test_draft_turret_recovery_uses_an_initialized_native_capture(self):
        f = self.fixture('DraftT2001', 'DraftT2001', 'Arena_DraftT2001_P', 172000, turret_count=1)
        f.add_map_capture()
        f.add_turret(1)
        f.add_turret(2)
        self.assertTrue(f.tick())
        self.assertIsNone(f.turret_binds)  # No native projection scale yet.
        f.widget.MapScale = 1024 / 172000
        self.assertTrue(f.tick())
        self.assertTrue(f.tick())
        self.assertEqual((f.widget.Turrets.children, f.turret_binds), (2, 1))
        self.assertEqual((f.requests, f.spawns), (0, 0))

    def test_no_radar_map_keeps_the_minimap_by_default(self):
        f = self.fixture(*MAPS[-1], radar_count=0)
        f.add_radars()
        self.assertTrue(f.tick())
        self.assertEqual(f.widget.visibility, 0)
        self.assertEqual(f.widget.RadarSensors.children, 0)
        self.assertEqual((f.requests, f.spawns), (1, 1))

    def test_only_local_minimap_is_collapsed_when_requested(self):
        for hide, match_hide in ((True, False), (False, True)):
            with self.subTest(hide=hide, match_hide=match_hide):
                f = self.fixture(*MAPS[-1], radar_count=0, hide=hide, match_hide=match_hide)
                self.assertTrue(f.tick())
                self.assertEqual(f.widget.visibility, 1)
                self.assertEqual((f.requests, f.spawns), (0, 0))
                f.widget.visibility = 0  # Native UI can reset the widget after initial setup.
                self.assertTrue(f.tick())
                self.assertEqual(f.widget.visibility, 1)

    def test_retail_and_map_owned_capture_keep_native_behavior(self):
        retail = self.fixture('Katabatic', 'Katabatic', 'Arena_Katabatic_P', 172000, retail=True)
        native = ('CachedZoom', 'TargetZoom', 'DefaultZoom', 'DefaultMinZoom', 'DefaultMaxZoom', 'MapScale')
        before = {name: retail.widget[name] for name in native}
        self.assertTrue(retail.tick())
        self.assertEqual(retail.spawns, 0)
        # #510: retail minimaps keep the native size and zoom; map.json zoom never touches them.
        self.assertEqual({name: retail.widget[name] for name in native}, before)
        authored = self.fixture(*MAPS[1])
        authored.add_map_capture()
        self.assertTrue(authored.tick())
        self.assertEqual((authored.requests, authored.spawns), (0, 0))

    def test_retail_rebinds_empty_native_radar_canvas_after_team_replication(self):
        retail = self.fixture('Katabatic', 'Katabatic', 'Arena_Katabatic_P', 172000, retail=True)
        widget = retail.widget
        retail.add_radars()
        retail.tick()  # Native minimap scale has not initialized yet.
        self.assertIsNone(retail.binds)
        widget.UpdateSublevel(widget)
        scale = widget.MapScale
        retail.radars[2].r_TeamId = 0
        retail.tick()
        self.assertIsNone(retail.binds)
        retail.radars[2].r_TeamId = 2
        retail.player_state.r_TeamId = 0
        retail.tick()
        self.assertIsNone(retail.binds)
        retail.player_state.r_TeamId = 1
        widget.visibility = 1
        retail.tick()
        self.assertIsNone(retail.binds)
        widget.visibility = 0
        retail.tick()
        retail.tick()
        self.assertEqual((retail.binds, widget.RadarSensors.children), (1, 2))
        self.assertEqual((widget.MapScale, widget.DetectionRange), (scale, 42500))
        self.assertEqual((retail.spawns, retail.requests), (0, 0))

    def test_retail_preserves_an_existing_native_sensor_layer(self):
        retail = self.fixture('Katabatic', 'Katabatic', 'Arena_Katabatic_P', 172000, retail=True)
        widget = retail.widget
        retail.add_radars()
        widget.UpdateSublevel(widget)
        widget.RadarSensors.children = 1
        retail.tick()
        self.assertIsNone(retail.binds)
        self.assertEqual(widget.RadarSensors.children, 1)
        widget.RadarSensors.children = 0
        retail.tick()
        self.assertIsNone(retail.binds)

    def test_waits_for_compatible_world_settings(self):
        f = self.fixture(*MAPS[2])
        f.settings_class = 'Class /Script/Engine.WorldSettings'
        self.assertFalse(f.tick())
        self.assertEqual(f.spawns, 0)
        f.settings_class = 'Class /Script/Valhalla.ValWorldSettings'
        self.assertTrue(f.tick())
        self.assertEqual(f.requests, 1)

    DRAFT_MINIMAP = ("{center={-20000,35000},extent={90000,60000},scale=1.5,rotation_deg=35,"
                     "zoom={min=.5,max=2,default=1.4},image_file='valid.png',"
                     "image_bounds={{-65000,-10000},{25000,80000}}}")

    def draft(self, minimap=DRAFT_MINIMAP):
        f = self.fixture('DraftT2007', 'DraftT2007', 'Arena_DraftT2007_P', 0, minimap=minimap)
        f.settings_class = 'Class /Script/Engine.WorldSettings'
        return f

    def test_level_without_native_settings_frames_from_map_json(self):
        f = self.draft()
        f.add_mesh('/Game/Community/DraftT2007/Terrain.Terrain', -60000, 40000, 9000)
        self.assertTrue(f.tick())
        self.assertTrue(f.tick())
        self.assertEqual(f.spawns, 1)
        self.assertEqual(f.requests, 1)
        self.assertEqual((f.origin.X, f.origin.Y), (-20000, 35000))
        self.assertEqual(f.height, 100000)
        self.assertEqual(f.component.OrthoWidth, 60000)
        world_to_canvas = 1024 / 60000
        self.assertAlmostEqual(f.widget.CachedMapScale, world_to_canvas)
        self.assertAlmostEqual(f.widget.MapScale, world_to_canvas)
        self.assertAlmostEqual(f.widget.CachedMapRotationAngle, 35)
        self.assertAlmostEqual(f.widget.TargetTranslation.X, 20000 * world_to_canvas)
        art = f.widget.MapTexture.Slot
        self.assertAlmostEqual(art.size.X, 90000 * world_to_canvas)
        self.assertAlmostEqual(art.position.X, -20000 * world_to_canvas)
        self.assertEqual(f.widget.MapTexture.Brush.ResourceObject.GetFullName(f.widget.MapTexture.Brush.ResourceObject),
                         'valid.png')
        reports = list(f.reports.values())
        fallback = [line for line in reports if line.startswith('BASE_WORLD_SETTINGS_FALLBACK|')]
        self.assertEqual(fallback, ['BASE_WORLD_SETTINGS_FALLBACK|map=DraftT2007|source=map.json|size=130000.0'])
        self.assertFalse(any(line.startswith('BASE_WORLD_SETTINGS_NATIVE|') for line in reports))
        self.assertFalse(any(line.startswith('BASE_RADAR_CLIENT_ERROR|') for line in reports))
        self.assertTrue(any('|mapMeshes=1|' in line and '|projectionSource=map.json|' in line for line in reports))

    def test_fallback_survives_native_settings_appearing_later(self):
        f = self.draft()
        self.assertTrue(f.tick())
        f.settings_class = 'Class /Script/Valhalla.ValWorldSettings'
        self.assertTrue(f.tick())
        self.assertEqual(f.spawns, 1)
        self.assertFalse(any(line.startswith('BASE_RADAR_CLIENT_ERROR|') for line in f.reports.values()))

    def test_fallback_needs_a_usable_map_json_extent(self):
        for minimap in (None, "{center={1000,2000},scale=2}", "{extent={0,0}}", "{extent={60000,60000},scale=0}"):
            with self.subTest(minimap=minimap):
                f = self.draft(minimap)
                self.assertFalse(f.tick())
                self.assertEqual(f.spawns, 0)
                self.assertFalse(any(line.startswith('BASE_WORLD_SETTINGS_FALLBACK|') for line in f.reports.values()))

    def test_native_settings_still_own_the_frame_when_map_json_is_present(self):
        f = self.fixture(*MAPS[0], minimap="{extent={90000,60000},scale=1.5}")
        self.assertTrue(f.tick())
        self.assertEqual(f.component.OrthoWidth, 60000)
        reports = list(f.reports.values())
        self.assertTrue(any(line.startswith('BASE_WORLD_SETTINGS_NATIVE|') for line in reports))
        self.assertFalse(any(line.startswith('BASE_WORLD_SETTINGS_FALLBACK|') for line in reports))
        self.assertTrue(any(line.startswith('BASE_RADAR_CLIENT_CAPTURE_CREATED|mapSize=146000|') for line in reports))
