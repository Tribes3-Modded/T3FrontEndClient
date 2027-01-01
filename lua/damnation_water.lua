-- Client-local splashes for map-authored liquids and collidable community water.
local INTERVAL_MS = 50
local SPLASH_SECONDS = 0.85
local MIN_SPEED = 350 -- cm/s
local WATER_LANDING_SPEED = 120

local function contact(previous, current, surface, dt, exit_audio)
    local before = previous.Z - surface.z
    local after = current.Z - surface.z
    local change = after - before
    local direction = before < 0 and 'exit' or 'enter'
    local threshold = surface.profile and (direction=='exit' and surface.profile.exit or surface.profile.minimum)
        or surface.minimum or MIN_SPEED
    if dt<=0 then return end
    local visual=math.abs(change)>=threshold*dt
    if not visual and not (exit_audio and direction=='exit' and not surface.ski) then return end
    if surface.ski then
        -- The capsule stops above the plane when it contacts the ski surface.
        if before <= 28 or after > 28 then return end
    elseif (before >= 0) == (after >= 0) then
        return
    end
    local alpha = math.max(0, math.min(1, -before / change))
    local x = previous.X + (current.X - previous.X) * alpha
    local y = previous.Y + (current.Y - previous.Y) * alpha
    if x < surface.xmin or x > surface.xmax or y < surface.ymin or y > surface.ymax then return end
    return x, y, math.abs(change) / dt, direction, visual
end

