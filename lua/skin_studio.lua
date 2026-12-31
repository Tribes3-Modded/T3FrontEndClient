-- Render only a pinned material with bounded parameters. Never load a path from a recipe.
return function(directory,valid,same,report,weaponView,keep)
    -- FIX(kept-object-identity) T3BackEndServer#1252: the studio's parent materials and each painted part's
    -- component, pawn, mesh and stock material are kept through keep, so valid() on each fails once its slot is another
    -- object. Depends on: client.lua passing its keep/valid pair.
    keep=keep or function(o) return o end
    local weapons={
        lightspinfusor=1,spinfusor=2,heavyspinfusor=3,pistol=4,phaserifle=5,
        grenadelauncher=6,shotgun=7,chaingun=8,mortarlauncher=9,lightboltlauncher=26,
        plasmagun=370,gladiator=378,boltlauncher=380,novablaster=421,shocklance=427,
        thumper=446,lightchaingun=448,chaincannon=449
    }
    -- The three equip choices share the Minigun asset family. Never infer an item on an unknown class.
    local chainByWeight={light=448,medium=8,heavy=449}
    local function armorWeight(pawn)
        return pawn:GetClass():GetFullName():lower():match('bp_topazcharacter_(%a+)_c$')
    end
    local materials,painted={},{}
    local previousWorld,lastCheck

    local function parse(path,personal)
        local f=io.open(directory..'/'..path,'rb')
        if not f then return {} end
        local raw=f:read(98305)
        f:close()
        if not raw or #raw>98304 then return {} end
        local stamp,body=raw:match('^(%d+)\n(.*)end\n$')
        if not stamp or (#body>0 and body:sub(-1)~='\n') then return {} end
        local age=os.time()-tonumber(stamp)
        if age<0 or age>6 then return {} end
        local result,count={},0
        for line in body:gmatch('([^\n]*)\n') do
            local id,target,base,accent,metal,glow,decal=line:match(
                '^([%w]+) ([%w:]+) (%x%x%x%x%x%x) (%x%x%x%x%x%x) (%d+) (%d+) ([0-3])$')
            if not id or (personal and id~='self') or (not personal and
                (not id:match('^%d+$') or #id>10 or tonumber(id)>=2147483648)) then return {} end
            if not personal then id=tonumber(id) end
            count=count+1
            if count>1344 or tonumber(metal)>100 or tonumber(glow)>100 then return {} end
            result[id]=result[id] or {}
            if result[id][target] then return {} end
            result[id][target]={key=line,base=base,accent=accent,metal=tonumber(metal)/100,
                                glow=tonumber(glow)/100,decal=tonumber(decal)}
        end
        return result
    end

    local function color(hex)
        local function channel(i)
            local v=tonumber(hex:sub(i,i+1),16)/255
            return v<=0.04045 and v/12.92 or ((v+0.055)/1.055)^2.4
        end
        return {R=channel(1),G=channel(3),B=channel(5),A=1}
    end

    local function material(component,design,first)
        local name=first and 'M_StudioFirst' or 'M_StudioBody'
        if not valid(materials[name]) then
            local sys=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
            local path='/Game/Community/SkinStudio/'..name..'.'..name
            local ref=sys:Conv_SoftObjPathToSoftObjRef(sys:MakeSoftObjectPath(path))
            local parent=sys:LoadAsset_Blocking(ref)
            assert(valid(parent) and parent:GetFullName()=='Material '..path,'studio_material_missing')
            materials[name]=keep(parent)
        end
        local lib=StaticFindObject('/Script/Engine.Default__KismetMaterialLibrary')
        local mid=lib:CreateDynamicMaterialInstance(component,materials[name],FName('None'),0)
        assert(valid(mid),'studio_material_instance')
        mid:SetVectorParameterValue(FName('StudioBase'),color(design.base))
        mid:SetVectorParameterValue(FName('StudioAccent'),color(design.accent))
        mid:SetScalarParameterValue(FName('StudioMetallic'),design.metal)
        mid:SetScalarParameterValue(FName('StudioRoughness'),0.62-0.4*design.metal)
        mid:SetScalarParameterValue(FName('StudioGlow'),design.glow*2)
        mid:SetScalarParameterValue(FName('StudioDecal'),design.decal)
        return mid
    end

    local function restore(entry)
        local part=entry.component
        if valid(part) and same(part:GetOwner(),entry.pawn) and part:GetNumMaterials()>0
           and same(part:GetMaterial(0),entry.mid) then
            local current=same(part:GetSkeletalMeshAsset(),entry.mesh)
            part:SetMaterial(0,current and valid(entry.stock) and entry.stock or nil)
        end
    end

    local function desire(wanted,pawn,part,choices,first,armor)
        if not valid(part) or not same(part:GetOwner(),pawn) or part:GetNumMaterials()<1 then return end
        local mesh=part:GetSkeletalMeshAsset()
        if not valid(mesh) then return end
        local target
        if armor then
            local weight=armorWeight(pawn)
            if weight then target='armor:'..weight end
        else
            local family=mesh:GetFullName():lower():match('^skeletalmesh /game/weapons/([%w_]+)/')
            local item=weapons[family]
            if family=='minigun' then item=chainByWeight[armorWeight(pawn)] end
            if item then target='weapon:'..item end
        end
        local design=choices[target]
        if design then
            wanted[part:GetAddress()]={component=keep(part),pawn=keep(pawn),mesh=keep(mesh),design=design,first=first}
        end
    end

    -- FIX(weapon-skin-respawn-view) #595
    -- Depends on: The Starter's live view check also gates the private Studio view model.
    -- Snapshot reads run once per second. Retire just the projected material on the next
    -- game frame, even when there is no replacement pawn to drive another snapshot.
    local function watchProjection(pc,world,address,entry)
        local function frame()
            if painted[address]~=entry then return end
            local ok,why=pcall(function()
                if valid(pc) and same(pc:GetWorld(),world) and same(pc.Pawn,entry.pawn)
                    and same(entry.pawn.FP_Gun,entry.component)
                    and same(entry.component:GetSkeletalMeshAsset(),entry.mesh)
                    and same(entry.component:GetMaterial(0),entry.mid) and weaponView(pc,world)=='first' then
                    ExecuteInGameThreadAfterFrames(1,frame)
                    return
                end
                restore(entry)
                painted[address]=nil
            end)
            if not ok then
                pcall(restore,entry)
                painted[address]=nil
                report('STUDIO_VIEW_UNAVAILABLE|'..tostring(why):sub(1,140))
            end
        end
        ExecuteInGameThreadAfterFrames(1,frame)
    end

    local function update(pc,world,playing)
        local personal=playing and parse('studio-local.txt',true).self or nil
        local remote=parse('studio-remote.txt',false)
        local wanted,candidates={},{}
        if personal or next(remote) then
            for _,pawn in ipairs(FindAllOf('ValCharacter') or {}) do
                if valid(pawn) and same(pawn:GetWorld(),world) and pawn.bInitialized==true then
                    local ps=pawn.PlayerState
                    if valid(ps) and same(ps:GetWorld(),world) and ps.r_bDead==false and ps:IsABot()==false then
                        local id=ps:GetPlayerId()
                        if candidates[id]==nil then candidates[id]=pawn else candidates[id]=false end
                    end
                end
            end
        end
        for id,pawn in pairs(candidates) do
            if pawn then
                local mine=playing and same(pawn,pc.Pawn)
                local choices=remote[id]
                if mine then choices=personal end
                if choices then
                    local gun=pawn:GetGunMesh3P()
                    -- FIX(world-weapon-skin-alignment) #588
                    -- Depends on: The active camera selects the material if both views use the same component.
                    local first=mine and weaponView(pc,world)=='first'
                    if first then desire(wanted,pawn,pawn.FP_Gun,choices,true,false) end
                    if not first or not same(gun,pawn.FP_Gun) then
                        desire(wanted,pawn,gun,choices,false,false)
                    end
                    desire(wanted,pawn,pawn:GetMesh3P(),choices,false,true)
                end
            end
        end
        for address,entry in pairs(painted) do
            local nextPaint=wanted[address]
            if nextPaint and entry.first==nextPaint.first and entry.design.key==nextPaint.design.key
               and same(entry.pawn,nextPaint.pawn)
               and same(entry.mesh,nextPaint.mesh) and same(entry.component,nextPaint.component)
               and same(entry.component:GetMaterial(0),entry.mid) then
                wanted[address]=nil
            else
                restore(entry)
                painted[address]=nil
            end
        end
        for address,entry in pairs(wanted) do
            -- Slot zero only. Keep ammo counters and all other slots under native control.
            local part=entry.component
            entry.stock=keep(part:GetMaterial(0))
            if valid(entry.stock) then
                entry.mid=keep(material(part,entry.design,entry.first))
                painted[address]=entry
                part:SetMaterial(0,entry.mid)
                assert(same(part:GetMaterial(0),entry.mid),'studio_material_readback')
                if entry.first then watchProjection(pc,world,address,entry) end
            end
        end
    end

    local disabled=false
    return function(pc,world,playing)
        if disabled then return end
        local now=os.time()
        if lastCheck==now and same(previousWorld,world) then return end
        previousWorld,lastCheck=world,now
        local ok,why=pcall(update,pc,world,playing)
        if not ok then
            for _,entry in pairs(painted) do pcall(restore,entry) end
            painted,disabled={},true
            report('STUDIO_MATERIAL_UNAVAILABLE|'..tostring(why):sub(1,140))
        end
    end
end
