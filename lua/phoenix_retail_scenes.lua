-- Camera and armor placement in Unreal centimetres. The menu launcher selects
-- a cooked map package and passes its scene definition to the showcase.
local function platform(x, y, z, heading, findFloor, tilt)
    local c, s = math.cos(heading), math.sin(heading)
    local function point(forward, right, height)
        return {X=x + forward*c - right*s, Y=y + forward*s + right*c, Z=z + height}
    end
    return {
        eye=point(-390, 0, 160), target=point(12600, 0, -510), tilt=tilt,
        positions={point(130, 15, 0), point(130, 122, 0), point(130, 229, 0)},
        captions={.54, .70, .86}, rotate=true, findFloor=findFloor,
    }
end

-- Keep the original floor traces and rotation hit areas. Light only the local
-- display suits, with a warm front fill and a cool separation from the arena.
local arena = platform(0, -6950, -914, 0, true, 5)
arena.lights = {
    {forward=-205, right=-85, height=245, power=1250, color={R=1,G=.78,B=.56,A=1}},
    {forward=150, right=110, height=215, power=1650, color={R=.40,G=.70,B=1,A=1}},
}

local oasis = {
    eye={X=-23980,Y=55834,Z=3812.77}, target={X=-21500,Y=60500,Z=3000}, tilt=-8.5,
    positions={
        {X=-23746.97,Y=56316.01,Z=3733.27},
        {X=-23846.28,Y=56368.80,Z=3690.77},
        {X=-23945.60,Y=56421.59,Z=3648.69},
    },
    captions={.529, .692, .851},
}

local bridge = platform(47884.5, -82522, 7209.63, 1.87986)
oasis.rotate = true
return {
    bridge=bridge, oasis=oasis,
    ["/Game/Community/PhoenixMenu/PhoenixOasis"]=oasis,
    ["/Game/Maps/Community/Rollercoaster/Arena_Rollercoaster_2026_P"]=oasis,
    -- The converted Team 1 catwalk reverses the mission's Y axis and yaw.
    ["/Game/Community/PhoenixMenu/PhoenixBridge"]=bridge,
    -- Keep the camera and suit lineup along the Team A spawn walkway, in front
    -- of the arena's cross-bracing.
    ["/Game/Maps/Community/DMW_Airarena_TA/Arena_DMW_Airarena_TA_P"]=
        arena,
}
