-- TEST-ONLY: in-game menu prototype (not shipped). Runs inside retail TribesRivals.exe via UE4SS.
-- Draws a UMG lobby list from a file the Starter helper writes, writes join requests,
-- and travels this same process to the endpoint the helper returns. No network code here.
local EVENTS=@@EVENTS@@
local EXCHANGE=@@EXCHANGE@@
local HOST_CLASSES=@@HOST_CLASSES@@
local START=os.time()
local seq=0

local function report(text)
    seq=seq+1
    local f=io.open(EVENTS,'ab')
    if f then f:write(tostring(os.time()-START),'|',tostring(text):gsub('[\r\n]',' '):sub(1,1500),'\n');f:close() end
end
local function valid(o) return o~=nil and o.IsValid~=nil and o:IsValid() end
local function read_all(path)
    local f=io.open(path,'rb');if not f then return nil end
    local data=f:read(65536);f:close();return data
end
local function write_atomic(path,text)
    local tmp=path..'.tmp'
    local f=assert(io.open(tmp,'wb'));f:write(text);f:close()
    os.remove(path);assert(os.rename(tmp,path))
end
local function split(line,sep)
    local out={};for part in (line..sep):gmatch('(.-)'..sep:gsub('%p','%%%0')) do out[#out+1]=part end;return out
end

local sys,gps,wbl
local function libs()
    sys=sys or StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
    gps=gps or StaticFindObject('/Script/Engine.Default__GameplayStatics')
    wbl=wbl or StaticFindObject('/Script/UMG.Default__WidgetBlueprintLibrary')
    return valid(sys) and valid(gps) and valid(wbl)
end

local function local_pc()
    local pcs=FindAllOf('PlayerController') or {}
    for _,pc in ipairs(pcs) do
        if valid(pc) and pc:IsLocalPlayerController() then return pc end
    end
end

-- UI state ---------------------------------------------------------------
local hold_menu_input
local leaveKey=false
local ui=nil          -- {widget=, list=, status=, buttons={}, name=}
local lastWorld=nil
local phase='boot'
local stateText=nil
local lobbies={}
local joinNonce=nil
local leaveSeen=nil
local reportedInput=false

local function cls(path) local c=StaticFindObject(path);assert(valid(c),'class_missing='..path);return c end

-- Our widgets get unique names. The host WBP's animations find their targets by name
-- (CanvasPanel_0, VerticalBox_0, ...), so default names could let a retail animation scale our menu.
local widgetSerial=0
local function new_widget(path,outer)
    widgetSerial=widgetSerial+1
    local short=path:match('%.(%w+)$') or 'Widget'
    return StaticConstructObject(cls(path),outer,FName('PhoenixMenu_'..short..'_'..widgetSerial))
end

local function text_block(tree,value,size)
    local t=new_widget('/Script/UMG.TextBlock',tree)
    t:SetText(FText(value))
    t:SetColorAndOpacity({SpecifiedColor={R=1,G=0.92,B=0.75,A=1},ColorUseRule=0})
    if size then local font=t.Font;font.Size=size;t:SetFont(font) end
    return t
end

local function add_row(vbox,widget,top)
    local slot=vbox:AddChildToVerticalBox(widget)
    if valid(slot) then slot:SetPadding({Left=0,Top=top or 4,Right=0,Bottom=4}) end
    return slot
end

local function make_button(tree,label)
    local b=new_widget('/Script/UMG.Button',tree)
    b:SetBackgroundColor({R=0.25,G=0.12,B=0.04,A=0.95})
    local t=text_block(tree,label,16)
    b:AddChild(t)
    return b,t
end

local function host_widget(pc)
    for _,path in ipairs(HOST_CLASSES) do
        local c=StaticFindObject(path)
        if not valid(c) then local ok,a=pcall(LoadAsset,path:match('^%S+%s+(.+)$') or path);if ok then c=a end end
        if not valid(c) then c=StaticFindObject(path:match('^%S+%s+(.+)$') or path) end
        if valid(c) then
            local ok,w=pcall(function() return wbl:Create(pc,c,pc) end)
            if ok and valid(w) then report('UI_HOST|'..c:GetFullName());return w end
            report('UI_HOST_FAILED|'..path..'|'..tostring(w))
        else
            report('UI_HOST_MISSING|'..path)
        end
    end
end

local function build_ui(pc)
    local widget=assert(host_widget(pc),'no_host_widget_class')
    local tree=new_widget('/Script/UMG.WidgetTree',widget)
    widget.WidgetTree=tree
    local canvas=new_widget('/Script/UMG.CanvasPanel',tree)
    tree.RootWidget=canvas
    local shade=new_widget('/Script/UMG.Border',tree)
    shade:SetBrushColor({R=0.02,G=0.02,B=0.03,A=0.72})
    local s=canvas:AddChildToCanvas(shade)
    s:SetAnchors({Minimum={X=0.06,Y=0.08},Maximum={X=0.62,Y=0.92}});s:SetOffsets({Left=0,Top=0,Right=0,Bottom=0})
    local vbox=new_widget('/Script/UMG.VerticalBox',tree)
    shade:AddChild(vbox)
    shade:SetPadding({Left=28,Top=24,Right=28,Bottom=24})
    add_row(vbox,text_block(tree,'PHOENIX RISING  (in-game menu prototype - TEST BUILD)',26),0)
    local status=text_block(tree,'Waiting for the Starter helper...',14);add_row(vbox,status)
    add_row(vbox,text_block(tree,'Player name (text input test):',14),12)
    local name=new_widget('/Script/UMG.EditableTextBox',tree)
    pcall(function() name:SetHintText(FText('(type a player name here)')) end)
    -- Name box: dark field, near-white text. The box keeps keyboard focus while the menu is up, and
    -- UE 5.3 draws focused text in the style's FocusedForegroundColor, so set every text colour, and
    -- darken the field so the text reads whichever colour wins. Each step is logged (NAMEBOX_STYLE).
    local light={SpecifiedColor={R=0.95,G=0.93,B=0.88,A=1},ColorUseRule=0}
    local steps={
        {'background',function() name.WidgetStyle.BackgroundColor={SpecifiedColor={R=0.06,G=0.06,B=0.08,A=1},ColorUseRule=0} end},
        {'foreground',function() name.WidgetStyle.ForegroundColor=light end},
        {'focused',function() name.WidgetStyle.FocusedForegroundColor=light end},
        {'textstyle',function() name.WidgetStyle.TextStyle.ColorAndOpacity=light end},
        {'setter',function() name:SetForegroundColor({R=0.95,G=0.93,B=0.88,A=1}) end},
    }
    local results={}
    for _,s in ipairs(steps) do
        local ok,why=pcall(s[2])
        results[#results+1]=s[1]..'='..(ok and 'ok' or tostring(why):gsub('[|\n]',' '):sub(1,80))
    end
    report('NAMEBOX_STYLE|'..table.concat(results,'|'))
    add_row(vbox,name)
    local refresh=make_button(tree,'Refresh lobbies');add_row(vbox,refresh,12)
    add_row(vbox,text_block(tree,'Lobbies on GameServer01 (in a match, press F8 to come back here):',18),12)
    local list=new_widget('/Script/UMG.VerticalBox',tree);add_row(vbox,list)
    local quit=make_button(tree,'Quit game');add_row(vbox,quit,18)
    pcall(function() widget:StopAllAnimations() end)
    widget:AddToViewport(100)
    pc.bShowMouseCursor=true
    local ok,why=pcall(function() wbl:SetInputMode_UIOnlyEx(pc,name,0,false) end)
    if not ok then report('INPUT_MODE_ERROR|'..tostring(why)) end
    ui={vbox=vbox,shade=shade,canvas=canvas,widget=widget,tree=tree,list=list,status=status,name=name,rows={},refresh=refresh,quit=quit,pressed={},lastName=''}
    report('MENU_UI_READY')
end

-- Retail game code puts the mouse back into game capture when the window gains focus,
-- so keep the cursor visible and the input mode UI-only for as long as the menu is up.
local inputChecks=0
hold_menu_input=function(pc)
    inputChecks=inputChecks+1
    local hidden=pc.bShowMouseCursor~=true
    if hidden then pc.bShowMouseCursor=true end
    if hidden or inputChecks%20==1 then
        local ok,why=pcall(function() wbl:SetInputMode_UIOnlyEx(pc,ui.name,0,false) end)
        if hidden then report('MENU_INPUT_RESTORED|ok='..tostring(ok)..(ok and '' or '|'..tostring(why))) end
    end
end

-- Slate.EnableGlobalInvalidation is on in this game, and our widget tree (swapped into a retail
-- WBP) is not redrawn on its own after a change: mark it for layout and paint whenever we change it.
local function redraw()
    if not ui then return end
    for _,k in ipairs({'widget','canvas','shade','vbox','list','status'}) do
        local w=ui[k]
        if valid(w) then pcall(function() w:InvalidateLayoutAndVolatility() end) end
    end
    pcall(function() ui.widget:ForceLayoutPrepass() end)
end

local function set_status(text) if ui and valid(ui.status) then ui.status:SetText(FText(text));redraw() end end

local function rebuild_list()
    if not ui then return end
    ui.list:ClearChildren();ui.rows={}
    for i,l in ipairs(lobbies) do
        local b=make_button(ui.tree,string.format('%s   |   %s   |   %s players',l.name,l.map,l.players))
        add_row(ui.list,b,2)
        ui.rows[i]={button=b,lobby=l}
    end
    if #lobbies==0 then add_row(ui.list,text_block(ui.tree,'(no lobbies)',14)) end
    redraw()
end

local function read_state()
    local data=read_all(EXCHANGE..'/menu-state.txt')
    if not data or data==stateText then return end
    stateText=data;lobbies={};local status=nil
    for line in data:gmatch('[^\n]+') do
        local p=split(line,'|')
        if p[1]=='LOBBY' then lobbies[#lobbies+1]={id=p[2],name=p[3] or '?',map=p[4] or '?',players=p[5] or '?'}
        elseif p[1]=='STATUS' then status=p[2] end
    end
    report('MENU_STATE|lobbies='..#lobbies)
    rebuild_list()
    if status then set_status(status) end
end

-- Edge-detect presses by polling (UE4SS cannot bind a Lua function to OnClicked directly).
local function clicked(key,button)
    local down=valid(button) and button:IsPressed()
    local was=ui.pressed[key];ui.pressed[key]=down
    return was and not down and button:IsHovered()
end

local function request(kind,arg)
    joinNonce=tostring(os.time())..'-'..tostring(seq)
    write_atomic(EXCHANGE..'/request.txt',kind..'|'..(arg or '')..'|'..joinNonce..'\n')
    report('REQUEST|'..kind..'|'..(arg or '')..'|'..joinNonce)
end

local function poll_ui(pc)
    if not ui then return end
    if not reportedInput then reportedInput=true;report('MOUSE_CURSOR|'..tostring(pc.bShowMouseCursor)) end
    local typed=ui.name:GetText():ToString()
    if typed~=ui.lastName then ui.lastName=typed;report('TEXT_INPUT|'..typed) end
    if clicked('refresh',ui.refresh) then request('REFRESH') end
    -- Shipping rejects the 'quit' console command; the Starter ends its owned Job instead.
    if clicked('quit',ui.quit) then report('QUIT_CLICKED');set_status('Closing...');request('QUIT') return end
    -- TEST-ONLY: lets the tester press a row from outside the game (exchange/test-click.txt holds a row id).
    local auto=read_all(EXCHANGE..'/test-click.txt')
    if auto then os.remove(EXCHANGE..'/test-click.txt');auto=auto:gsub('%s+$','');report('TEST_CLICK|'..auto) end
    for i,row in ipairs(ui.rows) do
        if (clicked('row'..i,row.button) or auto==row.lobby.id) and phase=='menu' then
            phase='joining';set_status('Joining '..row.lobby.name..' ...')
            request('JOIN',row.lobby.id)
        end
    end
end

local function poll_ready(pc)
    local data=read_all(EXCHANGE..'/join-ready.txt')
    if not data or not joinNonce then return end
    local p=split(data:gsub('%s+$',''),'|')
    if p[2]~=joinNonce then return end
    if p[1]=='READY' then
        local endpoint=p[3]
        report('TRAVEL|'..endpoint)
        pcall(function() wbl:SetInputMode_GameOnly(pc,false) end);pc.bShowMouseCursor=false
        phase='travelling'
        set_status('Connecting to '..endpoint..' ...')
        gps:OpenLevel(pc,FName(endpoint),true,'')
    elseif p[1]=='PROGRESS' then
        set_status(p[3] or '...')
    elseif p[1]=='FAILED' then
        phase='menu';set_status('Join failed: '..(p[3] or '?'));report('JOIN_FAILED|'..(p[3] or ''))
    end
end

-- F8 in a match: go back to the menu (UE4SS key bind; the callback only sets a flag for the game-thread tick).
pcall(function() RegisterKeyBind(Key.F8,function() leaveKey=true end) end)
local function poll_leave(pc)
    local data=read_all(EXCHANGE..'/leave.txt')
    if leaveKey then leaveKey=false;data='F8-'..tostring(os.time()) end
    if data and data~=leaveSeen then
        leaveSeen=data;report('LEAVE_REQUESTED');request('LEAVE')
        -- Travel the same process back to the offline menu map (also ends the server connection).
        gps:OpenLevel(pc,FName('/Game/Maps/Active/Drydock/Arena_Drydock_P'),true,'game=/Script/Engine.GameModeBase')
    end
end

local firstTick,firstPc=false,false
-- TEST-ONLY: once a second, the viewport size and UI scale, to find when the menu reaches full size.
local probeTicks,lastProbe=0,nil
local function probe(pc)
    probeTicks=probeTicks+1
    if probeTicks%20~=1 then return end
    local wll=StaticFindObject('/Script/UMG.Default__WidgetLayoutLibrary')
    local parts={}
    local ok,v=pcall(function() local s=wll:GetViewportSize(pc);return string.format('%.0fx%.0f',s.X,s.Y) end)
    parts[#parts+1]='vp='..tostring(v)
    ok,v=pcall(function() return string.format('%.3f',wll:GetViewportScale(pc)) end)
    parts[#parts+1]='scale='..tostring(v)
    ok,v=pcall(function() local s=wll:GetMousePositionOnViewport(pc);return string.format('%.0f,%.0f',s.X,s.Y) end)
    parts[#parts+1]='mouse='..tostring(v)
    ok,v=pcall(function() return string.format('%.4f',gps:GetWorldDeltaSeconds(pc)) end)
    parts[#parts+1]='dt='..tostring(v)
    if ui then
        ok,v=pcall(function() return tostring(ui.refresh:IsHovered())..'/'..tostring(ui.refresh:IsPressed()) end)
        parts[#parts+1]='refresh_hover_press='..tostring(v)
    end
    report('PROBE|'..table.concat(parts,'|'))
end
-- TEST-ONLY: every tick, report any change in the menu's laid-out size, scale or input state.
local lastSig=nil
local function probe_change(pc)
    if not ui then return end
    local wll=StaticFindObject('/Script/UMG.Default__WidgetLayoutLibrary')
    local parts={}
    local ok,v=pcall(function() local s=ui.refresh:GetDesiredSize();return string.format('%.1fx%.1f',s.X,s.Y) end)
    parts[#parts+1]='refresh_desired='..tostring(v)
    ok,v=pcall(function() local s=ui.widget:GetDesiredSize();return string.format('%.1fx%.1f',s.X,s.Y) end)
    parts[#parts+1]='menu_desired='..tostring(v)
    ok,v=pcall(function() return string.format('%.3f',wll:GetViewportScale(pc)) end)
    parts[#parts+1]='scale='..tostring(v)
    ok,v=pcall(function() local s=wll:GetViewportSize(pc);return string.format('%.0fx%.0f',s.X,s.Y) end)
    parts[#parts+1]='vp='..tostring(v)
    parts[#parts+1]='cursor='..tostring(pc.bShowMouseCursor)
    ok,v=pcall(function() return tostring(ui.widget:IsVisible())..'/'..tostring(ui.widget:IsInViewport()) end)
    parts[#parts+1]='visible_inviewport='..tostring(v)
    ok,v=pcall(function() return tostring(ui.refresh:IsHovered())..'/'..tostring(ui.refresh:IsPressed())..'/'..tostring(ui.quit:IsHovered()) end)
    parts[#parts+1]='refresh_hover_press_quithover='..tostring(v)
    for _,k in ipairs({'widget','canvas','shade','vbox'}) do
        ok,v=pcall(function() local r=ui[k].RenderTransform;return string.format('%.3f,%.3f',r.Scale.X,r.Scale.Y) end)
        parts[#parts+1]=k..'_scale='..tostring(v)
    end
    ok,v=pcall(function() return tostring(ui.widget:IsAnyAnimationPlaying()) end)
    parts[#parts+1]='host_anim='..tostring(v)
    local sig=table.concat(parts,'|')
    if sig~=lastSig then lastSig=sig;report('CHANGE|'..sig) end
end
local function tick()
    if not firstTick then firstTick=true;report('TICK_FIRST') end
    if not libs() then return end
    local pc=local_pc();if not pc then return end
    if not firstPc then firstPc=true;report('PC_FIRST|'..pc:GetFullName()) end
    local world=pc:GetWorld();if not valid(world) then return end
    -- A failed travel reloads the same map as a new world: key on the world object, not its name.
    local name=world:GetFullName()..'@'..tostring(world:GetAddress())
    local standalone=sys:IsStandalone(pc)
    if name~=lastWorld then
        lastWorld=name;ui=nil;leaveKey=false;viewportWaits=nil;viewportSettled=nil
        report('WORLD|'..name..'|standalone='..tostring(standalone)..'|pawn='..tostring(valid(pc.Pawn)))
        if standalone then phase='menu' else phase='match' end
        stateText=nil
    end
    if ui and not (valid(ui.widget) and valid(ui.name) and valid(ui.list)) then
        report('MENU_UI_STALE');ui=nil
    end
    -- TEST-ONLY probes run only after the world and stale-widget checks, and only on a live menu:
    -- before this order fix they read the Drydock menu's destroyed widgets on the first frame after
    -- a travel, and UE4SS crashed (access violation, exit 3) when DMW joined Public CTF.
    if ui and valid(ui.widget) and valid(ui.refresh) and valid(ui.quit) and valid(ui.vbox) then
        pcall(probe,pc)
        pcall(probe_change,pc)
    elseif not ui then
        pcall(probe,pc)
    end
    if standalone then
        -- Build the menu only once the viewport has its real size. Added while it is still 0x0
        -- (UI scale 0.444 on the first tick), the first draw can stay at that scale until a click.
        if not ui then
            local vpOk,vpX=pcall(function()
                local s=StaticFindObject('/Script/UMG.Default__WidgetLayoutLibrary'):GetViewportSize(pc)
                return s.X*s.Y
            end)
            if not (vpOk and type(vpX)=='number' and vpX>0) then
                viewportWaits=(viewportWaits or 0)+1
                if viewportWaits==1 then report('MENU_WAIT_VIEWPORT|'..tostring(vpX)) end
                if viewportWaits<200 then return end
                report('MENU_WAIT_VIEWPORT_GAVE_UP')
            else
                viewportSettled=(viewportSettled or 0)+1
                if viewportSettled<2 then return end
                report('MENU_VIEWPORT_READY|waits='..tostring(viewportWaits or 0))
            end
        end
        if not ui then
            local ok,why=pcall(build_ui,pc)
            if not ok then report('MENU_UI_ERROR|'..tostring(why));ui=nil;phase='broken';return end
            read_state()
        end
        -- The Starter's splash closes on MENU_DRAWN: the widget has been laid out by Slate, so it is on screen.
        ui.ticks=(ui.ticks or 0)+1
        if ui.ticks<=20 or ui.ticks%40==0 then redraw() end
        if not ui.drawn then
            ui.checks=(ui.checks or 0)+1
            local ok,size=pcall(function()
                local geo=ui.widget:GetCachedGeometry()
                local lib=StaticFindObject('/Script/UMG.Default__SlateBlueprintLibrary')
                local v=lib:GetLocalSize(geo)
                return v.X*v.Y
            end)
            if ok and type(size)=='number' and size>0 then
                ui.drawn=true;report('MENU_DRAWN|geometry|checks='..ui.checks)
            elseif ui.checks>=10 then
                ui.drawn=true;report('MENU_DRAWN|fallback|checks='..ui.checks..'|'..tostring(size))
            end
        end
        read_state()
        -- TEST-ONLY (step 3): open a map package named in exchange/test-open.txt, standalone, plain mode.
        local open=read_all(EXCHANGE..'/test-open.txt')
        if open then
            os.remove(EXCHANGE..'/test-open.txt');open=open:gsub('%s+$','')
            report('TEST_OPEN|'..open)
            gps:OpenLevel(pc,FName(open),true,'game=/Script/Engine.GameModeBase')
        end
        hold_menu_input(pc)
        poll_ui(pc)
        if phase=='joining' then poll_ready(pc) end
    else
        if pc.Pawn and valid(pc.Pawn) and phase=='match' then phase='match-pawn';report('MATCH_PAWN_READY') end
        poll_leave(pc)
    end
end

local stopped=false
local errors=0
local function schedule()
    if stopped then return end
    ExecuteInGameThreadWithDelay(50,function()
        local ok,why=pcall(tick)
        if not ok then
            errors=(errors or 0)+1;report('TICK_ERROR|'..tostring(why))
            if phase=='broken' or errors>=20 then stopped=true;report('MENU_RUNTIME_STOPPED') end
        end
        schedule()
    end)
end
report('MENU_RUNTIME_LOADED')
schedule()