-- FIX(tagged-water-layout) #738: identify the legacy splash pool by its complete set of tags.
-- Depends on: 12 splash actors and 77 surfaces in this world. An authored liquids list takes priority.
local function discover_tagged(world, valid, actors)
    if #actors < 12 then return end
    local surfaces, slots = {}, {}
    local function visit(items, callback)
        for _, actor in ipairs(items) do
            if valid(actor) and actor:GetWorld():GetAddress() == world:GetAddress() then
                local tags = actor.Tags
                if tags then
                    -- A second matching tag on one actor cannot supply a missing slot or surface.
                    local counted = false
                    tags:ForEach(function(_, tag)
                        if not counted then counted = callback(actor, tag:get():ToString()) end
                    end)
                end
            end
        end
    end
    visit(actors, function(actor, tag)
        if tag == 'DamnationSplash' then
            slots[#slots + 1] = {actor=actor}
            return true
        elseif tag:match('^DamnationSkiWater%d%d$') then
            local p = actor:K2_GetActorLocation()
            -- Each original lake lies within its 2150.4 m terrain tile.
            surfaces[#surfaces + 1] = {ski=actor.StaticMeshComponent, z=p.Z,
                xmin=p.X-107520, xmax=p.X+107520, ymin=p.Y-107520, ymax=p.Y+107520}
            return true
        end
    end)
    if #slots ~= 12 then return end
    visit(FindAllOf('WaterBodyCustom') or {}, function(actor, tag)
        local width, length = tag:match('^DamnationBasin:(%d+):(%d+)$')
        if width then
            local p = actor:K2_GetActorLocation()
            surfaces[#surfaces + 1] = {z=p.Z, xmin=p.X, xmax=p.X+tonumber(width),
                ymin=p.Y-tonumber(length), ymax=p.Y}
            return true
        end
    end)
    if #surfaces ~= 77 then return end
    return surfaces, slots
end

local water_materials = {
    ['/Game/Community/Stonehenge/Wildlands2026/Materials/M_Lake.M_Lake']=true,
    ['/Game/Community/Biomes2026/Materials/M_Scarabrae_Lake.M_Scarabrae_Lake']=true,
    ['/Game/Community/Biomes2026/Materials/M_Snowblind_Lake.M_Snowblind_Lake']=true,
    ['/Game/Community/Rollercoaster/Oasis2026/Materials/M_OasisWater.M_OasisWater']=true,
    ['/Game/Community/Damnation2026Shoreline/M_Damnation_LakeSurface.M_Damnation_LakeSurface']=true,
    ['/Game/Community/Damnation2026WaterMotion/M_Damnation_AnimatedWater.M_Damnation_AnimatedWater']=true,
    ['/Game/Community/RaindanceT2/Edition2026/Water/M_RT2_Water.M_RT2_Water']=
        '/Game/Community/RaindanceT2/Edition2026/Water/SM_RT2_WaterSurface.SM_RT2_WaterSurface',
}

local function object_path(object, valid)
    if valid(object) then return object:GetFullName():match('%S+$') end
end

local function discover_water(world, valid, actors)
    local system=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
    if not valid(system) then return end
    local surfaces={}
    for _,actor in ipairs(actors) do
        if valid(actor) and actor:GetWorld():GetAddress()==world:GetAddress() then
            local mesh=actor.StaticMeshComponent
            if valid(mesh) then
                local water=water_materials[object_path(mesh:GetMaterial(0),valid)]
                local collision=water and mesh:GetCollisionEnabled()~=0
                local sheet=type(water)=='string' and water==object_path(mesh.StaticMesh,valid)
                if collision or sheet then
                    local origin,extent={},{}
                    system:GetComponentBounds(mesh,origin,extent,{})
                    origin,extent=origin.Origin or origin,extent.BoxExtent or extent
                    -- The authored rectangular sheet has no gameplay collision. Only
                    -- accept it as a crossing plane when its bounds are horizontal.
                    if extent.X and extent.Y and extent.X>0 and extent.Y>0 and (collision or extent.Z<=1) then
                        surfaces[#surfaces+1]={ski=collision and mesh or nil,z=origin.Z+extent.Z,minimum=WATER_LANDING_SPEED,
                            xmin=origin.X-extent.X,xmax=origin.X+extent.X,
                            ymin=origin.Y-extent.Y,ymax=origin.Y+extent.Y}
                    end
                end
            end
        end
    end
    if #surfaces>0 then return surfaces,{} end
end

-- Native movement samples drive local, map-authored liquid effects.
local defaults = {
    minimum=367.5, medium=735, hard=2205, exit=367.5, inner=1500, range=10000,
    cooldown=.20, life=.85, gain={easy=.50, medium=.71, hard=.89, exit=.42},
    vfx={scale={easy=.7,medium=1,hard=1.4,exit=.6}},
    sounds={}, pitch_jitter=.06, volume_jitter=.10,
}
local land_water='/Game/Audio/SFX/PC/Player_Movement/Player_Land/Waves/Land_Water/'
local stock_water = {
    inner=defaults.inner,range=defaults.range,gain=defaults.gain,
    pitch_jitter=defaults.pitch_jitter,volume_jitter=defaults.volume_jitter,
    medium=735,hard=2205,
    sounds={easy=land_water..'Land_Water_01.Land_Water_01',
            medium=land_water..'Land_Water_02.Land_Water_02',
            hard=land_water..'Land_Water_03.Land_Water_03',
            exit=land_water..'Land_Water_01.Land_Water_01'},
}
local stock_splash='/Game/VFX/Abilities/Sprint/NS_Sprint_Footstep_WaterSplash_A.NS_Sprint_Footstep_WaterSplash_A'
local bounds = {
    minimum={1,10000}, medium={1,10000}, hard={1,10000}, exit={1,10000},
    inner={0,30000}, range={1,30000}, cooldown={.05,2}, life={.2,3},
    pitch_jitter={0,.25}, volume_jitter={0,.25},
}
local tiers = {easy=true,medium=true,hard=true,exit=true}
local armors = {light=true,medium=true,heavy=true}

-- Speed gates are the T2 values at the 1.05 cm-per-unit scale: splash 4 m/s, medium 10,
-- hard 20, exit only above 5 m/s. Starter resolves the verified pack's cue bindings.
local t2_timing = {minimum=420, medium=1050, hard=2100, exit=525}

-- Pick a tier's sound for an armor weight. A tier entry is an asset path or a table keyed by
-- light/medium/heavy; a missing weight uses medium.
local function pick_sound(sounds, tier, armor)
    local entry=sounds and sounds[tier]
    if type(entry)=='table' then return entry[armor] or entry.medium end
    return entry
end

-- Armor weight of a pawn from its class name. Rules map a weight to name fragments; the
-- descriptor may supply armor_classes = {light={'...'}, ...}. Unknown classes count as medium
-- and are reported once so the rules can be filled in from logs.
local DEFAULT_ARMOR_RULES = {light={'light'}, medium={'medium'}, heavy={'heavy'}}
local function armor_weight(class_name, rules, report, seen)
    local name=tostring(class_name or ''):lower()
    for _,weight in ipairs({'heavy','medium','light'}) do
        for _,fragment in ipairs(rules[weight] or {}) do
            if fragment~='' and name:find(fragment:lower(),1,true) then return weight end
        end
    end
    if seen and name~='' and not seen[name] then
        seen[name]=true
        report('LIQUID_ARMOR_UNRESOLVED|class='..name:sub(1,160))
    end
    return 'medium'
end

local function finite(n)
    return type(n)=='number' and n>-math.huge and n<math.huge
end

local function asset_path(path)
    assert(type(path)=='string' and #path<=240 and path:match('^/Game/Community/[%w_/]+%.[%w_]+$'),
           'liquid_asset_path_invalid')
    return path
end

local function merge_profile(base, patch)
    assert(type(patch)=='table','liquid_profile_table_required')
    local result={}
    for key,value in pairs(base) do result[key]=value end
    for key,value in pairs(patch) do
        local range=bounds[key]
        if range then
            assert(finite(value) and value>=range[1] and value<=range[2],'liquid_profile_number_invalid:'..key)
            result[key]=value
        elseif key=='vfx' then
            assert(type(value)=='table' and type(value.scale)=='table','liquid_vfx_scale_required')
            local scale={}
            for tier,n in pairs(result.vfx.scale) do scale[tier]=n end
            for tier,n in pairs(value.scale) do
                assert(tiers[tier] and finite(n) and n>0 and n<=10,'liquid_vfx_scale_invalid')
                scale[tier]=n
            end
            result.vfx={scale=scale}
        elseif key=='sounds' or key=='gain' then
            assert(type(value)=='table','liquid_profile_tiers_required')
            local parts={}
            for tier,entry in pairs(result[key]) do parts[tier]=entry end
            for tier,entry in pairs(value) do
                assert(tiers[tier],'liquid_profile_tier_unknown')
                if key=='sounds' and type(entry)=='table' then
                    -- Weight-level merge: an override names only the weights it changes; the
                    -- rest keep the tier's previous sound (a single path counts for every weight).
                    local weights={}
                    local previous=parts[tier]
                    for weight in pairs(armors) do
                        weights[weight]=type(previous)=='table' and previous[weight] or previous
                    end
                    for weight,path in pairs(entry) do
                        assert(armors[weight],'liquid_profile_armor_unknown')
                        weights[weight]=asset_path(path)
                    end
                    assert(next(weights)~=nil,'liquid_profile_armor_sounds_required')
                    parts[tier]=weights
                elseif key=='sounds' then
                    parts[tier]=asset_path(entry)
                else
                    assert(finite(entry) and entry>=0 and entry<=1,'liquid_profile_gain_invalid')
                    parts[tier]=entry
                end
            end
            result[key]=parts
        elseif key=='attenuation' or key=='concurrency' then
            result[key]=asset_path(value)
        else
            error('liquid_profile_field_unknown:'..tostring(key))
        end
    end
    if patch.inner or patch.range or patch.attenuation then result.authored_range=true end
    assert(result.minimum<=result.medium and result.medium<=result.hard and result.inner<result.range,
           'liquid_profile_threshold_order')
    return result
end

local function named(value)
    return type(value)=='string' and #value<=64 and value:match('^[%w_]+$')
end

local function count_list(values,limit)
    assert(type(values)=='table','liquid_list_required')
    local count=0
    for i in pairs(values) do
        assert(type(i)=='number' and i%1==0 and i>=1 and i<=limit,'liquid_list_out_of_bounds')
        count=count+1
    end
    for n=1,count do assert(values[n]~=nil,'liquid_list_not_contiguous') end
    return count
end

local function liquid_profiles(packs, report, sound_set)
    local base=sound_set=='T2' and merge_profile(defaults,t2_timing) or defaults
    local profiles={stagnant_water=base,river_water=base,lava=base}
    if packs==nil then return profiles end
    local ok,count=pcall(count_list,packs,8)
    if not ok then report('LIQUID_PROFILE_SKIPPED|'..tostring(count));return profiles end
    for i=1,count do
        local pack=packs[i]
        local loaded,problem=pcall(function()
            assert(type(pack)=='table' and pack.format==1 and type(pack.profiles)=='table','liquid_profile_pack_invalid')
            local pending={}
            local entries=0
            for name,value in pairs(pack.profiles) do
                entries=entries+1
                assert(entries<=16 and named(name),'liquid_profile_pack_entry_invalid')
                pending[name]=merge_profile(profiles[name] or defaults,value)
            end
            for name,value in pairs(pending) do profiles[name]=value end
        end)
        if not loaded then report('LIQUID_PROFILE_SKIPPED|pack='..i..'|'..tostring(problem)) end
    end
    return profiles
end

-- FIX(liquid-surface-id) #1169: keep the exact surface ID for duplicate checks and splash reports.
-- Depends on: authored IDs allowing up to 40 ASCII letters, digits, underscores or hyphens.
local function liquid_id(value)
    return named(value) or (type(value)=='string' and #value<=40 and value:match('^[A-Za-z0-9_%-]+$'))
end

local function authored_surface(item,profiles)
    assert(type(item)=='table' and liquid_id(item.id) and named(item.splash_pool_tag),'liquid_identity_invalid')
    local profile=assert(profiles[item.liquid_type],'liquid_type_unknown')
    local lo,hi,z=item.box_min_cm,item.box_max_cm,item.surface_z_cm
    assert(count_list(lo,3)==3 and count_list(hi,3)==3 and finite(z),'liquid_bounds_invalid')
    for i=1,3 do assert(finite(lo[i]) and finite(hi[i]) and lo[i]<hi[i],'liquid_box_invalid') end
    assert(z>=lo[3] and z<=hi[3],'liquid_surface_outside_box')
    local tint
    if item.tint~=nil then
        assert(count_list(item.tint,3)==3,'liquid_tint_invalid')
        for _,v in ipairs(item.tint) do assert(finite(v) and v>=0 and v<=1,'liquid_tint_out_of_range') end
        tint={R=item.tint[1],G=item.tint[2],B=item.tint[3],A=1}
    end
    -- The first Quagmire cook carries map-local wave assets until the shared
    -- profile pack supplies its own paths. Map overrides always apply last.
    -- They stay available as a fallback when the selected pack's waves are not cooked.
    local local_sounds
    if type(item.proposed_global_assets)=='table' and item.proposed_global_assets.sounds~=nil then
        local_sounds=merge_profile(defaults,{sounds=item.proposed_global_assets.sounds}).sounds
        profile=merge_profile(profile,{})
        local shared_sounds=profile.sounds
        profile.sounds=local_sounds
        profile=merge_profile(profile,{sounds=shared_sounds})
    end
    if item.overrides~=nil then profile=merge_profile(profile,item.overrides) end
    local water=item.liquid_type=='stagnant_water' or item.liquid_type=='river_water'
    return {id=item.id,tag=item.splash_pool_tag,xmin=lo[1],xmax=hi[1],ymin=lo[2],ymax=hi[2],zmin=lo[3],z=z,water=water,
            profile=profile,tint=tint,local_sounds=local_sounds,liquid_type=item.liquid_type}
end

local function armor_rules(descriptor)
    local rules=DEFAULT_ARMOR_RULES
    if type(descriptor.armor_classes)=='table' then
        rules={}
        for weight,fragments in pairs(descriptor.armor_classes) do
            assert(armors[weight] and count_list(fragments,16)>=0,'liquid_armor_classes_invalid')
            rules[weight]={}
            for i,fragment in ipairs(fragments) do
                assert(type(fragment)=='string' and #fragment>0 and #fragment<=64,'liquid_armor_class_invalid')
                rules[weight][i]=fragment
            end
        end
    end
    return rules
end

local function discover_authored(descriptor,world,valid,report)
    local profiles=liquid_profiles(descriptor.liquid_profile_packs,report,descriptor.sound_set)
    report('LIQUID_SOUND_SET|map='..tostring(descriptor.name)..'|set='..tostring(descriptor.sound_set or 'retail_T3'))
    local count=count_list(descriptor.liquids,32)
    local surfaces,allSlots,pools,ids={},{},{},{}
    for i=1,count do
        local ok,row=pcall(authored_surface,descriptor.liquids[i],profiles)
        if ok and not ids[row.id] then
            ids[row.id]=true
            pools[row.tag]=pools[row.tag] or {next=0,slots={}}
            row.pool=pools[row.tag]
            surfaces[#surfaces+1]=row
        else
            report('LIQUID_ENTRY_SKIPPED|index='..i..'|'..(ok and 'duplicate id' or tostring(row)))
        end
    end
    if #surfaces==0 then return end
    for _,actor in ipairs(FindAllOf('StaticMeshActor') or {}) do
        if valid(actor) and not actor.bReplicates and actor:GetWorld():GetAddress()==world:GetAddress() then
            local mesh=actor.StaticMeshComponent
            if valid(mesh) and mesh:GetCollisionEnabled()==0 then
                local owned=false
                actor.Tags:ForEach(function(_,tag)
                    local pool=pools[tag:get():ToString()]
                    if not owned and pool and #pool.slots<64 then
                        local slot={actor=actor}
                        pool.slots[#pool.slots+1]=slot
                        allSlots[#allSlots+1]=slot
                        owned=true
                    end
                end)
            end
        end
    end
    for tag,pool in pairs(pools) do
        if #pool.slots==0 then report('LIQUID_POOL_UNAVAILABLE|tag='..tag) end
    end
    return surfaces,allSlots
end

local function splash_tier(profile,speed,direction)
    if direction=='exit' then return 'exit' end
    if speed>=profile.hard then return 'hard' end
    if speed>=profile.medium then return 'medium' end
    return 'easy'
end

local function asset_loader(valid,report,load_asset,keep_sound)
    load_asset=load_asset or LoadAsset
    local unavailable={}
    return function(path, expected)
        if not path then return end
        local key=expected..'|'..path
        if unavailable[key] then return end
        local class=StaticFindObject(expected)
        if not valid(class) then return end
        local asset=StaticFindObject(path)
        if not valid(asset) then
            local ok,loaded=pcall(load_asset,path)
            asset=ok and loaded or nil
        end
        if valid(asset) and asset:IsA(class) then
            if keep_sound and expected=='/Script/Engine.SoundBase' then keep_sound(path,asset) end
            return asset
        end
        unavailable[key]=true
        report('LIQUID_ASSET_UNAVAILABLE|'..path)
    end
end

-- FIX(map-sound-assets-kept) T3FrontEndClient#1059: a Lua reference does not keep an engine object. A wave nothing
-- else holds was collected after it played, and its next play loaded its package again on the game thread, inside
-- the once-a-second client tick (about 20 ms in that frame, once a second on maps with placed sounds). Each sound
-- this module loads is held by the Sound property of one idle AudioComponent on the match's game state, so it loads
-- once per match. A holder is never played and never active, so it takes no voice. The game state belongs to one
-- world (a client never carries it into the next map, unlike its PlayerController), so the holders go with it when
-- the map changes or the match ends. When another game state takes over, every old holder that is still the same
-- object lets go of its sound and is destroyed, and the new one starts a new set and a new count. At
-- MAX_KEPT_SOUNDS holders no more are made (named once): further sounds load as before. A failed holder stops
-- keeping until the next game state. Any other fault in keeping never stops the sound. Faults are named once.
-- Depends on: every sound this module plays going through asset_loader; UAudioComponent.Sound being a strong
-- reference; valid() refusing a kept object once it is gone (kept-object-identity).
local MAX_KEPT_SOUNDS=512
local function sound_keeper(valid,report,keep)
    keep=keep or function(o) return o end
    local holders,owner,count,full,failed={},nil,0,false,false
    local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
    local function holds(component,asset) return valid(component) and same(component.Sound,asset) end
    local function release()
        for _,holder in pairs(holders) do
            if valid(holder) then
                pcall(holder.SetSound,holder,nil)
                pcall(holder.K2_DestroyComponent,holder,holder)
            end
        end
        holders,owner,count,full,failed={},nil,0,false,false
    end
    local broken=false
    local function unavailable(err)
        if not broken then broken=true;report('MAP_SOUNDS_KEEP_UNAVAILABLE|'..tostring(err):sub(1,200)) end
    end
    local function keep_one(gs,path,asset)
        if not valid(gs) or not valid(asset) then return end
        if not same(owner,gs) then release();owner=keep(gs) end
        if failed or holds(holders[path],asset) then return end
        if count>=MAX_KEPT_SOUNDS then
            if not full then full=true;report('MAP_SOUNDS_KEEP_FULL|count='..count) end
            return
        end
        local ok,component=pcall(function()
            local c=gs:AddComponentByClass(StaticFindObject('/Script/Engine.AudioComponent'),true,
                {Rotation={X=0,Y=0,Z=0,W=1},Translation={X=0,Y=0,Z=0},Scale3D={X=1,Y=1,Z=1}},false)
            assert(valid(c) and same(c:GetOwner(),gs),'sound_holder_unavailable')
            c.bAutoActivate=false
            c:SetSound(asset)
            assert(holds(c,asset) and not c:IsPlaying(),'sound_holder_not_set')
            return c
        end)
        if not ok then failed=true;unavailable(component);return end
        holders[path],count=keep(component),count+1
    end
    return function(gs,path,asset)
        -- Keeping never stands in the way of the sound itself: any other fault is named and the sound plays.
        local ok,err=pcall(keep_one,gs,path,asset)
        if not ok then unavailable(err) end
    end
end

local function spatial_audio(valid,report,load)
    return function(gameplay,context,pc,profile,tier,location,rotation,fallback_sound,armor,candidates,pack_only,t2_water)
        local camera=valid(pc) and pc.PlayerCameraManager
        if not valid(camera) then return end
        local listener=camera:GetCameraLocation()
        local dx,dy,dz=listener.X-location.X,listener.Y-location.Y,listener.Z-location.Z
        local distance=math.sqrt(dx*dx+dy*dy+dz*dz)
        local inner,outer=profile.inner,profile.range
        if t2_water and not profile.authored_range then
            -- T2 AudioClose3d, except light hard entry uses AudioDefault3d.
            -- Convert metres at the same 1.05 scale as player movement.
            if tier=='hard' and armor=='light' then inner,outer=2100,10500
            else inner,outer=1050,6300 end
        end
        if distance>=outer then return end
        local sound,spec
        for _,candidate in ipairs(candidates or {}) do
            sound=load(candidate.asset,'/Script/Engine.SoundBase')
            if sound then spec=candidate;break end
        end
        if not sound and not pack_only then
            sound=load(pick_sound(profile.sounds,tier,armor),'/Script/Engine.SoundBase')
                or load(fallback_sound,'/Script/Engine.SoundBase')
        end
        if not sound then return end
        local attenuation=(spec and load(spec.attenuation,'/Script/Engine.SoundAttenuation'))
            or load(profile.attenuation,'/Script/Engine.SoundAttenuation')
        local concurrency=load(profile.concurrency,'/Script/Engine.SoundConcurrency')
        local range_gain=attenuation and 1 or math.min(1,(outer-distance)/(outer-inner))
        local gain,base_pitch=profile.gain[tier],1
        local volume_jitter,pitch_jitter=profile.volume_jitter,profile.pitch_jitter
        if spec then
            gain,base_pitch=gain*spec.volume,spec.pitch
            volume_jitter,pitch_jitter=spec.volume_jitter or 0,spec.pitch_jitter or 0
        end
        local volume=gain*range_gain*(1+volume_jitter*(2*math.random()-1))
        local pitch=math.max(0.1,math.min(4,base_pitch*(1+pitch_jitter*(2*math.random()-1))))
        local start_time=tier=='exit' and spec and spec.start_time or 0
        local ok,component=pcall(gameplay.SpawnSoundAtLocation,gameplay,context,sound,location,rotation,
                                 volume,pitch,start_time,attenuation,concurrency,true)
        if not ok then report('LIQUID_AUDIO_ERROR|'..tostring(component)) end
        return ok and valid(component)
    end
end

local function play_stock_splash(valid,report,load,context,location,rotation,size)
    local fx=load(stock_splash,'/Script/Niagara.NiagaraSystem')
    local niagara=StaticFindObject('/Script/Niagara.Default__NiagaraFunctionLibrary')
    if fx and valid(niagara) then
        local ok,component=pcall(function()
            return niagara:SpawnSystemAtLocation(context,fx,location,rotation,
                {X=size,Y=size,Z=size},true,true,0,true)
        end)
        if not ok then report('WATER_SPLASH_FX_ERROR|'..tostring(component)) end
        return ok and valid(component)
    end
end

-- FIX(sound-objects-held) T3FrontEndClient#922: an engine object a sound player keeps from one tick to a later one
-- (a spawned sound component, the game state) is used only while it is still that object: valid and with the same
-- full name, as runtime-fixes/vehicle_audio.lua does. A wave that ends destroys its component, and a collected
-- object's slot can come back as another object that valid() accepts (T3BackEndServer#1248); such a voice counts as
-- ended and is never called.
-- Depends on: full object names being unique; every kept component going through keep() and every use through held().
local function held_objects(valid)
    local function full_name(o)
        local ok,n=pcall(function() return o:GetFullName() end)
        return ok and type(n)=='string' and n or nil
    end
    local function keep(o)
        local n=valid(o) and full_name(o)
        if n then return {o=o,name=n} end
    end
    local function held(k)
        if type(k)=='table' and valid(k.o) and full_name(k.o)==k.name then return k.o end
    end
    return keep,held
end

-- FIX(map-sound-priority) T3FrontEndClient#945: placed map sounds ask the engine for a voice at a priority below the
-- game's own sounds. A TA map has about 100 looping sounds in range at its busiest spots and the game has 32 voices,
-- so when they run short, map ambience gives way first and weapon, flag and vehicle sounds keep playing. UE weighs
-- each voice by final volume x Priority (UE 5.3 Audio.cpp:1070-1090, AudioDevice.cpp:4183-4277). A component uses its
-- own Priority only with bOverridePriority, read at Play (AudioComponent.cpp:736-742), so it is set on the spawned
-- component and Play(0) restarts it in the same call; a restart keeps an auto-destroy component and the same object
-- (AudioComponent.cpp:652-664). Only our components change, never a sound asset, so vehicle, weapon, music and splash
-- sounds from the same packs keep theirs (the engine default 1.0, SoundBase.cpp:16). 0.1 is our own number: a game
-- sound at 1.0 loses a voice to a map sound only when it is over 20 dB quieter at the listener.
-- Depends on: the map players spawning through SpawnSoundAtLocation/SpawnSound2D; T3's own sounds left at 1.0 or above.
local MAP_SOUND_PRIORITY=0.1
local function lower_priority(component)
    return pcall(function()
        component.bOverridePriority=true
        component.Priority=MAP_SOUND_PRIORITY
        component:Play(0)
    end)
end

-- FIX(map-room-acoustics) #901: only placed voices cross room boundaries. The emitter's room contributes
-- interior settings, the listener's exterior settings. Multiply gains and use the lower cutoff (UE 5.3
-- ActiveSound.cpp:1311-1356). Start a new fade from the current value, including on a quick reversal.
-- Depends on: map_zone_player returning the same priority winner for the camera and each fixed emitter.
-- UE 5.3 AudioVolume.cpp:31-46 converts legacy normalized filters. 1 is the original
-- neutral default. AudioMixerCore/AudioDefines.h defines MAX_FILTER_FREQUENCY as 20000 Hz.
local function cutoff(v)
    if v==1 then return 20000 end
    if v>1 then return math.max(20,v) end
    return math.max(20,40000*math.sin(math.pi*v/8))
end
local function room_value(a,b,start,seconds,t)
    if seconds<=0 then return b end
    return a+(b-a)*math.min(1,math.max(0,(t-start)/seconds))
end
local function room_ramp(side,zone,prefix,at,now,sampled)
    local settings=zone and zone.interior or nil
    if not settings and not side then return nil,1,20000 end
    if not side or side.settings~=settings then
        local times=settings or side.settings
        local volume=settings and settings[prefix..'_volume'] or 1
        local hz=settings and cutoff(settings[prefix..'_lpf']) or 20000
        local from,previous=volume,hz
        if side then
            from=room_value(side.from,side.volume,side.at,side.duration,at)
            previous=room_value(side.previous,side.hz,side.at,side.filter_time,at)
        elseif sampled then
            from,previous=1,20000
        end
        side={settings=settings,from=from,previous=previous,volume=volume,hz=hz,at=at,
              duration=times[prefix..'_time_s'],filter_time=times[prefix..'_lpf_time_s']}
    end
    return side,room_value(side.from,side.volume,side.at,side.duration,now),
        room_value(side.previous,side.hz,side.at,side.filter_time,now)
end
local function room_mix(voice,rooms,row,now)
    if rooms[row]==nil then return 1 end
    local source,listener=rooms[row],rooms.listener
    if source==listener then source,listener=false,false end
    local inside,inside_hz,outside,outside_hz
    voice.interior,inside,inside_hz=room_ramp(voice.interior,source,'interior',rooms.changed,now,voice.room_sampled)
    voice.exterior,outside,outside_hz=room_ramp(voice.exterior,listener,'exterior',rooms.changed,now,voice.room_sampled)
    voice.room_sampled=true
    local hz=math.min(inside_hz,outside_hz)
    return inside*outside,hz<20000 and hz or nil
end

-- A missing optional filter leaves volume, playback and all other rows intact. Verify both functions
-- before the first write (UE 5.3 Components/AudioComponent.h:683,689). Never filter a pack asset.
local function room_filter(env,name_once,held)
    local supported
    return function(state,kept,hz)
        if state.cutoff==hz or supported==false then return end
        if supported==nil then
            supported=pcall(function()
                env.signature('/Script/Engine.AudioComponent:SetLowPassFilterEnabled',
                    {{'InLowPassFilterEnabled','BoolProperty',0}})
                env.signature('/Script/Engine.AudioComponent:SetLowPassFilterFrequency',
                    {{'InLowPassFilterFrequency','FloatProperty',0}})
            end)
        end
        local ok=supported and pcall(function()
            if hz then
                held(kept):SetLowPassFilterFrequency(hz)
                if not state.cutoff then held(kept):SetLowPassFilterEnabled(true) end
            else
                held(kept):SetLowPassFilterEnabled(false)
            end
            state.cutoff=hz
        end)
        if not ok then name_once('filter','MAP_ZONES_FILTER_UNAVAILABLE') end
    end
end

local function pack_ambience(env,load)
    local valid,report=env.valid,env.report
    local keep,held=held_objects(valid)
    local world,voices,next_update,available=nil,{},0,nil
    local rotation={Pitch=0,Yaw=0,Roll=0}
    local function stop(voice)
        local c=held(voice.component)
        if c then pcall(c.Stop,c) end
    end
    local function clear()
        for _,voice in pairs(voices) do stop(voice) end
        if world then world,voices,next_update=nil,{},0 end
    end
    local function candidates(row,descriptor)
        if row.event then return descriptor.resolve_sound(row.event) end
        local total=0
        for _,choice in ipairs(row.choices) do total=total+choice.weight end
        local pick=math.random()*total
        local result={}
        for _,choice in ipairs(row.choices) do
            pick=pick-choice.weight
            if pick<=0 then result[1]=choice;break end
        end
        for _,choice in ipairs(row.choices) do
            if choice~=result[1] then result[#result+1]=choice end
        end
        return result
    end
    return function(gs,pc,descriptor)
        local rows=descriptor and descriptor.ambient_sounds
        if not rows or #rows==0 or not valid(pc) then clear();return end
        if available==nil then
            available=pcall(function()
                env.signature('/Script/Engine.AudioComponent:Stop',{})
                env.signature('/Script/Engine.AudioComponent:IsPlaying',{{'ReturnValue','BoolProperty',0}})
                env.signature('/Script/Engine.AudioComponent:SetVolumeMultiplier',{{'NewVolumeMultiplier','FloatProperty',0}})
                env.signature('/Script/Engine.GameStateBase:HasMatchEnded',{{'ReturnValue','BoolProperty',0}})
            end)
        end
        if not available then return end
        local game_world=gs:GetWorld()
        local client_world=pc:GetWorld()
        if not valid(game_world) or not valid(client_world)
            or game_world:GetAddress()~=client_world:GetAddress() then clear();return end
        local current=game_world:GetAddress()
        if world~=current then clear();world=current end
        if gs:HasMatchEnded() then clear();return end
        local info=gs.r_GameplayPhaseInfo
        local tag=info and info.Phase and info.Phase.TagName
        if not tag then return end
        local phase=tag:ToString()
        if phase~='GamePhase.GameplayStartPhase' and phase~='GamePhase.OvertimePhase'
            and phase~='GamePhase.SuddenDeath' then clear();return end
        local now=gs:GetServerWorldTimeSeconds()
        if now<next_update then return end
        next_update=now+0.25
        local camera=pc.PlayerCameraManager
        if not valid(camera) then clear();return end
        local listener=camera:GetCameraLocation()
        local nearest={}
        for index,row in ipairs(rows) do
            local x,y,z=row.x-listener.X,row.y-listener.Y,row.z-listener.Z
            local distance=x*x+y*y+z*z
            if distance < row.radius*row.radius then
                nearest[#nearest+1]={index=index,row=row,squared=distance}
            end
        end
        table.sort(nearest,function(a,b)
            if a.squared==b.squared then return a.index<b.index end
            return a.squared<b.squared
        end)
        local audible={}
        local gameplay=StaticFindObject('/Script/Engine.Default__GameplayStatics')
        if not valid(gameplay) then clear();return end
        for i=1,math.min(#nearest,12) do
            local item=nearest[i]
            local row,index=item.row,item.index
            audible[index]=true
            local voice=voices[index]
            local gain=math.min(1,(row.radius-math.sqrt(item.squared))/(row.radius-row.inner))
            local component=voice and held(voice.component)
            if component and component:IsPlaying() then
                component:SetVolumeMultiplier(gain*voice.volume)
                voice.due=now+2
            elseif not voice or now>=voice.due then
                voice={due=now+5,reported=voice and voice.reported}
                voices[index]=voice
                for _,candidate in ipairs(candidates(row,descriptor) or {}) do
                    local sound=load(candidate.asset,'/Script/Engine.SoundBase')
                    if sound then
                        local volume=candidate.volume or 1
                        local ok,component=pcall(gameplay.SpawnSoundAtLocation,gameplay,gs,sound,
                            {X=row.x,Y=row.y,Z=row.z},rotation,volume*gain,candidate.pitch or 1,0,nil,nil,true)
                        local kept=ok and keep(component)
                        if kept then
                            voice.component,voice.volume,voice.reported=kept,volume,nil
                            break
                        end
                        if not ok and not voice.reported then
                            voice.reported=true
                            report('PACK_AMBIENT_SPAWN_ERROR|index='..index..'|'..tostring(component):sub(1,250))
                        end
                    end
                end
            end
        end
        for index,voice in pairs(voices) do
            if not audible[index] then stop(voice);voices[index]=nil end
        end
    end, clear
end

-- FIX(pack-cue-graph-player) T3FrontEndClient#943: a map row naming a pack cue plays the cue's own graph
-- (client_entry.pack_cue_plan) as UE3 does: each track is a coroutine that yields a wait, a wave to play for its
-- length, a wave to hold (an asset imported looping) or a fork (Mixer, DistanceCrossFade). A waiting cue costs one
-- comparison per update, nothing per frame. A wave due while out of range plays silently (its time still passes, as
-- UE3's virtual sounds). A placed row has no cue cap: TA's MaxConcurrentPlayCount check in the exe belongs to
-- one-shot sounds, and TA's placed ambient sounds save bShouldRemainActiveIfDropped, so only the engine's own voice
-- limit applies and a dropped voice comes back (T3FrontEndClient#943 comment 8116736156). Not proven: whether TA
-- counts out-of-range components against its voices, and TA's MaxChannels.
-- Pitch is held to UE's 0.4..2.0 (UE 5.3 AudioDevice.cpp:398-399, applied at :7274), for play and for play time.
-- All cue voices stop at the match end, a map change and clear(); a kept component goes through keep()/held() (#1248).
-- When the engine's own voice limit refuses or virtualizes a wave, the player sees it as not playing: a one-shot
-- still waits out its length, a held loop is spawned again on a later update while in range.
-- Depends on: client_entry giving descriptor.map_sound_plans only for packs with node_defaults; plan waves marked
-- 'hold' exactly when their asset loops (sound-pack-loop-semantics in the Map Tool).
local function cue_graph(load,keep,held,name_once,filter)
    local function pick(lo,hi) return lo+(hi-lo)*math.random() end
    local function clamp_pitch(p) return math.max(0.4,math.min(2.0,p)) end
    -- UE3 SoundNodeAttenuation: full inside RadiusMin, silent from RadiusMax, the cue's distance model between.
    local function attenuation(att,distance)
        if not att or not att.on or distance<=att.r[1] then return 1 end
        if distance>=att.r[2] or att.r[2]<=att.r[1] then return 0 end
        local f=(distance-att.r[1])/(att.r[2]-att.r[1])
        local m,g=att.m,1-f
        if m=='log' then g=-0.5*math.log(f)
        elseif m=='inverse' then g=0.02/f
        elseif m=='logreverse' then g=1+0.5*math.log(1-f)
        elseif m=='natural' then g=10^(f*att.db/20) end
        return math.max(0,math.min(1,g))
    end
    -- DistanceCrossFade: one input's volume at this distance.
    local function band(xf,distance)
        if not xf then return 1 end
        local b=xf.band
        local g=b[5]*band(xf.outer,distance)  -- a crossfade inside another multiplies
        if distance<b[1] or distance>b[4] then return 0 end
        if distance<b[2] and b[2]>b[1] then g=g*(distance-b[1])/(b[2]-b[1]) end
        if distance>b[3] and b[4]>b[3] then g=g*(b[4]-distance)/(b[4]-b[3]) end
        return g
    end
    local function with(ctx,changes)
        local copy={v=ctx.v,p=ctx.p,att=ctx.att,xf=ctx.xf}
        for k,v in pairs(changes) do copy[k]=v end
        return copy
    end
    -- One pass of a node; true when it took time (played a wave or waited).
    local function run(node,ctx,state)
        local k=node.k
        if k=='wave' then
            coroutine.yield(node.hold and 'hold' or 'play',node,ctx)
            return true
        elseif k=='loop' then
            -- A counted loop plays its count plus the first pass (UE 5.3 SoundNodeLooping.cpp:58).
            local passes=node.n==-1 and math.huge or math.floor(pick(node.n[1],node.n[2]))+1
            local took=false
            local i=0
            while i<passes do
                i=i+1
                if not run(node.c,ctx,state) then break end  -- a pass with nothing to play ends the loop
                took=true
            end
            return took
        elseif k=='delay' then
            local wait=pick(node.lo,node.hi)
            if wait>0 then coroutine.yield('wait',wait) end
            return run(node.c,ctx,state) or wait>0
        elseif k=='rand' then
            local used=state[node] or {}
            state[node]=used
            local total=0
            for i,w in ipairs(node.w) do if not used[i] then total=total+w end end
            if total<=0 then used={};state[node]=used;for _,w in ipairs(node.w) do total=total+w end end
            local roll,chosen=math.random()*total,#node.c
            for i,w in ipairs(node.w) do
                if not used[i] then roll=roll-w;if roll<=0 then chosen=i;break end end
            end
            if node.norep then used[chosen]=true end
            return run(node.c[chosen],ctx,state)
        elseif k=='seq' then
            local took=false
            for i,child in ipairs(node.c) do took=run(child,with(ctx,{v=ctx.v*node.iv[i]}),state) or took end
            return took
        elseif k=='mix' or k=='xfade' then
            local branches={}
            for i,child in ipairs(node.c) do
                branches[i]={node=child,ctx=k=='mix' and with(ctx,{v=ctx.v*node.iv[i]})
                    or with(ctx,{xf={band=node.b[i],outer=ctx.xf}})}
            end
            return coroutine.yield('fork',branches)
        elseif k=='mod' then
            return run(node.c,with(ctx,{v=ctx.v*pick(node.v[1],node.v[2]),p=ctx.p*pick(node.p[1],node.p[2])}),state)
        elseif k=='att' then
            return run(node.c,with(ctx,{att=node}),state)
        end
        return false
    end
    local function track(node,ctx,state,parent,now)
        return {co=coroutine.create(function() return run(node,ctx,state) end),due=now,parent=parent}
    end
    local function level(row,tr,listener)
        if row.everywhere then return 1,true end
        local x,y,z=row.x-listener.X,row.y-listener.Y,row.z-listener.Z
        local distance=math.sqrt(x*x+y*y+z*z)
        local g=attenuation(tr.ctx.att,distance)*band(tr.ctx.xf,distance)
        return g,g>0
    end
    local function stop_track(voice,tr)
        local c=held(tr.comp)
        if c then pcall(c.Stop,c) end
        if tr.comp then
            tr.comp=nil
            voice.live=voice.live-1
        end
    end
    local function spawn(gameplay,gs,row,voice,tr,listener)
        local g,audible=level(row,tr,listener)
        if not audible then return end
        local sound=load(tr.wave.a,'/Script/Engine.SoundBase')
        if not sound then name_once('sound:'..row.id,'MAP_SOUNDS_NO_ASSET|id='..row.id);return end
        -- FIX(pack-wave-gain-once) #943: no wave volume or pitch here; the SoundWave asset carries its own.
        -- Depends on: sound-pack-wave-gain (the pack's waves imported at their own Volume and Pitch).
        local volume=voice.volume*voice.plan.v*tr.ctx.v
        g=g*voice.room_gain
        local pitch=clamp_pitch(voice.pitch*voice.plan.p*tr.ctx.p)
        local ok,component
        if row.everywhere or (tr.ctx.att and not tr.ctx.att.spatial) then
            ok,component=pcall(gameplay.SpawnSound2D,gameplay,gs,sound,volume*g,pitch,0,nil,true,true)
        else
            ok,component=pcall(gameplay.SpawnSoundAtLocation,gameplay,gs,sound,
                {X=row.x,Y=row.y,Z=row.z},{Pitch=0,Yaw=0,Roll=0},volume*g,pitch,0,nil,nil,true)
        end
        local kept=ok and keep(component)
        if not kept then
            if not ok then name_once('spawn:'..row.id,'MAP_SOUNDS_SPAWN_ERROR|id='..row.id..'|'..tostring(component):sub(1,200)) end
            return
        end
        -- As map-sound-priority: a cue row's wave asks for its voice below the game's own sounds, as wave rows do.
        if not lower_priority(component) then name_once('priority','MAP_SOUNDS_PRIORITY_NOT_SET') end
        tr.comp,tr.volume,tr.cutoff=kept,volume,nil
        filter(tr,kept,voice.hz)
        voice.live=voice.live+1
    end
    local finish
    local function advance(gameplay,gs,row,voice,tr,now,listener,...)
        local ok,what,a,b=coroutine.resume(tr.co,...)
        if not ok then
            name_once('cue:'..row.id,'MAP_SOUNDS_CUE_ERROR|id='..row.id..'|'..tostring(what):sub(1,200))
            return finish(gameplay,gs,row,voice,tr,now,listener,false)
        end
        if coroutine.status(tr.co)=='dead' then return finish(gameplay,gs,row,voice,tr,now,listener,what) end
        if what=='wait' then
            tr.due,tr.wave=now+a,nil
        elseif what=='play' or what=='hold' then
            tr.wave,tr.ctx,tr.hold=a,b,what=='hold'
            spawn(gameplay,gs,row,voice,tr,listener)
            local pitch=clamp_pitch(voice.pitch*voice.plan.p*a.tp*b.p)  -- the engine plays at the asset's pitch too
            tr.due=tr.hold and math.huge or now+a.d/pitch
        elseif what=='fork' then
            tr.due,tr.wave,tr.pending,tr.took=math.huge,nil,#a,false
            for _,branch in ipairs(a) do
                local child=track(branch.node,branch.ctx,voice.state,tr,now)
                voice.tracks[#voice.tracks+1]=child
                advance(gameplay,gs,row,voice,child,now,listener)
            end
            if #a==0 then return advance(gameplay,gs,row,voice,tr,now,listener,false) end
        end
    end
    finish=function(gameplay,gs,row,voice,tr,now,listener,took)
        tr.done=true
        stop_track(voice,tr)
        local parent=tr.parent
        if parent then
            parent.took=parent.took or took
            parent.pending=parent.pending-1
            if parent.pending==0 then return advance(gameplay,gs,row,voice,parent,now,listener,parent.took) end
        end
    end
    -- A new cue voice for a row: its own volume and pitch roll, root track due now.
    local function start(row,plan,now,pick_range)
        local voice={event=row.event,plan=plan,state={},tracks={},live=0,wake=now,
            volume=pick_range(row.volume),pitch=pick_range(row.pitch)}
        voice.tracks[1]=track(plan.root,{v=1,p=1},voice.state,nil,now)
        for _,kind in ipairs(plan.passed or {}) do
            name_once('pass:'..kind,'MAP_SOUNDS_CUE_NODE_NOT_MODELLED|kind='..kind)
        end
        return voice
    end
    -- One update of a cue voice: due tracks advance; live components follow the listener's distance.
    local function update(gameplay,gs,row,voice,now,listener,gain,hz)
        voice.room_gain,voice.hz=gain,hz
        if voice.live>0 or voice.holding then
            voice.holding=false
            for _,tr in ipairs(voice.tracks) do
                if not tr.done and tr.wave then
                    local c=held(tr.comp)
                    if tr.comp and not (c and c:IsPlaying()) then stop_track(voice,tr);c=nil end
                    if c then
                        local g,audible=level(row,tr,listener)
                        if audible then
                            c:SetVolumeMultiplier(g*tr.volume*voice.room_gain)
                            filter(tr,tr.comp,voice.hz)
                        else stop_track(voice,tr) end
                    elseif tr.hold then
                        spawn(gameplay,gs,row,voice,tr,listener)  -- a held loop comes back in range
                    end
                    if tr.hold then voice.holding=true end
                end
            end
        end
        if now<voice.wake then return end
        local i=1
        while i<=#voice.tracks do
            local tr=voice.tracks[i]
            if not tr.done and now>=tr.due then
                if tr.wave and not tr.hold then stop_track(voice,tr) end  -- its time is over
                advance(gameplay,gs,row,voice,tr,now,listener)
            end
            i=i+1
        end
        local wake,kept=math.huge,{}
        for _,tr in ipairs(voice.tracks) do
            if not tr.done then
                kept[#kept+1]=tr
                if tr.due<wake then wake=tr.due end
                if tr.hold then voice.holding=true end
            end
        end
        voice.tracks,voice.wake=kept,wake
    end
    local function stop(voice)
        for _,tr in ipairs(voice.tracks) do stop_track(voice,tr) end
        voice.tracks,voice.wake,voice.holding={},math.huge,false
    end
    local function reset() end
    return start,update,stop,reset
end

-- Placed map sounds from the map's sounds.json (T3BackEndServer#657, step 2). client_entry turns the checked file
-- into descriptor.map_sounds rows; each plays whenever its map's world is loaded (TA bAutoPlay, a T2 mission's
-- emitters), at its own position, volume, pitch and play rule, faded over its own inner and outer distance. No voice
-- limit of our own: the engine's limit chooses.
-- FIX(map-sounds-stop-on-map-change) T3BackEndServer#657: nothing keeps playing after a map change. Every voice
-- stops and every row's state is cleared when the world changes, the controller is lost, or the map has no rows.
-- Depends on: the factory calling this every tick with the current game state, and once with none on leaving.
local function map_sound_player(env,load)
    local valid,report=env.valid,env.report
    local keep,held=held_objects(valid)
    local world,voices,slice_due,peak,named=nil,{},nil,0,{}
    local rotation={Pitch=0,Yaw=0,Roll=0}
    -- FIX(map-sound-update-slices) T3FrontEndClient#945: a busy TA spot keeps about 90 voices live, and checking and
    -- fading each of them in one frame every 0.25 s is a regular burst of engine calls. Rows are split into SLICES
    -- groups, each due every PERIOD and staggered over the frames between, so no row waits longer than its PERIOD
    -- (frames coarser than PERIOD/SLICES take several groups at once). A looping voice in range is checked (held,
    -- IsPlaying) only once a CHECK_S, and SetVolumeMultiplier is sent only when its level moved by more than 2%
    -- (about 0.17 dB). A loop the engine dropped is spawned again within CHECK_S + PERIOD.
    -- Depends on: the factory calling this every frame; row modes 'continuous' (an endless loop), 'repeat', 'once',
    -- 'event'; held_objects (map-zone-sound-held) before any call on a kept component.
    local SLICES,PERIOD,CHECK_S=8,0.25,1
    local function moved(sent,level)
        return not sent or math.abs(level-sent)>0.02*math.max(sent,level)+1e-4
    end
    local function name_once(key,line)
        if not named[key] then named[key]=true;report(line) end
    end
    local filter=room_filter(env,name_once,held)
    local cue_start,cue_update,cue_stop,cue_reset=cue_graph(load,keep,held,name_once,filter)
    local ended_signed
    local function stop(voice)
        local c=held(voice.component)
        if c then pcall(c.Stop,c) end
        if voice.cue then cue_stop(voice.cue) end
    end
    local function clear()
        for _,voice in pairs(voices) do stop(voice) end
        world,voices,slice_due,peak,named=nil,{},nil,0,{}
        cue_reset()
    end
    -- As pack-cue-graph-player: cue voices end with the match.
    local function match_ended(gs)
        if ended_signed==nil then
            ended_signed=not env.signature or pcall(env.signature,'/Script/Engine.GameStateBase:HasMatchEnded',
                {{'ReturnValue','BoolProperty',0}})
        end
        if not ended_signed then return false end
        local ok,ended=pcall(function() return gs:HasMatchEnded() end)
        return ok and ended==true
    end
    local function pick(range)
        return range[1]+(range[2]-range[1])*math.random()
    end
    local function candidates(row,descriptor)
        if row.event then return descriptor.resolve_sound and descriptor.resolve_sound(row.event) end
        local total=0
        for _,choice in ipairs(row.choices) do total=total+choice.weight end
        local roll=math.random()*total
        local result={}
        for _,choice in ipairs(row.choices) do
            roll=roll-choice.weight
            if roll<=0 then result[1]=choice;break end
        end
        for _,choice in ipairs(row.choices) do
            if choice~=result[1] then result[#result+1]=choice end
        end
        return result
    end
    local function gain(row,listener)
        if row.everywhere or not row.outer or row.flat then return 1,true end
        local x,y,z=row.x-listener.X,row.y-listener.Y,row.z-listener.Z
        local distance=math.sqrt(x*x+y*y+z*z)
        if distance>=row.outer then return 0,false end
        if row.model then name_once('model:'..row.model,'MAP_SOUNDS_MODEL_LINEAR|model='..row.model) end
        if distance<=row.inner or row.outer<=row.inner then return 1,true end
        return (row.outer-distance)/(row.outer-row.inner),true
    end
    local function spawn(gameplay,gs,row,descriptor,voice,level)
        for _,candidate in ipairs(candidates(row,descriptor) or {}) do
            local sound=load(candidate.asset,'/Script/Engine.SoundBase')
            if sound then
                local volume=pick(row.volume)*(candidate.volume or 1)
                local pitch=math.max(0.1,math.min(4,pick(row.pitch)*(candidate.pitch or 1)))
                local ok,component
                if row.everywhere then
                    ok,component=pcall(gameplay.SpawnSound2D,gameplay,gs,sound,volume,pitch,0,nil,true,true)
                else
                    ok,component=pcall(gameplay.SpawnSoundAtLocation,gameplay,gs,sound,
                        {X=row.x,Y=row.y,Z=row.z},rotation,volume*level,pitch,0,nil,nil,true)
                end
                local kept=ok and keep(component)
                if kept then
                    -- As map-sound-priority: the same component, kept above, restarts at the lower priority.
                    if not lower_priority(component) then name_once('priority','MAP_SOUNDS_PRIORITY_NOT_SET') end
                    voice.component,voice.volume,voice.plays=kept,volume,(voice.plays or 0)+1
                    return true
                end
                if not ok then name_once('spawn:'..row.id,'MAP_SOUNDS_SPAWN_ERROR|id='..row.id..'|'..tostring(component):sub(1,200)) end
            end
        end
        name_once('sound:'..row.id,'MAP_SOUNDS_NO_ASSET|id='..row.id)
        return false
    end
    return function(gs,pc,descriptor,rooms)
        local rows=descriptor and descriptor.map_sounds
        if not rows or #rows==0 or not valid(pc) then clear();return end
        local game_world,client_world=gs:GetWorld(),pc:GetWorld()
        if not valid(game_world) or not valid(client_world)
            or game_world:GetAddress()~=client_world:GetAddress() then clear();return end
        local current=game_world:GetAddress()
        if world~=current then clear();world=current end
        local now=gs:GetServerWorldTimeSeconds()
        if not slice_due then
            -- All groups are due on the first frame, then PERIOD/SLICES apart.
            slice_due={}
            for s=1,SLICES do slice_due[s]=now-(s-1)*PERIOD/SLICES end
        end
        local due={}
        for s=1,SLICES do
            if now>=slice_due[s] then
                due[s]=true
                repeat slice_due[s]=slice_due[s]+PERIOD until slice_due[s]>now
            end
        end
        if not next(due) then return end
        local camera=pc.PlayerCameraManager
        if not valid(camera) then clear();return end
        -- Looked up each tick, not kept (#922).
        local gameplay=StaticFindObject('/Script/Engine.Default__GameplayStatics')
        if not valid(gameplay) then clear();return end
        local listener=camera:GetCameraLocation()
        local plans=descriptor.map_sound_plans
        local ended=plans and match_ended(gs)
        for index,row in ipairs(rows) do
          if due[(index-1)%SLICES+1] then
            local voice=voices[index] or {due=0}
            voices[index]=voice
            local multiplier,hz=1,nil
            if rooms then multiplier,hz=room_mix(voice,rooms,row,now)
            elseif voice.room_sampled then voice.interior,voice.exterior,voice.room_sampled=nil,nil,nil end
            local plan=plans and row.event and plans[row.event]
            if plan then
                if ended then
                    if voice.cue then cue_stop(voice.cue) end
                elseif not voice.cue or voice.cue.world~=current then
                    voice.cue=cue_start(row,plan,now,pick)
                    voice.cue.world=current
                end
                if not ended then cue_update(gameplay,gs,row,voice.cue,now,listener,multiplier,hz) end
                goto next_row
            end
            local level,audible=gain(row,listener)
            level=level*multiplier
            if audible and voice.component and row.mode=='continuous' and now<(voice.check or 0) then
                -- As map-sound-update-slices: a loop between checks costs a call only when its level moved.
                if not row.everywhere and moved(voice.sent,level*voice.volume) then
                    local component=held(voice.component)
                    if component then
                        component:SetVolumeMultiplier(level*voice.volume);voice.sent=level*voice.volume
                    else
                        voice.component,voice.check,voice.playing=nil,nil,nil
                    end
                end
                if voice.component then filter(voice,voice.component,hz) end
                goto next_row
            end
            local component=held(voice.component)
            local active=component and component:IsPlaying()
            -- FIX(map-sound-voice-peak) #949: a retained component may be silent between plays.
            -- Depends on: the slice's IsPlaying sample and successful spawns updating the last known state.
            voice.playing=audible and active
            voice.check=now+CHECK_S
            if not audible then
                if active then stop(voice) end
                if voice.component and row.mode=='repeat' and not voice.waiting then
                    -- Leaving range keeps the repeat schedule: re-entry waits its gap and doesn't spend its count.
                    voice.waiting,voice.due=true,math.max(voice.due,now+pick(row.gap))
                end
                voice.component=nil
            elseif active then
                if not row.everywhere and moved(voice.sent,level*voice.volume) then
                    component:SetVolumeMultiplier(level*voice.volume);voice.sent=level*voice.volume
                end
                filter(voice,voice.component,hz)
            elseif not voice.done and now>=voice.due then
                if voice.component and row.mode=='repeat' and not voice.waiting then
                    voice.waiting,voice.due=true,now+pick(row.gap)
                else
                    voice.waiting=nil
                    if spawn(gameplay,gs,row,descriptor,voice,level) then
                        voice.playing=true
                        voice.cutoff=nil
                        filter(voice,voice.component,hz)
                        voice.sent=not row.everywhere and level*voice.volume or nil
                        if row.mode=='once' or row.mode=='event'
                            or row.mode=='repeat' and row.count>=0 and voice.plays>=row.count then voice.done=true end
                    else
                        voice.due=now+5
                    end
                end
            end
          end
          ::next_row::
        end
        local playing=0
        for _,voice in pairs(voices) do
            if voice.playing then playing=playing+1 end
            if voice.cue then playing=playing+voice.cue.live end
        end
        if playing>peak then peak=playing;report('MAP_SOUNDS_VOICES|playing='..playing) end
    end, clear
end

-- Sound zones from the map's sounds.json (T3FrontEndClient#901, T3BackEndServer#1300). client_entry turns the checked
-- zones into descriptor.map_zones, highest priority first; the first zone whose hull holds the camera decides, and
-- its looping sound plays with no position, fading in and out over its fade_s. A zone without a sound still decides,
-- so inside it a lower zone is silent.
-- FIX(map-sound-zones) T3FrontEndClient#901: zone sounds play only inside their hull and stop with the map.
-- Depends on: client_entry.map_sound_zones sorting zones and boxing each piece; the factory calling this every tick
-- with the current game state, and once with none on leaving. No engine object is made or kept past its use: sounds
-- are spawned 2D components, only ever stopped.
-- FIX(map-zone-sound-held) T3BackEndServer#1248: a spawned component kept from one tick to a later one is used only
-- while it is still that object, valid and with the same full name (held_objects, as vehicle_audio). A wave that ends
-- auto-destroys its component, and a collected object's slot can come back as another object valid() accepts; such
-- a voice is treated as ended and never called.
-- Depends on: full object names being unique; SpawnSound2D's bAutoDestroy and bPersistAcrossLevelTransition=false
-- ending the components with their level, so a world change drops voices without calling them.
-- FIX(zone-reverb-from-pack) T3FrontEndClient#920: the deciding zone's reverb plays with its ENV pack's numbers
-- (zone.reverb.effect, from the source game's files), its volume and fade_s, under one tag: entering another zone
-- replaces it, a zone without reverb, leaving, the match end and clear() deactivate it. Like the underwater room
-- (#922), no engine object is kept: the effect is built on entry and held by the audio device while activated; the
-- game state is kept by full name, and on a world change the audio flush has already cleared the reverb.
-- Depends on: client_entry.map_sound_zones giving zone.reverb only for a preset the pack names; held_objects.
local function map_zone_player(env,load)
    local valid,report=env.valid,env.report
    local CHECK_EVERY,PLANE_BUDGET,MAX_FADING,RETRY=0.25,20000,4,1
    local world,current,next_check,last,named,checked=nil,nil,0,nil,{},false
    local voices,fading={},{}
    local rooms
    local gameplay
    local function name_once(key,line)
        if not named[key] then named[key]=true;report(line) end
    end
    local keep,held=held_objects(valid)
    local reverb_state,reverb_tag,reverb_on
    local function reverb_off(drop)
        if not reverb_on then return end
        reverb_on=false
        local game=not drop and held(reverb_state)
        local statics=game and StaticFindObject('/Script/Engine.Default__GameplayStatics')
        if statics and valid(statics) then pcall(statics.DeactivateReverbEffect,statics,game,reverb_tag) end
    end
    local function reverb_to(gs,zone)
        local wanted=zone and zone.reverb
        if not wanted then return reverb_off() end
        if not reverb_tag then
            if env.signature then env.signature('/Script/Engine.GameplayStatics:DeactivateReverbEffect',{
                {'WorldContextObject','ObjectProperty',0},{'TagName','NameProperty',8}})
            env.signature('/Script/Engine.GameplayStatics:ActivateReverbEffect',{
                {'WorldContextObject','ObjectProperty',0},{'ReverbEffect','ObjectProperty',8},
                {'TagName','NameProperty',16},{'Priority','FloatProperty',24},
                {'Volume','FloatProperty',28},{'FadeTime','FloatProperty',32}}) end
            reverb_tag=FName('PhoenixMapZone')
        end
        local class=StaticFindObject('/Script/Engine.ReverbEffect')
        assert(valid(class),'missing_reverb_class')
        local effect=StaticConstructObject(class,gs)
        assert(valid(effect),'missing_reverb_effect')
        for field,value in pairs(wanted.effect) do effect[field]=value end
        reverb_state=keep(gs)
        reverb_on=true
        gameplay:ActivateReverbEffect(gs,effect,reverb_tag,zone.priority,wanted.volume,wanted.fade)
    end
    local function stop(voice)
        local c=voice and held(voice.component)
        if c then pcall(function() c:Stop() end) end
    end
    -- drop: the world changed, so its components end with it and are not called.
    local function clear(drop)
        if not drop then for _,voice in pairs(voices) do stop(voice) end end
        reverb_off(drop)
        world,current,next_check,last,named=nil,nil,0,nil,{}
        voices,fading={},{}
        rooms=nil
    end
    -- true or false, and the plane tests left; nil when the budget runs out (the caller keeps its last answer).
    local function inside(zone,p,budget)
        local b=zone.box
        if p.X<b[1] or p.Y<b[2] or p.Z<b[3] or p.X>b[4] or p.Y>b[5] or p.Z>b[6] then return false,budget end
        for _,piece in ipairs(zone.pieces) do
            local q=piece.box
            if p.X>=q[1] and p.Y>=q[2] and p.Z>=q[3] and p.X<=q[4] and p.Y<=q[5] and p.Z<=q[6] then
                local planes=piece.planes
                if #planes>budget then return nil,0 end
                budget=budget-#planes
                local hit=true
                for _,f in ipairs(planes) do
                    if f[1]*p.X+f[2]*p.Y+f[3]*p.Z>f[4] then hit=false;break end
                end
                if hit then return true,budget end
            end
        end
        return false,budget
    end
    local function winner(zones,p,budget)
        local source=budget~=nil
        budget=budget or PLANE_BUDGET
        for index,zone in ipairs(zones) do
            local hit
            if source then
                budget=budget-1-#zone.pieces
                if budget<=0 then return nil,0 end
            end
            hit,budget=inside(zone,p,budget)
            if hit==nil then
                if source then return nil,0 end
                name_once('budget','MAP_ZONES_BUDGET|zones='..#zones)
                return current
            end
            if hit then return index,budget end
        end
        return nil,budget
    end
    -- Placed emitters are stationary. Classify them once, with a separate bounded allowance so that
    -- even a dense map cannot take the camera's plane budget. A deferred row keeps its original sound.
    local function classify(zones,rows,now)
        if rooms==nil then
            rooms=false
            for _,zone in ipairs(zones) do
                if zone.interior then rooms={next=1};break end
            end
        end
        if not rooms then return end
        local listener=current and zones[current] or false
        if rooms.listener~=listener then rooms.listener,rooms.changed=listener,now end
        local budget=PLANE_BUDGET
        while rows[rooms.next] and budget>0 do
            local row=rows[rooms.next]
            if not row.everywhere then
                local index,left=winner(zones,{X=row.x,Y=row.y,Z=row.z},budget)
                if left<=0 and budget<PLANE_BUDGET then break end
                if left>0 then rooms[row]=index and zones[index] or false
                else name_once('source_budget','MAP_ZONES_SOURCE_BUDGET|id='..row.id) end
                budget=left
            end
            rooms.next=rooms.next+1
        end
    end
    local function pick(range)
        return range[1]+(range[2]-range[1])*math.random()
    end
    local function candidates(sound,descriptor)
        if sound.event then return descriptor.resolve_sound and descriptor.resolve_sound(sound.event) end
        local total=0
        for _,choice in ipairs(sound.choices) do total=total+choice.weight end
        local roll=math.random()*total
        local result={}
        for _,choice in ipairs(sound.choices) do
            roll=roll-choice.weight
            if roll<=0 then result[1]=choice;break end
        end
        for _,choice in ipairs(sound.choices) do
            if choice~=result[1] then result[#result+1]=choice end
        end
        return result
    end
    local function spawn(gs,zone,voice,descriptor)
        local sound=zone.sound
        for _,candidate in ipairs(candidates(sound,descriptor) or {}) do
            local asset=load(candidate.asset,'/Script/Engine.SoundBase')
            if asset then
                local volume=pick(sound.volume)*(candidate.volume or 1)
                local pitch=math.max(0.1,math.min(4,pick(sound.pitch)*(candidate.pitch or 1)))
                local ok,component=pcall(gameplay.SpawnSound2D,gameplay,gs,asset,
                    volume*math.max(voice.level,0.001),pitch,0,nil,false,true)
                local kept=ok and keep(component)
                if kept then
                    voice.component,voice.volume,voice.applied=kept,volume,nil
                    return true
                end
                if not ok then
                    name_once('spawn:'..zone.id,'MAP_ZONES_SPAWN_ERROR|id='..zone.id..'|'..tostring(component):sub(1,200))
                end
            end
        end
        name_once('sound:'..zone.id,'MAP_ZONES_NO_ASSET|id='..zone.id)
        return false
    end
    local function fade(voice,dt)
        local step=voice.fade>0 and dt/voice.fade or 1
        if voice.level<voice.target then voice.level=math.min(voice.target,voice.level+step)
        elseif voice.level>voice.target then voice.level=math.max(voice.target,voice.level-step) end
    end
    return function(gs,pc,descriptor)
        local zones=descriptor and descriptor.map_zones
        if not zones or #zones==0 then
            if world then clear() end
            return
        end
        if not valid(pc) then clear();return end
        local game_world,client_world=gs:GetWorld(),pc:GetWorld()
        if not valid(game_world) or not valid(client_world)
            or game_world:GetAddress()~=client_world:GetAddress() then clear();return end
        if world~=game_world:GetAddress() then clear(world~=nil);world=game_world:GetAddress() end
        if not checked and env.signature then
            env.signature('/Script/Engine.AudioComponent:Stop',{})
            env.signature('/Script/Engine.AudioComponent:IsPlaying',{{'ReturnValue','BoolProperty',0}})
            env.signature('/Script/Engine.AudioComponent:SetVolumeMultiplier',{{'NewVolumeMultiplier','FloatProperty',0}})
            env.signature('/Script/Engine.GameStateBase:HasMatchEnded',{{'ReturnValue','BoolProperty',0}})
            checked=true
        end
        if gs:HasMatchEnded() then clear();world=game_world:GetAddress();return end
        local camera=pc.PlayerCameraManager
        if not valid(camera) then clear();return end
        -- Looked up each tick, not kept (#1248).
        gameplay=StaticFindObject('/Script/Engine.Default__GameplayStatics')
        if not valid(gameplay) then clear();return end
        local now=gs:GetServerWorldTimeSeconds()
        local dt=last and math.max(0,math.min(1,now-last)) or 0
        last=now
        if now>=next_check then
            next_check=now+CHECK_EVERY
            local best=winner(zones,camera:GetCameraLocation())
            if best~=current then
                if current and voices[current] then
                    voices[current].target=0
                    fading[#fading+1]=current
                end
                current=best
                local ok,why=pcall(reverb_to,gs,current and zones[current])
                if not ok then
                    pcall(reverb_off)
                    name_once('reverb','MAP_ZONES_REVERB_ERROR|'..tostring(why):sub(1,200))
                end
            end
            if descriptor.map_sounds then classify(zones,descriptor.map_sounds,now) end
            local zone=current and zones[current]
            if zone and zone.sound then
                local voice=voices[current] or {level=0,due=0,fade=zone.sound.fade or 0}
                voices[current],voice.target=voice,1
                for i=#fading,1,-1 do if fading[i]==current then table.remove(fading,i) end end
            end
            while #fading>MAX_FADING do
                local oldest=table.remove(fading,1)
                if oldest~=current then stop(voices[oldest]);voices[oldest]=nil end
            end
        end
        for index,voice in pairs(voices) do
            fade(voice,dt)
            local component=held(voice.component)
            local playing=component and component:IsPlaying()
            -- A sound fading out whose component ended or went invalid is dropped at once, so it never holds one
            -- of the MAX_FADING places for the rest of its fade.
            if voice.target==0 and (voice.level<=0 or not playing) then
                stop(voice);voices[index]=nil
                for i=#fading,1,-1 do if fading[i]==index then table.remove(fading,i) end end
            elseif playing then
                local applied=voice.volume*math.max(voice.level,0.001)
                if applied~=voice.applied then component:SetVolumeMultiplier(applied);voice.applied=applied end
            elseif voice.target>0 and now>=voice.due then
                -- A wave that is not a loop ends: the zone's sound always loops, so it starts again.
                voice.component=nil
                if not spawn(gs,zones[index],voice,descriptor) then voice.due=now+RETRY end
            end
        end
        return rooms
    end, clear
end

-- The pack has paired waves but no client foot-contact notifications.
-- Carry stride distance only across consecutive grounded samples in the same water.
local function water_steps(resolve,valid)
    local cues={}
    for _,weight in ipairs({'light','medium','heavy'}) do
        for _,depth in ipairs({'water','wade','uw'}) do
            if depth~='wade' or weight=='light' then
                local key='armor.footstep.'..weight..'.'..depth..'.'
                local left,right=resolve(key..'lf'),resolve(key..'rf')
                if left and right then cues[weight..depth]={left,right} end
            end
        end
    end
    if not next(cues) then return end
    local close={range=6300,inner=1050,gain={step=1}}
    local closest={range=3150,inner=525,gain={step=1}}
    return function(pawn,surfaces,sample,old,height,dt,now,weight_for)
        local water
        for _,s in ipairs(surfaces) do
            if s.water and s.zmin and sample.Z+height>=s.zmin and sample.Z<s.z
                and sample.X>=s.xmin and sample.X<=s.xmax and sample.Y>=s.ymin and sample.Y<=s.ymax then
                water=s
                break
            end
        end
        if not water or pawn:GetHealth()<=0 then return end
        local movement=pawn.CharacterMovement
        if not valid(movement) or movement:IsMovingOnGround()~=true or movement.bIsJetpackActive
            or movement:IsSkiing() then return end
        sample.water=water
        if not old or old.water~=water or dt<=0 or dt>=.23 then return end
        local distance=math.sqrt((sample.X-old.X)^2+(sample.Y-old.Y)^2)
        if distance<10*dt or distance>2000*dt+15 or math.abs(sample.Z-old.Z)>height then return end
        sample.stride=(old.stride or 0)+distance
        sample.foot=old.foot or 1
        sample.due=old.due
        if sample.stride<100 or now<(sample.due or 0) then return end
        sample.stride=sample.stride%100
        sample.due=now+.18
        local foot=sample.foot
        sample.foot=3-foot
        local armor=weight_for(pawn)
        local depth=water.z-sample.Z
        local kind=depth>2*height and 'uw' or armor=='light' and depth>=height and 'wade' or 'water'
        local pair=cues[armor..kind]
        if pair then return pair[foot],kind=='uw' and closest or close end
    end
end

local function underwater_loops(env,load,jet,bubbles,breath)
    local valid=env.valid
    local keep,held=held_objects(valid)
    local stop_distance,inner_distance=5250,1050 -- T2 CloseLooping3d, scaled by 1.05.
    local bubble_speed_squared=105^2 -- The Torque player starts bubbles above 1 m/s.
    local retry_delay=.25
    local loops={}
    if jet then
        loops[#loops+1]={name='jet',candidates=jet,active=function(pawn)
            local movement=pawn.CharacterMovement
            return valid(movement) and movement.bIsJetpackActive==true
        end}
    end
    if bubbles then
        loops[#loops+1]={name='bubbles',candidates=bubbles,active=function(pawn)
            local v=pawn:GetVelocity()
            return v.X*v.X+v.Y*v.Y+v.Z*v.Z>bubble_speed_squared
        end}
    end
    if breath and next(breath) then
        -- T2 ClosestLooping3d. Use only explicit armor mesh tokens. Do not
        -- infer a voice from armor weight, team or the player's name.
        local function variant(pawn)
            local mesh=valid(pawn.Mesh) and pawn.Mesh:GetSkeletalMeshAsset()
            if not mesh or not valid(mesh) then return end
            local name='_'..mesh:GetFName():ToString():lower()..'_'
            if name:find('_bioderm_',1,true) then return breath.bioderm end
            if name:find('_female_',1,true) then return breath.female end
        end
        loops[#loops+1]={name='breath',inner=525,outer=3150,active=function()return true end,
            select=function(pawn)
                local ok,result=pcall(variant,pawn)
                return ok and result or breath.default
            end}
    end
    local voices={}
    local checked=false
    local origin,rotation={X=0,Y=0,Z=0},{Pitch=0,Yaw=0,Roll=0}
    local function stop(voice)
        local c=voice and held(voice.component)
        if c then pcall(c.Stop,c) end
    end
    local function stop_player(key,player_voices)
        for _,voice in pairs(player_voices) do stop(voice) end
        voices[key]=nil
    end
    local function clear()
        for key,player_voices in pairs(voices) do stop_player(key,player_voices) end
    end
    local function submerged(row,surfaces)
        local p=row.position
        for _,surface in ipairs(surfaces) do
            if surface.water and surface.zmin and p.Z>=surface.zmin and row.top<surface.z
                and p.X>=surface.xmin and p.X<=surface.xmax and p.Y>=surface.ymin and p.Y<=surface.ymax then
                return true
            end
        end
    end
    local function refresh(gameplay,capsule,candidates,voice,gain,now)
        if voice then
            local component=held(voice.component)
            if component and component:IsPlaying() then
                component:SetVolumeMultiplier(voice.volume*(voice.attenuated and 1 or gain))
                return voice
            end
            if now<voice.retry_at then return voice end
            stop(voice)
        end
        voice={retry_at=now+retry_delay}
        for _,candidate in ipairs(candidates) do
            local sound=load(candidate.asset,'/Script/Engine.SoundBase')
            if sound then
                local volume=candidate.volume or 1
                local attenuation=load(candidate.attenuation,'/Script/Engine.SoundAttenuation')
                -- KeepRelativeOffset=0 and stop when the pawn's capsule is destroyed.
                local component=gameplay:SpawnSoundAttached(sound,capsule,FName('None'),origin,rotation,0,
                    true,volume*(attenuation and 1 or gain),candidate.pitch or 1,0,attenuation,nil,true)
                local kept=keep(component)
                if kept then
                    voice.component,voice.volume,voice.attenuated=kept,volume,attenuation~=nil
                    break
                end
            end
        end
        return voice
    end
    local function update(gameplay,gs,pc,surfaces,players,now)
        local camera=valid(pc) and pc.PlayerCameraManager
        if not valid(camera) then clear();return end
        if not checked then
            env.signature('/Script/Engine.AudioComponent:Stop',{})
            env.signature('/Script/Engine.AudioComponent:IsPlaying',{{'ReturnValue','BoolProperty',0}})
            env.signature('/Script/Engine.AudioComponent:SetVolumeMultiplier',{{'NewVolumeMultiplier','FloatProperty',0}})
            env.signature('/Script/Engine.GameStateBase:HasMatchEnded',{{'ReturnValue','BoolProperty',0}})
            checked=true
        end
        if gs:HasMatchEnded() then clear();return end
        local listener=camera:GetCameraLocation()
        local audible={}
        for key,row in pairs(players) do
            local p=row.position
            local dx,dy,dz=p.X-listener.X,p.Y-listener.Y,p.Z-listener.Z
            local distance_squared=dx*dx+dy*dy+dz*dz
            if distance_squared<stop_distance*stop_distance and submerged(row,surfaces) and row.pawn:GetHealth()>0 then
                local player_voices=voices[key] or {}
                voices[key]=player_voices
                local distance=math.sqrt(distance_squared)
                for index,loop in ipairs(loops) do
                    local voice=player_voices[index]
                    local outer,inner=loop.outer or stop_distance,loop.inner or inner_distance
                    local candidates=loop.candidates
                    if loop.select and distance<outer then
                        candidates=voice and voice.candidates or loop.select(row.pawn)
                    end
                    if candidates and distance<outer and loop.active(row.pawn) then
                        local gain=math.min(1,(outer-distance)/(outer-inner))
                        local ok,updated=pcall(refresh,gameplay,row.capsule,candidates,voice,gain,now)
                        if ok then
                            updated.candidates=candidates
                            player_voices[index]=updated
                        else
                            stop(voice)
                            player_voices[index]={retry_at=now+retry_delay}
                            if not loop.failure_reported then
                                loop.failure_reported=true
                                env.report('UNDERWATER_LOOP_ERROR|cue='..loop.name..'|'..tostring(updated):sub(1,250))
                            end
                        end
                    else
                        stop(voice)
                        player_voices[index]=nil
                    end
                end
                audible[key]=next(player_voices)~=nil
            end
        end
        for key,player_voices in pairs(voices) do
            if not audible[key] then stop_player(key,player_voices) end
        end
    end
    return update,clear
end

-- T2 serverAudio.cs uses the UNDERWATER room at 0.6. Translate the
-- overlapping OpenAL EFX underwater preset fields to a private UE effect.
local function underwater_room(env,gs,surfaces,numbers)
    -- FIX(sound-objects-held) #922: no engine object is kept here. The effect is built on each entry and handed to
    -- the audio device, which holds an activated effect (FAudioDevice::AddReferencedObjects over ActivatedReverbs)
    -- until DeactivateReverbEffect or the world's audio flush; GameplayStatics is looked up on use; the game state is
    -- kept by full name and the room does nothing once it is gone (the flush then cleared the reverb).
    -- Depends on: held_objects; the effect's numbers being T2's UNDERWATER (T2-ENV's table, or today's same values without one; guarded).
    local keep,held=held_objects(env.valid)
    local state=keep(gs)
    local active,failed,tag
    local function statics()
        local gameplay=StaticFindObject('/Script/Engine.Default__GameplayStatics')
        assert(env.valid(gameplay),'missing_gameplay_statics')
        return gameplay
    end
    local function leave()
        if not active then return end
        active=false
        local game=held(state)
        if game then statics():DeactivateReverbEffect(game,tag) end
    end
    local function enter()
        if active then return end
        local game=held(state)
        if not game then return end
        if not tag then
            env.signature('/Script/Engine.GameplayStatics:DeactivateReverbEffect',{
                {'WorldContextObject','ObjectProperty',0},{'TagName','NameProperty',8}})
            env.signature('/Script/Engine.GameplayStatics:ActivateReverbEffect',{
                {'WorldContextObject','ObjectProperty',0},{'ReverbEffect','ObjectProperty',8},
                {'TagName','NameProperty',16},{'Priority','FloatProperty',24},
                {'Volume','FloatProperty',28},{'FadeTime','FloatProperty',32}})
            tag=FName('PhoenixT2Water')
        end
        local class=StaticFindObject('/Script/Engine.ReverbEffect')
        assert(env.valid(class),'missing_reverb_class')
        local effect=StaticConstructObject(class,game)
        assert(env.valid(effect),'missing_reverb_effect')
        -- FIX(zone-reverb-from-pack) T3FrontEndClient#920: T2-ENV's own UNDERWATER numbers when the pack carries
        -- its reverb table (numbers); an older pack keeps today's numbers below, so Damnation sounds as before.
        -- Depends on: client_entry giving the selected map row.underwater_reverb from the pack's table.
        if numbers then
            for field,value in pairs(numbers) do effect[field]=value end
        else
            effect.Density=0.3645
            effect.Diffusion=1
            effect.Gain=0.3162
            effect.GainHF=0.01
            effect.DecayTime=1.49
            effect.DecayHFRatio=0.1
            effect.ReflectionsGain=0.5963
            effect.ReflectionsDelay=0.007
            effect.LateGain=7.0795
            effect.LateDelay=0.011
            effect.AirAbsorptionGainHF=0.9943
        end
        active=true
        statics():ActivateReverbEffect(game,effect,tag,1,0.6,0.15)
    end
    local function update(pc)
        local camera=env.valid(pc) and pc.PlayerCameraManager
        local game=held(state)
        if camera and env.valid(camera) and game and not game:HasMatchEnded() then
            local p=camera:GetCameraLocation()
            for _,s in ipairs(surfaces) do
                if s.water and s.zmin and p.Z>=s.zmin and p.Z<s.z
                    and p.X>=s.xmin and p.X<=s.xmax and p.Y>=s.ymin and p.Y<=s.ymax then
                    return enter()
                end
            end
        end
        leave()
    end
    return function(pc)
        if failed and not active then return end
        local ok,why=pcall(failed and leave or update,pc)
        if not ok and not failed then
            failed=true
            pcall(leave)
            env.report('UNDERWATER_ROOM_ERROR|'..tostring(why):sub(1,250))
        end
    end
end

-- FIX(water-search-once) T3FrontEndClient#1146: a world's water is searched for once. Placed water belongs to a level,
-- so water that arrives later comes with a level added to the world: only a new level starts another search, and
-- nothing searches again on a timer. A map whose own data lists no liquids (an empty list) is not searched at all.
-- Depends on: UWorld.Levels gaining an entry, or its last entry changing, when a level is added to the world;
-- configure_water running on a new world address as a new world.
-- One property read and one element a call, so a world waiting for water costs almost nothing a tick.
-- UE4SS indexes a TArray from 1, so levels[count] is the last level added.
local function level_mark(world,valid)
    local levels=world.Levels
    local count=levels and levels:GetArrayNum()
    assert(type(count)=='number','world_levels_unreadable')
    local last=count>0 and levels[count] or nil
    return count,valid(last) and last:GetAddress() or 0
end

local function factory(env)
    local valid, report = env.valid, env.report
    local current_world,current_pc,current_state
    -- searching: this world may still need a search. levels_seen, last_level_seen: its level list when a search last
    -- found no water (nil before the first search).
    local searching,levels_seen,last_level_seen,level_watch_reported
    local function watch_levels(world)
        local read,count,last=pcall(level_mark,world,valid)
        if read then return count,last end
        searching=false -- without the level list, this world keeps its one search
        if not level_watch_reported then
            level_watch_reported=true
            report('WATER_LEVEL_WATCH_UNAVAILABLE|'..tostring(count):sub(1,200))
        end
    end
    local clear_loops,room
    local function clear_underwater()
        if room then room(nil) end
        if clear_loops then clear_loops() end
    end
    local keep_sound=sound_keeper(valid,report,env.keep)
    local load=asset_loader(valid,report,env.load_asset,function(path,asset) keep_sound(current_state,path,asset) end)
    local play_audio=spatial_audio(valid,report,load)
    local ambience,clear_ambience=pack_ambience(env,load)
    local map_sounds,clear_map_sounds=map_sound_player(env,load)
    local map_zones,clear_map_zones=map_zone_player(env,load)
    local ambient_error_reported,map_sounds_error_reported,map_zones_error_reported=false,false,false
    return function(game_state,pc)
        current_pc,current_state=pc,game_state
        if not game_state then
            clear_ambience();clear_map_sounds();clear_map_zones();clear_underwater()
            ambient_error_reported,map_sounds_error_reported,map_zones_error_reported=false,false,false
            return
        end
        local name=game_state:GetFullName()
        local descriptor
        for _,row in pairs(env.descriptors or {}) do
            if type(row.world)=='string' and name:find(row.world,1,true) then
                descriptor=row
                break
            end
        end
        local zones_ok,rooms=pcall(map_zones,game_state,pc,descriptor)
        if not zones_ok then
            clear_map_zones()
            if not map_zones_error_reported then
                map_zones_error_reported=true
                report('MAP_ZONES_ERROR|'..tostring(rooms):sub(1,250))
            end
        end
        local sounds_ok,sounds_why=pcall(map_sounds,game_state,pc,descriptor,zones_ok and rooms)
        if not sounds_ok then
            clear_map_sounds()
            if not map_sounds_error_reported then
                map_sounds_error_reported=true
                report('MAP_SOUNDS_ERROR|'..tostring(sounds_why):sub(1,250))
            end
        end
        local ambient_ok,why=pcall(ambience,game_state,pc,descriptor)
        if not ambient_ok then
            clear_ambience()
            if not ambient_error_reported then
                ambient_error_reported=true
                report('PACK_AMBIENCE_ERROR|'..tostring(why):sub(1,250))
            end
        end
        if not descriptor and not name:find('/Game/Maps/Community/',1,true) then
            current_pc=nil;clear_underwater();return
        end
        local world = game_state:GetWorld()
        local world_address = world:GetAddress()
        if current_world ~= world_address then
            clear_underwater()
            room,clear_loops=nil,nil
            current_world=world_address
            searching,levels_seen,last_level_seen=true,nil,nil
        end
        if not searching then return end
        if descriptor and type(descriptor.liquids)=='table' and next(descriptor.liquids)==nil then
            searching=false -- the map's own data says it has no liquids
            return
        end
        if levels_seen then
            local count,last=watch_levels(world)
            if not count or count==levels_seen and last==last_level_seen then return end
        end
        local error_prefix=descriptor and 'LIQUID_ERROR|' or 'WATER_SPLASH_ERROR|'

        local ok, problem = pcall(function()
            local gameplay = StaticFindObject('/Script/Engine.Default__GameplayStatics')
            assert(valid(gameplay),'liquid_gameplay_statics_unavailable')

            local surfaces,slots,actors
            if descriptor and descriptor.liquids~=nil then
                surfaces,slots=discover_authored(descriptor,world,valid,report)
            else
                actors=FindAllOf('StaticMeshActor') or {}
                surfaces,slots=discover_tagged(world,valid,actors)
            end
            local stock=not surfaces
            if stock then surfaces,slots=discover_water(world,valid,actors or FindAllOf('StaticMeshActor') or {}) end
            if not surfaces then
                -- No water yet: wait for a level to be added to this world (FIX(water-search-once)).
                levels_seen,last_level_seen=watch_levels(world)
                return
            end
            searching=false
            local materials = StaticFindObject('/Script/Engine.Default__KismetMaterialLibrary')
            local character_class = StaticFindObject('/Script/Valhalla.ValCharacter')
            local age_parameter = FName('SplashAge')
            local empty_name = FName('None')
            local rotation = {Pitch=0, Yaw=0, Roll=0}
            local previous, next_slot, last = {}, 0, nil
            assert(valid(character_class) and (#slots==0 or valid(materials)))
            -- FIX(sound-objects-held) #922: this world's loop keeps its game state, its world and each splash
            -- slot's actor and material by full name. The loop stops on a new world address, but a new map's world
            -- can take the old address, so a kept object is used only while it is still that object.
            -- Depends on: held_objects; every slot actor and material going through keep() and every use through
            -- held(). Class and default objects (GameplayStatics, KismetMaterialLibrary) are never collected.
            local keep,held=held_objects(valid)
            local kept_state,kept_world=keep(game_state),keep(world)
            for _,slot in ipairs(slots) do slot.actor=keep(slot.actor) end

            local event_count=0
            local rules=descriptor and armor_rules(descriptor) or DEFAULT_ARMOR_RULES
            local unresolved_armor={}
            local t2=descriptor and descriptor.sound_set=='T2'
            local detected_water=t2 and merge_profile(stock_water,t2_timing) or stock_water
            local function weight_for(pawn)
                local named,class_name=pcall(function()
                    local class=pawn:GetClass()
                    return valid(class) and class:GetFName():ToString() or nil
                end)
                return armor_weight(named and class_name or nil,rules,report,unresolved_armor)
            end
            local update_underwater,steps
            -- FIX(zone-reverb-from-pack) T3FrontEndClient#920: a map whose zones carry reverb (the T2 export's water
            -- zone with the T2-ENV table) plays it from the zone player; the built-in underwater room stays for packs
            -- and maps without one, so a water body never gets two reverbs.
            -- Depends on: client_entry giving zone.reverb only for a preset the pack names.
            local zone_reverb=false
            for _,zone in ipairs(descriptor and descriptor.map_zones or {}) do
                if zone.reverb then zone_reverb=true;break end
            end
            if not stock and t2 and not zone_reverb then
                room=underwater_room(env,game_state,surfaces,descriptor and descriptor.underwater_reverb)
            end
            if not stock and t2 and descriptor.resolve_sound then
                steps=water_steps(descriptor.resolve_sound,valid)
                local jet=descriptor.resolve_sound('armor.jet.underwater')
                local bubbles=descriptor.resolve_sound('armor.underwater.bubbles')
                local cue='armor.underwater.breath'
                local breath={default=descriptor.resolve_sound(cue),
                    female=descriptor.resolve_sound(cue,cue..'.female'),
                    bioderm=descriptor.resolve_sound(cue,cue..'.bioderm')}
                if jet or bubbles or next(breath) then
                    update_underwater,clear_loops=underwater_loops(env,load,jet,bubbles,breath)
                end
            end
            local function splash(event,armor,now,travel_speed)
                local surface,x,y,speed,direction=event.surface,event.x,event.y,event.speed,event.direction
                local z=surface.z
                local profile=surface.profile or detected_water
                local kind=surface.water and 'water' or surface.liquid_type or 'water'
                -- T2 uses the full movement speed to choose the entry sound tier.
                local tier_speed=t2 and kind=='water' and travel_speed or speed
                local tier=splash_tier(profile,tier_speed,direction)
                -- Detected water keeps its existing visual contact threshold.
                local audible=surface.profile~=nil or not t2
                    or (direction=='exit' and speed>profile.exit)
                    or (direction=='enter' and speed>=profile.minimum)
                if t2 and kind=='water' and direction=='exit' then audible=event.exit_audio end
                local sound_spawned
                if audible then
                    local fallback_sound=pick_sound(surface.local_sounds,tier,armor)
                        or surface.water and stock_water.sounds[tier] or nil
                    local candidates
                    if descriptor and descriptor.resolve_sound then
                        local event='liquid.'..kind..(tier=='exit' and '.exit' or '.enter.'..tier)
                        candidates=descriptor.resolve_sound(event,armor and event..'.'..armor)
                    end
                    -- FIX(ta-lava-splash-audio) #1160: an unbound TA crossing must not play an old profile's wave.
                    -- Depends on: apply_pack setting sound_set only for a loaded environment and resolving overrides first.
                    local pack_only=descriptor and descriptor.sound_set=='TA' and (kind=='water' or kind=='lava')
                    sound_spawned=play_audio(gameplay,game_state,pc,profile,tier,{X=x,Y=y,Z=z},rotation,
                                             fallback_sound,armor,candidates,pack_only,t2 and kind=='water')
                end
                if not event.visual then return end
                local size=math.min(1.55,0.66+speed/4600)
                if stock or surface.water and #surface.pool.slots==0 then
                    local fx_spawned=play_stock_splash(valid,report,load,game_state,{X=x,Y=y,Z=z+6},rotation,size)
                    event_count=event_count+1
                    if event_count<=64 then
                        report('WATER_SPLASH|tier='..tier..'|fx='..tostring(fx_spawned==true)
                               ..'|audio='..tostring(sound_spawned==true))
                    end
                    return
                end
                local slot
                if surface.profile then
                    event_count=event_count+1
                    if event_count<=64 then
                        report('LIQUID_SPLASH|id='..surface.id..'|tier='..tier..'|armor='..tostring(armor)
                               ..'|speed_cm_s='..math.floor(speed))
                    end
                    local pool=surface.pool
                    if #pool.slots==0 then return end
                    pool.next=pool.next % #pool.slots + 1
                    slot=pool.slots[pool.next]
                    size=profile.vfx.scale[tier]
                else
                    next_slot=next_slot % #slots + 1
                    slot=slots[next_slot]
                end
                local actor = held(slot.actor)
                if not actor then return end
                local material = held(slot.material)
                if not material then
                    local mesh = actor.StaticMeshComponent
                    material = materials:CreateDynamicMaterialInstance(actor, mesh:GetMaterial(0), empty_name, 0)
                    assert(valid(material), 'liquid splash material failed to initialize')
                    mesh:SetMaterial(0, material)
                    slot.material,slot.original_color = keep(material),nil
                end
                slot.time,slot.life = now,profile.life or SPLASH_SECONDS
                -- Map Tool cooks SplashColor. A single pool can serve several liquids.
                if surface.tint or slot.original_color then
                    local name=FName('SplashColor')
                    if not slot.original_color then
                        local c=material:K2_GetVectorParameterValue(name)
                        slot.original_color={R=c.R,G=c.G,B=c.B,A=c.A}
                    end
                    material:SetVectorParameterValue(name,surface.tint or slot.original_color)
                    if not surface.tint then slot.original_color=nil end
                end
                actor:SetActorScale3D({X=size, Y=size, Z=size})
                actor:K2_TeleportTo({X=x, Y=y, Z=z+23}, rotation)
                material:SetScalarParameterValue(age_parameter, 0.07)
                actor:SetActorHiddenInGame(false)
            end

            -- FIX(liquid-player-samples) #1172: a character can be loading while others cross the surface.
            -- Depends on: replacing previous with this tick's observations so a gap cannot replay a crossing.
            local sample_warned=false
            local function sample_player(item)
                local player=item:get()
                if not valid(player) or player:GetWorld():GetAddress()~=world_address then return end
                local pawn=player:GetPawn()
                if not valid(pawn) or not pawn:IsA(character_class) or pawn.bInitialized~=true then return end
                local key,capsule=pawn:GetAddress(),pawn.CapsuleComponent
                if not finite(key) or not valid(capsule) then return end
                local half_height=capsule:GetScaledCapsuleHalfHeight()
                if not finite(half_height) or half_height<=0 then return end
                local p=pawn:K2_GetActorLocation()
                local x,y,z=p.X,p.Y,p.Z
                if not finite(x) or not finite(y) or not finite(z) then return end
                local underwater=update_underwater and
                    {pawn=pawn,capsule=capsule,position={X=x,Y=y,Z=z},top=z+half_height}
                return key,{X=x,Y=y,Z=z-half_height},pawn,half_height,underwater
            end

            local function update()
                local now = gameplay:GetTimeSeconds(game_state)
                local dt = last and now-last or 0
                last = now
                for _, slot in ipairs(slots) do
                    if slot.time then
                        local age = (now-slot.time)/slot.life
                        local actor,material = held(slot.actor),held(slot.material)
                        if age >= 1 or not actor or not material then
                            if actor then actor:SetActorHiddenInGame(true) end
                            slot.time = nil
                        else
                            material:SetScalarParameterValue(age_parameter, math.max(.07, age))
                        end
                    end
                end

                local observed = {}
                local underwater_players=update_underwater and {}
                game_state.PlayerArray:ForEach(function(_, item)
                    local ok,key,sample,pawn,half_height,underwater=pcall(sample_player,item)
                    if ok then
                        if key then
                            if underwater_players then underwater_players[key]=underwater end
                            observed[key] = sample
                            local old = previous[key]
                            if steps then
                                local ok,why=pcall(function()
                                    if game_state:HasMatchEnded() then return end
                                    local cues,profile=steps(pawn,surfaces,sample,old,half_height,dt,now,weight_for)
                                    if cues then
                                        play_audio(gameplay,game_state,current_pc,profile,'step',
                                            {X=sample.X,Y=sample.Y,Z=sample.Z},rotation,nil,nil,cues,true)
                                    end
                                end)
                                if not ok then
                                    report('LIQUID_STEP_ERROR|'..tostring(why))
                                    steps=nil
                                end
                            end
                            sample.next_splash=old and old.next_splash
                            sample.next_exit_sound=old and old.next_exit_sound
                            local splash_ready=now>=(sample.next_splash or 0)
                            local exit_ready=t2 and now>=(sample.next_exit_sound or 0)
                            if old and dt > 0 and dt < .23 and (splash_ready or exit_ready) then
                                local dx, dy, dz = sample.X-old.X, sample.Y-old.Y, sample.Z-old.Z
                                local travel_squared=dx*dx + dy*dy + dz*dz
                                if travel_squared <= (40000*dt+250)^2 then
                                    local travel_speed=t2 and math.sqrt(travel_squared)/dt
                                    local event
                                    for _,surface in ipairs(surfaces) do
                                        local exit_audio=exit_ready and (surface.water or not surface.liquid_type)
                                            and travel_speed>(surface.profile or detected_water).exit
                                        local x,y,speed,direction,visual=contact(old,sample,surface,dt,exit_audio)
                                        visual=visual and splash_ready
                                        exit_audio=exit_audio and direction=='exit'
                                        if x and (visual or exit_audio) then
                                            local z=surface.z
                                            -- FIX(trace-component-arity) #710: the retail UE5 K2_LineTraceComponent
                                            -- takes 9 parameters (HitLocation, HitNormal, BoneName, OutHit outs);
                                            -- UE4SS refuses 8 and the water loop stopped after the first ski crossing.
                                            -- Depends on: UPrimitiveComponent::K2_LineTraceComponent's UE5 signature.
                                            local hit=not surface.ski or valid(surface.ski) and surface.ski:K2_LineTraceComponent(
                                                {X=x,Y=y,Z=z+50},{X=x,Y=y,Z=z-50},true,false,false,{},{},{},{})
                                            -- Retain the first visual crossing if waters overlap.
                                            if hit and (visual or not event) then
                                                event={surface=surface,x=x,y=y,speed=speed,direction=direction,
                                                       visual=visual,exit_audio=exit_audio}
                                                if visual then break end
                                            end
                                        end
                                    end
                                    if event then
                                        local surface=event.surface
                                        local armor=weight_for(pawn)
                                        if surface.profile then
                                            if not surface.failed then
                                                local ok,why=pcall(splash,event,armor,now,travel_speed)
                                                if not ok then
                                                    surface.failed=true
                                                    report('LIQUID_ENTRY_SKIPPED|id='..surface.id..'|'..tostring(why))
                                                end
                                            end
                                        else splash(event,armor,now,travel_speed) end
                                        local next_time=now+(surface.profile and surface.profile.cooldown or .20)
                                        if event.visual then sample.next_splash=next_time end
                                        if event.exit_audio then sample.next_exit_sound=next_time end
                                    end
                                end
                            end
                        end
                    elseif not sample_warned then
                        sample_warned=true
                        report('LIQUID_SAMPLE_SKIPPED|player read failed')
                    end
                end)
                previous = observed
                if room then room(current_pc) end
                if update_underwater then
                    local ok,why=pcall(update_underwater,gameplay,game_state,current_pc,surfaces,underwater_players,now)
                    if not ok then
                        clear_loops()
                        update_underwater=nil
                        report('UNDERWATER_AUDIO_ERROR|'..tostring(why))
                    end
                end
            end

            local function tick()
                ExecuteInGameThreadWithDelay(INTERVAL_MS, function()
                    if current_world ~= world_address then return end
                    if not held(kept_state) or not held(kept_world) then clear_underwater();return end
                    local success, reason = pcall(update)
                    if success then tick() else clear_underwater();report(error_prefix..tostring(reason)) end
                end)
            end
            report((stock and 'WATER_SPLASH_READY' or descriptor and 'LIQUID_READY|map='..descriptor.name or 'DAMNATION_WATER_READY')
                   ..'|surfaces='..#surfaces..'|splash_pool='..#slots)
            tick()
        end)
        if not ok then
            searching=false
            report(error_prefix..tostring(problem))
        end
    end
end

return factory, contact, authored_surface, liquid_profiles, splash_tier, pick_sound, armor_weight
