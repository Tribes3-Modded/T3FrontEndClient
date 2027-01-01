-- One board drawn by the game itself, for what the Starter used to open in a window of its own. An OBS game capture
-- records it. The Starter decides what it says and what a click means; this file draws it and passes clicks back.
--
-- FIX(game-drawn-board) T3BackEndServer#1391
-- Depends on: board-v1.txt, written by GameBoard in phoenix_menu_panels.py into the private launch folder, and the
-- caller polling on the game thread only while a board can be open: the results screen of a match, or the home menu.
return function(env)
    local valid, report, folder = env.valid, env.report, env.folder
    local STATE, SHOWN, CLICK = folder .. "/board-v1.txt", folder .. "/board-shown-v1.txt", folder .. "/board-click-v1.txt"
    local LIMIT, LIFE = 16384, 7
    local WIDTH, ROW, GAP, TOP = 760, 72, 10, 132
    local WHITE, MUTED = {R=.96,G=.97,B=1,A=1}, {R=.58,G=.68,B=.78,A=1}
    local FACES = {hot={R=.72,G=.23,B=.024,A=1}, chosen={R=.39,G=.114,B=.014,A=1}, idle={R=.036,G=.108,B=.168,A=1}}
    -- FIX(game-drawn-results) #1179: with a table the board is wider and its buttons stand in one row below it.
    -- Depends on: the Starter sending the same columns and the same number of rows for every page of one table.
    local WIDE, LINE, BUTTON, CELLS = 1120, 40, 200, 64
    local INK = {b={R=.19,G=.48,B=1,A=1}, r={R=1,G=.29,B=.29,A=1}, ["-"]=WHITE}
    local view, seen, failedToken

    -- T3BackEndServer#1252: a widget is used again only while it is valid and still the one we made.
    local function held(item)
        return item and valid(item.widget) and item.widget:GetFullName() == item.name
    end

    local function write(path, text)
        local file = io.open(path .. ".tmp", "wb")
        if not file then return false end
        local written = file:write(text)
        if not file:close() or not written then return false end
        os.remove(path)
        return os.rename(path .. ".tmp", path) == true
    end

    local function cells(text)
        local list = {}
        for cell in (text .. "\t"):gmatch("([^\t]*)\t") do list[#list+1] = cell end
        return list
    end

    -- PRBOARD1 / expiry|token / T|title / S|line under it / H|width:heading, tab between / R|b, r or -|cells, tab
    -- between / B|0 or 1|button. Anything else shows no board.
    local function parse(raw, now)
        local expires, token, body = raw:match("^PRBOARD1\n(%d+)|([0-9a-f]+)\n(.+\n)$")
        expires = tonumber(expires)
        if not expires or #token ~= 24 or expires <= now or expires > now + LIFE then return end
        local state = {token=token, title="", note="", buttons={}, columns={}, rows={}}
        for line in body:gmatch("([^\n]*)\n") do
            local kind, text = line:match("^(%u)|(.*)$")
            if kind == "T" then state.title = text
            elseif kind == "S" then state.note = text
            elseif kind == "B" and text:find("^[01]|.") then
                state.buttons[#state.buttons+1] = {chosen=text:sub(1, 1) == "1", text=text:sub(3)}
            elseif kind == "H" and #state.columns == 0 then
                for index, cell in ipairs(cells(text)) do
                    local width, heading = cell:match("^(%d%d?%d?):(.+)$")
                    if not width or tonumber(width) == 0 then return end
                    state.columns[index] = {width=tonumber(width), text=heading}
                end
            elseif kind == "R" and text:find("^[br%-]|") then
                local row = cells(text:sub(3))
                if #row ~= #state.columns then return end
                state.rows[#state.rows+1] = {ink=text:sub(1, 1), cells=row}
            else return end
        end
        if #state.rows * #state.columns > CELLS * 4 then return end
        if #state.buttons >= 1 and #state.buttons <= 10 then return state end
    end

    local function read(now)
        local file = io.open(STATE, "rb")
        if not file then return end
        local raw = file:read(LIMIT + 1) or ""
        file:close()
        if #raw <= LIMIT then return parse(raw, now) end
    end

    local function make(kind, tree)
        local class = StaticFindObject("/Script/UMG." .. kind)
        assert(valid(class), "no " .. kind)
        local widget = StaticConstructObject(class, tree)
        assert(valid(widget), "no new " .. kind)
        return {widget=widget, name=widget:GetFullName()}
    end

    local function place(canvas, item, x, y, width, height, order)
        local slot = canvas.widget:AddChildToCanvas(item.widget)
        assert(valid(slot), "no slot")
        slot:SetAnchors({Minimum={X=0,Y=0}, Maximum={X=0,Y=0}})
        slot:SetOffsets({Left=x, Top=y, Right=width, Bottom=height})
        slot:SetZOrder(order)
    end

    local function label(tree, size, colour, cell)
        local item = make("TextBlock", tree)
        local font = item.widget.Font
        font.Size = size
        item.widget:SetFont(font)
        item.widget:SetColorAndOpacity({SpecifiedColor=colour, ColorUseRule=0})
        item.widget:SetJustification(cell == "name" and 0 or 1)
        item.widget:SetAutoWrapText(not cell)
        item.widget:SetVisibility(3)
        return item
    end

    local function say(item, text)
        if item.text == text then return end
        item.widget:SetText(FText(text))
        item.text = text
    end

    -- A Slate checkbox keeps a click that is shorter than one poll, in any input mode that lets the player use the
    -- mouse on the screen behind it. It never takes the keyboard, so Escape stays with that screen.
    local function button(canvas, tree, x, y, width, height)
        local row = {face=make("Border", tree), label=label(tree, 20, WHITE), hit=make("CheckBox", tree)}
        row.face.widget:SetVisibility(3)
        row.face.widget:SetHorizontalAlignment(0) -- the full width, so a long name wraps inside it
        row.face.widget:SetVerticalAlignment(2)
        row.face.widget:AddChild(row.label.widget)
        row.hit.widget.IsFocusable = false
        row.hit.widget:SetRenderOpacity(.001)
        row.hit.widget:SetVisibility(0)
        place(canvas, row.face, x, y, width, height, 1)
        place(canvas, row.hit, x, y, width, height, 2)
        return row
    end

    local function shape(state)
        local parts = {#state.buttons, #state.rows}
        for _, column in ipairs(state.columns) do parts[#parts+1] = column.width end
        return table.concat(parts, ",")
    end

    local function table_rows(canvas, tree, state)
        local total, rows = 0, {}
        for _, column in ipairs(state.columns) do total = total + column.width end
        for index = 0, #state.rows do
            local row, x = {}, 32
            for number, column in ipairs(state.columns) do
                local width = column.width / total * (WIDE - 64)
                local cell = label(tree, 18, index == 0 and MUTED or WHITE, number == 1 and "name" or "value")
                place(canvas, cell, x, TOP + index * LINE, width, LINE, 1)
                row[number], x = cell, x + width
            end
            rows[index] = row
        end
        return rows
    end

    local function ink(item, name)
        if item.ink == name then return end
        item.widget:SetColorAndOpacity({SpecifiedColor=INK[name], ColorUseRule=0})
        item.ink = name
    end

    local function close()
        local old = view
        view = nil
        if old and held(old.root) then old.root.widget:RemoveFromParent() end
    end

    local function build(tree, state)
        close()
        local parent = tree.RootWidget
        assert(valid(parent), "the screen has no root")
        local isCanvas = parent:IsA(StaticFindObject("/Script/UMG.CanvasPanel"))
        -- Other panels hold one child or arrange theirs in a row; adding to them could change the screen.
        assert(isCanvas or parent:IsA(StaticFindObject("/Script/UMG.Overlay")),
               "the screen's root is " .. parent:GetClass():GetFullName())
        local root = make("CanvasPanel", tree)
        root.widget:SetVisibility(4)
        local made = {root=root, parent=parent:GetFullName(), shape=shape(state), buttons={}}
        view = made -- from here on close() can take a half-built board away
        if isCanvas then
            local slot = parent:AddChildToCanvas(root.widget)
            slot:SetAnchors({Minimum={X=0,Y=0}, Maximum={X=1,Y=1}})
            slot:SetOffsets({Left=0,Top=0,Right=0,Bottom=0})
            slot:SetZOrder(500)
        else
            local slot = parent:AddChild(root.widget)
            slot:SetHorizontalAlignment(0)
            slot:SetVerticalAlignment(0)
        end
        local wide = #state.columns > 0
        local width = wide and WIDE or WIDTH
        local below = TOP + (wide and (#state.rows + 1) * LINE + 20 or 0)
        local height = below + (wide and 52 or #state.buttons * (ROW + GAP)) + 22
        local panel, back = make("CanvasPanel", tree), make("Border", tree)
        panel.widget:SetVisibility(4)
        local slot = root.widget:AddChildToCanvas(panel.widget)
        slot:SetAnchors({Minimum={X=.5,Y=.5}, Maximum={X=.5,Y=.5}})
        slot:SetAlignment({X=.5,Y=.5})
        slot:SetOffsets({Left=0, Top=0, Right=width, Bottom=height})
        back.widget:SetBrushColor({R=.006,G=.014,B=.025,A=.96})
        back.widget:SetVisibility(0) -- a click beside a button must not reach the screen behind the board
        place(panel, back, 0, 0, width, height, 0)
        made.title, made.note = label(tree, 30, WHITE), label(tree, 18, MUTED)
        place(panel, made.title, 24, 20, width - 48, 52, 1)
        place(panel, made.note, 24, 78, width - 48, 36, 1)
        if wide then made.rows = table_rows(panel, tree, state) end
        for index = 1, #state.buttons do
            if wide then
                local left = width - 32 - (#state.buttons - index + 1) * (BUTTON + GAP) + GAP
                made.buttons[index] = button(panel, tree, left, below, BUTTON, 52)
            else
                made.buttons[index] = button(panel, tree, 32, below + (index - 1) * (ROW + GAP), width - 64, ROW)
            end
        end
        report("BOARD_DRAWN|buttons=" .. #state.buttons)
    end

    local function current(tree, state)
        if not view or view.shape ~= shape(state) or not held(view.root) or not valid(view.root.widget:GetParent())
            or not valid(tree.RootWidget) or tree.RootWidget:GetFullName() ~= view.parent
            or not held(view.title) or not held(view.note) then return false end
        for _, row in ipairs(view.buttons) do
            if not (held(row.face) and held(row.label) and held(row.hit)) then return false end
        end
        for index = 0, #state.columns > 0 and #state.rows or -1 do
            for _, cell in ipairs(view.rows[index]) do
                if not held(cell) then return false end
            end
        end
        return true
    end

    local function draw(tree, state, now)
        if not current(tree, state) then build(tree, state) end
        local fresh = view.token ~= state.token
        view.token = state.token
        say(view.title, state.title)
        say(view.note, state.note)
        for number, column in ipairs(state.columns) do
            say(view.rows[0][number], column.text)
            for index, row in ipairs(state.rows) do
                ink(view.rows[index][number], row.ink)
                say(view.rows[index][number], row.cells[number])
            end
        end
        local clicked
        for index, row in ipairs(view.buttons) do
            local wanted = state.buttons[index]
            say(row.label, wanted.text)
            local hit = row.hit.widget
            if hit:IsChecked() then
                hit:SetIsChecked(false)
                if not fresh then clicked = index end -- a click meant for the board before this one is dropped
            end
            local style = hit:IsHovered() and "hot" or wanted.chosen and "chosen" or "idle"
            if style ~= row.style then
                row.face.widget:SetBrushColor(FACES[style])
                row.style = style
            end
        end
        if clicked then write(CLICK, state.token .. "|" .. clicked .. "\n") end
        if seen ~= state.token .. now then
            if write(SHOWN, now .. "|" .. state.token .. "|S\n") then seen = state.token .. now end
        end
    end

    local board = {}
    -- Once per poll. tree() gives the widget tree to draw in, or nil while there is none. Returns whether a board is open.
    function board.poll(tree)
        local now = os.time()
        local state = read(now)
        if not state or state.token == failedToken then
            pcall(close)
            return false
        end
        local ok, why = pcall(function()
            local target = tree()
            if valid(target) then draw(target, state, now) end
        end)
        if ok then return true end
        -- The Starter opens its own window instead and writes this reason into its log.
        failedToken = state.token
        why = tostring(why):gsub("[^%w%p ]", " "):gsub("|", "/"):sub(1, 200)
        report("BOARD_ERROR|" .. why)
        write(SHOWN, now .. "|" .. state.token .. "|F|" .. why .. "\n")
        pcall(close)
        return false
    end
    board.close = function() pcall(close) end
    -- The world that held the board is gone: drop the references without calling anything on them.
    board.forget = function() view = nil end
    return board
end
