"""Cover the radar overlay without changing the native minimap widgets."""

import json
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


ROOT = Path(__file__).resolve().parent
SOURCE = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
START = SOURCE.index('local refresh_radar_border=(function()')
END = SOURCE.index('local postMatchEscapeBound', START)

FIXTURE = """
local function valid(object) return object~=nil and object:IsValid() end
local function same_object(a,b) return valid(a) and valid(b) and a==b end
local fixture={created=0,imports=0,reports=0,layouts=0,frames={}}
local function object()
    return {IsValid=function(self) return not self.invalid end}
end
fixture.world,fixture.pc=object(),object()
local canvasClass,imageClass,texture=object(),object(),object()
function StaticFindObject(path)
    return ({
        ['/Script/UMG.CanvasPanel']=canvasClass,
        ['/Script/UMG.Default__SlateBlueprintLibrary']=fixture.slate,
        ['/Script/UMG.Image']=imageClass,
    })[path]
end
function FindAllOf(class)
    assert(class=='UI_Game_MiniMap_C')
    return fixture.frames
end
local function signature() end
local function report(message) fixture.reports=fixture.reports+1;fixture.message=message end
local function loaded()
    return {ImportFileAsTexture2D=function(_,pc,path)
        assert(pc==fixture.pc)
        fixture.imports=fixture.imports+1
        fixture.path=path
        return not fixture.fail_import and texture or nil
    end}
end
function StaticConstructObject(class,tree)
    assert(class==imageClass and valid(tree))
    fixture.created=fixture.created+1
    local art=object()
    function art:SetBrushFromTexture(image,matchSize)
        assert(image==texture and not matchSize)
    end
    function art:SetVisibility(visibility) self.visibility=visibility end
    function art:GetParent() return self.parent end
    function art:RemoveFromParent()
        self.parent.art=nil
        self.parent=nil
    end
    return art
end
function fixture.frame(owner,world)
    local tree,canvas,frame,retainer,map=object(),object(),object(),object(),object()
    function canvas:IsA(class) return class==canvasClass end
    function canvas:GetOuter() return tree end
    function canvas:AddChildToCanvas(art)
        assert(not self.art)
        self.art=art
        art.parent=self
        local slot=object()
        art.slot=slot
        function slot:SetAnchors(anchors) self.anchors=anchors end
        function slot:SetOffsets(offsets)
            fixture.layouts=fixture.layouts+1
            self.offsets=offsets
        end
        function slot:SetAlignment(alignment) self.alignment=alignment end
        function slot:SetZOrder(z) self.z=z end
        function slot:SetAutoSize(auto) assert(not auto) end
        return slot
    end
    frame.Map,frame.RetainerBox_0,frame.canvas=map,retainer,canvas
    function frame:GetWorld() return world end
    function frame:GetOwningPlayer() return owner end
    function frame:GetParent() if not self.detached then return canvas end end
    function frame:IsInViewport() return false end
    function frame:GetVisibility() return self.visibility or 0 end
    function retainer:GetParent() return canvas end
    function retainer:GetVisibility() return self.visibility or 0 end
    fixture.slate=object()
    function fixture.slate:GetLocalSize(geometry)
        if self.invalid_result then return {} end
        return geometry
    end
    function retainer:GetCachedGeometry() return {X=self.actual or 0,Y=self.actual or 0} end
    function retainer:GetDesiredSize() return {X=320,Y=320} end
    function map:GetVisibility() return self.visibility or 0 end
    retainer.Slot=object()
    function retainer.Slot:GetAutoSize() return not self.custom end
    function retainer.Slot:GetOffsets() return {Left=4,Top=6,Right=self.width or 0,Bottom=250} end
    function retainer.Slot:GetAnchors() return {Minimum={X=0,Y=0},Maximum={X=0,Y=0}} end
    function retainer.Slot:GetAlignment() return {X=0.5,Y=0.25} end
    function retainer.Slot:GetZOrder() return 2 end
    fixture.frames[#fixture.frames+1]=frame
    return frame
end
"""


