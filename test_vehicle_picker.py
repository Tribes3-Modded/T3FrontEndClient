"""Station picker (#258, backend #879). Exercise the shipped Lua against a small UMG tree."""
from pathlib import Path
import struct
import unittest

from lupa.lua54 import LuaRuntime


RUNTIME = Path(__file__).resolve().parent / 'runtime-fixes'
FIXTURE = r"""
local widget={}
function new(kind)
 return setmetatable({kind=kind,children={},Font={},scales=0,writes=0},{__index=widget})
end
function widget:GetAddress() return self end
function widget:GetParent() return self.parent end
function widget:GetCachedGeometry() return self.size end
function widget:SetVisibility(v) self.visibility=v end
function widget:SetRenderTransformPivot(v) self.pivot=v end
function widget:SetRenderScale(v) self.scale=v;self.scales=self.scales+1 end
function widget:SetJustification(v) self.justification=v end
function widget:SetFont(v) self.Font=v end
function widget:SetText(v) self.text=v;self.writes=self.writes+1 end
function widget:SetColorAndOpacity(v) self.color=v end
function widget:SetBrushFromTexture(tex,match)
 assert(not match)
 assert(tex.full~='Texture2D /Engine/Transient.Reused','a collected texture reached the engine')
 images[tex.name]=self
end
function widget:RemoveFromParent()
 local siblings=self.parent.children
 for i,child in ipairs(siblings) do
  if child==self then table.remove(siblings,i);self.parent=nil;return end
 end
 error('widget was not attached')
end
function widget:AddChildToCanvas(child)
 assert(not child.parent)
 local slot={moves=0}
 function slot:SetAutoSize(v) self.auto=v end
 function slot:SetAnchors(v) self.anchors=v end
 function slot:SetAlignment(v) self.alignment=v end
 function slot:SetOffsets(v) self.offsets=v end
 function slot:SetZOrder(v) self.z=v end
 function slot:SetPosition(v) self.position=v;self.moves=self.moves+1 end
 child.slot,child.parent=slot,self
 self.children[#self.children+1]=child
 return slot
end

overlay,panel=new('Overlay'),new('CanvasPanel')
panel.size={X=1600,Y=900}
images,imports,created,imported={},0,0,{}
vehicles={'cycle','tank','shrike'}
env={pc={},directory='runtime-fixes/',valid=function(o) return o and not o.dead end}
function env.signature(path,params)
 assert(path=='/Script/Engine.KismetRenderingLibrary:ImportFileAsTexture2D')
 assert(params[2][1]=='Filename' and params[2][2]=='StrProperty')
end
local renderer,slate,layout={},{},{}
function renderer:ImportFileAsTexture2D(pc,path)
 assert(pc==env.pc)
 local name=assert(path:match('vehicle_picker_([a-z]+)%.png$'))
 assert(path==env.directory..'vehicle_picker_'..name..'.png')
 imports=imports+1
 if name~=missing then
  local t={name=name,full='Texture2D /Engine/Transient.Texture2D_'..imports}
  function t:GetFullName() return self.full end
  imported[#imported+1]=t
  return t
 end
end
function slate:GetLocalSize(geometry) return geometry end
function layout:GetViewportSize(pc) assert(pc==env.pc);return pixels end
function layout:GetViewportScale(pc) assert(pc==env.pc);return dpi end
function StaticFindObject(path)
 if path=='/Script/Engine.Default__KismetRenderingLibrary' then return renderer end
 if path=='/Script/UMG.Default__SlateBlueprintLibrary' then return slate end
 if path=='/Script/UMG.Default__WidgetLayoutLibrary' then return layout end
 return {kind=assert(path:match('^/Script/UMG%.(%a+)$'))}
end
function StaticConstructObject(cls,owner)
 assert(owner==overlay)
 created=created+1
 local w=new(cls.kind)
 if w.kind=='TextBlock' then caption=w end
 return w
end
function FText(text) return text end
function show(focus,now,message)
 assert(picker.show(overlay,panel,focus,now or 0,message))
 assert(#panel.children==1)
 return panel.children[1]
end
"""


