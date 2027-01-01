-- Loads the cooked Phoenix menu in a private Windows client.
local EVENTS = @@EVENTS@@
local EXCHANGE = @@EXCHANGE@@
local MENU_MAP = @@MAP@@
local MENU_WORLD = MENU_MAP:match("/([^/]+)$")
local MENU_PACKAGE = "/Game/Community/PhoenixMenu/WBP_PhoenixMenu"
local MENU_ASSET = MENU_PACKAGE .. ".WBP_PhoenixMenu"
local MENU_CLASS = MENU_ASSET .. "_C"
local STARTER_PANELS = @@STARTER_PANELS@@
local LOGO = @@LOGO@@
local SHOWCASE = @@SHOWCASE@@
local SCENES = @@SCENES@@
local SCENE_ART = @@SCENE_ART@@
local LINEUP = @@LINEUP@@
local BOARD = @@BOARD@@
local MENU_MODE = "game=/Script/Engine.GameModeBase"

local function report(message)
    local file = io.open(EVENTS, "ab")
    if file then
        file:write(message:gsub("[\r\n]", " "):sub(1, 400), "\n")
        file:close()
    end
end

local function read(name)
    local file = io.open(EXCHANGE .. "/" .. name, "rb")
    if not file then return nil end
    local contents = file:read(65536)
    file:close()
    return contents
end

local requestNumber = 0
local function send(action, argument)
    requestNumber = requestNumber + 1
    local name = EXCHANGE .. "/request-" .. requestNumber .. ".txt"
    local file = assert(io.open(name .. ".tmp", "wb"))
    file:write(action, "|", argument or "", "\n")
    file:close()
    assert(os.rename(name .. ".tmp", name))
    report("REQUEST|" .. action)
    return tostring(requestNumber)
end

local function valid(obj)
    return obj and obj.IsValid and obj:IsValid()
end

local function string_value(value)
    if type(value) == "string" then return value end
    if value and value.ToString then return value:ToString() end
    return ""
end