class RadarBorderTest(unittest.TestCase):
    def fixture(self, markers_path=None):
        lua = LuaRuntime()
        markers_path = markers_path or ROOT / 'lua/flag_markers.lua'
        code = SOURCE[START:END].replace('@@FLAG_MARKERS@@', json.dumps(markers_path.as_posix()))
        return lua.execute(FIXTURE + code + '\nfixture.refresh=refresh_radar_border; return fixture')

    def test_uses_one_input_transparent_border_and_follows_resize(self):
        fixture = self.fixture()
        frame = fixture.frame(fixture.pc, fixture.world)
        fixture.refresh(fixture.pc, fixture.world)
        fixture.refresh(fixture.pc, fixture.world)
        art = frame.canvas.art
        self.assertEqual((fixture.created, fixture.imports, fixture.layouts), (1, 1, 1))
        self.assertEqual(fixture.path, (ROOT / 'lua/radar_border.png').as_posix())
        self.assertEqual((art.visibility, art.slot.z, art.slot.offsets.Right), (3, 3, 320))
        self.assertEqual((art.slot.offsets.Left, art.slot.offsets.Top, art.slot.alignment.X), (4, 6, 0.5))
        frame.RetainerBox_0.Slot.custom = True
        frame.RetainerBox_0.Slot.width = 280
        fixture.refresh(fixture.pc, fixture.world)
        self.assertEqual((art.slot.offsets.Right, art.slot.offsets.Bottom, fixture.layouts), (280, 250, 2))

    def test_auto_border_tracks_allocated_local_size_after_layout(self):
        fixture = self.fixture()
        frame = fixture.frame(fixture.pc, fixture.world)
        fixture.refresh(fixture.pc, fixture.world)
        art = frame.canvas.art
        self.assertEqual(art.slot.offsets.Right, 320)
        fixture.slate.invalid_result = True
        fixture.refresh(fixture.pc, fixture.world)
        self.assertEqual(art.slot.offsets.Right, 320)
        fixture.slate.invalid_result = False
        for actual in (270, 270, 350):
            frame.RetainerBox_0.actual = actual
            fixture.refresh(fixture.pc, fixture.world)
            self.assertEqual((art.slot.offsets.Right, art.slot.offsets.Bottom), (actual, actual))
        self.assertEqual((fixture.created, fixture.layouts, fixture.reports), (1, 3, 0))
        frame.RetainerBox_0.Slot.custom = True
        frame.RetainerBox_0.Slot.width = 420
        fixture.refresh(fixture.pc, fixture.world)
        self.assertEqual((art.slot.offsets.Right, art.slot.offsets.Bottom), (420, 250))

    def test_hiding_or_replacing_the_radar_removes_the_old_border(self):
        fixture = self.fixture()
        old = fixture.frame(fixture.pc, fixture.world)
        fixture.refresh(fixture.pc, fixture.world)
        old.Map.visibility = 1
        fixture.refresh(fixture.pc, fixture.world)
        self.assertIsNone(old.canvas.art)
        old.detached = True
        new = fixture.frame(fixture.pc, fixture.world)
        fixture.refresh(fixture.pc, fixture.world)
        self.assertIsNotNone(new.canvas.art)
        self.assertEqual(fixture.imports, 1)

    def test_other_players_or_missing_art_do_not_modify_the_hud(self):
        fixture = self.fixture()
        wrong = fixture.frame(fixture.world, fixture.world)
        fixture.refresh(fixture.pc, fixture.world)
        self.assertIsNone(wrong.canvas.art)
        self.assertEqual(fixture.imports, 0)

        fixture = self.fixture(ROOT / 'missing-radar-package' / 'flag_markers.lua')
        frame = fixture.frame(fixture.pc, fixture.world)
        fixture.refresh(fixture.pc, fixture.world)
        self.assertIsNone(frame.canvas.art)
        self.assertEqual(fixture.imports, 0)

    def test_failed_import_leaves_the_original_radar_available(self):
        fixture = self.fixture()
        frame = fixture.frame(fixture.pc, fixture.world)
        fixture.fail_import = True
        fixture.refresh(fixture.pc, fixture.world)
        fixture.refresh(fixture.pc, fixture.world)
        self.assertIsNone(frame.canvas.art)
        self.assertEqual((fixture.imports, fixture.reports, frame.Map.GetVisibility(frame.Map)), (1, 1, 0))
