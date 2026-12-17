local Art = {}
local Materials = {
    sand = "M_LobbySand",
    water = "M_LobbyWater",
    drift = "M_LobbyBlowingSand",
}

local function valid(obj)
    return obj and obj.IsValid and obj:IsValid()
end

local function load_scene_materials()
    local helpers = StaticFindObject("/Script/AssetRegistry.Default__AssetRegistryHelpers")
    assert(valid(helpers), "Missing Asset Registry helpers")
    local registry = helpers:GetAssetRegistry()
    assert(valid(registry), "Missing Asset Registry")
    local assets, files = {}, {}
    for _, name in pairs(Materials) do
        files[#files+1] = "/Game/Community/PhoenixMenu/Scene/" .. name .. ".uasset"
    end
    registry:ScanFilesSynchronous(files, false)
    for tag, name in pairs(Materials) do
        local path = "/Game/Community/PhoenixMenu/Scene/" .. name .. "." .. name
        local value = StaticFindObject(path)
        if not valid(value) then value = LoadAsset(path) end
        assert(valid(value), "Missing cooked scene material " .. name)
        assets[tag] = value
    end
    return assets
end

function Art.apply(world, report)
    local materials = load_scene_materials()
    local sand, water, drift = 0, 0, 0
    local worldAddress = world:GetAddress()
    for _, actor in ipairs(FindAllOf("StaticMeshActor") or {}) do
        if valid(actor) and valid(actor:GetWorld()) and actor:GetWorld():GetAddress() == worldAddress then
            local mesh = actor.StaticMeshComponent
            if valid(mesh) then
                local count, sandSlots = mesh:GetNumMaterials(), 0
                for slot = 0, count - 1 do
                    local original = mesh:GetMaterial(slot)
                    if valid(original) then
                        local name = original:GetFName():ToString()
                        if name == "M_DuneSand" or name == "M_RollercoasterSand" then
                            mesh:SetMaterial(slot, materials.sand)
                            sand, sandSlots = sand + 1, sandSlots + 1
                        elseif name == "M_OasisWater" then
                            mesh:SetMaterial(slot, materials.water)
                            water = water + 1
                        end
                    end
                end
                -- UE 5.3 applies an overlay to the whole component. Keep
                -- the dust on meshes whose sections all use the dune material.
                if count > 0 and sandSlots == count then
                    mesh:SetOverlayMaterial(materials.drift)
                    drift = drift + 1
                end
            end
        end
    end
    report(string.format("OASIS_ART_APPLIED|sand=%d|water=%d|drift=%d", sand, water, drift))
end

return Art