class VehiclePickerTests(unittest.TestCase):
    def run_lua(self, body):
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(FIXTURE)
        factory = lua.execute((RUNTIME / 'vehicle_picker.lua').read_text(encoding='utf-8'))
        lua.globals().picker = factory(lua.globals().env)
        lua.execute(body)

    def test_artwork_matches_deck_strip_and_five_by_five_atlases(self):
        expected = {'deck': (1600, 900), 'focus': (1344, 400),
                    'cycle': (1680, 1120), 'tank': (1680, 1120), 'shrike': (1680, 1120)}
        files = {p.name for p in RUNTIME.glob('vehicle_picker_*.png')}
        self.assertEqual(files, {f'vehicle_picker_{name}.png' for name in expected})
        for name, size in expected.items():
            with self.subTest(name=name):
                with (RUNTIME / f'vehicle_picker_{name}.png').open('rb') as source:
                    self.assertEqual(source.read(16), b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR')
                    self.assertEqual(struct.unpack('>II', source.read(8)), size)

    def test_neutral_start_and_each_highlight_stay_inside_their_card(self):
        self.run_lua("""
            local root=show()
            assert(root.visibility==3 and images.deck.parent==root)
            local mask=images.focus.parent
            assert(mask.visibility==1 and mask.Clipping==1)
            assert(mask.slot.offsets.Right==448 and images.focus.slot.offsets.Right==1344)
            assert(caption.text=='Vehicle station')
            for i,name in ipairs(vehicles) do
                local art=images[name]
                assert(art.color.B==1 and art.visibility==3 and art.parent.Clipping==1)
                local bounds=art.parent.slot.offsets
                assert(bounds.Left==128+(i-1)*448 and bounds.Right==448 and bounds.Bottom==298)
            end
            for i,name in ipairs(vehicles) do
                assert(show(i,0,'Requesting '..name)==root)
                assert(mask.visibility==3 and mask.slot.position.X==128+(i-1)*448)
                assert(images.focus.slot.position.X==-(i-1)*448)
                assert(caption.text=='Requesting '..name)
                for j,other in ipairs(vehicles) do assert((images[other].color.R==1)==(i==j)) end
            end
            show()
            assert(mask.visibility==1 and caption.text=='Vehicle station')
            for _,name in ipairs(vehicles) do assert(images[name].color.B==1) end
        """)

    def test_sweep_updates_all_atlases_without_rebuilding_or_reimporting(self):
        self.run_lua("""
            env.directory='local-art/'
            local root=show()
            local count=created
            local function frame(x,y,moves)
                for _,name in ipairs(vehicles) do
                    local slot=images[name].slot
                    assert(slot.offsets.Right==5*448 and slot.offsets.Bottom==5*298)
                    assert(slot.position.X==x and slot.position.Y==y and slot.moves==moves)
                end
            end
            frame(-896,-596,1)
            show(nil,.001)
            frame(-896,-596,1)
            show(nil,math.pi/2/.92)
            frame(-1792,-1192,2)
            show(nil,3*math.pi/2/.92)
            frame(0,0,3)
            assert(imports==5 and created==count and root.scales==1 and caption.writes==1)
        """)

    def test_centered_layout_uses_dpi_until_local_geometry_is_ready_and_refits_on_resize(self):
        self.run_lua("""
            panel.size={X=0,Y=0}
            pixels,dpi={X=3200,Y=1800},2
            local root=show()
            local slot=root.slot
            assert(slot.anchors.Minimum.X==.5 and slot.anchors.Maximum.Y==.4)
            assert(slot.alignment.X==.5 and slot.alignment.Y==.5 and not slot.auto)
            assert(root.pivot.X==.5 and root.pivot.Y==.5)
            assert(slot.offsets.Right==1600 and slot.offsets.Bottom==900)
            assert(root.scale.X==.69 and root.scale.Y==.69)
            -- Real Katabatic HUD puts the loadout prompt at 76% and score at 6%.
            local top=slot.anchors.Minimum.Y-root.scale.Y*400/900
            local bottom=slot.anchors.Maximum.Y+root.scale.Y*420/900
            assert(top>.08 and bottom<.74)
            panel.size={X=800,Y=900}
            assert(show()==root and root.scale.X==.345 and root.scale.Y==.345)
            panel.size={X=3840,Y=1800}
            assert(show()==root and root.scale.X==1.38 and root.scale.Y==1.38)
            assert(root.scales==3 and imports==5)
        """)

    COLLECTED = """
        show(3)
        picker.hide()
        -- vehicle-kept-assets: with the widgets gone nothing holds the images; the collector frees them and their
        -- slots come back as other objects that IsValid() still accepts.
        for _,t in ipairs(imported) do t.full='Texture2D /Engine/Transient.Reused' end
        show(3)
        assert(imports==10,'the freed images are imported again')
        for _,t in ipairs(imported) do if t.full~='Texture2D /Engine/Transient.Reused' then assert(images[t.name]) end end
    """

    def test_guard_a_reopened_picker_never_shows_a_collected_image(self):
        self.run_lua(self.COLLECTED)

    def test_undo_proof_the_picker_image_guard_fails_without_the_fix(self):
        from lupa.lua54 import LuaError
        source = (RUNTIME / 'vehicle_picker.lua').read_text(encoding='utf-8')
        fixed = "  if not (valid(t) and t:GetFullName()==names[name]) then"
        self.assertEqual(source.count(fixed), 1)
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(FIXTURE)
        factory = lua.execute(source.replace(fixed, "  if not valid(t) then"))
        lua.globals().picker = factory(lua.globals().env)
        with self.assertRaisesRegex(LuaError, 'a collected texture reached the engine'):
            lua.execute(self.COLLECTED)

    def test_hide_reopen_overlay_replacement_and_permanent_close(self):
        self.run_lua("""
            local first=show(3,0,'Busy')
            picker.hide();picker.hide()
            assert(not first.parent and #panel.children==0)
            local second=show()
            assert(second~=first and images.focus.parent.visibility==1 and caption.text~='Busy')
            local old=panel
            overlay,panel=new('Overlay'),new('CanvasPanel')
            panel.size=old.size
            local third=show(1)
            assert(third~=second and #old.children==0 and imports==5)
            picker.close();picker.close()
            assert(not picker.show(overlay,panel,1,0) and #panel.children==0 and imports==5)
        """)

    def test_reparented_tree_is_left_with_its_new_owner(self):
        self.run_lua("""
            local first=show()
            first:RemoveFromParent()
            local other=new('CanvasPanel')
            other:AddChildToCanvas(first)
            assert(show()~=first)
            picker.close()
            assert(#panel.children==0 and other.children[1]==first and first.parent==other)
        """)

    def test_missing_texture_does_not_attach_a_partial_tree_and_retry_recovers(self):
        self.run_lua("""
            missing='tank'
            local ok,reason=pcall(picker.show,overlay,panel,nil,0)
            assert(not ok and reason:find('missing station texture tank',1,true))
            assert(#panel.children==0)
            picker.hide()
            missing=nil
            show()
            assert(imports==6 and images.tank and images.shrike)
        """)