local system, gameplay, widgets, layout
local menu, worldKey, networkWorld, drawn, settled
local lastState, lastReply, pendingJoin, departure
local activePage
local showcaseStarted, updateShowcase, rotateShowcase, nextShowcasePoll
local pages = {stream=true, play=true, maps=true, about=true, public=true, stats=true, armor=true, settings=true}
local lastError, drawAttempts, inputPending = nil, 0, true
local viewportWidth, viewportHeight, viewportScale
local readyToLoadAfter = 0
local retailMatch, lastRetailMatch
-- The Starter page the player left for a match (the lobby or Live matches); the menu reopens on it.
local returnPage
-- One native projectile creation hook per game process (it can't be removed); it calls only the current match's handlers.
local projectileNotifyHooked = false

-- The same process travels to a match, including spectator joins. Only change
-- settings we can read back and restore. Do not write GameUserSettings.ini.
local savedGraphics = {}
local function menu_graphics(pc, enabled)
    local settings = enabled and {["r.ScreenPercentage"]=100, ["r.MaxAnisotropy"]=16, ["t.MaxFPS"]=30}
        or savedGraphics
    for key, value in pairs(settings) do
        local ok, reason = pcall(function()
            local previous = system:GetConsoleVariableFloatValue(key)
            assert(type(previous) == "number", "unreadable setting")
            if enabled and key == "r.ScreenPercentage" then value = math.max(previous, value) end
            if previous ~= value then
                if enabled then savedGraphics[key] = savedGraphics[key] or previous end
                system:ExecuteConsoleCommand(pc, key .. " " .. tostring(value), pc)
                local actual = system:GetConsoleVariableFloatValue(key)
                assert(math.abs(actual - value) < .01, "read back " .. tostring(actual))
            end
            report("MENU_GRAPHICS|" .. key .. "=" .. tostring(value))
        end)
        -- Never keep issuing console commands on the match tick.
        if not enabled then savedGraphics[key] = nil end
        if not ok then report("MENU_GRAPHICS_SKIPPED|" .. key .. "|" .. tostring(reason)) end
    end
end

local navigation = {play="PlayPage", maps="MapsPage", about="AboutPage", public="PublicPage",
                    stats="StatsPage", armor="ArmorPage", settings="SettingsPage", exit="ExitPage"}
local faces = {}
local function decorate_navigation(pc, tree)
    faces = {}
    if not LOGO then return end
    local renderer = StaticFindObject("/Script/Engine.Default__KismetRenderingLibrary")
    local overlayClass = StaticFindObject("/Script/UMG.Overlay")
    local imageClass = StaticFindObject("/Script/UMG.Image")
    for id, name in pairs(navigation) do
        local button = id ~= "public" and menu[name]
        if valid(button) then
            local caption, previous
            local ok, message = pcall(function()
                local path = LOGO:gsub("phoenix%-emblem%.png$", "home-" .. id .. ".png")
                local texture = renderer:ImportFileAsTexture2D(pc, path)
                assert(valid(texture), "No button art")
                caption = button:GetChildAt(0)
                assert(valid(caption), "No caption")
                previous = {Left=10,Top=4,Right=10,Bottom=4}
                local box = StaticConstructObject(overlayClass, tree, FName(name .. "Glass"))
                local image = StaticConstructObject(imageClass, tree, FName(name .. "Face"))
                image:SetBrushFromTexture(texture, false)
                image:SetDesiredSizeOverride({X=1,Y=id == "play" and 64 or 42})
                local art = box:AddChildToOverlay(image)
                art:SetHorizontalAlignment(0)
                art:SetVerticalAlignment(0)
                box:SetVisibility(3) -- button owns all hit testing
                button:RemoveChild(caption)
                local text = box:AddChildToOverlay(caption)
                text:SetPadding({Left=56,Top=0,Right=18,Bottom=0})
                text:SetVerticalAlignment(2)
                text:SetHorizontalAlignment(1)
                local slot = button:AddChild(box)
                slot:SetHorizontalAlignment(0)
                slot:SetVerticalAlignment(0)
                slot:SetPadding({Left=0,Top=0,Right=0,Bottom=0})
                if id == "about" then caption:SetText(FText("About")) end
                faces[id] = {button=button, image=image}
            end)
            if not ok then
                if valid(caption) and caption:GetParent() ~= button and button:GetChildrenCount() == 0 then
                    caption:RemoveFromParent()
                    local slot = button:AddChild(caption)
                    slot:SetHorizontalAlignment(1)
                    if previous then slot:SetPadding(previous) end
                end
                report("MENU_FACE_SKIPPED|" .. id .. "|" .. tostring(message))
            end
        end
    end
end

local function refresh_navigation()
    for id, face in pairs(faces) do
        local button = face.button
        local hot = button:IsHovered() or button:HasKeyboardFocus()
        local mode = button:IsPressed() and "down" or hot and "hot"
            or face.selected and "active" or "idle"
        if face.mode ~= mode then
            local shade = mode == "down" and .56 or mode == "hot" and 1.8
                or mode == "active" and 1.25 or 1
            local accent = face.selected and id ~= "play"
            face.image:SetColorAndOpacity({R=shade*(accent and 2.6 or 1),G=shade,
                B=shade*(accent and .52 or 1),A=1})
            face.mode = mode
        end
    end
end

local function style_navigation(page)
    for id, name in pairs(navigation) do
        -- Remain compatible with older cooked widgets missing a button.
        local ok, reason = pcall(function()
            local button = menu[name]
            if not valid(button) then return end
            -- Collapse the separate link in already-cooked releases as well.
            if id == "public" then button:SetVisibility(1) return end
            local selected = id == page or (page == "home" and id == "play")
            if faces[id] then
                faces[id].selected = selected
                button:SetBackgroundColor({R=1,G=1,B=1,A=0})
                return
            end
            button:SetBackgroundColor(selected and {R=.45,G=.145,B=.026,A=.97}
                or {R=.017,G=.030,B=.049,A=.84})
        end)
        if not ok then report("MENU_STYLE_SKIPPED|" .. name .. "|" .. tostring(reason)) end
    end
end

-- A reader can briefly lock panel-page.txt on Windows. Retry only the latest
-- resolved page, never the click that toggled it, even during match travel.
local pendingPage
local function publish_panel_page()
    if not pendingPage then return end
    local path = STARTER_PANELS .. "/panel-page.txt"
    local pending = path .. ".tmp"
    local file = io.open(pending, "wb")
    if not file then return end
    local written = file:write(pendingPage, "\n")
    if not file:close() or not written then return end
    os.remove(path)
    if os.rename(pending, path) then pendingPage = nil end
end

local function select_page(page)
    if not STARTER_PANELS then return end
    if page == "public" then page = "play" end
    if page == activePage then page = "home" end
    activePage, pendingPage = page, page
    publish_panel_page()
    if page ~= "match" then style_navigation(page) end
    menu.LineupLabels:SetVisibility((page == "home" or page == "armor") and 4 or 2)
    report("MENU_PAGE|" .. page)
end

-- FIX(lobby-view-summary) #351: the Starter publishes only a short room caption, never join details.
-- Depends on: a new label for each owned menu and the same v1 snapshot consumed by the UE 5.8 preview.
local captionLabel, captionTime, captionValue
local function lobby_caption(now)
    local file = io.open(STARTER_PANELS .. "/lobby-view-v1.txt", "rb")
    if not file then return "" end
    local raw = file:read(65) or ""
    file:close()
    if #raw > 64 then return "" end
    local untilTime, text = raw:match("^(%d+)|([A-Za-z0-9 /]+)$")
    local expires = tonumber(untilTime)
    if expires and now < expires and expires <= now + 7 then
        local phase, count = text:match("^([A-Za-z]+)  /  ([1-9]%d?%d?) players?$")
        if phase == "Lobby" or phase == "Ready" or phase == "Finished" or phase == "Starting" then
            if text == phase .. "  /  " .. count .. (count == "1" and " player" or " players") then return text end
        end
    end
    return ""
end

local function refresh_caption()
    if not STARTER_PANELS then return end
    local now = os.time()
    if captionTime == now then return end
    captionTime = now
    local text = lobby_caption(now)
    if not valid(captionLabel) then
        if text == "" then return end
        local tree = menu.WidgetTree
        local class = StaticFindObject("/Script/UMG.TextBlock")
        if not valid(tree) or not valid(tree.RootWidget) or not valid(class) then return end
        local label = StaticConstructObject(class, tree)
        if not valid(label) then return end
        label:SetVisibility(4)
        label:SetShadowColorAndOpacity({R=0,G=0,B=0,A=1})
        label:SetShadowOffset({X=1,Y=1})
        label:SetText(FText(""))
        local slot = tree.RootWidget:AddChildToCanvas(label)
        local point = {X=.6,Y=.027}
        slot:SetAnchors({Minimum=point, Maximum=point})
        slot:SetAlignment({X=.5,Y=.5})
        slot:SetAutoSize(true)
        slot:SetPosition({X=0,Y=0})
        captionLabel, captionValue = label, nil
    end
    if text ~= captionValue then
        captionLabel:SetText(FText(text))
        captionValue = text
    end
end

-- FIX(capture-lobby-controls) #351
-- Depends on: the per-launch panel folder and a fresh Starter view. Only the Starter resolves a row into an action.
local streamView
-- FIX(lobby-unassigned-when-used) #1086: the team line is listed with and without Waiting.
-- Depends on: phoenix_menu_panels.py writing one of those two forms; an unlisted row hides the whole menu.
local streamLabels = {}
for label in ([[
Public|Public vote|Lobbies|Private|Servers|Working|Connecting to server|Lobby unavailable|No matches available
Next matches|Previous matches|Join by code|Create lobby|Cancel creation|Cancel start|Cancelling
Lock after start - On|Lock after start - Off|Join Phoenix|Join Diamond Sword|Start match|Join game
Your team - Phoenix|Your team - Diamond Sword|Phoenix # / Diamond Sword # / Waiting #
Phoenix # / Diamond Sword #
Copy lobby code|Code copied|New setup|Stop match|Exit lobby
Server selection unavailable|No listed servers|Finish current activity to switch|Refreshing servers
Refresh servers|Next servers|Previous servers|Public lobby unavailable|Checking public lobby|Public lobby
Match in progress|Preparing public match|Voting for next round|Loading next round|Players # / #
Join public match|Rejoin public match|Join queue|Join team A|Join team B|Leave queue|Leave public match
Queue position # / #|Joining public match|Leaving public match
]]):gmatch("[^|\n]+") do streamLabels[label] = true end
for _, phase in ipairs({"Setup","Starting","Ready","Finished","Stopped","Failed"}) do
    streamLabels[phase], streamLabels[phase .. " - Leader"] = true, true
end
for _, region in ipairs({"", " - Primary", " - US East", " - US West", " - US Central", " - Europe", " - Japan"}) do
    local label = "Server #" .. region
    streamLabels[label], streamLabels[label .. " - Connected"] = true, true
end
for _, mode in ipairs({"CTF","TDM","Arena","Other"}) do
    streamLabels["Mode - " .. mode] = true
    for _, verb in ipairs({"Join lobby", "Join match", "Rejoin", "Closed"}) do
        local label = verb .. " # - " .. mode .. " - # / #"
        streamLabels[label], streamLabels["Remote " .. label] = true, true
    end
end
for _, mode in ipairs({"", " CTF", " TDM", " Arena"}) do
    for _, votes in ipairs({" vote", " votes"}) do
        local label = "Option #" .. mode .. " / #" .. votes
        streamLabels[label], streamLabels[label .. " Selected"] = true, true
    end
end

local function read_stream(now)
    local file = io.open(STARTER_PANELS .. "/stream-v1.txt", "rb")
    if not file then return end
    local raw = file:read(769) or ""
    file:close()
    local expires, token, body = raw:match("^(%d+)|([0-9a-f]+)\n(.+\n)$")
    if not expires or #raw > 768 or #token ~= 24 or not tonumber(expires)
        or tonumber(expires) <= now or tonumber(expires) > now + 7 then return end
    local rows = {}
    for line in body:gmatch("([^\n]*)\n") do
        local kind, text = line:match("^([SAC])|([A-Za-z0-9 /%-]+)$")
        if not text or #text > 48 or text:find("%d%d%d%d") or not streamLabels[(text:gsub("%d+", "#"))]
            or (kind == "C") ~= (text == "Join by code") then return end
        rows[#rows+1] = {kind=kind, text=text}
    end
    if #rows >= 5 and #rows <= 12 then return token, rows end
end

local function stream_send(token, index, code)
    local path = STARTER_PANELS .. "/stream-action-v1.txt"
    local file = io.open(path .. ".tmp", "wb")
    if not file then return false end
    local written = file:write(token, "|", tostring(index), "|", code, "\n")
    if file:close() and written and os.rename(path .. ".tmp", path) then return true end
    os.remove(path .. ".tmp")
    return false
end

-- A Slate checkbox latches even a click shorter than one menu poll. The face behind it draws the button.
local function stream_widgets()
    local tree, view = menu.WidgetTree, {buttons={}}
    local function make(name)
        local class = StaticFindObject("/Script/UMG." .. name)
        assert(valid(class))
        local item = StaticConstructObject(class, tree)
        assert(valid(item))
        return item
    end
    view.layer = make("CanvasPanel")
    local function place(item, left, top, right, bottom)
        local slot = view.layer:AddChildToCanvas(item)
        slot:SetAnchors({Minimum={X=left,Y=top}, Maximum={X=right,Y=bottom}})
        slot:SetOffsets({Left=0,Top=0,Right=0,Bottom=0})
        slot:SetZOrder(20)
        item:SetVisibility(1)
    end
    local function button(left, top, right, bottom)
        local face, text, hit = make("Border"), make("TextBlock"), make("CheckBox")
        text:SetColorAndOpacity({SpecifiedColor={R=.96,G=.97,B=1,A=1},ColorUseRule=0})
        face:AddChild(text)
        face:SetHorizontalAlignment(2)
        face:SetVerticalAlignment(2)
        place(face, left, top, right, bottom)
        place(hit, left, top, right, bottom)
        hit:SetRenderOpacity(.001)
        return {face=face, text=text, hit=hit}
    end
    view.back = make("Border")
    view.back:SetBrushColor({R=.006,G=.014,B=.025,A=.96})
    place(view.back, .27, .068, .965, .951)
    view.switch = button(.738, .083, .946, .149)
    view.hint = button(.288, .083, .73, .149)
    for index=1,12 do
        if index <= 4 then
            local x = .288 + (index - 1) * .166
            view.buttons[index] = button(x, .165, x+.160, .233)
        else
            local y = .25 + (index-5)*.085
            view.buttons[index] = button(.288, y, .946, y+.074)
        end
    end
    local root = tree.RootWidget:AddChildToCanvas(view.layer)
    root:SetAnchors({Minimum={X=0,Y=0},Maximum={X=1,Y=1}})
    root:SetOffsets({Left=0,Top=0,Right=0,Bottom=0})
    root:SetZOrder(20)
    view.layer:SetVisibility(4)
    return view
end

local function stream_button(button, label, enabled, selected)
    if not label and not button.label then return false end
    local hit, face = button.hit, button.face
    local pushed = hit:IsChecked()
    if pushed then hit:SetIsChecked(false) end
    if not label then
        face:SetVisibility(1)
        hit:SetVisibility(1)
        button.label = nil
        return false
    end
    local changed = label ~= button.label
    if changed then
        button.label = label
        button.text:SetText(FText(label))
    end
    local hot = enabled and (hit:IsHovered() or hit:HasKeyboardFocus())
    local style = hot and "hot" or selected and "current" or enabled and "idle" or "disabled"
    if style ~= button.style then
        face:SetBrushColor(hot and {R=.72,G=.23,B=.024,A=1}
            or selected and {R=.39,G=.114,B=.014,A=1}
            or enabled and {R=.036,G=.108,B=.168,A=1} or {R=.012,G=.028,B=.046,A=1})
        button.style = style
    end
    face:SetVisibility(3)
    hit:SetVisibility(enabled and 0 or 1)
    return enabled and not changed and pushed
end

local function stream_code(view)
    if not view.code then
        local tree = menu.WidgetTree
        local class = StaticFindObject("/Script/UMG.EditableTextBox")
        assert(valid(class))
        local box = StaticConstructObject(class, tree)
        assert(valid(box))
        box:SetIsPassword(true)
        box:SetHintText(FText("Lobby code"))
        local slot = view.layer:AddChildToCanvas(box)
        slot:SetAnchors({Minimum={X=.309,Y=.746}, Maximum={X=.925,Y=.838}})
        slot:SetOffsets({Left=0,Top=0,Right=0,Bottom=0})
        slot:SetZOrder(21)
        view.code = box
    end
    view.code:SetText(FText(""))
    view.code:SetVisibility(0)
    view.code:SetKeyboardFocus()
end

local function refresh_stream(active)
    if not STARTER_PANELS or not valid(menu) then return end
    if not streamView then
        if activePage ~= "home" and activePage ~= "stream" then return end
        streamView = stream_widgets()
    end
    local view = streamView
    local open = activePage == "stream"
    if not open and activePage ~= "home" and not view.open then
        view.layer:SetVisibility(1)
        view.switch.label = nil
        return
    end
    view.layer:SetVisibility(4)
    view.open = open
    view.back:SetVisibility(open and 3 or 1)
    if stream_button(view.switch, open and "Back home" or activePage == "home" and "Stream Play", active) then
        select_page(open and "home" or "stream")
        return
    end
    local token, rows
    if open and active then token, rows = read_stream(os.time()) end
    local changed = token ~= view.token or not active
    if changed then
        view.token, view.wait, view.message, view.entering = token, nil, nil, nil
        if view.code then
            view.code:SetText(FText(""))
            view.code:SetVisibility(1)
        end
    end
    local message = not token and "Connecting to Starter" or view.wait and "Working"
        or view.message or "Stream Play"
    stream_button(view.hint, open and message, false)
    local selected
    for index, button in ipairs(view.buttons) do
        local row = rows and rows[index]
        local enabled = row and row.kind ~= "S" and not view.wait
        if stream_button(button, row and row.text, enabled, index <= 4 and row and row.kind == "S")
            and not changed then selected = index end
    end
    if not selected then return end
    local code = ""
    if rows[selected].kind == "C" then
        if not view.code or not view.entering or view.entering ~= token then
            stream_code(view)
            view.entering, view.message = token, "Enter code then Join by code"
            return
        end
        code = string_value(view.code:GetText())
        if #code ~= 6 or code:find("[^A-Za-z2-9]") then
            view.message = "Use six letters or digits 2-9"
            return
        end
    end
    if view.code then
        view.code:SetText(FText(""))
        view.code:SetVisibility(1)
        view.entering = nil
    end
    view.wait = stream_send(token, selected, code)
    if not view.wait then view.message = "Try again" end
end

-- FIX(game-drawn-board) T3BackEndServer#1391: one board module for the home menu and the results screen of a match.
-- Depends on: phoenix_retail_board.lua, and PostMatchBoard below being called only from the results phase on.
local gameBoard
if BOARD and STARTER_PANELS then
    local ok, made = pcall(function()
        return assert(loadfile(BOARD))()({valid=valid, report=report, folder=STARTER_PANELS})
    end)
    if ok then gameBoard = made else report("BOARD_UNAVAILABLE|" .. tostring(made)) end
end

-- Home, and the pause menu of a match while it is open, look for a board every fourth menu tick (a sixth to a third
-- of a second), and every tick while one is open. Without a board the file isn't there and the look is one failed open.
local boardOpen, boardWait = false, 0
local function refresh_board(tree)
    if not gameBoard then return end
    boardWait = boardWait - 1
    if not boardOpen and boardWait > 0 then return end
    boardWait = 4
    boardOpen = gameBoard.poll(tree)
end

local function load_menu_class()
    local class = StaticFindObject(MENU_CLASS)
    if valid(class) then return class end

    -- Loose community content is missing from the game's cooked asset registry.
    local helpers = StaticFindObject("/Script/AssetRegistry.Default__AssetRegistryHelpers")
    assert(valid(helpers), "Asset registry helpers unavailable")
    local registry = helpers:GetAssetRegistry()
    assert(valid(registry), "Asset registry unavailable")
    registry:ScanFilesSynchronous({MENU_PACKAGE .. ".uasset"}, false)

    local asset, registered = LoadAsset(MENU_CLASS)
    if valid(asset) then return asset end
    local blueprint, blueprintRegistered = LoadAsset(MENU_ASSET)
    class = StaticFindObject(MENU_CLASS)
    if not valid(class) and valid(blueprint) then class = blueprint.GeneratedClass end
    assert(valid(class), "Cooked widget load failed. Class registered=" .. tostring(registered)
        .. " asset registered=" .. tostring(blueprintRegistered))
    return class
end

local function redraw()
    local function invalidate(component)
        if valid(component) then component:InvalidateLayoutAndVolatility() end
    end
    pcall(invalidate, menu)
    pcall(function()
        local tree = menu.WidgetTree
        if valid(tree) then invalidate(tree.RootWidget) end
        invalidate(menu.MenuStatus)
        invalidate(menu.LobbyRows)
    end)
    pcall(function() menu:ForceLayoutPrepass() end)
end

local function update_viewport(pc, detached)
    local size = layout:GetViewportSize(pc)
    local scale = layout:GetViewportScale(pc)
    if size.X <= 1 or size.Y <= 1 or scale <= 0 then
        -- Do not consume the input reset on a temporary swap-chain size.
        viewportWidth, viewportHeight, viewportScale = nil, nil, nil
        return
    end
    if detached then
        menu:AddToViewport(100)
    elseif size.X == viewportWidth and size.Y == viewportHeight and scale == viewportScale then
        return
    end

    menu:SetDesiredSizeInViewport({X=size.X/scale,Y=size.Y/scale})
    menu:SetPositionInViewport({X=0,Y=0}, false)
    viewportWidth, viewportHeight, viewportScale = size.X, size.Y, scale
    inputPending = true
    redraw()
    report(string.format("VIEWPORT_SIZE|%.0fx%.0f|scale=%.2f", size.X, size.Y, scale))
end

local lastInputError
local function focus_menu(pc)
    if not viewportWidth then return end
    local hidden = pc.bShowMouseCursor ~= true
    if hidden then pc.bShowMouseCursor = true end
    if hidden or inputPending then
        local ok, reason = pcall(function()
            local entry = menu.MatchId
            local target = valid(entry) and entry or menu
            if rotateShowcase then
                widgets:SetInputMode_GameAndUIEx(pc, target, 0, false, true)
            else
                widgets:SetInputMode_UIOnlyEx(pc, target, 0, false)
            end
        end)
        -- Slate can still be rebuilding on the first full-sized frame.
        inputPending = not ok
        if not ok and reason ~= lastInputError then report("MENU_INPUT_ERROR|" .. tostring(reason)) end
        lastInputError = reason
    end
end

-- FIX(menu-focus-recovery) #593: Alt+Tab can leave the same viewport dimensions and a visible cursor.
-- Depends on: PanelWindow publishing inactive or a fresh active:<generation> beside panel-page.txt.
-- A minimized game may miss the entire inactive period, so compare the generation as a string.
local focusStamp, menuController, skipFocusPoll
local function menu_focus()
    if not STARTER_PANELS then return end
    local file = io.open(STARTER_PANELS .. "/menu-focus.txt", "rb")
    if not file then return focusStamp end
    local value = file:read(48)
    file:close()
    if value == "inactive" or (value and value:match("^active:%d+$")) then return value end
    return focusStamp
end

local function update_menu_input(pc)
    local owner = pc:GetAddress()
    local replaced = menuController and menuController ~= owner
    local previous = focusStamp
    -- Poll at the normal 80 ms menu cadence even when armor input runs twice as fast.
    local needsInput = replaced or inputPending or not viewportWidth or not pc.bShowMouseCursor
    if not skipFocusPoll or (focusStamp ~= "inactive" and needsInput) then
        focusStamp = menu_focus()
        skipFocusPoll = rotateShowcase ~= nil
    else
        skipFocusPoll = false
    end
    local active = focusStamp ~= "inactive"
    if previous ~= focusStamp or (active and replaced) then
        viewportWidth, viewportHeight, viewportScale = nil, nil, nil
        inputPending = true
        if rotateShowcase then rotateShowcase(layout, 0, false, active and replaced and pc or nil) end
    end
    if not active then return false end
    if replaced and menu.SetOwningPlayer then menu:SetOwningPlayer(pc) end
    menuController = owner
    local wasSized = viewportWidth
    update_viewport(pc, not menu:IsInViewport())
    if wasSized and not viewportWidth and rotateShowcase then rotateShowcase(layout, 0, false) end
    focus_menu(pc)
    return true
end

local function open_menu(pc)
    menu = nil
    gameplay:OpenLevel(pc, FName(MENU_MAP), true, MENU_MODE)
end

local function write_match_state(match, state)
    local path = EXCHANGE .. "/match-" .. match.id .. ".txt"
    local pending = assert(io.open(path .. ".tmp", "wb"))
    pending:write(state, "\n")
    pending:close()
    os.remove(path)
    assert(os.rename(path .. ".tmp", path))
end

-- The in-game Settings tab reads the live profile. Only allowlisted graphics
-- options can be changed, never arbitrary properties or console commands.
local qualityGroups = {"ViewDistance", "Texture", "Shadow", "AntiAliasing", "VisualEffect", "PostProcessing"}
-- The first six fields are the original Starter exchange. Optional groups
-- use x for an unavailable engine binding. Never use request text as a key.
local extraGraphics = {
    {"GetGlobalIlluminationQuality","SetGlobalIlluminationQuality"},
    {"GetReflectionQuality","SetReflectionQuality"},
    {"GetFoliageQuality","SetFoliageQuality"},
    {"GetShadingQuality","SetShadingQuality"},
    {"IsVSyncEnabled","SetVSyncEnabled",true},
    {"IsDynamicResolutionEnabled","SetDynamicResolutionEnabled",true},
}
local function extra_value(settings, option)
    assert(settings[option[2]])
    local value = settings[option[1]](settings)
    if option[3] then
        assert(type(value) == "boolean")
        return value and "1" or "0"
    end
    assert(math.tointeger(value) and value >= 0 and value <= 4)
    return tostring(math.tointeger(value))
end

-- Three fixed digits keep legacy six/twelve-character exchanges unambiguous.
-- Preserve fractional, unsupported or out-of-range limits without rounding.
local function frame_limit(settings)
    assert(settings.SetFrameRateLimit)
    local fps = math.tointeger(settings:GetFrameRateLimit())
    assert(fps and fps >= 0 and fps <= 999)
    return string.format("%03d", fps)
end

-- UE 5.3 normalizes the profile scale over 0..100 percent. Keep the
-- original float for rollback and never rewrite it on unrelated edits.
local function render_scale(settings)
    assert(settings.SetResolutionScaleNormalized)
    local scale = settings:GetResolutionScaleNormalized()
    assert(type(scale) == "number" and scale >= 0 and scale <= 1)
    return string.format("%05d", math.floor(scale * 10000 + 0.5)), scale
end

local function graphics_values(settings, extended, includeLimit, includeScale)
    local result = {}
    for i, group in ipairs(qualityGroups) do
        local value = settings["Get" .. group .. "Quality"](settings)
        assert(math.tointeger(value) and value >= 0 and value <= 4, "Unknown quality level")
        result[i] = tostring(math.tointeger(value))
    end
    if extended then
        for i, option in ipairs(extraGraphics) do
            local ok, value = pcall(extra_value, settings, option)
            result[#qualityGroups+i] = ok and value or "x"
        end
    end
    if includeLimit then
        local ok, value = pcall(frame_limit, settings)
        result[#result+1] = ok and value or "xxx"
    end
    local rawScale
    if includeScale then
        local ok, value, raw = pcall(render_scale, settings)
        result[#result+1] = ok and value or "xxxxx"
        rawScale = raw
    end
    return table.concat(result), rawScale
end

local function apply_graphics(payload)
    local includeScale = payload == "read4" or #payload == 20
    local includeLimit = includeScale or payload == "read3" or #payload == 15
    local extended = includeLimit or payload == "read2" or #payload == 12
    local reading = payload == "read" or payload == "read2" or payload == "read3" or payload == "read4"
    if not reading then
        if includeLimit then
            local limit = payload:sub(13,15)
            assert(limit == "xxx" or limit:match("^%d%d%d$"), "Invalid frame limit")
        end
        assert((#payload == 6 or extended) and not payload:sub(1,6):find("[^0-4]")
            and not payload:sub(7,10):find("[^0-4x]") and not payload:sub(11,12):find("[^01x]"),
            "Invalid quality levels")
    end
    local defaults = StaticFindObject("/Script/Engine.Default__GameUserSettings")
    local settings = defaults:GetGameUserSettings()
    assert(valid(settings), "Game settings unavailable")
    local original, rawScale = graphics_values(settings, extended, includeLimit, includeScale)
    if reading or payload == original then return original end
    local changeLimit = includeLimit and payload:sub(13,15) ~= original:sub(13,15)
    local changeScale = includeScale and payload:sub(16) ~= original:sub(16)
    if changeScale then
        local scale = tonumber(payload:sub(16))
        assert(scale and (scale == 0 or (scale >= 5000 and scale <= 10000)), "Invalid render scale")
    end
    assert(original:gsub("%d","_") == payload:gsub("%d","_"), "Graphics capabilities changed")
    local function set(values)
        for i, group in ipairs(qualityGroups) do
            settings["Set" .. group .. "Quality"](settings, tonumber(values:sub(i,i)))
        end
        if extended then
            for i, option in ipairs(extraGraphics) do
                local digit = values:sub(#qualityGroups+i, #qualityGroups+i)
                if digit ~= "x" then
                    local value = tonumber(digit)
                    if option[3] then value = digit == "1" end
                    settings[option[2]](settings, value)
                end
            end
        end
        if changeLimit then settings:SetFrameRateLimit(tonumber(values:sub(13,15))) end
        if changeScale then
            settings:SetResolutionScaleNormalized(values == original and rawScale or tonumber(values:sub(16))/10000)
        end
        settings:ApplyNonResolutionSettings()
        assert(graphics_values(settings, extended, includeLimit, includeScale) == values, "Game rejected quality levels")
    end
    local ok, reason = pcall(function()
        set(payload)
        settings:SaveSettings()
    end)
    if not ok then
        pcall(set, original)
        error(reason)
    end
    -- Leaving the menu restores this override. Use the newly saved gameplay
    -- limit, even if the previous profile already matched the 30 FPS menu.
    if changeLimit then savedGraphics["t.MaxFPS"] = tonumber(payload:sub(13,15)) end
    if changeScale then savedGraphics["r.ScreenPercentage"] = tonumber(payload:sub(16))/100 end
    return payload
end

-- Read the same player-local values that client.lua restores on match entry.
-- The factory belongs to the current HUD. Never apply via a stale world.
local function profile_context(pc)
    local settings = StaticFindObject("/Script/Engine.Default__GameUserSettings"):GetGameUserSettings()
    assert(valid(settings))
    local hud, factory = pc.MyHUD
    if valid(hud) then
        for _, candidate in ipairs(FindAllOf("RHSettingsDataFactory") or {}) do
            if valid(candidate) and candidate:GetClass():GetFullName() == "Class /Script/RallyHereStart.RHSettingsDataFactory" then
                local owner = candidate:GetOuter()
                if valid(owner) and owner:GetAddress() == hud:GetAddress() then
                    assert(not factory, "Ambiguous game settings")
                    factory = candidate
                end
            end
        end
    end
    local function text(item)
        local ok, value = pcall(function() return item:get() end)
        if not ok then value = item end
        return type(value) == "string" and value or value:ToString()
    end
    local function saved(includeInput)
        local values = {}
        local function collect(k, v) values[text(k)] = text(v) end
        if factory then
            settings.SavedSettingsConfig:ForEach(collect)
            if includeInput then
                -- Mouse and stick sensitivity live in ValPlayerInput (Input.ini).
                -- Never use another local controller's input profile.
                pcall(function()
                    local input = pc.PlayerInput
                    if valid(input) then input.SavedSettingsConfig:ForEach(collect) end
                end)
            end
        end
        return values
    end
    return settings, factory, saved
end

-- Numeric fields use integer steps on the wire. Bool and Int use the
-- exact option indices from the retail SettingsInfo assets.
local profileOptions = {
    voice = {{"VoiceChatEnabled"}, {"PushToTalkEnabled"}},
    hud = {
        {"ShowMinimapOnHUD"}, {"ShowSkiModeOnHUD"}, {"ShowCrosshair"}, {"CrosshairColor","Int",6},
        {"VelocityCrosshairEnabled"}, {"ClampFlagOverlays"}, {"ShowDamageNumbers"}, {"DamageNumbersColor","Int",6},
        {"AlwaysShowFriendlyNames"}, {"GroundTargeter"}, {"FPSStats"}, {"NetStats"},
        {"VGSEnabled"}, {"UseLegacyVGS"},
        {"ShowAccuracyInfo", field="ShowAccuracyInfo"},
        {"ReticleShadowOpacity","Int",100, field="ReticleShadowOpacity"},
    },
    camera = {
        {"FieldOfView","Float",120,1,70}, {"AdaptFOVBasedOnSpeed"},
        {"CameraMovementIntensity","Float",100,100}, {"MotionBlurEnabled"},
        {"Gamma","Float",25,10,19}, {"SafeFrameScale","Float",100,100,90},
        {"CameraBob", field="bDisableCameraBob", inverted=true},
    },
    controls = {
        {"InvertY"}, {"ADSMode","Int",1},
        {"MouseLookSensitivity","Float",400,2,2}, {"MouseLookSensitivityADS","Float",400,2,2},
        {"GamepadLookSensitivityX","Float",400,2,20}, {"GamepadLookSensitivityY","Float",400,2,20},
        {"GamepadLookSensitivityADSX","Float",200,1,10}, {"GamepadLookSensitivityADSY","Float",200,1,10},
        {"AutoSprint", field="AutoSprint"}, {"ManualJetpackThrust", field="ManualJetpackThrust"},
        {"DeployablePreview", field="bDeployablePreview"},
    },
}

-- FIX(native-inheritance-menu) #550
-- Depends on: the six SavedSettingsConfig category names read by client.lua.
-- The panel exchanges whole percent steps. The game keeps fractional values.
profileOptions.inheritance = {}
for _, category in ipairs({"Spinfusor","BoltLauncher","Chaingun","Thumper","PlasmaGun","Honorfusor"}) do
    for _, axis in ipairs({"Forward","Lateral"}) do
        table.insert(profileOptions.inheritance, {category..axis.."Inheritance","Float",100,100})
    end
end

local function apply_profile(pc, payload, section)
    local options = assert(profileOptions[section])
    local settings, factory, saved = profile_context(pc)
    -- Unmodified retail options may have a reflected value but no entry
    -- in SavedSettingsConfig. Only use known, typed game profile fields.
    local properties = {
        FieldOfView="FOV", AdaptFOVBasedOnSpeed="AdaptFOVBasedOnSpeed", Gamma="Gamma",
        CameraMovementIntensity="CameraMovementIntensity", InvertY="InvertYAxis",
        FPSStats="FPSStats", NetStats="NetStats", ShowDamageNumbers="ShowDamageNumbers",
        GroundTargeter="GroundTargeter",
        VoiceChatEnabled="bValVoiceChatEnabled_SV", PushToTalkEnabled="bValPushToTalkEnabled",
    }
    local function snapshot()
        local fields = {}
        local source = saved(section == "controls")
        for i, option in ipairs(options) do
            local value = source[option[1]]
            if section == "inheritance" and i%2 == 0 then
                -- #548 skips an absent forward key and treats absent lateral as zero.
                if fields[i-1] == "xxx" then value = nil else value = value or "0" end
            end
            local property = properties[option[1]]
            -- These typed options are direct ValGameUserSettings config fields.
            -- Do not invent factory keys or edit a conflicting saved override.
            if option.field then
                local ok, live = pcall(function() return settings[option.field] end)
                local conflict = value or source[option.field]
                value = nil
                if factory and ok and not conflict then
                    if option[2] == "Int" and math.type(live) == "integer" then
                        value = tostring(live)
                    elseif not option[2] and type(live) == "boolean" then
                        value = tostring(live ~= (option.inverted == true))
                    end
                end
            elseif factory and not value and property then
                local ok, live = pcall(function() return settings[property] end)
                if ok and (type(live) == "boolean" or type(live) == "number") then value = tostring(live) end
            end
            local number
            if not option[2] then
                value = value and value:lower()
                if value == "true" or value == "1" then number = 1 end
                if value == "false" or value == "0" then number = 0 end
            elseif tonumber(value) then
                local scaled = tonumber(value)*(option[4] or 1)
                if math.abs(scaled-math.floor(scaled+.5)) < .0001 then number = math.floor(scaled+.5) end
            end
            fields[i] = number and number >= (option[5] or 0) and number <= (option[3] or 1)
                and string.format("%03d",number) or "xxx"
        end
        return table.concat(fields)
    end
    local original = snapshot()
    if payload == "read" then return original end
    assert(factory and #payload == 2*#original and payload:sub(1,#original) == original, "Reload settings")
    local target = payload:sub(#original+1)
    local changes = {}
    for i, option in ipairs(options) do
        local before, after = original:sub(i*3-2,i*3), target:sub(i*3-2,i*3)
        if before ~= after then
            assert(before ~= "xxx" and after:match("^%d%d%d$"))
            assert(tonumber(after) >= (option[5] or 0) and tonumber(after) <= (option[3] or 1))
            local kind = option[2] or "Bool"
            local function decode(value)
                if kind == "Bool" then return value == "001" end
                if kind == "Int" then return math.tointeger(value) end
                return tonumber(value)/(option[4] or 1)
            end
            local change = {old=decode(before), new=decode(after), field=option.field, inverted=option.inverted}
            if not option.field then
                change.key = FName(option[1])
                change.apply = assert(factory["ApplySettingAs"..kind])
                change.save = assert(factory["SaveSettingAs"..kind])
            end
            changes[#changes+1] = change
        end
    end
    if #changes == 0 then return original end
    local attempted = 0
    local function set(change, value)
        if change.field then
            if change.inverted then value = not value end
            settings[change.field] = value
            return
        end
        change.apply(factory, change.key, value)
        change.save(factory, change.key)
    end
    local ok, reason = pcall(function()
        for i, change in ipairs(changes) do
            attempted = i
            set(change, change.new)
        end
        assert(snapshot() == target, "Game rejected settings")
        settings:SaveSettings()
    end)
    if not ok then
        for i=attempted,1,-1 do pcall(set, changes[i], changes[i].old) end
        pcall(function() settings:SaveSettings() end)
        error(reason)
    end
    return target
end

local function apply_audio(pc, payload)
    local settings, factory, saved = profile_context(pc)
    local keys = {"MasterSoundVolume", "SFXSoundVolume", "MusicSoundVolume", "LobbyMusicSoundVolume",
                  "VGSSoundVolume", "AnnouncerSoundVolume", "AmbienceSoundVolume", "VoiceSoundVolume"}
    local function snapshot()
        local raw, fields = saved(), {}
        for i, name in ipairs(keys) do
            local level = tonumber(raw[name])
            raw[name] = level
            fields[i] = level and level >= 0 and level <= 1 and string.format("%03d", math.floor(level*100+.5)) or "xxx"
        end
        local ok, background = pcall(function() return settings:GetBackgroundAudio() end)
        fields[9] = ok and type(background) == "boolean" and (background and "1" or "0") or "x"
        return table.concat(fields), raw, background
    end
    local original, raw, background = snapshot()
    if payload == "read" then return original end
    assert(#payload == 50 and payload:sub(1,25) == original, "Reload changed audio settings")
    local wanted = payload:sub(26)
    if wanted == original then return original end
    local changes = {}
    for i, name in ipairs(keys) do
        local at = 3*i-2
        local part = wanted:sub(at,at+2)
        local before = original:sub(at,at+2)
        if part ~= before then
            assert(before ~= "xxx" and part:match("^%d%d%d$") and tonumber(part) <= 100)
            changes[#changes+1] = {name=FName(name), old=raw[name], new=tonumber(part)/100}
        end
    end
    local toggle = wanted:sub(25) ~= original:sub(25)
    if toggle then assert(original:sub(25) ~= "x" and wanted:sub(25):match("^[01]$")) end
    -- A retail profile can reapply its saved preference over the live flag.
    -- Leave profiles without an override on the original native setter.
    local preference = "BackgroundAudioEnabled"
    local function as_flag(value)
        value = value:lower()
        assert(value == "true" or value == "false" or value == "1" or value == "0")
        return value == "true" or value == "1"
    end
    local key, previous
    if toggle and raw[preference] then
        previous = as_flag(raw[preference])
        assert(factory.ApplySettingAsBool and factory.SaveSettingAsBool)
        key = FName(preference)
    end
    local function volume(change, level)
        factory:ApplySettingAsFloat(change.name, level)
        factory:SaveSettingAsFloat(change.name)
    end
    local function persist(enabled)
        factory:ApplySettingAsBool(key, enabled)
        factory:SaveSettingAsBool(key)
        assert(as_flag(saved()[preference]) == enabled, "Background preference readback failed")
    end
    local attempted, touched = 0, false
    local ok, reason = pcall(function()
        for i, change in ipairs(changes) do
            attempted = i
            volume(change, change.new)
        end
        if toggle then
            touched = true
            local enabled = wanted:sub(25) == "1"
            if key then persist(enabled) end
            settings:SetBackgroundAudio(enabled)
        end
        assert(snapshot() == wanted, "Audio readback failed")
        settings:SaveSettings()
    end)
    if not ok then
        -- The saved preference may differ from the live flag. A rejected
        -- factory write must not block restoration of the other values.
        if touched then
            if key then pcall(persist, previous) end
            pcall(function() settings:SetBackgroundAudio(background) end)
        end
        for i=attempted,1,-1 do pcall(volume, changes[i], changes[i].old) end
        pcall(function() settings:SaveSettings() end)
        error(reason)
    end
    return wanted
end

-- Keep the timeout in the game. A hidden, stalled or closed Starter cannot
-- confirm a display preview. Never let another SaveSettings persist it.
local displayTrial
local menuOverride, nextFullscreenCheck = nil, 0

-- The Starter panels are separate windows. An exclusive swap chain can
-- cover them even when the buttons and the panels both receive clicks.
-- Change the live viewport only. Keep the player's mode and match size in
-- GameUserSettings, including during a fullscreen preview.
-- FIX(starter-panels-over-fullscreen) #571, #572: while the Starter menu is open an exclusive Fullscreen
-- viewport becomes borderless at the desktop size, and the player's saved mode returns on match travel.
-- Depends on: STARTER_PANELS; GetFullscreenMode()==0 meaning exclusive; match_display() running on both
-- travel paths; r.SetRes taking a "wf" (windowed fullscreen) target.
local function borderless_menu(pc, settings)
    local ok, size = pcall(function() return settings:GetDesktopResolution() end)
    if not ok or not size or size.X <= 1 or size.Y <= 1 then size = settings:GetScreenResolution() end
    local target = string.format("%dx%dwf", size.X, size.Y)
    if menuOverride == target then
        local readOk, current = pcall(function()
            return string_value(system:GetConsoleVariableStringValue("r.SetRes"))
        end)
        if not readOk or current == "" or current == target then return end
    end
    system:ExecuteConsoleCommand(pc, "r.SetRes " .. target, pc)
    menuOverride = target
    viewportWidth, viewportHeight, viewportScale = nil, nil, nil
    report("DISPLAY_MENU_BORDERLESS|" .. target)
end

local function ensure_menu_display(pc)
    if not STARTER_PANELS or displayTrial or os.time() < nextFullscreenCheck then return end
    nextFullscreenCheck = os.time() + 2
    local settings = StaticFindObject("/Script/Engine.Default__GameUserSettings"):GetGameUserSettings()
    if valid(settings) and math.tointeger(settings:GetFullscreenMode()) == 0 then
        borderless_menu(pc, settings)
    end
end

local function match_display()
    if not menuOverride then return end
    menuOverride, nextFullscreenCheck = nil, 0
    -- A display error must not interrupt match travel or run on every match tick.
    local ok, reason = pcall(function()
        local settings = StaticFindObject("/Script/Engine.Default__GameUserSettings"):GetGameUserSettings()
        settings:ApplyResolutionSettings(false)
    end)
    if not ok then report("DISPLAY_MATCH_RESTORE_ERROR|" .. tostring(reason)) end
end

local function apply_resolution(pc, settings)
    -- Fullscreen and borderless can have identical dimensions and DPI.
    viewportWidth, viewportHeight, viewportScale = nil, nil, nil
    if STARTER_PANELS and math.tointeger(settings:GetFullscreenMode()) == 0 then
        borderless_menu(pc, settings)
    else
        settings:ApplyResolutionSettings(false)
        menuOverride = nil
    end
end

local function display_value(settings)
    local size = settings:GetScreenResolution()
    local mode = math.tointeger(settings:GetFullscreenMode())
    assert(mode and mode >= 0 and mode <= 2 and size.X > 0 and size.Y > 0)
    return string.format("%dx%dx%d", mode, size.X, size.Y)
end

local function restore_display(pc)
    if not displayTrial then return end
    local trial = displayTrial
    local settings = trial.settings
    -- A failed native setter must not block every future menu tick.
    displayTrial = nil
    local ok = pcall(function()
        settings:SetFullscreenMode(trial.mode)
        settings:SetScreenResolution({X=trial.width, Y=trial.height})
        apply_resolution(pc, settings)
        assert(display_value(settings) == trial.before)
    end)
    if not ok then
        settings:RevertVideoMode()
        apply_resolution(pc, settings)
        assert(display_value(settings) == trial.before, "Display restore failed")
    end
end

local function expire_display(pc)
    if displayTrial and (activePage ~= "settings" or os.time() >= displayTrial.deadline) then
        restore_display(pc)
    end
end

local function apply_display(pc, payload, nonce)
    local settings = StaticFindObject("/Script/Engine.Default__GameUserSettings"):GetGameUserSettings()
    assert(valid(settings))
    expire_display(pc)
    if payload == "read" then
        restore_display(pc)
        return display_value(settings)
    end
    if displayTrial then
        local trial = displayTrial
        if payload == "undo"..trial.id then
            restore_display(pc)
            return display_value(settings)
        end
        assert(payload == "keep"..trial.id, "Unknown display preview")
        local ok, why = pcall(function()
            assert(display_value(settings) == trial.target, "Display mode changed")
            settings:ConfirmVideoMode()
            settings:SaveSettings()
        end)
        if not ok then
            restore_display(pc)
            settings:ConfirmVideoMode()
            settings:SaveSettings()
            error(why)
        end
        displayTrial = nil
        return trial.target
    end
    local stamp, before, target, mode, width, height =
        payload:match("^try(%d+)a(%dx%d+x%d+)a(([012])x(%d+)x(%d+))$")
    assert(stamp and math.abs(os.time()-tonumber(stamp)) <= 5 and display_value(settings) == before,
           "Stale display preview")
    mode, width, height = tonumber(mode), tonumber(width), tonumber(height)
    assert(width >= 1024 and width <= 16384 and height >= 720 and height <= 16384
           and width*height <= 7680*4320, "Invalid screen size")
    local size = settings:GetScreenResolution()
    assert(settings.SetScreenResolution and settings.SetFullscreenMode and settings.ApplyResolutionSettings
           and settings.ConfirmVideoMode and settings.SaveSettings)
    displayTrial = {id=nonce, settings=settings, before=before, target=target, deadline=os.time()+15,
                    mode=settings:GetFullscreenMode(), width=size.X, height=size.Y}
    local ok, why = pcall(function()
        settings:SetFullscreenMode(mode)
        settings:SetScreenResolution({X=width, Y=height})
        apply_resolution(pc, settings)
        assert(display_value(settings) == target, "Display preview rejected")
    end)
    if not ok then restore_display(pc); error(why) end
    return "preview"..target
end

local nextGraphicsCheck = 0
local function check_graphics(pc)
    if activePage ~= "settings" or os.time() < nextGraphicsCheck then return end
    nextGraphicsCheck = os.time() + 1
    local message, prefix
    for _, section in ipairs({"display", "graphics", "audio", "voice", "hud", "camera", "controls", "inheritance"}) do
        message = read(section .. "-request.txt")
        if message then prefix = section; break end
    end
    if not message or not os.remove(EXCHANGE .. "/" .. prefix .. "-request.txt") then return end
    local nonce, payload = message:match("^([0-9a-f]+)|([a-z0-9]+)$")
    if not nonce or #nonce ~= 16 then return end
    local ok, result
    if prefix == "display" then
        ok, result = pcall(apply_display, pc, payload, nonce)
    elseif displayTrial then
        ok, result = false, "Confirm or revert the display preview first"
    elseif profileOptions[prefix] then
        ok, result = pcall(apply_profile, pc, payload, prefix)
    elseif prefix == "audio" then
        ok, result = pcall(apply_audio, pc, payload)
    else
        ok, result = pcall(apply_graphics, payload)
        if not payload:match("^read") then menu_graphics(pc, true) end
    end
    if not ok then report(prefix:upper() .. "_SETTINGS_ERROR|" .. tostring(result)) end
    local path = EXCHANGE .. "/" .. prefix .. "-reply.txt"
    local file = assert(io.open(path .. ".tmp", "wb"))
    file:write(nonce, "|", ok and result or "error")
    file:close()
    os.remove(path)
    assert(os.rename(path .. ".tmp", path))
end

-- FIX(match-world-stop) #833: what outlives a match's world is only the retail home's own code: its tick (schedule),
-- the key and projectile creation dispatchers and the map-load stop below, plus the engine's default objects (the input
-- settings). Every timer, hook, frame call, key handler and projectile creation handler a match runtime registers belongs to
-- the world it runs in. The gate closes when the engine starts loading the next map, before the old world is torn
-- down, so no match code touches that world's objects afterwards: not even an "is it valid" check, which reads the
-- object's own memory. A dropped callback is logged once by the part that registered it; the last one that ran is
-- named in the stop line, so a crash after it points at code that still ran.
-- The shipped UE4SS runtime has its map-load hook switched off (HookLoadMap = 0), so the stop that works is the
-- gate's own world check: once a match is in its world, every callback first reads the current world from the game
-- viewport, which outlives every map, and stops the match when it is not the match's world any more.
-- Depends on: the game viewport's World property following the engine's current world; match runtimes reaching the
-- callback APIs only through env. The map-load hook and the menu tick's world change check are extra, earlier or
-- later stops.
local function callback_part(callback)
    local info = debug and debug.getinfo and debug.getinfo(callback, "S")
    if not info then return "?" end
    local source = tostring(info.short_src or info.source or "?"):gsub("\\", "/"):match("([^/]*)$") or "?"
    source = source:gsub("^match%-%x+%.lua$", "client.lua")
    return source .. ":" .. tostring(info.linedefined or "?")
end

-- FIX(match-callback-trail) T3BackEndServer#1537, #1538: the part of the match runtime that started last is kept in
-- one small file, so a game that ends without a word in any log still names it. One fixed-size record is written over
-- the last one, only when another part starts than the one before (a part that runs again writes nothing), straight
-- to the system without a buffer, so it is on disk when the process dies. Ending a match writes "home".
-- Depends on: owned() passing each wrapper's record, made once when the callback is registered; the Starter keeping
-- this run folder and the match's events when the game exits with an error (phoenix_retail_start.keep_match_events).
local TRAIL_BYTES = 128
local trail, trailFailed, trailLast
local function trail_record(text)
    text = tostring(text):gsub("[%c|]", " "):sub(1, TRAIL_BYTES - 1)
    return text .. string.rep(" ", TRAIL_BYTES - 1 - #text) .. "\n"
end
local function store_trail(record)
    if not trail then
        trail = io.open(EXCHANGE .. "/last-callback.txt", "wb")
        if not trail then return false end
        trail:setvbuf("no")
    end
    return trail:seek("set", 0) and trail:write(record)
end
local function write_trail(record)
    if record == trailLast or trailFailed then return end
    -- Diagnostics must never prevent a callback, input release or hook removal.
    local ok, written = pcall(store_trail, record)
    if ok and written then trailLast = record else trailFailed = true end
end
local TRAIL_HOME = trail_record("home")

-- FIX(match-callback-trail-outer) #1130: the record names the outermost recorded part that is running, not the last one
-- that started. A part that starts inside another one, such as a trace hook that fires during a call the vehicle timer
-- makes, writes nothing: the record keeps the outer part, nothing has to be put back afterwards, and driving writes no
-- more than before. A part that raises still ends its turn, so the next outermost part writes again.
-- Depends on: every nesting part being a game-thread one started through run_part (owned() for hooks, game-thread
-- timers, frame chains and watched keys; the menu's pause and hint steps). New-object callbacks never count as
-- running, so a callback UE4SS ran on another thread could not keep a game-thread part from writing.
local partDepth = 0
local function end_part(ok, ...)
    partDepth = partDepth - 1
    if not ok then error((...), 0) end
    return ...
end
local function run_part(record, callback, ...)
    if partDepth > 0 then return callback(...) end
    write_trail(record)
    partDepth = partDepth + 1
    return end_part(pcall(callback, ...))
end
local NESTING_KINDS = {hook=true, timer=true, frame=true, game_thread=true, key=true}
-- The menu's own 80 ms timer is a part too ("menu tick"), so a crash in its reads names it. Inside it, its pause and
-- hint steps name themselves when they have work; a match part started inside the menu still writes nothing.
local TRAIL_MENU = trail_record("menu tick")
local TRAIL_PAUSE = trail_record("menu pause_roster")
local TRAIL_HINT = trail_record("menu mode_hint")
local menuPart = false
local function menu_step(record)
    if partDepth == 0 or menuPart then write_trail(record) end
end

local function report_dropped(match)
    local parts = {}
    for part, count in pairs(match.dropped or {}) do parts[#parts+1] = part .. "=" .. count end
    if #parts == 0 then return end
    table.sort(parts)
    report("RETAIL_MATCH_CALLBACKS_DROPPED|" .. table.concat(parts, ";"))
end

-- Count a callback the gate dropped, by the part that registered it; the first drop of each part is logged.
local function note_dropped(match, part)
    match.dropped = match.dropped or {}
    local count = (match.dropped[part] or 0) + 1
    match.dropped[part] = count
    if count == 1 then
        report("RETAIL_MATCH_CALLBACK_DROPPED|part=" .. part .. "|reason="
               .. tostring(match.worldGone or (match.returning and "returning") or "finished"))
    end
end

-- FIX(match-world-stop) #833: the current world, read from the game viewport. The viewport is made once per game
-- process and its World follows the engine's current world through every map load (null while one is between
-- worlds), so this never reads a freed world. 0 means no world; nil means it cannot be read. The world itself is
-- returned too, so its name can be read: it is the current, live world.
-- Depends on: UGameViewportClient's reflected World property.
local viewportClient
local function current_world_address()
    if not valid(viewportClient) then
        viewportClient = FindFirstOf and FindFirstOf("GameViewportClient")
        if not valid(viewportClient) then return nil end
    end
    local world = viewportClient.World
    if not valid(world) then return 0 end
    return world:GetAddress(), world
end

-- Who a world is beyond its address, which a later world can reuse once the engine frees this one: its full name and
-- its net driver's. A client match world has its own net driver, named with a number no other object in this game
-- process gets, so the same map loaded again at the same address is still another world. The engine also shuts that
-- driver down first when it tears the world down, before the world's actors go.
-- Depends on: UWorld's reflected NetDriver property, cleared by the engine's net driver shutdown.
local function world_identity(world)
    local driver = world.NetDriver
    return world:GetFullName() .. "|" .. (valid(driver) and driver:GetFullName() or "none")
end

-- FIX(menu-rotation-player) #1155: both local controllers can be visible during travel, in either order.
-- Depends on: the viewport following the active level and world_identity distinguishing reused addresses.
local function departed(world, address, identity)
    if not address or world:GetAddress() ~= address then return false end
    if valid(world.NetDriver) then return world_identity(world) == identity end
    -- The old driver can already be gone. The menu can reuse its address with a different level name.
    local level = world:GetFullName() .. "|"
    return identity:sub(1, #level) == level
end

local function player_world(pc, address, current, requireLocal)
    if not valid(pc) or (requireLocal and not pc:IsLocalPlayerController()) then return end
    local world = pc:GetWorld()
    if not valid(world) then return end
    if address == nil then
        -- Losing the viewport during travel is not evidence that the outgoing controller is usable again.
        local match = retailMatch
        if match and (match.worldGone and departed(world, match.worldAddress, match.worldName)
                      or departed(world, match.previousAddress, match.previousName)) then return end
        if not requireLocal then
            if valid(world.NetDriver) then return world, world_identity(world), world:GetAddress() end
            return
        end
        return world
    end
    if address == 0 or world:GetAddress() ~= address then return end
    local identity = world_identity(current)
    if rawequal(world, current) or world_identity(world) == identity then return world, identity end
end

-- A missing viewport still permits the original untracked match. During rotation, false means the
-- viewport is available but its next network world or the local player is not ready yet.
local function match_world(pc, rotating)
    local address, current = current_world_address()
    if address then
        if rotating and (address == 0 or not valid(current.NetDriver)) then return false end
        local ok, world, name = pcall(player_world, pc, address, current)
        if ok and world then return address, name end
        if rotating then return false end
    end
    if not address and rotating and retailMatch.worldAddress then
        local ok, world, name, candidate = pcall(player_world, pc, nil)
        if not ok or not world then return false end
        -- Follow this player while the viewport is absent, then resume the ordinary check when it returns.
        report("RETAIL_MATCH_WORLD_CHECK_UNAVAILABLE")
        return candidate, name, true
    end
    report("RETAIL_MATCH_WORLD_CHECK_UNAVAILABLE")
end

-- Anything but the match's own world counts as left: no world (0), a new or half-loaded one, a world at the same
-- address with another identity (a freed world's address can be reused), the match world once its net driver is
-- shut down, and a viewport that cannot be read any more (nil), since it could be read when the match entered.
-- Movement hooks can run hundreds of times a frame, so a "still in" answer is reused within one tick of os.clock
-- (one millisecond) and read again after it. "Left" is never reused. A map load takes far longer than that between
-- the viewport letting go of the old world and the engine freeing it.
local now = os.clock
local inWorld, inWorldAt
local function world_left(match)
    if not match.worldAddress then return false end
    local at = now()
    if inWorld == match.worldAddress and inWorldAt == at then return false end
    local address, world = current_world_address()
    if match.waitingViewport then
        if address == nil then return false end
        match.waitingViewport = nil
    end
    -- A world whose identity cannot be read counts as left too, like one that cannot be found.
    local named, identity = false, nil
    if address == match.worldAddress then named, identity = pcall(world_identity, world) end
    if address ~= match.worldAddress or not named or identity ~= match.worldName then
        inWorld = nil
        return true
    end
    inWorld, inWorldAt = address, at
    return false
end

-- FIX(match-world-stop) #833: called by the gate's world check, the map-load hook or the menu tick.
-- Only flags and log lines: it must never call into the engine or raise into the map load.
-- Depends on: owned() checking match.worldGone; a match that has not reached its world yet (connected) keeps running
-- through the load that takes it there.
local function stop_match_world(reason)
    local match = retailMatch
    if not match or not match.connected or match.worldGone then return end
    local thread = "?"
    if IsInGameThread then
        local ok, inGame = pcall(IsInGameThread)
        if ok then thread = inGame and "game" or "other" end
    end
    report("RETAIL_MATCH_WORLD_STOP|before|reason=" .. reason .. "|last=" .. tostring(match.last or "none")
           .. "|thread=" .. thread)
    match.worldGone = reason
    write_trail(trail_record("match stopped " .. reason))
    report("RETAIL_MATCH_WORLD_STOP|after|reason=" .. reason)
end

-- FIX(match-watch-diagnostics) #1159: report a key chain error or a missing frame once per interruption.
-- Depends on: the connected menu continuing to poll independently of the single game-thread key chain.
local function watch_problem(match, reason)
    if retailMatch ~= match or match.returning or match.worldGone or match.watchReported then return end
    match.watchReported = true
    pcall(report, "RETAIL_MATCH_KEY_CHAIN_ERROR|reason=" .. reason)
end

local function check_watch_progress(match)
    if not match.watching or match.watchReported then return end
    -- Each scheduled frame clears the observation. Only count time while the menu itself keeps ticking.
    -- Allow a full second between its usual 40 or 80 ms polls and start over after a hitch or a clock reset.
    local at = now()
    if not match.watchSince or at < match.watchChecked or at - match.watchChecked > 1 then
        match.watchSince = at
    elseif at - match.watchSince >= 2 then
        watch_problem(match, "no_frame")
    end
    match.watchChecked = at
end

local function install_match_runtime(match)
    local env = setmetatable({}, {__index=_G})
    local hooks = {}
    -- stopped is what a dropped callback returns: true ends a LoopAsync loop and a new-object notification.
    local function owned(callback, kind, stopped)
        if not callback then return nil end
        local part = callback_part(callback) .. " " .. kind
        local record = trail_record("match " .. part)
        local nests = NESTING_KINDS[kind]
        return function(...)
            if retailMatch == match and not match.returning and not match.worldGone then
                if not world_left(match) then
                    match.last = part
                    if nests then return run_part(record, callback, ...) end
                    -- FIX(match-watch-diagnostics) #1159: an object notice keeps the running part's record.
                    -- Depends on: run_part owning the depth. An object notice only observes it.
                    if partDepth == 0 then write_trail(record) end
                    return callback(...)
                end
                stop_match_world("world_left")
            end
            note_dropped(match, part)
            return stopped
        end
    end
    env.RegisterHook = function(path, before, after)
        local pre, post
        if after then pre, post = RegisterHook(path, owned(before, "hook"), owned(after, "hook"))
        else pre, post = RegisterHook(path, owned(before, "hook")) end
        hooks[#hooks+1] = {path, pre, post}
        return pre, post
    end
    -- A service can retire its own hook before the match ends. Keep it for cleanup only if removal failed.
    env.UnregisterHook = function(path, pre, post)
        for i, hook in ipairs(hooks) do
            if hook[1] == path and hook[2] == pre and hook[3] == post then
                local result = UnregisterHook(path, pre, post)
                if result ~= false then table.remove(hooks, i) end
                return result
            end
        end
    end
    -- FIX(game-thread-only-callbacks) #1130 [MUST STAY ACTIVE]: UE4SS runs key binds on its own update thread and
    -- LoopAsync, ExecuteAsync and ExecuteWithDelay on its async thread, on the Lua state its game-thread hooks and
    -- timers use, which take no lock while they run. A key press during a game-thread call could change that call's
    -- stack and close the game. Match code gets none of them; WatchKey reads keys on the game thread instead.
    -- Depends on: match code resolving these names through env (test_match_world_stop checks it), and no shipped Lua
    -- calling them itself (test_game_thread_only_callbacks).
    for _, name in ipairs({"RegisterKeyBind", "RegisterKeyBindAsync", "LoopAsync", "ExecuteAsync", "ExecuteWithDelay"}) do
        env[name] = function() error(name .. " is not available to match code: it runs off the game thread", 2) end
    end
    -- FIX(game-thread-only-callbacks) #1130 [MUST STAY ACTIVE]: WatchKey(pc, key, callback, active) calls back on the
    -- game thread when the key goes down. One frame chain serves every watched key of the match and runs only while one
    -- is watched, so normal play reads no keys. A key already down when its watch starts is no press. A watch ends when
    -- active() stops returning true (checked each frame, before the key), when its callback returns false, and with the
    -- match, its world and its controller.
    -- Depends on: PlayerController:IsInputKeyDown; the chain closing with the match the way owned() does. The chain
    -- itself writes no record; a key's callback writes its own when it runs.
    match.watches = {}
    local keyNames
    local watch_keys
    local function guard_watch(phase, work, ...)
        local ok, why = pcall(work, ...)
        if not ok then
            watch_problem(match, phase)
            error(why, 0)
        end
    end
    local function next_watch()
        match.watching = true
        match.watchSince, match.watchReported = nil, nil
        ExecuteInGameThreadAfterFrames(1, watch_keys)
    end
    -- An active check, key read or callback can return to the menu or even start another match.
    local function watch_stopped()
        if retailMatch == match and not match.returning and not match.worldGone then return false end
        if match.watching then match.watching, match.watches = false, {} end
        return true
    end
    local function poll_keys()
        if watch_stopped() then return end
        local left = world_left(match)
        if watch_stopped() then return end
        if left then
            match.watching, match.watches = false, {}
            stop_match_world("world_left")
            return
        end
        -- The chain counts as running until the end of this pass: a callback that watches another key adds it to the
        -- new list, and no second chain starts.
        local current = match.watches
        match.watches = {}
        local live = match.watches
        for _, watch in ipairs(current) do
            -- A watch that fails is reported and ends; the others go on.
            local ok, keep = pcall(function()
                if not valid(watch.pc) or watch_stopped() then return false end
                if watch.active and (watch.active() ~= true or watch_stopped()) then return false end
                local down = watch.pc:IsInputKeyDown(watch.key) == true
                if watch_stopped() then return false end
                local pressed = down and watch.down == false
                watch.down = down
                return not (pressed and watch.callback() == false)
            end)
            if ok and keep then live[#live+1] = watch
            elseif not ok then report("RETAIL_MATCH_KEY_ERROR|detail=" .. tostring(keep):gsub("[\r\n|]", " "):sub(1, 200)) end
            if watch_stopped() then return end
        end
        if #live > 0 then next_watch() else match.watching = false end
    end
    function watch_keys()
        guard_watch("frame", poll_keys)
    end
    local function add_watch(pc, key, callback, active)
        if not keyNames then
            keyNames = {}
            for constant, name in pairs({ESCAPE="Escape", LEFT_MOUSE_BUTTON="LeftMouseButton",
                    RIGHT_MOUSE_BUTTON="RightMouseButton", MIDDLE_MOUSE_BUTTON="MiddleMouseButton", F7="F7", F8="F8"}) do
                keyNames[Key[constant]] = name
            end
        end
        local name = assert(keyNames[key], "WatchKey: no game key name for this key")
        assert(valid(pc) and type(callback) == "function", "WatchKey: controller and callback required")
        assert(active == nil or type(active) == "function", "WatchKey: active must be a function")
        assert(ExecuteInGameThreadAfterFrames, "WatchKey: this UE4SS has no frame callbacks")
        match.watches[#match.watches+1] = {pc=pc, key={KeyName=FName(name)}, callback=owned(callback, "key"), active=active}
        if not match.watching then next_watch() end
    end
    env.WatchKey = function(...)
        -- Adding another key during a live pass cannot stop the chain. Keep its per-watch handling.
        if match.watching then return add_watch(...) end
        guard_watch("start", add_watch, ...)
    end
    -- FIX(game-drawn-board) T3BackEndServer#1391: PostMatchBoard(result, alive) lets the Starter's board show on the
    -- results screen. It starts one timer chain on the game thread, which ends when alive() stops returning true and
    -- with the match or its world, so a match reads no file before its results are open.
    -- Depends on: client.lua passing the results widget it has checked, and alive() checking that same widget again.
    -- FIX(game-drawn-results) #1179: the pause menu that update_pause_page found on top, while it is still that widget.
    -- It covers the results screen, so an open board moves onto it and back.
    -- Depends on: update_pause_page setting match.pauseMenu and match.pauseName together, each menu tick.
    match.pause_menu = function()
        local widget = match.pauseMenu
        if valid(widget) and widget:GetFullName() == match.pauseName then return widget end
    end
    env.PostMatchBoard = gameBoard and function(result, alive)
        if match.boardResult then return end
        boardOpen = false
        match.boardResult = result
        local step
        local again = owned(function() return step() end, "timer")
        function step()
            local ok, live = pcall(alive)
            if not ok or live ~= true then
                match.boardResult = nil
                gameBoard.close()
                return
            end
            gameBoard.poll(function() return (match.pause_menu() or result).WidgetTree end)
            ExecuteInGameThreadWithDelay(100, again)
        end
        step()
    end
    env.ExecuteInGameThread = function(callback) return ExecuteInGameThread(owned(callback, "game_thread")) end
    env.ExecuteInGameThreadWithDelay = function(delay, callback)
        return ExecuteInGameThreadWithDelay(delay, owned(callback, "timer"))
    end
    -- New-object notices: UE4SS queues them to the game thread; the gate is checked when a callback starts.
    -- FIX(projectile-launch-visual) #1007: the shipped runtime disables begin-play callbacks.
    -- Depends on: one process notification forwarding only to the active match.
    if NotifyOnNewObject then
        env.NotifyOnNewObject = function(class, callback)
            if class ~= "/Script/Valhalla.ValProjectile" then
                return NotifyOnNewObject(class, owned(callback, "new_object", true))
            end
            match.projectileNotify = match.projectileNotify or {}
            match.projectileNotify[#match.projectileNotify+1] = callback
            if projectileNotifyHooked then return end
            NotifyOnNewObject(class, function(...)
                -- Package loading can construct a projectile default object off the game thread.
                if IsInGameThread then
                    local ok, inGame = pcall(IsInGameThread)
                    if not ok or not inGame then return end
                end
                local current = retailMatch
                for _, handler in ipairs(current and current.projectileNotify or {}) do
                    if retailMatch ~= current or current.returning or current.worldGone then
                        if current and current.worldGone then note_dropped(current, "new_projectile") end
                        return
                    end
                    -- One failing handler must not skip the others in the hook every later match shares.
                    local ok, why = pcall(handler, ...)
                    if not ok and not current.projectileNotifyFailed then
                        current.projectileNotifyFailed = true
                        report("RETAIL_MATCH_PROJECTILE_ERROR|detail=" .. tostring(why):gsub("[\r\n|]", " "):sub(1, 200))
                    end
                end
            end)
            projectileNotifyHooked = true
        end
    end
    -- FIX(retail-match-frame-callbacks) #833: per-frame chains and projectile creation handlers belong to one match, like
    -- its timers and hooks. Ungated, a finished match's frame chains kept running and its projectile creation handler kept
    -- receiving the next match's actors, both holding the finished match's world, controller and widgets.
    -- Depends on: check_retail_match marking the match as returning before opening home, and clearing
    -- retailMatch on arrival. The match runtime and its modules resolve the callback APIs through env.
    if ExecuteInGameThreadAfterFrames then
        env.ExecuteInGameThreadAfterFrames = function(frames, callback)
            return ExecuteInGameThreadAfterFrames(frames, owned(callback, "frame"))
        end
    end
    env.loadfile = function(path, mode, scope) return loadfile(path, mode or "t", scope or env) end
    -- FIX(vehicle-seat-input) #859
    -- Depends on: each match owning its travel setup and releasing it on cancellation and failed travel.
    match.prepareExit = function(pc)
        local prepare = rawget(env, "PhoenixPrepareVehicleExit")
        if prepare then pcall(prepare, pc) end
    end
    match.stopInput = function()
        local stop = rawget(env, "PhoenixStopVehicleExit")
        if stop then
            write_trail(trail_record("match cleanup input"))
            pcall(stop)
        end
    end
    -- FIX(player-camera-roll) #45: release this match's optional effect before timer callbacks are cancelled.
    -- Depends on: the match environment owning its own PhoenixStopPlayerRoll function.
    match.stopRoll = function()
        local close = rawget(env, "PhoenixStopPlayerRoll")
        if close then
            write_trail(trail_record("match cleanup roll"))
            pcall(close)
        end
    end
    match.cleanup = function()
        -- After the world is gone, forget only: the roll effect lived on that world's camera. The exit key is a
        -- row in the engine's default input settings, which outlive every world, so it is still removed.
        if not match.worldGone then match.stopRoll() end
        match.stopInput()
        if #hooks > 0 then write_trail(trail_record("match cleanup hooks")) end
        for _, hook in ipairs(hooks) do pcall(UnregisterHook, table.unpack(hook)) end
    end
    assert(loadfile(EXCHANGE .. "/match-" .. match.id .. ".lua", "t", env))()
end

local function finish_retail_match(state)
    local match = retailMatch
    retailMatch, networkWorld, departure = nil, false, nil
    if match.cleanup then match.cleanup() end
    write_trail(TRAIL_HOME)
    report_dropped(match)
    write_match_state(match, state)
    report("RETAIL_MATCH_" .. state)
end

-- FIX(public-mode-vote) #981
-- Depends on: retail Escape handling and the Starter checking the active seat before showing the roster.
-- Do not take a key from gameplay or change the page to which the player returns.
local function open_pause_roster(pc)
    local class = "WidgetBlueprintGeneratedClass /Game/UI/RallyHereUpdates/Shared/Scenes/UI_Scene_Menu_RH_v2.UI_Scene_Menu_RH_v2_C"
    for _, widget in ipairs(FindAllOf("UI_Scene_Menu_RH_v2_C") or {}) do
        if valid(widget) and widget:GetClass():GetFullName() == class
            and widget:IsVisible() and widget:IsTopViewRoute() then
            local owner, world = widget:GetOwningPlayer(), widget:GetWorld()
            if valid(owner) and valid(world) and owner:GetAddress() == pc:GetAddress()
                and world:GetAddress() == pc:GetWorld():GetAddress() then return true, widget end
        end
    end
    return false
end

-- FIX(match-callback-trail-outer) #1130: the pause check has its own record, written only while the cursor shows and
-- the check has work to do.
-- Depends on: menu_step and the cursor being shown while any pause screen is open.
local function pause_roster(pc)
    if not pc.bShowMouseCursor then return false end
    menu_step(TRAIL_PAUSE)
    return open_pause_roster(pc)
end

-- FIX(game-drawn-results) #1179: results opened from the roster page of a match are drawn on the game's pause menu.
-- Depends on: this running only for an open pause menu, so play without one reads no board; the results screen's own
-- chain (match.boardResult) polling instead once the match has ended.
local function pause_board(match)
    if not gameBoard or match.boardResult then return end
    if match.pauseMenu then
        pcall(refresh_board, function()
            local widget = match.pause_menu()
            return widget and widget.WidgetTree
        end)
    elseif boardOpen then
        boardOpen = false
        gameBoard.close()
    end
end

local function update_pause_page(pc, match)
    if not STARTER_PANELS then return end
    local ok, open, widget = pcall(pause_roster, pc)
    match.pauseMenu, match.pauseName = nil, nil
    if ok and open and widget then match.pauseMenu, match.pauseName = widget, widget:GetFullName() end
    pause_board(match)
    local page = ok and open and "roster" or "match"
    if page ~= (match.pausePage or "match") then
        match.pausePage, pendingPage = page, page
        publish_panel_page()
    end
end

-- The fixed, non-interactive label never takes keyboard or mouse focus. No player or host text is rendered.
-- FIX(kept-object-identity) T3BackEndServer#1252, #1537: the hint label lives on the match HUD and is kept from one
-- second to the next. It is used only while it is valid and still has the full name it had when it was made; a HUD
-- rebuilt or collected meanwhile can leave its slot to another object that IsValid() accepts.
-- Depends on: match.hintName set with match.hintLabel.
local function hint_label(match, fresh)
    local label = fresh or match.hintLabel
    if valid(label) then
        local ok, name = pcall(function() return label:GetFullName() end)
        if ok and type(name) == "string" and name:find("%S") and (fresh or name == match.hintName) then
            if fresh then match.hintLabel, match.hintName = label, name end
            return label
        end
    end
    -- Losing the label once also retires it for a subsequent clear in this same tick.
    match.hintLabel, match.hintName = nil, nil
end

local function clear_mode_hint(match)
    local label = hint_label(match)
    match.hintLabel, match.hintName = nil, nil
    if label then label:RemoveFromParent() end
end

local draw_mode_hint
local function mode_hint(pc, match)
    local session = retailMatch
    local function active() return retailMatch == session and not match.returning and not match.worldGone end
    local now = os.time()
    if match.hintAt == now then return end
    match.hintAt = now
    local id, kind, expires = (read("mode-hint.txt") or ""):match("^([a-f0-9]+)|([a-z]+)|(%d+)\n$")
    local text = ({ready="Esc  ·  Public roster and voting", open="Vote open  ·  Press Esc to vote",
                   passed="Vote passed  ·  Change applies next round"})[kind]
    if not text or id ~= match.id or tonumber(expires) <= now or tonumber(expires) > now + 30 then
        -- FIX(match-callback-trail-outer) #1130: the hint step has its own record, written only when it has a label to
        -- clear or a hint to draw.
        -- Depends on: menu_step.
        if match.hintName and active() then menu_step(TRAIL_HINT); clear_mode_hint(match) end
        return
    end
    menu_step(TRAIL_HINT)
    return draw_mode_hint(pc, match, text, active)
end

function draw_mode_hint(pc, match, text, active)
    local world = pc:GetWorld()
    local canvas = StaticFindObject("/Script/UMG.CanvasPanel")
    local labelClass = StaticFindObject("/Script/UMG.TextBlock")
    if valid(world) and valid(canvas) and valid(labelClass) then
        -- #1112: widget reads and text conversion can run through a change of match or pawn.
        local worldId, playerId = world:GetAddress(), pc:GetAddress()
        local function address(o) return valid(o) and o:GetAddress() or nil end
        local pawnId = address(pc.Pawn)
        local function current(overlay)
            return valid(overlay) and valid(pc) and address(overlay:GetOwningPlayer()) == playerId
                and address(overlay:GetWorld()) == worldId and address(pc:GetWorld()) == worldId
                and address(pc.Pawn) == pawnId and active()
        end
        for _, overlay in ipairs(FindAllOf("UI_Game_Overlays_C") or {}) do
            if valid(overlay) and overlay:GetFullName():find("/Engine/Transient.", 1, true)
                and current(overlay) then
                local child = valid(overlay.Flags) and overlay.Flags or overlay.Players
                for _ = 1, 12 do
                    if not valid(child) then break end
                    child = child:GetParent()
                    if valid(child) and child:IsA(canvas) then
                        local label = hint_label(match)
                        if not valid(label) or not valid(label:GetParent())
                            or label:GetParent():GetAddress() ~= child:GetAddress() then
                            clear_mode_hint(match)
                            label = hint_label(match, StaticConstructObject(labelClass, overlay))
                            if not label or not current(overlay) then return end
                            label:SetVisibility(4)
                            label:SetShadowColorAndOpacity({R=0,G=0,B=0,A=1})
                            label:SetShadowOffset({X=2,Y=2})
                            local slot = child:AddChildToCanvas(label)
                            local point = {X=.5,Y=.80}
                            slot:SetAnchors({Minimum=point, Maximum=point})
                            slot:SetAlignment({X=.5,Y=.5})
                            slot:SetAutoSize(true)
                            slot:SetPosition({X=0,Y=0})
                        end
                        local message = FText(text)
                        -- FIX(vote-hint-write) #1112. Check the label before reading its parent and again
                        -- before writing. The parent or player lookup can replace it during this update.
                        -- Depends on: hint_label checking the retained name and active rejecting a returning match.
                        if active() and hint_label(match) == label and valid(child)
                            and address(label:GetParent()) == child:GetAddress() and current(overlay)
                            and hint_label(match) == label and active() then
                            label:SetText(message)
                        end
                        return
                    end
                end
            end
        end
    end
    if active() then clear_mode_hint(match) end
end

-- A match that loads another match world without going home gets a fresh runtime there, exactly once. The
-- Starter still sees one match: its state stays PLAYING.
local function restart_match_world(worldKey, pc)
    local address, name, waiting = match_world(pc, true)
    if address == false then return end
    local old = retailMatch
    retailMatch = nil
    if old.cleanup then old.cleanup() end
    write_trail(trail_record("match restart"))
    report_dropped(old)
    -- A failed load can leave the old world in place: say so, since its roll effect was not cleaned up.
    if worldKey and worldKey == old.worldKey then report("RETAIL_MATCH_WORLD_KEPT") end
    local match = {id=old.id, started=old.started, connected=true, worldKey=worldKey, pausePage=old.pausePage}
    match.worldAddress, match.worldName, match.waitingViewport = address, name, waiting
    if address ~= old.worldAddress or name ~= old.worldName then
        match.previousAddress, match.previousName = old.worldAddress, old.worldName
    end
    retailMatch = match
    local ok, why = pcall(install_match_runtime, match)
    if not ok then
        report("RETAIL_MATCH_SETUP_ERROR|" .. tostring(why))
        finish_retail_match("FAILED")
        return
    end
    report("RETAIL_MATCH_WORLD_CHANGED")
end

local function check_retail_match(pc, standalone, worldKey)
    if retailMatch then
        -- The late stop: the map-load stop did not run (its hook is missing or failed), so the gate closes only now.
        if retailMatch.connected and not retailMatch.worldGone and worldKey and retailMatch.worldKey
            and worldKey ~= retailMatch.worldKey then
            stop_match_world("world_changed")
        end
        if standalone and (retailMatch.connected or retailMatch.returning) then
            finish_retail_match("RETURNED")
        elseif retailMatch.returning then
            return
        elseif retailMatch.worldGone then
            -- FIX(match-rotation-wait) #833: following the host to its next map, the engine shuts the old world's
            -- net driver down and keeps that world running while it connects (about a second). The match is stopped
            -- there; its fresh runtime waits for a world with a net driver, the next match world.
            -- Depends on: the viewport's current world (current_world_address); an unreadable viewport restarts
            -- as before.
            restart_match_world(worldKey, pc)
            return
        elseif read("match-cancel.txt") == retailMatch.id .. "\n" then
            -- #833, #981: stop match work before travel, including the pause and hint polls below.
            retailMatch.returning = true
            if retailMatch.stopRoll then retailMatch.stopRoll() end
            if retailMatch.stopInput then retailMatch.stopInput() end
            if retailMatch.pausePage == "roster" then pendingPage = "match" end
            write_trail(trail_record("match return menu"))
            open_menu(pc)
            return
        elseif not standalone and not retailMatch.connected and worldKey ~= retailMatch.homeKey then
            -- FIX(match-world-stop) #833: while the client connects, the home world it leaves from already reports a
            -- client net mode. The match is in its world only once the world is not home.
            -- Depends on: homeKey recorded when the match is requested.
            retailMatch.connected = true
            retailMatch.worldKey = worldKey
            retailMatch.worldAddress, retailMatch.worldName = match_world(pc)
            write_match_state(retailMatch, "PLAYING")
            report("RETAIL_MATCH_ENTERED")
        elseif not standalone and not retailMatch.connected and not retailMatch.connecting then
            -- FIX(match-join-progress) #833: home is connecting to the match. The Starter gives a join that has
            -- started connecting its own, longer time to load the match map.
            -- Depends on: phoenix_retail_start.py reading CONNECTING from the match state file.
            retailMatch.connecting = true
            write_match_state(retailMatch, "CONNECTING")
            report("RETAIL_MATCH_CONNECTING")
        elseif standalone and not retailMatch.connected and os.time() - retailMatch.started > 65 then
            finish_retail_match("FAILED")
        end
    end
    if retailMatch then
        if retailMatch.connected and not standalone then
            pcall(check_watch_progress, retailMatch)
            update_pause_page(pc, retailMatch)
            pcall(mode_hint, pc, retailMatch)
        end
        return
    end
    if not standalone or not valid(menu) then return end
    local request = read("match-request.txt")
    local id, target, spectator
    if request then id, target, spectator = request:match("^([a-f0-9]+)|(127%.0%.0%.1:%d+)|([01])\n$") end
    if not id or #id ~= 32 or id == lastRetailMatch then return end
    restore_display(pc)
    lastRetailMatch = id
    retailMatch = {id=id, started=os.time(), homeKey=worldKey}
    local ok, error = pcall(install_match_runtime, retailMatch)
    if not ok then
        report("RETAIL_MATCH_SETUP_ERROR|" .. tostring(error))
        finish_retail_match("FAILED")
        return
    end
    returnPage = pages[activePage] and activePage or nil
    select_page("match")
    widgets:SetInputMode_GameOnly(pc, false)
    pc.bShowMouseCursor = false
    menu:RemoveFromParent()
    menu, departure = nil, os.time()
    menu_graphics(pc, false)
    match_display()
    report("RETAIL_MATCH_TRAVEL_REQUESTED")
    if retailMatch.prepareExit then retailMatch.prepareExit(pc) end
    gameplay:OpenLevel(pc, FName(target), true, spectator == "1" and "SpectatorOnly=1" or "")
end

-- FIX(match-world-stop) #833: the first line in each new world is written before the menu calls anything on that
-- world's objects, and a match that has left its world is stopped here too. A crash with this line and no WORLD
-- line after it is in the menu's first calls; without it, it is before the menu ran in that world.
-- Depends on: current_world_address reading only the game viewport.
local seenWorld
local function note_world_loaded()
    local address, world = current_world_address()
    if address == nil then return end
    if address ~= seenWorld then
        seenWorld = address
        report(address == 0 and "WORLD_LOADED|none" or "WORLD_LOADED")
    elseif not (retailMatch and retailMatch.waitingViewport) then
        return address, world
    end
    inWorld = nil
    if retailMatch and not retailMatch.worldGone and world_left(retailMatch) then stop_match_world("world_left") end
    return address, world
end

local function tick()
    publish_panel_page()
    system = system or StaticFindObject("/Script/Engine.Default__KismetSystemLibrary")
    gameplay = gameplay or StaticFindObject("/Script/Engine.Default__GameplayStatics")
    widgets = widgets or StaticFindObject("/Script/UMG.Default__WidgetBlueprintLibrary")
    layout = layout or StaticFindObject("/Script/UMG.Default__WidgetLayoutLibrary")
    if not (valid(system) and valid(gameplay) and valid(widgets) and valid(layout)) then return end
    local address, current = note_world_loaded()
    if address == 0 then return end
    local pc, world
    for _, controller in ipairs(FindAllOf("PlayerController") or {}) do
        local ok, candidate = pcall(player_world, controller, address, current, true)
        if ok and candidate then
            pc, world = controller, candidate
            break
        end
    end
    if not pc then return end
    expire_display(pc)
    local name = world:GetFullName()
    local key = name .. "@" .. tostring(world:GetAddress())
    local standalone = system:IsStandalone(pc)
    if key ~= worldKey then
        worldKey, menu, drawn, settled, lastState = key, nil, false, 0, nil
        streamView = nil
        if gameBoard then gameBoard.forget() end
        boardOpen = false
        drawAttempts, inputPending = 0, true
        focusStamp, menuController, skipFocusPoll = nil, nil, false
        showcaseStarted, updateShowcase, rotateShowcase, nextShowcasePoll = false, nil, nil, 0
        viewportWidth, viewportHeight, viewportScale = nil, nil, nil
        report("WORLD|" .. name .. "|standalone=" .. tostring(standalone))
    end
    if (next(savedGraphics) or menuOverride) and (not standalone or not name:find(MENU_WORLD, 1, true)) then
        menu_graphics(pc, false)
        match_display()
    end
    check_retail_match(pc, standalone, key)
    if retailMatch then return end
    if not standalone then
        if not networkWorld then report("MATCH_WORLD_ENTERED") end
        networkWorld, pendingJoin, departure = true, nil, nil
        return
    end
    if networkWorld then
        networkWorld = false
        send("LEAVE")
        report("RETURNED_TO_STANDALONE")
    end
    if departure and os.time() - departure > 35 then
        departure = nil
        pendingJoin = nil
        send("LEAVE")
        report("TRAVEL_TIMEOUT")
    end
    if departure then return end
    if not name:find(MENU_WORLD, 1, true) then
        if os.time() >= readyToLoadAfter then
            readyToLoadAfter = os.time() + 8
            open_menu(pc)
        end
        return
    end
    if not valid(menu) then
        local size = layout:GetViewportSize(pc)
        if size.X * size.Y <= 0 then return end
        settled = (settled or 0) + 1
        if settled < 4 or os.time() < readyToLoadAfter then return end
        readyToLoadAfter = os.time() + 4
        local class = load_menu_class()
        local candidate = widgets:Create(pc, class, pc)
        assert(valid(candidate), "Couldn't create cooked widget")
        local tree = candidate.WidgetTree
        assert(valid(tree) and valid(tree.RootWidget), "Cooked widget is missing its root")
        local originalRoot = tree.RootWidget
        local canvasClass = StaticFindObject("/Script/UMG.CanvasPanel")
        assert(valid(canvasClass), "Canvas panel class unavailable")
        local canvas = StaticConstructObject(canvasClass, tree, FName("PhoenixPreviewCanvas"))
        assert(valid(canvas), "Could not create the viewport canvas")
        local slot = canvas:AddChildToCanvas(originalRoot)
        assert(valid(slot), "Could not attach the cooked panel")
        slot:SetAnchors({Minimum={X=0,Y=0},Maximum={X=1,Y=1}})
        slot:SetOffsets({Left=0,Top=0,Right=0,Bottom=0})
        tree.RootWidget = canvas
        candidate:AddToViewport(100)
        menu = candidate
        captionLabel, captionTime, captionValue, streamView = nil, nil, nil, nil
        if LOGO and valid(menu.HomeLogoImage) then
            local rendering = StaticFindObject("/Script/Engine.Default__KismetRenderingLibrary")
            if valid(rendering) then
                local texture = rendering:ImportFileAsTexture2D(pc, LOGO)
                if valid(texture) then
                    menu.HomeLogoImage:SetBrushFromTexture(texture, false)
                    menu.HomeLogoImage:SetDesiredSizeOverride({X=140,Y=140})
                    menu.HomeLogoImage.Slot:SetHorizontalAlignment(1)
                    menu.HomeLogoImage:SetVisibility(4)
                    menu.HomeLogo:SetVisibility(2)
                end
            end
        end
        decorate_navigation(pc, tree)
        activePage = nil
        menu_graphics(pc, true)
        if SHOWCASE and LINEUP and not showcaseStarted then
            showcaseStarted = true
            if SCENE_ART then
                local artOk, artError = pcall(function()
                    assert(loadfile(SCENE_ART))().apply(world, report)
                end)
                if not artOk then report("OASIS_ART_ERROR|" .. tostring(artError)) end
            end
            local ok, reason = pcall(function()
                local lineup = assert(loadfile(LINEUP))()
                local scene = SCENES and assert(loadfile(SCENES))()[@@HOME_SCENE@@ or MENU_MAP]
                updateShowcase, rotateShowcase = assert(loadfile(SHOWCASE))().start(world, pc, lineup, report, scene)
            end)
            if not ok then report("ARMOR_SHOWCASE_ERROR|" .. tostring(reason)) end
        end
        if STARTER_PANELS then
            select_page(returnPage or "home")
            returnPage = nil
        elseif valid(menu.Backdrop) then
            menu.Backdrop:SetVisibility(0)
        end
        report("WIDGET_ADDED|" .. MENU_CLASS)
        redraw()
    end

    -- Keep the display trial timeout, travel and request pump independent of menu focus.
    if update_menu_input(pc) then
        local fullscreenOk, fullscreenError = pcall(ensure_menu_display, pc)
        if not fullscreenOk then
            nextFullscreenCheck = os.time() + 60
            report("DISPLAY_FULLSCREEN_ERROR|" .. tostring(fullscreenError))
        end
    end
    check_graphics(pc)
    if rotateShowcase and viewportWidth then
        local dragging = rotateShowcase(layout, viewportWidth / viewportScale,
                                        activePage == "home" or activePage == "armor")
        if dragging then skipFocusPoll = false end
    end
    if updateShowcase and os.time() >= nextShowcasePoll then
        nextShowcasePoll = os.time() + 1
        updateShowcase(STARTER_PANELS and STARTER_PANELS .. "/armory", menu.LineupLabels)
    end
    -- A cosmetic failure must never interrupt the request/quit pump.
    local styled, reason = pcall(refresh_navigation)
    if not styled then
        faces = {}
        style_navigation(activePage)
        report("MENU_FACE_RESET|" .. tostring(reason))
    end
    drawAttempts = drawAttempts + 1
    if drawAttempts <= 20 or not drawn and drawAttempts % 30 == 0 then redraw() end
    if drawAttempts == 15 or drawAttempts == 60 then
        local desired = menu:GetDesiredSize()
        report("MENU_VIEWPORT|attached=" .. tostring(menu:IsInViewport()) .. "|visible=" .. tostring(menu:IsVisible())
            .. string.format("|desired=%.0fx%.0f", desired.X, desired.Y))
    end
    if not drawn and menu:IsInViewport() then
        local geometry = menu:GetCachedGeometry()
        local mathlib = StaticFindObject("/Script/UMG.Default__SlateBlueprintLibrary")
        if valid(mathlib) then
            local size = mathlib:GetLocalSize(geometry)
            if size.X * size.Y > 0 then
                drawn = true
                report(string.format("MENU_DRAWN|%.0fx%.0f", size.X, size.Y))
            end
        end
    end

    pcall(refresh_caption)
    if streamView ~= false then
        local ok = pcall(refresh_stream, focusStamp ~= "inactive" and viewportWidth ~= nil)
        if not ok then
            if streamView then pcall(function() streamView.layer:RemoveFromParent() end) end
            report("STREAM_PLAY_UNAVAILABLE")
            if activePage == "stream" then select_page("home") end
            streamView = false
        end
    end
    pcall(refresh_board, function() return menu.WidgetTree end)
    local state = read("menu-state.txt")
    if state and state ~= lastState then
        local status, rows = "", {}
        for line in state:gmatch("[^\r\n]+") do
            if line:sub(1, 7) == "STATUS|" then status = line:sub(8) end
            if line:sub(1, 6) == "LOBBY|" then rows[#rows + 1] = line:sub(7) end
        end
        menu:SetStatus(status)
        menu:SetLobbies(table.concat(rows, "\n"))
        lastState = state
        redraw()
        report("MENU_STATE_APPLIED|" .. #rows)
    end

    local request = menu.PendingRequest
    local command = string_value(request)
    if command ~= "" then
        menu.PendingRequest = ""
        assert(string_value(menu.PendingRequest) == "", "Widget request was not cleared")
        local action, argument = command:match("^([A-Z]+)|?(.*)$")
        if action == "PAGE" and pages[argument] then
            select_page(argument)
        elseif action == "QUIT" or action == "REFRESH" or action == "MODE" then
            if action == "QUIT" then restore_display(pc) end
            send(action, argument)
        elseif action == "JOIN" and not pendingJoin then
            if argument:match("^[%w_%-]+$") then
                pendingJoin = send(action, argument)
                menu:SetProgress(0.1, "Requesting a seat")
            else
                menu:SetStatus("Enter the match ID shown in the list.")
            end
        end
    end

    local reply = read("join-ready.txt")
    if reply and reply ~= lastReply then
        lastReply = reply
        local kind, nonce, detail = reply:match("^([A-Z]+)|(%d+)|([^\r\n]*)")
        if nonce and nonce == pendingJoin then
            if kind == "PROGRESS" then
                menu:SetProgress(0.5, detail)
                redraw()
            elseif kind == "FAILED" then
                pendingJoin = nil
                menu:SetProgress(0.0, detail)
                redraw()
            elseif kind == "READY" and detail:match("^127%.0%.0%.1:%d+$") then
                restore_display(pc)
                menu:SetProgress(1.0, "Connecting to the match")
                widgets:SetInputMode_GameOnly(pc, false)
                pc.bShowMouseCursor = false
                menu:RemoveFromParent()
                returnPage = pages[activePage] and activePage or nil
                menu, departure = nil, os.time()
                menu_graphics(pc, false)
                match_display()
                report("MATCH_TRAVEL_REQUESTED")
                gameplay:OpenLevel(pc, FName(detail), true, "")
            end
        end
    end
end

local function schedule()
    ExecuteInGameThreadWithDelay(rotateShowcase and 40 or 80, function()
        -- FIX(match-callback-trail-outer) #1130: the menu timer's own reads are recorded as "menu tick".
        -- Depends on: run_part raising the tick's error unchanged, so the report below still sees it.
        menuPart = true
        local ok, error = pcall(run_part, TRAIL_MENU, tick)
        menuPart = false
        if not ok and error ~= lastError then
            lastError = error
            report("MENU_ERROR|" .. tostring(error))
        elseif ok then
            lastError = nil
        end
        schedule()
    end)
end

-- FIX(match-world-stop) #833: the map-load stop is registered once per game process, before any match. It runs only
-- in a UE4SS runtime with HookLoadMap on; the shipped one has it off, and the gate's world check does the stop.
-- Depends on: UE4SS calling it on the game thread inside UEngine::LoadMap, before the old world's teardown.
if RegisterLoadMapPreHook then
    local ok, why = pcall(RegisterLoadMapPreHook, function()
        pcall(stop_match_world, "load_map")
        -- Return nothing: a value returned from this hook would replace the engine's own map load.
    end)
    report(ok and "RETAIL_MATCH_WORLD_STOP_READY" or "RETAIL_MATCH_WORLD_STOP_UNAVAILABLE|" .. tostring(why))
else
    report("RETAIL_MATCH_WORLD_STOP_UNAVAILABLE|missing")
end

report("BRIDGE_LOADED")
schedule()
