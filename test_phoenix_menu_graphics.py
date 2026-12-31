"""Run the retail menu's Lua against fake console variables and local actors."""
from pathlib import Path
import re
import unittest

from lupa.lua54 import LuaRuntime


LUA = Path(__file__).parent / 'lua'
MENU = (LUA / 'phoenix_retail_menu.lua').read_text(encoding='utf-8')


class MenuGraphicsTests(unittest.TestCase):
    def test_borderless_refreshes_input_on_the_first_usable_frame(self):
        LuaRuntime().execute("""
            local activePage, now = "settings", 1000
            local os = {time=function() return now end}
            local viewportWidth, viewportHeight, viewportScale, inputPending
            local pc, layout, menu, widgets = {bShowMouseCursor=true}, {}, {}, {}
            local rotateShowcase, draws, inputs = true, 0, 0
            local function report() end
            local function valid(obj) return obj ~= nil end
            local function redraw() draws=draws+1 end
            local size = {X=1920,Y=1080}
            function layout:GetViewportSize() return size end
            function layout:GetViewportScale() return 1 end
            function menu:SetDesiredSizeInViewport() end
            function menu:SetPositionInViewport() end
            local failFocus = false
            function widgets:SetInputMode_GameAndUIEx()
                if failFocus then error("display is still switching") end
                inputs=inputs+1
            end
            local s={mode=0}
            function s:GetScreenResolution() return {X=1920,Y=1080} end
            function s:GetFullscreenMode() return self.mode end
            function s:SetFullscreenMode(mode) self.mode=mode end
            function s:SetScreenResolution() end
            function s:ApplyResolutionSettings() end
            function s:ConfirmVideoMode() end
            function s:SaveSettings() end
            local function StaticFindObject() return {GetGameUserSettings=function() return s end} end
        """ + MENU[MENU.index('local function update_viewport'):MENU.index('local function open_menu')]
            + MENU[MENU.index('local displayTrial'):MENU.index('local nextGraphicsCheck')] + """
            local function frame() update_viewport(pc); focus_menu(pc) end
            local function refreshed(expected)
                frame(); frame()
                assert(draws==expected and inputs==expected)
            end
            refreshed(1)
            apply_display(pc,'try1000a0x1920x1080a1x1920x1080','a')
            -- No resize notification at all when the dimensions match.
            refreshed(2)
            apply_display(pc,'undoa')
            size={X=1,Y=1}
            frame()
            assert(draws==2 and inputs==2)
            size={X=1920,Y=1080}
            refreshed(3)
            apply_display(pc,'try1000a0x1920x1080a1x1920x1080','b')
            refreshed(4)
            now=1016
            expire_display()
            failFocus=true
            frame()
            assert(draws==5 and inputs==4)
            failFocus=false
            refreshed(5)
            apply_display(pc,'try1016a0x1920x1080a1x1920x1080','c')
            refreshed(6)
            apply_display(pc,'keepc')
            refreshed(6)
        """)

    def test_panel_page_retry_during_travel_keeps_latest_selection(self):
        LuaRuntime().execute("""
            local STARTER_PANELS, activePage = "surface", "play"
            local io, os, menu = {}, {}, {LineupLabels={}}
            local locked, page, data, renames, styles = true, "play\\n", nil, 0, 0
            local function style_navigation() styles=styles+1 end
            function menu.LineupLabels:SetVisibility() end
            local function report() end
            local function valid() return false end  -- no controller or widgets during travel
            local function StaticFindObject() end
            function io.open(path, mode)
                assert(path=="surface/panel-page.txt.tmp" and mode=="wb")
                return {write=function(f, name, newline) data=name..newline; return f end,
                        close=function() return true end}
            end
            function os.remove() if not locked then page=nil end end
            function os.rename()
                renames=renames+1
                if locked then return nil, "sharing violation" end
                page=data
                return true
            end
        """ + MENU[MENU.index('local pendingPage'):MENU.index('local function load_menu_class')]
            + MENU[MENU.index('local function tick()'):MENU.index('local function schedule()')]
            .replace('@@HOME_SCENE@@', 'nil') + """
            select_page("match")
            assert(activePage=="match" and page=="play\\n")
            tick()
            locked=false; tick(); tick()
            assert(page=="match\\n" and renames==3 and styles==0)
            locked=true; select_page("play"); tick()
            assert(page=="match\\n" and activePage=="play" and styles==1)
            -- A new click supersedes the unsent page, even if the old file is still open.
            select_page("armor")
            locked=false; tick(); tick()
            assert(page=="armor\\n" and activePage=="armor" and styles==2 and renames==7)
            -- Toggling the current page returns home exactly once.
            locked=true; select_page("armor"); locked=false; tick()
            assert(page=="home\\n" and activePage=="home" and styles==3)
        """)

    def test_focus_recovery_ignores_background_and_rebinds_without_a_resize(self):
        showcase = (LUA / 'phoenix_retail_showcase.lua').read_text(encoding='utf-8')
        # Exercise the actual drag closure. Losing focus while dragging must release the old mouse sample.
        LuaRuntime().execute("""
            local STARTER_PANELS, stamp, reads = "surface", nil, 0
            local io = {}
            function io.open(path, mode)
                assert(path=="surface/menu-focus.txt" and mode=="rb")
                reads=reads+1
                if stamp then return {read=function() return stamp end, close=function() end} end
            end
            local function valid(x) return x ~= nil end
            local function report() end
            local viewportWidth, viewportHeight, viewportScale, inputPending
            local draws, inputs, binds, camera = 0, 0, 0, {}
            local function redraw() draws=draws+1 end
            local layout, menu, widgets = {}, {attached=true}, {}
            local function player(id)
                return {bShowMouseCursor=true, GetAddress=function() return id end,
                    IsInputKeyDown=function() return true end,
                    SetViewTargetWithBlend=function(self, view) self.view=view end}
            end
            local pc, width = player(1), 1920
            local controller, mouseButton, x = pc, {}, 0
            local held, drag, lastX = false, nil, nil
            local suit={name='Light',yaw=0,actors={}}
            local function pick_suit() return suit end
            function layout:GetMousePositionOnViewport(c) assert(c==pc); return {X=x} end
            function layout:GetViewportSize() return {X=width,Y=1080} end
            function layout:GetViewportScale() return 1 end
            function menu:SetDesiredSizeInViewport() end
            function menu:SetPositionInViewport() end
            function menu:SetOwningPlayer(c) self.owner=c end
            function menu:IsInViewport() return self.attached end
            function menu:AddToViewport(z) assert(z==100); self.attached=true; binds=binds+1 end
            function widgets:SetInputMode_GameAndUIEx(c) assert(c==pc); inputs=inputs+1 end
        """ + showcase[showcase.index('local function rotate_suit'):showcase.index('return update_suits, rotate_suit')]
            + 'local rotateShowcase = rotate_suit\n'
            + MENU[MENU.index('local function update_viewport'):MENU.index('local function open_menu')] + """
            local activePage, checks = 'armor', 0
            local function ensure_menu_display() checks=checks+1 end
            local function check_graphics() end
            local function frame()
                local before=checks
        """ + MENU[MENU.index('if update_menu_input(pc) then'):MENU.index('if updateShowcase and os.time()')] + """
                return checks>before
            end
            frame(); x=8; frame()
            assert(inputs==1 and draws==1 and reads==2 and suit.yaw==-3)
            stamp="inactive"; pc.bShowMouseCursor=false; x=720
            assert(not frame() and not held and not viewportWidth)
            stamp=nil
            assert(not frame() and not pc.bShowMouseCursor and inputs==1)
            stamp="active:12"; frame(); frame()
            assert(inputs==2 and draws==2 and pc.bShowMouseCursor and suit.yaw==-3)
            -- The game thread missed the entire inactive interval while minimized.
            x=812; stamp="active:13"; frame(); frame()
            assert(inputs==3 and draws==3 and suit.yaw==-3)
            frame(); frame()
            assert(inputs==3 and draws==3)
            -- Same world and size, replaced controller and a detached widget.
            pc=player(2); menu.attached=false; width=1
            frame()
            assert(inputs==3 and binds==0 and menu.owner==pc and pc.view==camera and controller==pc)
            width=1920; frame(); frame()
            assert(binds==1 and inputs==4 and draws==4)
            menu.attached=false; frame(); frame()
            assert(binds==2 and inputs==5 and draws==5)
            width=0; frame()
            assert(not held and not viewportWidth)
            width=1920; x=1050; frame()
            assert(inputs==6 and suit.yaw==-3)
        """)

    def test_display_preview_times_out_without_starter_and_only_keeps_current_token(self):
        LuaRuntime().execute("""
            local activePage, now = "settings", 1000
            local os = {time=function() return now end}
            local function valid(obj) return obj ~= nil end
            local s={mode=0,size={X=1920,Y=1080},saves=0,confirmed=0}
            function s:GetScreenResolution() return self.size end
            function s:GetFullscreenMode() return self.mode end
            function s:SetScreenResolution(value) self.size=value end
            function s:SetFullscreenMode(value) self.mode=value end
            function s:ApplyResolutionSettings(overrides)
                assert(overrides==false)
                if self.size.X==1440 then self.mode=0 end
            end
            function s:ConfirmVideoMode() self.confirmed=self.mode end
            function s:SaveSettings()
                if self.fail then self.fail=false;error("save failed") end
                self.saves=self.saves+1
            end
            local function StaticFindObject() return {GetGameUserSettings=function() return s end} end
        """ + MENU[MENU.index('local displayTrial'):MENU.index('local nextGraphicsCheck')] + """
            local function display(payload,id) return apply_display({},payload,id or 'a') end
            local initial='0x1920x1080'
            local target='2x1280x720'
            local function preview(id)
                assert(display('try'..now..'a'..initial..'a'..target,id)=='preview'..target)
            end
            assert(display('read')==initial)
            for _,bad in ipairs({'try990a0x1920x1080a2x1280x720','try1000a1x1920x1080a2x1280x720',
                'try1000a0x1920x1080a3x1280x720','try1000a0x1920x1080a2x800x600',
                'try1000a0x1920x1080a2x1440x900','try1000a0x1920x1080a2x16384x16384'}) do
                assert(not pcall(display,bad) and display_value(s)==initial)
            end
            preview('a')
            assert(s.saves==0 and s.confirmed==0)
            now=1015
            expire_display()
            assert(display_value(s)==initial and not pcall(display,'keepa'))
            preview('b')
            assert(not pcall(display,'keepa') and display('undob')==initial)
            preview('c')
            activePage='home'
            expire_display()
            assert(display_value(s)==initial and s.saves==0)
            activePage='settings'
            preview('d')
            s.fail=true
            assert(not pcall(display,'keepd') and display_value(s)==initial and s.confirmed==0)
            preview('e')
            assert(display('keepe')==target and s.confirmed==2 and s.saves==2)
            now=1200
            expire_display()
            assert(display('read')==target)
        """)

    def test_exclusive_matches_keep_a_borderless_menu_without_saving_over_the_player(self):
        LuaRuntime().execute("""
            local activePage, now = "settings", 1000
            local os = {time=function() return now end}
            local function valid(obj) return obj ~= nil end
            local function string_value(value) return value end
            local function report() end
            local STARTER_PANELS, system, pc, commands = true, {}, {}, {}
            local s={mode=0,size={X=1280,Y=720},saves=0,confirmed=0,desktop={X=2560,Y=1440}}
            function system:ExecuteConsoleCommand(world,command,controller)
                assert(world==pc and controller==pc)
                commands[#commands+1]=command
                self.value=command:match('^r.SetRes (.+)$')
            end
            function system:GetConsoleVariableStringValue(key)
                assert(key=='r.SetRes')
                return self.value
            end
            function s:GetScreenResolution() return self.size end
            function s:GetFullscreenMode() return self.mode end
            function s:GetDesktopResolution() return self.desktop end
            function s:SetScreenResolution(value) self.size=value end
            function s:SetFullscreenMode(value) self.mode=value end
            function s:ApplyResolutionSettings(overrides)
                assert(overrides==false)
                commands[#commands+1]=string.format("%dx%dx%d",self.mode,self.size.X,self.size.Y)
                system.value=nil
            end
            function s:ConfirmVideoMode() self.confirmed=self.confirmed+1 end
            function s:SaveSettings() self.saves=self.saves+1 end
            local function StaticFindObject() return {GetGameUserSettings=function() return s end} end
        """ + MENU[MENU.index('local displayTrial'):MENU.index('local nextGraphicsCheck')] + """
            local function display(payload,id) return apply_display(pc,payload,id or 'a') end
            local function preview(before,target,id)
                assert(display('try'..now..'a'..before..'a'..target,id)=='preview'..target)
            end
            local saved, menuSize = '0x1280x720', 'r.SetRes 2560x1440wf'
            ensure_menu_display(pc)
            assert(#commands==1 and commands[1]==menuSize)
            now=now+5
            ensure_menu_display(pc)
            assert(#commands==1 and display('read')==saved and s.confirmed==0 and s.saves==0)
            -- Switching to windowed or borderless cancels the temporary override.
            preview(saved,'2x1600x900','a')
            assert(commands[2]=='2x1600x900')
            assert(display('undoa')==saved and commands[3]==menuSize)
            preview(saved,'1x2560x1440','b')
            assert(display('keepb')=='1x2560x1440')
            match_display()
            assert(#commands==4 and commands[4]=='1x2560x1440')
            -- A fullscreen preview must keep the confirmation buttons visible.
            preview('1x2560x1440',saved,'c')
            assert(commands[5]==menuSize and s.saves==1)
            now=now+16
            expire_display(pc)
            assert(commands[6]=='1x2560x1440' and s.saves==1)
            preview('1x2560x1440',saved,'d')
            assert(display('keepd')==saved and commands[7]==menuSize)
            assert(s.saves==2 and s.confirmed==2)
            match_display()
            match_display()
            assert(#commands==8 and commands[8]==saved)
            -- An immediate return from a match must show the menu again.
            ensure_menu_display(pc)
            assert(commands[9]==menuSize and s.saves==2 and s.confirmed==2)
            -- A settings reload can reapply exclusive mode without changing dimensions.
            system.value='1280x720f'
            now=now+5
            ensure_menu_display(pc)
            assert(commands[10]==menuSize and display_value(s)==saved)
            match_display()
            STARTER_PANELS=nil
            now=now+5
            ensure_menu_display(pc)
            assert(#commands==11 and commands[11]==saved)
            -- No desktop metrics during the transition. Still request a borderless viewport.
            STARTER_PANELS,s.desktop=true,nil
            now=now+5
            ensure_menu_display(pc)
            assert(commands[12]=='r.SetRes 1280x720wf' and s.saves==2)
        """)

    def test_profile_categories_use_native_types_and_reject_stale_or_unavailable_edits(self):
        LuaRuntime().execute("""
            local function valid(obj) return obj ~= nil end
            local function FName(name) return name end
            local data = {FPSStats='true', CrosshairColor='1', ShowSkiModeOnHUD='false',
                          FieldOfView='105.0', ADSMode='0'}
            local input={MouseLookSensitivity='45.5'}
            local settings={SavedSettingsConfig={}, Gamma=2.2, FOV=90, InvertYAxis=false}
            function settings.SavedSettingsConfig:ForEach(cb)
                for k,v in pairs(data) do cb(k,v) end
            end
            function settings:SaveSettings() end
            local function StaticFindObject() return {GetGameUserSettings=function() return settings end} end
            local hud={GetAddress=function() return 44 end}
            local pc={MyHUD=hud,PlayerInput={SavedSettingsConfig={}}}
            function pc.PlayerInput.SavedSettingsConfig:ForEach(cb)
                for k,v in pairs(input) do cb(k,v) end
            end
            local factory={writes=0}
            function factory:GetClass()
                return {GetFullName=function() return "Class /Script/RallyHereStart.RHSettingsDataFactory" end}
            end
            function factory:GetOuter() return hud end
            for _,kind in ipairs({"Bool","Int","Float"}) do
                factory["ApplySettingAs"..kind]=function(self,key,v)
                    if kind=="Bool" then assert(type(v)=="boolean")
                    elseif kind=="Int" then assert(math.type(v)=="integer")
                    else assert(type(v)=="number") end
                    self.pending=v
                end
                factory["SaveSettingAs"..kind]=function(self,key)
                    self.writes=self.writes+1
                    if key=="MouseLookSensitivity" then input[key]=tostring(self.pending); return end
                    if key=="CrosshairColor" and self.pending==4 then return end
                    data[key]=tostring(self.pending)
                end
            end
            local function FindAllOf() return {factory} end
        """ + MENU[MENU.index('local function profile_context'):MENU.index('local nextGraphicsCheck')] + """
            local function read(section) return apply_profile(pc,"read",section) end
            local function edit(value,i,part) return value:sub(1,i*3-3)..part..value:sub(i*3+1) end
            data.SpinfusorForwardInheritance='0.5'
            data.ChaingunForwardInheritance='1.0'
            data.ChaingunLateralInheritance='0.25'
            local axes=read('inheritance')
            assert(axes=='050000xxxxxx100025'..string.rep('x',18),axes)
            local target=edit(edit(axes,2,'030'),5,'075')
            assert(not pcall(apply_profile,pc,axes..edit(axes,1,'101'),'inheritance'))
            assert(not pcall(apply_profile,pc,axes..edit(axes,3,'000'),'inheritance'))
            assert(apply_profile(pc,axes..target,'inheritance')==target)
            assert(tonumber(data.SpinfusorLateralInheritance)==0.30)
            assert(tonumber(data.ChaingunForwardInheritance)==0.75)
            assert(not data.BoltLauncherForwardInheritance)
            assert(not pcall(apply_profile,pc,axes..target,'inheritance'))
            factory.writes=0
            local hud=read('hud')
            assert(hud:sub(-6)=='xxxxxx')
            settings.ShowAccuracyInfo=false
            settings.ReticleShadowOpacity=50
            hud=read('hud')
            assert(hud:sub(-6)=='000050')
            assert(not pcall(apply_profile,pc,hud..edit(hud,16,'101'),'hud'))
            local changed=edit(edit(hud,15,'001'),16,'000')
            assert(apply_profile(pc,hud..changed,'hud')==changed)
            assert(settings.ShowAccuracyInfo and settings.ReticleShadowOpacity==0)
            assert(apply_profile(pc,changed..hud,'hud')==hud)
            data.ReticleShadowOpacity='90'
            assert(read('hud'):sub(-3)=='xxx')
            data.ReticleShadowOpacity=nil
            assert(#hud==48 and hud:sub(4,6)=='000' and hud:sub(10,12)=='001' and hud:sub(31,33)=='001')
            assert(not pcall(apply_profile,pc,hud..edit(hud,1,'001'),'hud'))
            assert(not pcall(apply_profile,pc,hud..edit(hud,4,'007'),'hud'))
            assert(factory.writes==0)
            local bad=edit(edit(edit(hud,2,'001'),4,'004'),16,'100')
            assert(not pcall(apply_profile,pc,hud..bad,'hud'))
            assert(read('hud')==hud)
            local good=edit(edit(hud,11,'000'),4,'006')
            assert(apply_profile(pc,hud..good,'hud')==good and data.FPSStats=="false" and data.CrosshairColor=="6")
            assert(not pcall(apply_profile,pc,hud..hud,'hud'))
            local camera=read('camera')
            assert(camera=='105xxxxxxxxx022xxxxxx')
            settings.bDisableCameraBob=false
            camera=read('camera')
            assert(camera:sub(-3)=='001')
            local steady=edit(camera,7,'000')
            assert(apply_profile(pc,camera..steady,'camera')==steady and settings.bDisableCameraBob)
            camera=steady
            assert(not pcall(apply_profile,pc,camera..edit(camera,1,'121'),'camera'))
            local nextCamera=edit(edit(camera,1,'070'),5,'025')
            assert(apply_profile(pc,camera..nextCamera,'camera')==nextCamera and tonumber(data.Gamma)==2.5)
            local missing=read('controls')
            assert(#missing==33 and missing:sub(-9)=='xxxxxxxxx')
            assert(not pcall(apply_profile,pc,missing..edit(missing,9,'001'),'controls'))
            settings.AutoSprint=false
            settings.ManualJetpackThrust=true
            settings.bDeployablePreview=false
            local initial=read('controls')
            assert(initial:sub(-9)=='000001000')
            local changed=edit(edit(edit(initial,9,'001'),10,'000'),11,'001')
            local save=settings.SaveSettings
            settings.SaveSettings=function() error('write failed') end
            assert(not pcall(apply_profile,pc,initial..changed,'controls'))
            settings.SaveSettings=save
            assert(read('controls')==initial)
            assert(apply_profile(pc,initial..changed,'controls')==changed)
            assert(settings.AutoSprint and not settings.ManualJetpackThrust and settings.bDeployablePreview)
            assert(not pcall(apply_profile,pc,initial..changed,'controls'))
            assert(data.AutoSprint==nil and input.AutoSprint==nil)
            data.AutoSprint='false'
            assert(read('controls'):sub(-9,-7)=='xxx')
            data.AutoSprint=nil
            settings.AutoSprint=1
            assert(read('controls'):sub(-9,-7)=='xxx')
            settings.AutoSprint=true
            local controls=read('controls')
            assert(controls:sub(1,9)=='000000091')
            local nextControls=edit(edit(controls,3,'101'),2,'001')
            assert(apply_profile(pc,controls..nextControls,'controls')==nextControls)
            assert(data.ADSMode=='1' and tonumber(input.MouseLookSensitivity)==50.5)
            assert(read('hud')==good)
            assert(read('voice')=='xxxxxx')
            assert(not pcall(apply_profile,pc,'xxxxxx001001','voice'))
            settings.bValVoiceChatEnabled_SV=false
            settings.bValPushToTalkEnabled=true
            assert(read('voice')=='000001')
            assert(not pcall(apply_profile,pc,'000001001002','voice'))
            assert(read('voice')=='000001')
            assert(apply_profile(pc,'000001001000','voice')=='001000')
            assert(data.VoiceChatEnabled=='true' and data.PushToTalkEnabled=='false')
            assert(not pcall(apply_profile,pc,'000001000000','voice'))
        """)

    def test_audio_native_round_trip_ownership_and_rollback(self):
        LuaRuntime().execute("""
            local function valid(obj) return obj ~= nil end
            local function FName(name) return name end
            local levels = {MasterSoundVolume="0.37", SFXSoundVolume="0", VoiceSoundVolume="1",
                            MusicSoundVolume="0.234", FieldOfView="100", VGSSoundVolume="1.5"}
            local settings = {SavedSettingsConfig={}, background=false, saves=0}
            function settings.SavedSettingsConfig:ForEach(cb)
                for k,v in pairs(levels) do cb({get=function() return k end}, {ToString=function() return v end}) end
            end
            function settings:GetBackgroundAudio() return self.background end
            function settings:SetBackgroundAudio(enabled) self.background=enabled end
            function settings:SaveSettings() self.saves=self.saves+1 end
            local function StaticFindObject() return {GetGameUserSettings=function() return settings end} end
            local hud={GetAddress=function() return 44 end}
            local pc={MyHUD=hud}
            local factory={writes=0}
            function factory:GetClass()
                return {GetFullName=function() return "Class /Script/RallyHereStart.RHSettingsDataFactory" end}
            end
            function factory:GetOuter() return hud end
            function factory:ApplySettingAsFloat(name, value)
                self.writes=self.writes+1
                self.pending=value
            end
            function factory:SaveSettingAsFloat(name)
                if self.pending ~= .78 then levels[name]=tostring(self.pending) end
            end
            local function FindAllOf() return {factory} end
        """ + MENU[MENU.index('local function profile_context'):MENU.index('local nextGraphicsCheck')] + """
            local before="037000023xxxxxxxxxxxx1000"
            local after="045000023xxxxxxxxxxxx1001"
            assert(apply_audio(pc,"read")==before)
            assert(not pcall(apply_audio,pc,before.."101"..after:sub(4)))
            assert(not pcall(apply_audio,pc,before..after:gsub("xxx","030",1)))
            assert(factory.writes==0)
            assert(apply_audio(pc,before..after)==after and settings.background)
            assert(factory.writes==1 and settings.saves==1 and levels.MusicSoundVolume=="0.234")
            assert(not pcall(apply_audio,pc,before..before) and factory.writes==1)
            assert(not pcall(apply_audio,pc,after.."078"..before:sub(4)))
            assert(apply_audio(pc,"read")==after and settings.background)

            -- A retail profile may persist a separate background preference.
            levels.BackgroundAudioEnabled="true"
            function factory:ApplySettingAsBool(name, enabled)
                assert(name=="BackgroundAudioEnabled" and type(enabled)=="boolean")
                settings.background=enabled
                self.pendingBool=enabled
            end
            function factory:SaveSettingAsBool(name)
                assert(not self.reject, "write refused")
                levels[name]=tostring(self.pendingBool)
            end
            local muted=after:sub(1,24).."0"
            assert(apply_audio(pc,after..muted)==muted)
            assert(levels.BackgroundAudioEnabled=="false" and not settings.background)
            factory.reject=true
            assert(not pcall(apply_audio,pc,muted..after))
            assert(not settings.background and levels.BackgroundAudioEnabled=="false")
            factory.reject=false
            assert(apply_audio(pc,muted..after)==after)
            assert(levels.BackgroundAudioEnabled=="true" and settings.background)
            levels.BackgroundAudioEnabled="false"
            assert(not pcall(apply_audio,pc,after.."078"..muted:sub(4)))
            assert(settings.background and levels.BackgroundAudioEnabled=="false")
            assert(apply_audio(pc,"read")==after)
            factory.reject=true
            assert(not pcall(apply_audio,pc,after..muted))
            assert(settings.background and levels.BackgroundAudioEnabled=="false")
            factory.reject=false
            levels.BackgroundAudioEnabled="unknown"
            assert(not pcall(apply_audio,pc,after..muted))
            assert(levels.BackgroundAudioEnabled=="unknown" and settings.background)
            pc.MyHUD={GetAddress=function() return 45 end}
            assert(apply_audio(pc,"read")==string.rep("x",24).."1")
            assert(not pcall(apply_audio,pc,after..before))
        """)

    def test_menu_returns_graphics_before_both_travel_paths(self):
        lua = LuaRuntime()
        lua.compile(re.sub(r'@@[A-Z_]+@@', '"fixture"', MENU))
        for target in ('target', 'detail'):
            before = MENU[:MENU.index('gameplay:OpenLevel(pc, FName(' + target + ')')]
            self.assertIn('menu_graphics(pc, false)', before.split('menu:RemoveFromParent()')[-1])
            self.assertIn('match_display()', before.split('menu:RemoveFromParent()')[-1])
        lua.execute("""
            local system, menu, pc = {}, {}, {}
            local values = {["r.ScreenPercentage"]=72.5, ["t.MaxFPS"]=0, ["r.MaxAnisotropy"]=4}
            local function report(_) end
            function system:GetConsoleVariableFloatValue(key) return values[key] end
            function system:ExecuteConsoleCommand(world, command, player)
                assert(world == pc and player == pc)
                local key, value = command:match("^(%S+) (%S+)$")
                values[key] = tonumber(value)
            end
        """ + MENU[MENU.index('local savedGraphics'):MENU.index('local navigation =')] + """
            menu_graphics(pc, true)
            menu_graphics(pc, true)
            assert(values["r.ScreenPercentage"] == 100 and values["t.MaxFPS"] == 30)
            assert(values["r.MaxAnisotropy"] == 16)
            menu_graphics(pc, false)
            assert(values["r.ScreenPercentage"] == 72.5 and values["t.MaxFPS"] == 0)
            assert(values["r.MaxAnisotropy"] == 4 and not next(savedGraphics))
            values["r.ScreenPercentage"], values["r.MaxAnisotropy"], values["t.MaxFPS"] = 125, nil, 144
            menu_graphics(pc, true)
            assert(values["r.ScreenPercentage"] == 125 and values["t.MaxFPS"] == 30)
            assert(values["r.MaxAnisotropy"] == nil)
            menu_graphics(pc, false)
            assert(values["t.MaxFPS"] == 144 and not next(savedGraphics))
        """)

    def test_match_limit_survives_menu_override_and_travel(self):
        LuaRuntime().execute('''
            local system, pc, settings = {}, {}, {}
            local live = {['t.MaxFPS']=30,['r.ScreenPercentage']=100,['r.MaxAnisotropy']=16}
            local limit = 30
            local function report(_) end
            local function valid(w) return w == settings end
            local function StaticFindObject() return {GetGameUserSettings=function() return settings end} end
            function system:GetConsoleVariableFloatValue(key) return live[key] end
            function system:ExecuteConsoleCommand(_, command)
                local key, value = command:match("^(%S+) (%S+)$")
                live[key] = tonumber(value)
            end
            function settings:GetFrameRateLimit() return limit end
            function settings:SetFrameRateLimit(value) limit=value end
            function settings:ApplyNonResolutionSettings() live['t.MaxFPS']=limit end
            function settings:SaveSettings() end
        ''' + MENU[MENU.index('local savedGraphics'):MENU.index('local navigation =')]
            + MENU[MENU.index('local qualityGroups'):MENU.index('local nextGraphicsCheck')] + '''
            for _,group in ipairs(qualityGroups) do
                settings["Get"..group.."Quality"]=function() return 2 end
                settings["Set"..group.."Quality"]=function() end
            end
            for _,fps in ipairs({120, 0, 60}) do
                menu_graphics(pc,true)
                apply_graphics('222222xxxxxx'..string.format('%03d',fps))
                menu_graphics(pc,true)
                assert(live['t.MaxFPS']==30)
                menu_graphics(pc,false)
                assert(live['t.MaxFPS']==fps and not next(savedGraphics))
            end
        ''')

    def test_render_scale_preserves_custom_values_and_restores_match_on_travel(self):
        LuaRuntime().execute('''
            local system, pc, settings = {}, {}, {}
            local live = {['t.MaxFPS']=30,['r.ScreenPercentage']=66.666,['r.MaxAnisotropy']=16}
            local scale,limit,saves,writes=0.66666,144,0,0
            local function report(_) end
            local function valid(w) return w == settings end
            local function StaticFindObject() return {GetGameUserSettings=function() return settings end} end
            function system:GetConsoleVariableFloatValue(key) return live[key] end
            function system:ExecuteConsoleCommand(_, command)
                local key, value = command:match("^(%S+) (%S+)$")
                live[key] = tonumber(value)
            end
            function settings:GetFrameRateLimit() return limit end
            function settings:SetFrameRateLimit(value) limit=value end
            function settings:ApplyNonResolutionSettings() live['t.MaxFPS']=limit end
            function settings:SaveSettings() saves=saves+1 end
        ''' + MENU[MENU.index('local savedGraphics'):MENU.index('local navigation =')]
            + MENU[MENU.index('local qualityGroups'):MENU.index('local nextGraphicsCheck')] + '''
            for _,group in ipairs(qualityGroups) do
                settings["Get"..group.."Quality"]=function() return 2 end
                settings["Set"..group.."Quality"]=function() end
            end
            local base='222222xxxxxx'
            menu_graphics(pc,true)
            assert(apply_graphics('read4')==base..'144xxxxx')
            function settings:GetResolutionScaleNormalized() return scale end
            function settings:SetResolutionScaleNormalized(value) scale=value;writes=writes+1 end
            assert(apply_graphics('read4')==base..'14406667')
            apply_graphics(base..'12006667')
            assert(limit==120 and scale==0.66666 and writes==0)
            for _,bad in ipairs({'00001','10001','0x000','xxxxx'}) do
                assert(not pcall(apply_graphics,base..'120'..bad))
            end
            assert(writes==0 and saves==1)
            function settings:SaveSettings() error('save failed') end
            assert(not pcall(apply_graphics,base..'06007500'))
            assert(limit==120 and scale==0.66666)
            function settings:SaveSettings() saves=saves+1 end
            apply_graphics(base..'12007500')
            menu_graphics(pc,true)
            assert(scale==0.75 and live['r.ScreenPercentage']==100 and saves==2)
            menu_graphics(pc,false)
            assert(live['r.ScreenPercentage']==75 and live['t.MaxFPS']==120)
        ''')

    def test_tribes_graphics_read_apply_and_reject_invalid_requests(self):
        lua = LuaRuntime()
        lua.execute("""
            local savedGraphics = {['t.MaxFPS']=144}
            local values = {1,2,3,1,2,3}
            local saves = 0
            local settings = {}
            local function valid(w) return w ~= nil end
            local function StaticFindObject()
                return {GetGameUserSettings=function() return settings end}
            end
            function settings:ApplyNonResolutionSettings() end
            function settings:SaveSettings() saves=saves+1 end
        """ + MENU[MENU.index('local qualityGroups'):MENU.index('local nextGraphicsCheck')] + """
            for i, group in ipairs(qualityGroups) do
                settings["Get"..group.."Quality"]=function() return values[i] end
                settings["Set"..group.."Quality"]=function(_, v) values[i]=v end
            end
            assert(apply_graphics('read') == '123123' and saves == 0)
            assert(not pcall(apply_graphics,'991200'))
            assert(apply_graphics('432104') == '432104' and saves == 1)
            assert(apply_graphics('read') == '432104')
            assert(apply_graphics('read2') == '432104xxxxxx')
            assert(not pcall(apply_graphics,'432104111111'))
            local extra = {4,3,2,1,true,false}
            for i, option in ipairs(extraGraphics) do
                settings[option[1]]=function() return extra[i] end
                settings[option[2]]=function(_, value)
                    assert(type(value) == (option[3] and 'boolean' or 'number'))
                    extra[i]=value
                end
            end
            assert(apply_graphics('read2') == '432104432110')
            assert(not pcall(apply_graphics,'432104432122'))
            assert(not pcall(apply_graphics,'4321044321xx'))
            assert(apply_graphics('432104123401') == '432104123401')
            assert(not extra[5] and extra[6] and saves == 2)
            settings.SetFoliageQuality = nil
            assert(apply_graphics('read2') == '43210412x401')
            assert(not pcall(apply_graphics,'432104123401'))
            assert(apply_graphics('43210412x410') == '43210412x410')
            assert(saves == 3 and extra[3] == 3)
            assert(apply_graphics('read3') == '43210412x410xxx')
            assert(not pcall(apply_graphics,'43210412x410120'))
            local fps = 137
            function settings:GetFrameRateLimit() return fps end
            function settings:SetFrameRateLimit(value) fps=value end
            assert(apply_graphics('read3') == '43210412x410137')
            assert(not pcall(apply_graphics,'43210412x4101x0'))
            assert(not pcall(apply_graphics,'43210412x410xxx'))
            assert(apply_graphics('43210412x410120') == '43210412x410120')
            assert(fps==120 and savedGraphics['t.MaxFPS']==120)
            assert(apply_graphics('43210412x410000') == '43210412x410000')
            assert(fps==0 and savedGraphics['t.MaxFPS']==0)
            fps=59.94
            assert(apply_graphics('read3') == '43210412x410xxx')
            assert(apply_graphics('43210412x410xxx') == '43210412x410xxx' and fps==59.94)
            fps=0
            settings.SaveSettings = function() error('save failed') end
            assert(not pcall(apply_graphics,'43210412x410060'))
            assert(fps==0 and savedGraphics['t.MaxFPS']==0)
            assert(not pcall(apply_graphics,'00000000x001'))
            assert(apply_graphics('read2') == '43210412x410')
            settings.SetShadowQuality = function() error('unsupported') end
            assert(not pcall(apply_graphics,'111111'))
            assert(apply_graphics('read') == '432104' and saves == 5)
        """)

    def test_legacy_public_link_collapses_and_play_is_highlighted(self):
        LuaRuntime().execute("""
            local function valid(w) return w ~= nil end
            local function report(s) error(s) end
            local menu = {PublicPage={}, PlayPage={}}
            function menu.PublicPage:SetVisibility(v) self.visibility=v end
            function menu.PlayPage:SetBackgroundColor(c) self.color=c end
        """ + MENU[MENU.index('local navigation ='):MENU.index('local function select_page')] + """
            style_navigation('play')
            assert(menu.PublicPage.visibility == 1 and menu.PlayPage.color.R > .1)
            menu.PublicPage=nil
            style_navigation('settings')
            assert(menu.PlayPage.color.R < .1)
        """)

    def test_arena_lighting_is_local_and_optional(self):
        lua = LuaRuntime()
        lua.globals().scenes = lua.execute((LUA / 'phoenix_retail_scenes.lua').read_text(encoding='utf-8'))
        showcase = (LUA / 'phoenix_retail_showcase.lua').read_text(encoding='utf-8')
        lua.compile(showcase)
        lua.execute("""
            local function valid(actor) return actor ~= nil end
            local lights, removed, reports = {}, 0, 0
            local function spawn(_, class, location)
                assert(class == 'PointLight')
                local light = {location=location}
                lights[#lights+1] = light
                function light:SetMobility(value) assert(value == 2) end
                function light:SetCastShadows(value) assert(value == false) end
                function light:SetAttenuationRadius(value) assert(value <= 550) end
                function light:SetLightColor(value) self.tint = value end
                function light:SetIntensity(value) assert(value) self.power = value end
                return {LightComponent=light, K2_DestroyActor=function() removed=removed+1 end}
            end
        """ + showcase[showcase.index('local function light_lineup'):showcase.index('function Showcase.start')] + """
            local function report(_) reports=reports+1 end
            for path, scene in pairs(scenes) do
                if path:find("Airarena") then
                    light_lineup({}, scene.positions[2], scene.lights, report)
                    assert(#lights == 2 and reports == 0)
                    assert(lights[1].tint.R > lights[1].tint.B and lights[2].tint.B > lights[2].tint.R)
                    assert(lights[1].power > 0 and lights[2].power > 0)
                    light_lineup({}, scene.positions[2], {{forward=0,right=0,height=10}}, report)
                else
                    assert(not scene.lights)
                end
            end
            assert(removed == 1 and reports == 1)
        """)
