import json
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


class MatchServerLabelTests(unittest.TestCase):
    def test_label_follows_owned_native_scoreboard(self):
        source = (Path(__file__).parent / 'lua' / 'client.lua').read_text(encoding='utf-8')
        code = source[source.index('local matchServerLabel=nil'):source.index('local function refresh_ctf_score_bar')]
        self.assertIn('refresh_match_server_label(pc,world)', source[source.index('local function client_tick'):])
        server = 'Montréal "Beta" (Canada East)'
        literal = json.dumps(server, ensure_ascii=False)
        code = code.replace('local matchServerLabel=nil', f'local matchServerLabel={literal}', 1)
        lua = LuaRuntime()
        label_text = lua.execute('''
            local function valid(object) return type(object)=='table' end
            local function same_object(left,right) return valid(left) and left==right end
            local function class(name) return {GetFullName=function()return name end} end
            local canvas_class=class('Class /Script/UMG.CanvasPanel')
            local board_class=class('WidgetBlueprintGeneratedClass /Game/UI/Components/Game/UI_Game_Scoreboard.UI_Game_Scoreboard_C')
            local widgets,labels={},{}
            local pc,remote,world,old_world={},{},{},{}
            local function canvas()
                local panel={GetClass=function()return canvas_class end,GetParent=function()end}
                function panel:AddChildToCanvas(label)
                    label.parent=self
                    return {SetAnchors=function()end,SetAlignment=function()end,
                            SetAutoSize=function()end,SetPosition=function()end}
                end
                return panel
            end
            local function board(key,owner,scene,kind)
                local panel=canvas()
                return {panel=panel,GetClass=function()return kind or board_class end,
                        GetWorld=function()return scene end,GetOwningPlayer=function()return owner end,
                        GetAddress=function()return key end,
                        ScoreText_Friendly={GetClass=function()return class('Text')end,
                                            GetParent=function()return panel end}}
            end
            function FText(text) return text end
            function FindAllOf(name) assert(name=='UI_Game_Scoreboard_C');return widgets end
            function StaticFindObject(path) assert(path=='/Script/UMG.TextBlock');return {} end
            function StaticConstructObject(_,owner)
                local label={owner=owner,SetVisibility=function()end,
                             SetShadowColorAndOpacity=function()end,SetShadowOffset=function()end}
                function label:SetText(text) self.text=text end
                function label:GetParent() return self.parent end
                function label:RemoveFromParent() self.parent=nil end
                labels[#labels+1]=label
                return label
            end
        ''' + code + '''
            local mine=board(1,pc,world)
            widgets={mine,board(2,remote,world),board(3,pc,old_world),board(4,pc,world,class('Unexpected'))}
            refresh_match_server_label(pc,world)
            assert(#labels==1 and labels[1].owner==mine and labels[1].parent==mine.panel)
            refresh_match_server_label(pc,world)
            assert(#labels==1, 'the current scoreboard already has its label')

            local replacement=canvas()
            mine.ScoreText_Friendly.GetParent=function()return replacement end
            refresh_match_server_label(pc,world)
            assert(#labels==2 and labels[1].parent==nil and labels[2].parent==replacement)

            refresh_match_server_label(nil,nil)
            assert(labels[2].parent==nil, 'leaving the world clears the scoreboard label')
            return labels[2].text
        ''')
        self.assertEqual(label_text, server)
