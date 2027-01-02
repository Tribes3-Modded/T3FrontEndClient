-- Private launcher runtime. All calls run on the game thread in this exact child.
local EXPECTED=@@EXPECTED@@
local OUTPUT=@@OUTPUT@@
local GAME_CONTENT=@@GAME_CONTENT@@
local DESTINATION=@@DESTINATION@@
-- SPECTATOR_CLIENT_CONTRACT_V1
local SPECTATOR_ROLE=@@SPECTATOR_ROLE@@
local SPECTATOR_LEASE=@@MATCH_LEASE@@
local SPECTATOR_WATCH=@@WATCH_ID@@
local spectatorRuntime=nil
local nativeSpectatorPresentation
local MODE="BlueprintGeneratedClass /Game/Topaz/Game/BP_TopazGameMode_CTF_Persistent_BotBackfill.BP_TopazGameMode_CTF_Persistent_BotBackfill_C"
local joined=false
local externalTravel=false
local nextHandle=nil
local stopped=false
local records={}
local recordCount=0
local written=0
-- FIX(client-script-local-budget) T3BackEndServer#1181 [MUST STAY ACTIVE]: the generated match script needs
-- 20 free locals under Lua 5.4's limit of 200. Only the three functions escape this private scope.
-- Depends on: the launcher and menu both rendering this file, including optional projectile code.
local valid,keep,shared_searches=(function()
-- FIX(kept-object-identity) T3BackEndServer#1252, #1538 [MUST STAY ACTIVE]: an engine object kept from one callback
-- to a later one is used only while it is still that object. A Lua reference keeps nothing alive: once the engine's
-- garbage collector frees an object, its slot can come back as another object that IsValid() accepts. Every place
-- that keeps an engine object stores it through keep(), which records its full name; from then on valid() on that
-- reference is true only while the object is valid and still has that name (an unreadable name counts as gone, and
-- gone stays gone). The name is read again only after a collection: a marker object of our own, referenced by
-- nothing, is collected by the same pass, so while it is still there by its own name no slot has been reused, and
-- a kept object's earlier answer stands (one marker check per millisecond in all, no lookup per kept object). From
-- the moment the marker is unreachable or gone until SETTLE seconds after a new one is made, every kept object is
-- checked by name at each use, once per millisecond at most, which covers a purge spread over several frames.
-- Without a marker (it cannot be made) every kept object is checked by name, once per millisecond at most.
-- Depends on: the engine's collection being one pass over every unreferenced object (the marker with them);
-- full object names being unique; StaticConstructObject with the transient package as outer.
local keptNames=setmetatable({},{__mode='k'})
local function full_name(o) return o:GetFullName() end
local KEPT_SETTLE=2
local keptEpoch,keptEpochAt,keptMarker,keptMarkerName,keptSettled,keptMarkers=0,nil,nil,nil,nil,0
local UNREACHABLE=(type(EInternalObjectFlags)=='table' and EInternalObjectFlags.Unreachable) or nil
local function unreachable(m) return m:HasAnyInternalFlags(UNREACHABLE) end
local function kept_marker_standing()
    local m=keptMarker
    if m==nil or not m:IsValid() then return false end
    if UNREACHABLE then
        local ok,gone=pcall(unreachable,m)
        if ok and gone then return false end
    end
    local ok,name=pcall(full_name,m)
    return ok and name==keptMarkerName
end
local function kept_new_marker()
    keptMarker,keptMarkerName=nil,nil
    pcall(function()
        local class=StaticFindObject('/Script/UMG.TextBlock')
        local outer=StaticFindObject('/Engine/Transient')
        if not (class and class:IsValid() and outer and outer:IsValid()) then return end
        keptMarkers=keptMarkers+1
        local m=StaticConstructObject(class,outer,FName('PhoenixKeptMarker_'..keptMarkers))
        local name=m and m:IsValid() and m:GetFullName()
        if type(name)=='string' then keptMarker,keptMarkerName=m,name end
    end)
end
-- The current collection epoch: it moves on whenever a collection may have freed a slot since the last check.
local function kept_epoch()
    local now=os.clock()
    if keptEpochAt==now then return keptEpoch end
    keptEpochAt=now
    if keptSettled and now>=keptSettled and kept_marker_standing() then return keptEpoch end
    keptEpoch=keptEpoch+1
    if keptSettled==nil or (now>=keptSettled and not kept_marker_standing()) then
        -- Collected (or never made): make a new marker. Unreachable but not yet freed: wait for the purge.
        if keptMarker==nil or not keptMarker:IsValid() or select(2,pcall(full_name,keptMarker))~=keptMarkerName then
            kept_new_marker()
        end
        keptSettled=now+KEPT_SETTLE
    end
    return keptEpoch
end
-- A wrapper observed gone stays retired even inside a cached epoch. Only a fresh
-- reference can identify a replacement in the same slot, including one with the old name.
local function standing(o,k)
    if k and not k.ok then return false end
    if o and o:IsValid() then return true end
    if k then k.ok=false end
    return false
end
local function valid(o)
    local k=o and keptNames[o]
    if not standing(o,k) then return false end
    if k==nil then return true end
    local epoch=kept_epoch()
    if k.epoch==epoch then return true end
    local ok,name=pcall(full_name,o)
    k.ok,k.epoch=ok and name==k.name,epoch
    return k.ok
end
-- Keep an engine object for a later callback only with a usable name. Retire a failed first
-- reference too, so a caller holding the wrapper cannot promote a replacement in its slot.
local function keep(o)
    local k=o and keptNames[o]
    if not standing(o,k) then
        if o and not k then keptNames[o]={ok=false} end
        return nil
    end
    local ok,name=pcall(full_name,o)
    if not ok or type(name)~='string' or not name:find('%S') or (k and name~=k.name) then
        keptNames[o]={ok=false}
        return nil
    end
    keptNames[o]={name=name,ok=true,epoch=kept_epoch()}
    return o
end
-- FIX(client-tick-shared-searches) T3FrontEndClient#1059: FindAllOf walks every engine object, and one round of the
-- client tick searched the same classes many times over. While the stages of one round run, the first search for a
-- class in SHARED_SEARCHES is kept for the round (each object through keep), and every later search in that round
-- gets a copy holding only the objects valid() still accepts. That is the snapshot the round used when it ran in one
-- frame: an object that appears during the round is seen by the next one, a second later, as before. Only classes
-- this client never creates are listed. Between stages (engine-tick hooks, other callbacks), and for every other
-- class, each search is the engine's own.
-- Depends on: client-tick-spread starting a fresh set for each round; keep and valid (kept-object-identity) telling
-- a gone object from a new one in its slot; no listed class being spawned by this client (TopFlagStand, minimap
-- captures, audio components, mesh actors and force fields are left out).
local engineFindAllOf=FindAllOf
local SHARED_SEARCHES={
    ValPlayerController=true,ValGameState=true,TopGameMode_Topaz=true,TopPickup_Flag=true,TargetPoint=true,
    AmbientSound=true,UI_Game_Scoreboard_C=true,UI_Game_Overlays_C=true,UI_Game_Map_C=true,UI_Game_MiniMap_C=true,
    WBP_Game_ScoreBar_CTF_C=true,WBP_Game_ScoreBar_TDM_C=true,BP_Objective_RadarSensor_C=true,
    BP_Topaz_BaseTurret_C=true,TeamState=true,ValMinimapManager=true,
}
local sharedSearches,roundSearches=nil,{}
FindAllOf=function(name,...)
    if not sharedSearches or select('#',...)>0 or not SHARED_SEARCHES[name] then return engineFindAllOf(name,...) end
    local found=sharedSearches[name]
    if found==nil then
        found={}
        -- FIX(shared-search-identity) T3BackEndServer#1537, #1538 [MUST STAY ACTIVE]: share only named objects.
        -- Depends on: keep recording names in keptNames and valid checking them after collection.
        for _,o in ipairs(engineFindAllOf(name) or {}) do
            local held=keep(o)
            if held then found[#found+1]=held end
        end
        sharedSearches[name]=found
    end
    local copy={}
    for _,o in ipairs(found) do if valid(o) then copy[#copy+1]=o end end
    if #copy>0 then return copy end
end
-- Runs one stage of the client tick with the round's searches shared; fresh starts a new round's set. An error still
-- reaches the caller.
local function shared_searches(stage,fresh)
    if fresh then roundSearches={} end
    sharedSearches=roundSearches
    local ok,why=pcall(stage)
    sharedSearches=nil
    if not ok then error(why,0) end
end
return valid,keep,shared_searches
end)()
-- FIX(vehicle-pawn-team) T3BackEndServer#1120, #820: the team of a player's pawn. A ValCharacter answers itself; any
-- other pawn answers with the PlayerState that possesses it. That is the rule, not a vehicle rule: a driven hull (a
-- plain Character with no GetTeamId) gives its driver's team, a spectator pawn the spectator's, a possessed seat its
-- occupant's. Calling GetTeamId on it broke the minimap and score-bar player refresh for the whole ride (the arrow stayed
-- where the player boarded) and would switch force-field access off for the match.
-- Depends on: the hull's replicated PlayerState being its driver's, as the host's possession gives it.
-- The rule now lives in runtime-fixes/pawn_team.lua, the one copy host and Starter share, embedded here byte for byte
-- (check_source) so an update needs no new package path; this name keeps every caller as it was.
local pawn_team=(function()
-- BEGIN SHARED pawn_team.lua
-- The team of a player's pawn, one rule for host and Starter. The Starter embeds this file byte for byte in lua/client.lua
-- (tools/check_source.py compares them); the host loads it from runtime-fixes.
-- FIX(pawn-team-shared) T3BackEndServer#1138, #820: a ValCharacter (a body) answers its own team. Any other pawn
-- answers with the team of the PlayerState that possesses it: a driven or ridden hull gives its rider's team, never
-- the hull's (a plain /Script/Engine.Character has no team), a spectator pawn the spectator's. No call is made that
-- a pawn can't answer, so a hull never errors.
-- The second answer says what the pawn is: 'body' (a ValCharacter), 'hull' (exactly /Script/Engine.Character, the
-- class every vehicle hull and seat proxy has) or 'other'. Callers that need to know whether a hull is occupied ask
-- the ride itself (vehicle_host); this only reads the team.
-- Depends on: the hull's replicated PlayerState being its rider's, as the host's possession gives it; the class
-- paths staying the game's (ValCharacter) and the engine's (Character).
return function(env)
 local valid,find=env.valid,env.find
 local characterClass,hullClass
 local api={}
 -- team, kind for a pawn; nil when there is no pawn or no team to read.
 function api.team(pawn)
  if not valid(pawn) then return nil end
  if not valid(characterClass) then characterClass=find('/Script/Valhalla.ValCharacter') end
  if valid(characterClass) and pawn:IsA(characterClass) then return pawn:GetTeamId(),'body' end
  local state=pawn.PlayerState
  if not valid(state) then return nil end
  if not valid(hullClass) then hullClass=find('/Script/Engine.Character') end
  local class=pawn:GetClass()
  local hull=valid(hullClass) and valid(class) and class:GetAddress()==hullClass:GetAddress()
  return state.r_TeamId,hull and 'hull' or 'other'
 end
 return api
end
-- END SHARED pawn_team.lua
end)()({valid=valid,find=function(path) return StaticFindObject(path) end}).team
local function report(text)
    text=tostring(text):gsub("[\r\n]"," "):sub(1,2048)
    written=written+#text+1;assert(written<=1048576,"launcher_runtime_output_bound")
    local f=assert(io.open(OUTPUT,"ab"));assert(f:write(text,"\n"));assert(f:flush());assert(f:close())
end
-- FIX(client-lua-generational-gc) T3FrontEndClient#1059: Lua collects in generational mode. In the default incremental
-- mode one step at the end of each cycle freed the whole cycle's garbage, about the size of the live heap (6.8 to 7 MB,
-- 3.4 to 3.9 times a second in a match), and the frame that ran it paid 3 to 6 ms. Minor collections free the young
-- garbage the frequent jobs make in small pieces; a major collection still bounds the heap.
-- Depends on: Lua 5.4's collectgarbage('generational', minor, major) (UE4SS ships 5.4.7); no code that relies on when
-- Lua runs a __gc or clears a weak table.
report('LUA_GC|mode=generational|minor=10|major=100|previous='..tostring(collectgarbage('generational',10,100)))
local function loaded(path,identity)
    local o=StaticFindObject(path);assert(valid(o) and o:GetFullName()==identity,"loaded_identity_required="..path);return o
end
local function signature(path,fields)
    local fn=loaded(path,"Function "..path);local n=0
    fn:ForEachProperty(function(p)
        n=n+1;local field=assert(fields[n],"extra_function_parameter")
        assert(p:GetFullName()==field[2].." "..path..":"..field[1] and p:GetOffset_Internal()==field[3],"function_parameter_changed="..path)
    end);assert(n==#fields,"parameter_count_changed="..path)
end
-- FIX(pack-asset-in-memory) T3FrontEndClient#1188: every pack, vehicle and music asset of ours comes through here.
-- An asset already in memory is used as it is; LoadAsset (a synchronous load on the game thread when the asset is not
-- in memory) runs only for one that is not. On the test channel, a load that really runs after play has begun in
-- this match names itself once: LOADED_DURING_PLAY|<asset path>|<our part that asked>, at most 60 a match. It reports
-- a fault (that part should have loaded the asset before play); it is not a measuring probe, and nothing reads it.
-- Depends on: StaticFindObject never returning an object the collector has marked (UE 5.3 UObjectHash.cpp 712);
-- the client round setting lateLoadMatch to its game state once this player's session is ready in that match, and
-- only when testLogging is on (test-logging-channel), and clearing it when it sees another game state or none (a
-- world change). The launcher script's main function has no local to spare (it
-- holds at most 200: test_client_script_local_budget; a main-chunk local such as mirrorFieldEnv counts against it), so
-- lateLoadMatch, and lateLoadPreload (set by our own music preload, music-held-before-play), are globals on purpose;
-- the rest lives in the do block, which ends after the loader. A load our preload makes after play began is marked
-- |preload. Flags that cannot be read (pack-asset-whole) are said once, and those loads are not named as late.
local load_community_asset
do
local countedMatch,lateLoads=nil,0
local getinfo=debug and debug.getinfo
-- FIX(pack-asset-whole) T3FrontEndClient#1188: StaticFindObject also finds an object whose load has not finished (the
-- engine makes it first and fills it in later). One of those is used only when it is whole: no need-load or
-- need-post-load flag and no async load under way. Otherwise, or when the flags cannot be read, LoadAsset runs as it
-- did before and finishes the load.
-- Depends on: UE4SS's UObject HasAnyFlags and HasAnyInternalFlags reading the object's own flags and its EObjectFlags
-- and EInternalObjectFlags tables (RE-UE4SS 1ba38db4, LuaUObject.hpp 679-726, LuaMod.cpp 637-684).
local flagsRead,notWhole,loading=pcall(function()
    return EObjectFlags.RF_NeedLoad|EObjectFlags.RF_NeedPostLoad|EObjectFlags.RF_NeedPostLoadSubobjects,
        EInternalObjectFlags.AsyncLoading
end)
if not flagsRead or math.type(notWhole)~='integer' or math.type(loading)~='integer' then notWhole,loading=nil,nil end
local flagsNoted=false
local function whole(o) -- true, or false and why: 'loading' or 'unreadable'
    if not notWhole then return false,'unreadable' end
    local read,busy=pcall(function() return o:HasAnyFlags(notWhole) or o:HasAnyInternalFlags(loading) end)
    if not read or type(busy)~='boolean' then return false,'unreadable' end
    if busy then return false,'loading' end
    return true
end
local function asking_part()
    if type(getinfo)~="function" then return "unknown" end
    for level=4,9 do -- 1 pcall, 2 asking_part, 3 load_community_asset, 4 its caller
        local ok,info=pcall(getinfo,level,'Sl')
        if not ok or type(info)~='table' then break end
        if info.what~='C' then
            local source=tostring(info.source or '')
            local name=source:match('^[@=].-([^/\\@=]+)$') or 'chunk'
            return (name:gsub('%.lua$',''):gsub('[^%w_%-%.]','')..':'..tostring(info.currentline or '?')):sub(1,80)
        end
    end
    return 'unknown'
end
function load_community_asset(path)
    local found=StaticFindObject(path)
    local why
    if valid(found) then
        local ok
        ok,why=whole(found)
        if ok then return found end  -- pack-asset-whole
        if why=='unreadable' and not flagsNoted then
            flagsNoted=true -- once a run: every found asset then goes through LoadAsset, as before this loader
            report('PACK_ASSET_FLAGS_UNREADABLE|'..(notWhole and 'read_failed' or 'no_flag_tables'))
        end
    end
    if why~='unreadable' and lateLoadMatch and valid(lateLoadMatch) then
        local match=tostring(lateLoadMatch:GetAddress())..' '..tostring(lateLoadMatch:GetFullName())
        if match~=countedMatch then countedMatch,lateLoads=match,0 end
        if lateLoads<60 then
            lateLoads=lateLoads+1
            report('LOADED_DURING_PLAY|'..tostring(path):sub(1,300)..'|'..asking_part()..(lateLoadPreload and '|preload' or ''))
        end
    end
    local asset,registered=LoadAsset(path)
    if valid(asset) or registered~=false then return asset end
    local package=path:match('^(/Game/Community/[A-Za-z0-9_/-]+)%.[A-Za-z0-9_]+$')
    if not package then return end
    local helpers=loaded('/Script/AssetRegistry.Default__AssetRegistryHelpers',
                         'AssetRegistryHelpers /Script/AssetRegistry.Default__AssetRegistryHelpers')
    signature('/Script/AssetRegistry.AssetRegistryHelpers:GetAssetRegistry',
              {{'ReturnValue','InterfaceProperty',0}})
    signature('/Script/AssetRegistry.AssetRegistry:ScanFilesSynchronous',
              {{'InFilePaths','ArrayProperty',0},{'bForceRescan','BoolProperty',16}})
    local registry=helpers:GetAssetRegistry()
    assert(valid(registry),'community_asset_registry_required')
    registry:ScanFilesSynchronous({package..'.uasset'},false)
    return LoadAsset(path)
end
end -- pack-asset-in-memory
-- FIX(client-scope-once) T3FrontEndClient#1059: the owned command line is checked once per runtime. A process's command
-- line never changes, and scope() runs in every frequent job (about 1,000 times a second): rebuilding the 500-character
-- line, its trimmed copy and the library's name on each call was a large share of the client's garbage.
-- Depends on: the game thread check staying on every call; the checked library object staying valid (it is a CDO).
local scope=(function()
    local checked=nil
    return function()
        assert(IsInGameThread()==true,"game_thread_required")
        if checked~=nil and valid(checked) then return checked end
        local sys=loaded("/Script/Engine.Default__KismetSystemLibrary","KismetSystemLibrary /Script/Engine.Default__KismetSystemLibrary")
        local c=sys:GetCommandLine();c=type(c)=="string" and c or c:ToString()
        assert(c:match("^%s*(.-)%s*$")==EXPECTED,"exact_owned_command_required")
        checked=sys
        return sys
    end
end)()
-- FIX(test-logging-channel) T3BackEndServer#1512: special test logging (lines kept only to find or confirm one open
-- bug) is written only by a Starter whose release channel is test; client_entry writes true here. Logging only:
-- nothing that plays the match reads it.
-- Depends on: client_entry reading this code set's RELEASE.json; the launch visual and vehicle envs passing it on.
local testLogging=false
-- FIX(test-log-times) T3BackEndServer#1512: on the test channel, every line report() writes to the events file also goes
-- to UE4SS.log, which stamps each line with the local time to 0.1 µs (the stamp its "Asset loaded" lines carry), so
-- our lines can be set against the frames of a recording. The events file and a stable Starter stay as they were.
-- Event logging, not a measuring probe. report is reassigned here, before any part is handed it (geometry, next line).
-- Depends on: UE4SS's print going through Output::send, as its own stamped lines do (RE-UE4SS 1ba38db4, LuaLibrary.cpp
-- print_impl); client_entry writing testLogging true only for the test channel (test-logging-channel).
-- FIX(test-event-lines) T3BackEndServer#1512: on the test channel only, one line per flag event and one per death and
-- respawn, with team and slot (the PlayerState's PlayerId), never a name:
--   FLAG_EVENT|grab|pickup|catch|throw|drop|return|capture|flag=<team>|slot=<PlayerId or ->
--   PLAYER_DIED|team=<team>|slot=<PlayerId>  and  PLAYER_RESPAWNED|team=<team>|slot=<PlayerId>
-- A flag event is read when the flag's attachment or movement replicates, through the flag stand events table that
-- flag-release-handoff's hooks already call (no hook of its own); a carrier who is still alive at the release threw,
-- one who is not dropped; a pickup after a throw is a catch; a carried flag that goes home is a capture. Deaths and
-- respawns are read once a client round from the match's PlayerArray (r_bDead), the first sight of each player
-- being no event. At most 300 flag and 1000 death and respawn lines a match. testEvents is a global on purpose:
-- the launcher script's main function has no local to spare (test_client_script_local_budget).
-- Depends on: TopPickup_Flag r_TeamId and GetHeldBy() (bReturned, Holder), as the stingers read them; the stand
-- icons' CachedFlag, refreshed once a second by the flag markers; PlayerState r_TeamId, r_bDead and PlayerId.
-- FIX(test-hit-counts) T3BackEndServer#1512: on the test channel only, once a client round in a match (alive, dead or
-- driving) and only when one is not 0: HITS|given=<n>|health_lost=<n>|seen=<n>|s=<seconds since the last round>.
-- It is a count, not damage:
--   given: this player's own shots (on foot or from a vehicle they drive) that stopped directly on an enemy player's
--     body. Splash is not counted, so a disc that lands at someone's feet and hurts them is not in it; neither is a
--     shot on an enemy's driven vehicle (a vehicle is a plain Engine.Character, a body is not).
--   health_lost: how far this player's own body's health fell (GetHealth read once a round; none while driving).
--     Falls, own disc jumps and anything else that hurts count too: it is health lost, not hits taken.
--   seen: every projectile that stopped in this game, anyone's.
-- Each shot counts once: the client's predicted copy of an own shot (bIsClientProjectile) is skipped and its
-- replicated twin counted, because the vehicle shot log's facts show the predicted copy on a channel the hull boxes
-- ignore (box=0) where the replicated one carries the host's answer; other players' shots have only the replicated one.
-- One registration of ValProjectile:OnProjectileStopped a run serves this and the vehicle shot log (env.shot_stops),
-- which still gets both copies; per stop it reads the copy flag, adds one to seen and checks only whether it is an
-- own shot on an enemy body. At most 1800 lines a match.
-- A stable Starter has no testEvents, so it registers nothing.
-- Depends on: ValProjectile:OnProjectileStopped running on this game for every projectile that stops, with its
-- HitResult (as vehicle-shot-log reads it); the projectile's Instigator being the shooter's pawn; ValCharacter
-- GetHealth answering on the client (as vehicle_hold reads it); the round calling testEvents.round(gs,pc).
if testLogging then
    local to_file=report
    report=function(text)
        to_file(text)
        pcall(print,(tostring(text):gsub('[\r\n]',' '):sub(1,2048))..'\n')
    end
    -- FIX(test-lines-null-reads) T3BackEndServer#1656 [MUST STAY ACTIVE]: nothing here reads from a pawn, a
    -- PlayerState, a projectile, a hit part or its owner before valid() on exactly that object. A read on a null engine
    -- object ends the game (EXCEPTION_ACCESS_VIOLATION), pcall or not: 2027.01.02.001 crashed on joining, in the first
    -- round, before the player had a body.
    -- Depends on: valid() asking the engine (IsValid) without reading the object's fields.
    testEvents=(function()
        local MAX_FLAG,MAX_LIFE=300,1000
        local match,flagLines,lifeLines=nil,0,0
        local flags,lives={},{}
        local function slot_of(pawn)
            local ps=valid(pawn) and pawn.PlayerState  -- test-lines-null-reads
            if not valid(ps) then return '-' end
            local ok,id=pcall(function() return ps.PlayerId end)
            return ok and math.type(id)=='integer' and tostring(id) or '-'
        end
        local function carrier_dead(pawn)
            if not valid(pawn) then return true end
            local ok,dead=pcall(function()
                if pawn.bInitialized==true and pawn:IsAlive()==false then return true end
                local ps=pawn.PlayerState  -- test-lines-null-reads
                return valid(ps) and ps.r_bDead==true
            end)
            return not ok or dead==true
        end
        local function flag_seen(id)
            local row=flags[id]
            local flag=row and row.flag
            if not valid(flag) or flag:GetAddress()~=id then return end
            local ok,team,info=pcall(function() return flag.r_TeamId,flag:GetHeldBy() end)
            if not ok or (team~=1 and team~=2) or not info or type(info.bReturned)~='boolean' then return end
            local holder=not info.bReturned and info.Holder or nil
            local state=info.bReturned and 'home' or (valid(holder) and 'held' or 'dropped')
            local before=row.state
            if state==before then return end
            row.state=state
            local event,slot
            if state=='held' then
                event=before=='home' and 'grab' or (row.thrown and 'catch' or 'pickup')
                row.holder,row.slot,row.thrown=holder,slot_of(holder),nil
                slot=row.slot
            elseif state=='dropped' then
                row.thrown=before=='held' and not carrier_dead(row.holder)
                event,slot=row.thrown and 'throw' or 'drop',row.slot or '-'
                row.holder=nil
            else
                event,slot=before=='held' and 'capture' or 'return',before=='held' and row.slot or '-'
                row.holder,row.slot,row.thrown=nil,nil,nil
            end
            if before==nil or flagLines>=MAX_FLAG then return end  -- the first sight of a flag is no event
            flagLines=flagLines+1
            report('FLAG_EVENT|'..event..'|flag='..team..'|slot='..slot)
        end
        local STOP='/Script/Valhalla.ValProjectile:OnProjectileStopped'
        local MAX_HITS=1800
        local stopHooked,stopFns,hitLines=false,{},0
        local VEHICLE='Class /Script/Engine.Character'  -- a driven vehicle's pawn; a player's body is a ValCharacter
        local given,seen,lost,ownPawn,ownTeam,health,roundAt=0,0,0,nil,nil,nil,nil
        local function count(context,hit)
            local shot=context:get()
            if not valid(shot) then return end  -- test-lines-null-reads
            if shot.bIsClientProjectile==true then return end  -- the predicted copy: its replicated twin counts
            seen=seen+1
            if not ownPawn then return end
            local by=shot.Instigator
            if not valid(by) or by:GetAddress()~=ownPawn then return end
            local part=hit:get().Component:Get()
            local target=valid(part) and part:GetOwner()
            local ps=valid(target) and target.PlayerState  -- test-lines-null-reads
            local team=valid(ps) and ps.r_TeamId
            if (team==1 or team==2) and team~=ownTeam and target:GetClass():GetFullName()~=VEHICLE then
                given=given+1
            end
        end
        local function on_stop(context,hit)
            pcall(count,context,hit)
            for _,fn in ipairs(stopFns) do pcall(fn,context,hit) end
        end
        local function hook_stops()  -- once a run, for the counter and the vehicle shot log together
            if stopHooked then return end
            stopHooked=true
            local ok,why=pcall(function()
                signature(STOP,{{'HitResult','StructProperty',0}})
                RegisterHook(STOP,on_stop,function()end)
            end)
            if not ok then report('TEST_HITS_UNAVAILABLE|'..tostring(why):sub(1,160)) end
        end
        local both,bothFor
        return {
            -- The vehicle shot log's handler, called from the one registration; the answer takes it off again.
            on_stop=function(fn)
                hook_stops()
                stopFns[#stopFns+1]=fn
                return function()
                    for i=#stopFns,1,-1 do if stopFns[i]==fn then table.remove(stopFns,i) end end
                end
            end,
            -- Once a second, from the flag markers' stand pass: this stand's flag reports its events.
            flag=function(flag,events,stand)
                if not valid(flag) then return end
                local id=flag:GetAddress()
                local row=flags[id]
                if row then row.flag=flag else flags[id]={flag=flag};flag_seen(id) end
                if events[id]==stand and stand then
                    if bothFor~=stand then bothFor,both=stand,function(address) stand(address);flag_seen(address) end end
                    events[id]=both
                elseif events[id]==nil then
                    events[id]=flag_seen
                end
            end,
            -- Once a client round in a match: a new match starts the counts again; deaths and respawns.
            round=function(gs,pc)
                if not valid(gs) then return end  -- test-lines-null-reads
                hook_stops()
                local key=tostring(gs:GetAddress())..' '..tostring(gs:GetFullName())
                if key~=match then
                    match,flagLines,lifeLines,flags,lives=key,0,0,{},{}
                    hitLines,given,seen,lost,ownPawn,health,roundAt=0,0,0,0,nil,nil,nil
                end
                pcall(function()
                    gs.PlayerArray:ForEach(function(_,element)
                        local ps=element:get()
                        if not valid(ps) then return end
                        local team=ps.r_TeamId
                        if team~=1 and team~=2 then return end
                        local id,dead=ps:GetAddress(),ps.r_bDead==true
                        local was=lives[id]
                        lives[id]=dead
                        if was==nil or was==dead or lifeLines>=MAX_LIFE then return end
                        lifeLines=lifeLines+1
                        local slot=math.type(ps.PlayerId)=='integer' and tostring(ps.PlayerId) or '-'
                        report((dead and 'PLAYER_DIED' or 'PLAYER_RESPAWNED')..'|team='..team..'|slot='..slot)
                    end)
                end)
                -- test-hit-counts: the same body a round later that has less health lost the difference; a driven
                -- vehicle's own shots count as given, its health is not the player's
                local ok,id,team,now=pcall(function()
                    -- test-lines-null-reads: joining or dead, there may be no pawn or no PlayerState yet.
                    if not valid(pc) then return end
                    local pawn,ps=pc.Pawn,pc.PlayerState
                    if not (valid(pawn) and valid(ps)) then return end
                    local body=pawn:GetClass():GetFullName()~=VEHICLE
                    -- test-lines-null-reads: health only from a set-up player body (true exactly: a vehicle's missing
                    -- field reads as a truthy TrivialObject); while joining a body can be valid but not set up yet.
                    local set_up=body and pawn.bInitialized==true
                    return pawn:GetAddress(),ps.r_TeamId,set_up and pawn:GetHealth() or nil
                end)
                if not ok then id,team,now=nil,nil,nil end
                if id and id==ownPawn and type(health)=='number' and type(now)=='number' and now<health then
                    lost=lost+(health-now)
                end
                ownPawn,ownTeam,health=id,team,now
                local at=os.clock()
                if (given>0 or seen>0 or lost>0) and hitLines<MAX_HITS then
                    hitLines=hitLines+1
                    report(('HITS|given=%d|health_lost=%.0f|seen=%d|s=%s'):format(given,lost,seen,
                        roundAt and ('%.2f'):format(at-roundAt) or '-'))
                end
                given,seen,lost,roundAt=0,0,0,at
            end,
        }
    end)()
end
local mapDefinitions=assert(loadfile(@@MAP_DEFINITIONS@@))()
local configure_geometry=assert(loadfile(@@GEOMETRY@@))()({valid=valid,report=report,signature=signature,settings=assert(loadfile(@@LEVEL_SETTINGS@@))(),descriptors=mapDefinitions})
local configure_weather=assert(loadfile(@@SNOWBLIND_WEATHER@@))()({valid=valid,keep=keep,report=report,scope=scope,descriptors=mapDefinitions})
-- BEGIN vehicle exit input
-- FIX(vehicle-seat-input) #859: a private action with exactly one key. Listening to a
-- game action would also consume the player's other keys for that action.
-- Depends on: UE 5.3 PlayerInput.cpp PostInitProperties copying InputSettings when
-- OpenLevel creates the match player. Never rebuild existing keymaps or save settings.
local vehicleExit=(function()
 local seatKey=nil
 if not seatKey or SPECTATOR_ROLE~='player' then return end
 local wanted=false
 for _,row in pairs(mapDefinitions) do
  if type(row)=='table' and row.asset_pack_gameplay and row.asset_pack_gameplay.vehicles then wanted=true;break end
 end
 if not wanted then return end
 local action='T3StarterSeat_'..seatKey
 local state={key=seatKey}
 local pending,expiry,warning
 local function warn()
  if not warning then warning=true;pcall(report,'VEHICLE_EXIT_INPUT_UNAVAILABLE|mapping') end
 end
 local function drop()
  if not pending then return end
  local ok=pcall(function() pending.settings:RemoveActionMapping(pending.mapping,false) end)
  if ok then pending=nil else warn() end
 end
 local function prepare(pc)
  drop()
  if pending then return end
  state.action=nil
  if not valid(pc) or not pc:IsLocalPlayerController() or not scope():IsStandalone(pc) then return end
  local api=StaticFindObject('/Script/Engine.Default__GameplayStatics')
  if api:GetNumLocalPlayerControllers(pc)~=1 then return end
  local settings=StaticFindObject('/Script/Engine.Default__InputSettings')
  if not valid(StaticFindObject('/Script/Engine.InputSettings:RemoveActionMapping')) then warn();return end
  local rows=settings.ActionMappings
  local count=rows:GetArrayNum()
  if count>2048 then return end
  for i=1,count do
   if rows[i].ActionName:ToString():lower()==action:lower() then warn();return end
  end
  local mapping={ActionName=FName(action),Key={KeyName=FName(seatKey)}}
  pending={settings=settings,mapping=mapping}
  expiry=os.time()+65
  settings:AddActionMapping(mapping,false)
  state.action=mapping.ActionName
 end
 function state.prepare(pc)
  if not pcall(prepare,pc) then drop();warn() end
 end
 -- Remove only our single temporary default. The newly created player's private
 -- copy stays in place, inert unless the occupant's listener is on the input stack.
 function state.arrival()
  if not pending then return end
  local ok,ready=pcall(function()
   if os.time()>=expiry then return true end
   local pcs=FindAllOf('ValPlayerController') or {}
   for _,pc in ipairs(pcs) do
    if valid(pc) and pc:IsLocalPlayerController() and not pc:HasAuthority()
       and not scope():IsStandalone(pc) and valid(pc.PlayerInput) then return true end
   end
  end)
  if ready or not ok then drop() end
 end
 function state.stop()
  drop()
  if pending then drop() end
  if state.release then state.release() end
 end
 return state
end)()
if externalTravel and vehicleExit then
 PhoenixPrepareVehicleExit=vehicleExit.prepare
 PhoenixStopVehicleExit=vehicleExit.stop
end
-- END vehicle exit input
-- T3_ASSET_PACK_CLIENT_V1
-- FIX(asset-pack-client-collision) #614 (T3BackEndServer#857)
-- Depends on: client_entry.py giving the selected map asset_pack_gameplay from the pack.json the host announced
-- and asset_pack_layout from its own editor_layout entries; runtime-fixes/asset_pack_shapes.lua (shared byte
-- for byte with the host) turning each placement's source_transform and retail anchor into world shapes.
-- A map with asset packs gets the pack's collision on this client's copy of each replicated retail generator,
-- exactly as the host builds it, so movement prediction agrees. Anything that can't be built stops the game
-- (RUNTIME_ERROR|asset_pack_...): this client never plays against different collision from the host. The
-- model is optional per player: it is drawn only for the announced version, and any model failure keeps the
-- retail look. REQUIRED FOLLOW-UP for #614 (DMW, Dec 19): step 1 is not done until the skeletal TA generator
-- model, with its damage morphs, is installed and drawn. Only a static mesh is drawn here and nothing installs
-- a model yet.
-- The client's force field mirror (set below with force_field_access) and its vehicle sweep failure flag.
local mirrorFieldEnv,vehicleFieldFailed=nil,false
local asset_pack_runtime=function(env)
 local valid,report,descriptors=env.valid,env.report,env.descriptors
 local keep=keep or function(o) return o end  -- kept-object-identity: client.lua's keep (plain where a test cuts this out)
 local GENERATOR='BlueprintGeneratedClass /Game/Topaz/Game/Objectives/BP_Objective_Generator.BP_Objective_Generator_C'
 local TURRET='BlueprintGeneratedClass /Game/Topaz/Game/AI/BotPawns/BP_Topaz_BaseTurret.BP_Topaz_BaseTurret_C'
 -- Layout roles this client builds pack collision on (the host's base kit places both on retail actors).
 local CLIENT_LAYOUT_ROLES={generator=true,turret=true,radar=true}
 local RADAR='BlueprintGeneratedClass /Game/Topaz/Game/Objectives/BP_Objective_RadarSensor.BP_Objective_RadarSensor_C'
 local HORIZONTAL_CM,VERTICAL_CM=425,650
 local shapes,failed,built,used,world,actorsPlaced,teamWait=nil,false,{},{},nil,false,{}
 local vehicles,owner,vehicleState
 local restartMatch,restarts,restartAt,restartRefused
 local vehicleReportState
 -- FIX(vehicle-camera-screen-shape) #896: keep the warning at match scope, even if the vehicle service restarts.
 -- Depends on: the fresh vehicle runtimes all reporting through this match's callback.
 local function vehicle_report_for(match,worldKey)
  if not vehicleReportState or vehicleReportState.match~=match or vehicleReportState.world~=worldKey then
   local shapeSaid=false
   local function report_vehicle(line)
    if line=='VEHICLE_VIEW_SHAPE|kept_16_9' then
     if shapeSaid then return end
     shapeSaid=true
    end
    report(line)
   end
   vehicleReportState={match=match,world=worldKey,write=report_vehicle}
  end
  return vehicleReportState.write
 end
 local vehiclePads,padMeshes,sceneryMeshes={},{},{}
 local posing={}  -- skeletal models drawn hidden until their pose is checked
 local turrets,turretClock,turretHooked,turretTimer
 -- FIX(objective-state-reading) #1002: one reading of an objective's state, for its mesh (state_of) and for a
 -- turret's pose (turret_anim.lua). A turret dies at health 0 or below while its downed flag may not reach this
 -- client, so health counts as well. Health is read only once the actor's maximum has arrived, so a turret
 -- whose health hasn't replicated yet never reads as destroyed.
 -- Depends on: GetHealth and GetHealthMax replicating together; TopPoweredComponent r_bOwnerDowned and
 -- r_bGeneratorPowered on the actor's own PoweredComp.
 -- Returns destroyed (true or nil), then the component's power (a boolean or nil) and the component.
 -- FIX(turret-shot-lead-source) T3BackEndServer#1439: the world's projectiles, for turret_anim's short look after a
 -- turret's fire cue. Never a begin-play hook: the shipped UE4SS settings turn HookBeginPlay off.
 -- Depends on: turret-shot-lead (turret_anim.lua looks only while a turret waits for its shot); FindAllOf finding
 -- subclasses of ValProjectile.
 local function find_projectiles() return FindAllOf('ValProjectile') or {} end
 local function objective_state(actor)
  local ok,health=pcall(function() return actor:GetHealth() end)
  if ok and type(health)=='number' and health<=0 then
   local known,most=pcall(function() return actor:GetHealthMax() end)
   if not known or type(most)~='number' or most>0 then return true end
  end
  local comp
  pcall(function() comp=actor.PoweredComp end)
  if not valid(comp) then return nil end
  local owned,owner=pcall(function() return comp:GetOwner() end)
  if not owned or not valid(owner) or owner:GetAddress()~=actor:GetAddress() then return nil end
  if comp.r_bOwnerDowned==true then return true end
  local power=comp.r_bGeneratorPowered
  if type(power)~='boolean' then power=nil end
  return nil,power,comp
 end
 local sentries={}
 local objectives,objectiveClock,objectiveState
 local bars
 local changing,stationHealth={},{}
 local stationShapes={}  -- vehicle_station pack actor id -> its plain actor's collision components
 local stations,viewer={},nil
 local fx
 local function local_effect_actor()
  local actor=fx.actor
  return valid(actor) and actor.bReplicates==false and actor:GetAddress()==fx.address
         and actor:GetFullName()==fx.name and valid(actor:GetWorld()) and tostring(actor:GetWorld():GetAddress())==world
 end
 local function reset()
  objectiveState=nil
  for _,station in pairs(stations) do station.cancel=nil end
  if fx then
   pcall(fx.player.close)
   pcall(function() if local_effect_actor() then fx.actor:K2_DestroyActor() end end)
   fx=nil
  end
  viewer=nil
  if vehicles and vehicles.stop then vehicles.stop() end
  vehicles,owner,vehicleState=nil,nil,nil
  turretTimer=nil;turretClock=nil
  sentries={}
  if turrets then turrets.stop() end
  if objectives then objectives.stop() end
  if bars then bars.stop() end
 end
 local function directory()return assert(env.shapes_path:match('^(.*/)'),'vehicle_runtime_directory') end
 local function fail(reason)
  failed=true
  report('RUNTIME_ERROR|asset_pack_'..tostring(reason):gsub('[\r\n|]',' '):sub(1,300))
 end
 local function module()
  if shapes==nil then
   assert(type(env.shapes_path)=='string','shapes_module_missing')
   shapes=assert(loadfile(env.shapes_path))()
  end
  return shapes
 end
 -- FIX(turret-model-aim) #648: TA's turret aim and recoil on the checked pack model (runtime-fixes/turret_anim.lua).
 -- Depends on: GameplayCue.Shoot.Fire reaching every client through the turret ability system component's
 -- NetMulticast_InvokeGameplayCueExecuted_WithParams (probe 2, Dec 20); the component's owner being the turret.
 local FIRE_CUE='GameplayCue.Shoot.Fire'
 local IMPACT_CUE='GameplayCue.Shoot.Projectile.Impact'
 local turret_effect
 local FIRE_RPC='/Script/GameplayAbilities.AbilitySystemComponent:NetMulticast_InvokeGameplayCueExecuted_WithParams'
 -- FIX(turret-anim-optional) #660: a turret_anim.lua that won't load leaves the TA turret model still (no aim or
 -- recoil), logged once; it never ends the player's match (a .009 client without the file was sent home).
 -- Depends on: turrets staying a table of bind/tick/stop/fired, and RUNTIME_ERROR lines ending the client match.
 local STILL_TURRETS={bind=function()end,tick=function()end,stop=function()end,fired=function()end}
 local function turret_aim()
  if not turrets then
   local ok,start=pcall(function() return assert(loadfile(directory()..'turret_anim.lua'))() end)
   -- FIX(pack-socket-place) #1016: the shared pack-socket helper for parts mounted on a pack socket row.
   -- Depends on: vehicle_anim.lua's socketsOnly entry; without it such a part stays off with part_socket_helper.
   local found,sockets=pcall(function() return assert(loadfile(directory()..'vehicle_anim.lua'))()({socketsOnly=true}) end)
   if ok then
    ok,start=pcall(start,{valid=valid,keep=keep,report=report,rotator_quat=module().rotator_quat,quat_mul=module().quat_mul,
                          rotate=module().rotate,load_asset=env.load_asset,pack_socket=found and sockets or nil,
                          objective_state=objective_state,find_projectiles=find_projectiles})
   end
   if not ok then
    report('ASSET_PACK_TURRET_ANIM|ok=0|reason='..tostring(start):gsub('[\r\n|]',' '):sub(1,160))
    turrets=STILL_TURRETS
    return turrets
   end
   turrets=start
  end
  if not turretHooked then
   turretHooked=true
   local ok,why=pcall(RegisterHook,FIRE_RPC,function(context,tag,_,parameters)
    pcall(function()
     if stopped or failed or not turrets then return end
     local cue=tag:get().TagName:ToString()
     if cue~=FIRE_CUE and cue~=IMPACT_CUE then return end
     local actor=context:get():GetOwner()
     if cue==FIRE_CUE then pcall(turrets.fired,actor) end
     if parameters and valid(actor) then turret_effect(actor,cue,parameters) end
    end)
   end)
   if not ok then report('ASSET_PACK_TURRET_FIRE_HOOK|ok=0|reason='..tostring(why):gsub('[\r\n|]',' '):sub(1,120)) end
  end
  return turrets
 end
 -- FIX(objective-loop-rate) #641: the generator's (and later the sensor's) TA loop, eased as TA's Tick eases it
 -- (runtime-fixes/objective_anim.lua). A missing or failing file leaves the model still, logged once; never the
 -- match. Depends on: model.loop from asset_packs._loop; the retail generator's IsOnline() reading false only while
 -- it is destroyed (TA's BlownUp state); team power as the emergency lighting reads it (any online generator, or
 -- none on that team).
 local STILL_OBJECTIVES={bind=function()end,tick=function()end,stop=function()end}
 local function objective_loop()
  if not objectives then
   local ok,start=pcall(function() return assert(loadfile(directory()..'objective_anim.lua'))() end)
   if ok then ok,start=pcall(start,{valid=valid,keep=keep,report=report,load=env.load_asset}) end
   if not ok then
    report('ASSET_PACK_LOOP_ANIM|ok=0|reason='..tostring(start):gsub('[\r\n|]',' '):sub(1,160))
    start=STILL_OBJECTIVES
   end
   objectives=start
  end
  return objectives
 end
 -- FIX(objective-health-bars) #692: TA's objective name, shield bar and health bar over the pack generator, turret
 -- or radar the player aims at (runtime-fixes/objective_bars.lua). A missing or failing file draws no bars, logged
 -- once; never the match. Depends on: each built objective bound with its pack collision components and source
 -- transform (below); the retail objective answering GetHealth/GetHealthMax on the client.
 local NO_BARS={bind=function()end,tick=function()end,stop=function()end}
 local function objective_bars()
  if not bars then
   local ok,start=pcall(function() return assert(loadfile(directory()..'objective_bars.lua'))() end)
   -- FIX(objective-bar-frame-loop) #715: the bars' own frame loop runs each step in the owned game thread.
   -- Depends on: scope() as the 25 ms ski and speed polls use it.
   local function schedule(ms,fn) return ExecuteInGameThreadWithDelay(ms,function() if pcall(scope) then fn() end end) end
   if ok then ok,start=pcall(start,{valid=valid,keep=keep,report=report,schedule=schedule,score_bars=env.score_bars}) end
   if not ok then
    report('ASSET_PACK_OBJECTIVE_BARS|ok=0|reason='..tostring(start):gsub('[\r\n|]',' '):sub(1,160))
    start=NO_BARS
   end
   bars=start
  end
  return bars
 end
 -- FIX(client-station-radar) T3BackEndServer#947: each TA vehicle station may have a hidden retail radar as its
 -- health owner (TA's TrVehicleStation: 4000 health). It is optional: with none, nothing here changes. A same-team
 -- radar within 100 cm (3D) of a vehicle_station pack actor's source_transform.position_cm is that station's, checked
 -- before the radar layout match, so it never takes a radar slot (a real radar sits at its own TA anchor). The
 -- client hides it, turns its collision off (component settings don't replicate), never counts it as a radar
 -- (layout match, minimap count and binding) and draws the station's health without a name.
 -- Depends on: the host spawning it exactly at that position on the pack actor's team (#947 contract); the client's
 -- asset_pack_actors carrying id, role, team and source_transform (Tribes3MapTool asset_pack_maps.pack_actors).
 local STATION_RADAR_CM=100
 local function station_for(row,team,place)
  local actors=type(row)=='table' and row.asset_pack_actors
  if type(actors)~='table' or (team~=1 and team~=2) or type(place)~='table' then return nil end
  for _,packActor in ipairs(actors) do
   local p=type(packActor)=='table' and packActor.role=='vehicle_station' and packActor.team==team
           and type(packActor.source_transform)=='table' and packActor.source_transform.position_cm
   if type(p)=='table' and type(p[1])=='number' and type(p[2])=='number' and type(p[3])=='number'
      and type(place.X)=='number' and type(place.Y)=='number' and type(place.Z)=='number'
      and (p[1]-place.X)^2+(p[2]-place.Y)^2+(p[3]-place.Z)^2<=STATION_RADAR_CM^2 then
    return packActor
   end
  end
 end
 -- The station a replicated radar belongs to, or nil: for the radar client's count and minimap binding.
 local function station_radar(row,actor)
  if not valid(actor) then return nil end
  local team=-1
  pcall(function() team=actor:GetTeamId() end)
  if team~=1 and team~=2 then pcall(function() team=actor.r_TeamId end) end
  local ok,place=pcall(function() return actor:K2_GetActorLocation() end)
  if not ok then return nil end
  return station_for(row,team,place)
 end
 -- The retail objective's own overlay (TopOverlayComponent: the game's icon and bars), by its exact class.
 local function is_overlay(part)
  -- An unreadable class is unknown. Retry once before deciding whether to keep the retail look.
  for _=1,2 do
   local ok,name=pcall(function() return part:GetClass():GetFName():ToString() end)
   if ok and type(name)=='string' and name~='' and name~='None' then return name=='TopOverlayComponent' end
  end
 end
 local function hide_station_radar(radar,station)
  local ok,why=pcall(function()
   radar:SetActorEnableCollision(false)
   radar:SetActorHiddenInGame(true)
  end)
  -- FIX(station-radar-overlay-off) #780: hiding the actor leaves its overlay component's own flags visible, so turn
  -- the radar's overlay off too: the game's radar bar (radar icon, radar health) never shows on a station, which
  -- keeps our bar (objective-bars-game-overlay-roles).
  -- Depends on: the station's retail radar carrying a TopOverlayComponent (a PrimitiveComponent) and
  -- objective-bars-game-overlay-roles leaving vehicle_station out of the roles the game draws its own bar for.
  pcall(function()
   local parts=radar:K2_GetComponentsByClass(env.load_class('/Script/Engine.PrimitiveComponent')) or {}
   for i=1,#parts do
    local part=module().native_element(parts[i])
    -- This entire radar is hidden. An unknown part here may still draw a second bar.
    if valid(part) and is_overlay(part)~=false then part:SetVisibility(false,false) end
   end
  end)
  report('ASSET_PACK_STATION_RADAR|id='..tostring(station.id)..'|team='..tostring(station.team)..'|hidden='..(ok and 1 or 0)..
         (ok and '' or '|reason='..tostring(why):gsub('[\r\n|]',' '):sub(1,120)))
 end
 local function team_powered(team)
  local gs=objectiveState
  local generators=valid(gs) and gs.r_Generators
  if not generators then return true end
  local any,online=false,false
  for i=1,math.min(generators:GetArrayNum(),64) do
   local weak=generators[i]
   local actor=weak and weak:Get()
   if valid(actor) and actor.r_TeamId==team then
    any=true
    if actor:IsOnline()==true then online=true end
   end
  end
  return online or not any
 end
 local function objective_holds(actor)
  -- A powered objective (the radar) answers from its own replicated TopPoweredComponent: alive while not downed
  -- (TA's BlownUp), powered while its generator powers it. The generator answers from IsOnline().
  -- Remember only the kind of owner. A replacement component belongs to this tick,
  -- while the previous component may already have been collected.
  local powered=false
  pcall(function() powered=valid(actor.PoweredComp) end)
  return function(name)
   if not valid(actor) then return false end
   if powered then
    local comp=actor.PoweredComp
    if not valid(comp) then return false end
    if name=='alive' then return comp.r_bOwnerDowned~=true end
    if name=='powered' then return comp.r_bGeneratorPowered~=false end
    return false
   end
   if name=='alive' then return actor:IsOnline()~=false end
   if name=='powered' then return team_powered(actor.r_TeamId) end
   return false
  end
 end
 -- Every pack placement of every map with packs must build before the game joins, as the host refuses to
 -- start a pack map whose placements can't (anchor_drift, a bad source_transform).
 local function check()
  local ok,why=pcall(function()
   for id,row in pairs(descriptors) do
    if type(row)=='table' and row.asset_pack_gameplay~=nil then
     -- FIX(asset-pack-plain-only-map) Tribes3MapTool#586: a station-only map has no legacy objective placements.
     -- Depends on: pack_actors validating the plain roles before pack_placements counts both kinds of placement.
     local layout=row.asset_pack_layout
     assert(layout==nil or (type(layout)=='table' and (#layout>0 or next(layout)==nil)),
            'layout_invalid='..tostring(id))
     layout=layout or {}
     -- The host's own rule (network.lua): a pack map must place at least one role its packs carry.
     local roles={}
     for index,entry in ipairs(layout) do roles[index]=entry.role end
     -- FIX(asset-pack-plain-actors) T3BackEndServer#865: the station and pad get plain actors, as on the host.
     -- Depends on: client_entry.py giving the map's editor_layout pack_actors as asset_pack_actors, and the
     -- shared asset_pack_shapes pack_actors/place_actor; the host never replicates its own copy.
     local actors,bad,stationPairs,skipped=module().pack_actors(row.asset_pack_gameplay,row.asset_pack_actors)
     assert(actors,'actors_invalid='..tostring(bad)..'|'..tostring(id))
     -- FIX(asset-pack-plain-actor-skip) T3BackEndServer#1117: as on the host, vehicles need a real station pair, and
     -- a bad plain actor is skipped, not the map.
     -- Depends on: asset_pack_shapes.pack_actors returning the pair count third and the skipped actors fourth.
     assert(not row.asset_pack_gameplay.vehicles or (stationPairs or 0)>0,'vehicle_station_pair_required')
     -- The map's whole list counts as its pack placements, as on the host: a map whose only pack objects are
     -- skipped plays on.
     local placed,none=module().pack_placements(row.asset_pack_gameplay,roles,row.asset_pack_actors)
     assert(placed,tostring(none)..'='..tostring(id))
     for index,entry in ipairs(layout) do
      -- asset-pack-two-poses (T3BackEndServer#875): the rows are checked at their source; where the host stood each
      -- actor is read per actor below (pack_made), and the anchor may be the T3 prop's corrected place.
      local source=entry.source_transform
      local made,reason=module().placement_shapes(row.asset_pack_gameplay,entry.role,source,
                                                  type(source)=='table' and source.position_cm or nil,
                                                  entry.variant)
      if made then
       assert(CLIENT_LAYOUT_ROLES[entry.role],'role_unsupported='..tostring(entry.role))
      else
       assert(reason=='retail_role','placement_invalid='..tostring(entry.id or index)..'|'..tostring(reason))
      end
     end
     report('ASSET_PACK_CLIENT_READY|map='..tostring(id)..'|placements='..placed)
    end
   end
  end)
  if not ok then fail(why) end
 end
 local function map_row(gs)
  local name=gs:GetFullName()
  if not name:find('/Game/Maps/Community/',1,true) then return nil end
  for _,row in pairs(descriptors) do
   if type(row)=='table' and type(row.world)=='string' and name:find(row.world,1,true) then return row end
  end
 end
 -- The host spawns each generator and turret at its layout anchor on the entry's team; take the nearest unused
 -- one of that layout role.
 local function entry_for(row,actor,layoutRole,team)
  local place=actor:K2_GetActorLocation()
  local best,nearest
  for index,entry in ipairs(row.asset_pack_layout or {}) do
   -- asset-pack-two-poses (T3BackEndServer#875): the host stands a pack-backed actor at its source and a fallen-back
   -- one at its anchor (the T3 prop's corrected place), so either place matches.
   local source=type(entry.source_transform)=='table' and entry.source_transform.position_cm or nil
   for _,p in ipairs({entry.anchor_position_cm,source}) do
    if entry.role==layoutRole and entry.team==team and not used[index] and type(p)=='table' then
     local d=math.sqrt((p[1]-place.X)^2+(p[2]-place.Y)^2)
     if d<=HORIZONTAL_CM and math.abs(place.Z-p[3])<=VERTICAL_CM and (not nearest or d<nearest) then
      best,nearest=index,d
     end
    end
   end
  end
  return best
 end
 -- FIX(asset-pack-host-retail) T3BackEndServer#875
 -- Depends on: the host standing a pack-backed actor at its source_transform and moving one whose pack it could not
 -- build to its retail pose (asset-pack-host-fallback-pose), and asset_pack_shapes.host_pose (shared, byte for byte).
 -- This actor's pack shapes, or nil when the host fell back to retail for it: then this Starter builds no pack
 -- collision and draws no model at the moved actor either (logged once: ASSET_PACK_HOST_RETAIL), so movement and
 -- look match the host. A place that is neither its source nor its retail pose is treated the same way.
 local hostRetail={}
 local function pack_made(row,entry,kind,actor)
  local source=entry.source_transform
  local here=type(source)=='table' and source.position_cm or nil
  if here then
   local p=actor:K2_GetActorLocation()
   local pose,bad=module().host_pose(source,entry.anchor_position_cm,{p.X,p.Y,p.Z},kind=='turret')
   if pose~='pack' then
    if not hostRetail[tostring(entry.id)] then
     hostRetail[tostring(entry.id)]=true
     report('ASSET_PACK_HOST_RETAIL|id='..tostring(entry.id)..'|kind='..kind..'|pose='..tostring(pose or bad))
    end
    return nil
   end
  end
  local made,reason=module().placement_shapes(row.asset_pack_gameplay,kind,source,here,entry.variant)
  assert(made,'placement_invalid='..tostring(entry.id)..'|'..tostring(reason))
  return made
 end
 -- The pack model, for exactly the announced version that this session's game holds (client_entry.py writes
 -- asset_pack_models only then). Any failure removes what was added and keeps the retail look; collision is the
 -- pack's either way. hide_retail hides the owner's retail parts (the generator); the plain station and pad
 -- actors have none.
 -- FIX(asset-pack-skeletal-models) #614
 -- Depends on: asset_packs._model giving the object path and kind, SkeletalMeshComponent:SetSkeletalMeshAsset
 -- (as the champion weapon overlay uses it), and the model collision off: the pack's shapes stay the collision.
 local MODEL_CLASSES={static='/Script/Engine.StaticMeshComponent',skeletal='/Script/Engine.SkeletalMeshComponent'}
 -- FIX(objective-overlay-kept) #780: the retail objective's own overlay (TopOverlayComponent, the game's icon and
 -- bars) stays when the pack model hides the retail parts, lifted to just above the model's top, so the game's bar
 -- shows by its own rules; ours is never drawn for these roles (objective-bars-game-overlay-roles). Only the overlay
 -- is spared; every other retail part is hidden as before. If the lift fails the overlay stays visible where the
 -- retail objective put it (DeadManWalking, Dec 25: a bar in the wrong place beats none); logged as
 -- ASSET_PACK_OBJECTIVE_OVERLAY kept=0 with the reason.
 -- Depends on: the overlay being a PrimitiveComponent of class TopOverlayComponent on the retail generator, turret
 -- or sensor (probe runs 1 and 2, Dec 23), KismetSystemLibrary.GetComponentBounds on the drawn model, and
 -- objective-bars-game-overlay-roles never drawing ours for the generator, turret and sensor.
 local OVERLAY_LIFT_CM=50
 local overlayReported={}
 -- Identify all parts before hiding any. Never guess that an unreadable objective overlay is a mesh.
 local function model_parts(retail,role)
  local hide,overlays={},{}
  for i=1,#retail do
   local part=module().native_element(retail[i])
   if valid(part) then
    local overlay=is_overlay(part)
    if overlay then overlays[#overlays+1]=part
    elseif part:IsVisible() then
     if overlay==nil and (role=='generator' or role=='base_turret' or role=='sensor') then return nil end
     hide[#hide+1]=part
    end
   end
  end
  return hide,overlays
 end
 -- Lift exactly the overlays we spared above the drawn model's top; on failure leave them where they are.
 local function keep_overlays(overlays,model,roleName)
  if #overlays==0 then return end
  local ok,why=pcall(function()
   local sys=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
   assert(valid(sys),'overlay_bounds')
   local origin,extent={},{}
   sys:GetComponentBounds(model,origin,extent,{})
   local o,e=origin.Origin or origin,extent.BoxExtent or extent
   assert(type(o.Z)=='number' and type(e.Z)=='number' and e.Z>0 and o.Z+e.Z<math.huge,'overlay_bounds')
   for _,part in ipairs(overlays) do
    local at=part:K2_GetComponentLocation()
    part:K2_SetWorldLocation({X=at.X,Y=at.Y,Z=o.Z+e.Z+OVERLAY_LIFT_CM},false,{},true)
   end
  end)
  local key=roleName..(ok and '|kept' or '|failed')  -- each role's first success and first failure
  if not overlayReported[key] then
   overlayReported[key]=true
   report('ASSET_PACK_OBJECTIVE_OVERLAY|role='..roleName..'|kept='..(ok and #overlays or 0)
          ..(ok and '' or '|reason='..tostring(why):gsub('[\r\n|]',' '):sub(1,120)))
  end
 end
 -- FIX(asset-pack-team-looks) #817: the look of the placement's team (1, 2 or the neutral 255), as asset_packs.py
 -- builds it: that team's own mesh, or the role's mesh with that team's material slots set. A team with no row draws
 -- the role's model; a slot whose material can't be loaded keeps the mesh's own and is reported, never fatal.
 -- Depends on: asset_packs._team_looks rows {team, mesh?, kind?, materials}; callers passing the layout entry's or
 -- the pack actor's team.
 local function team_look(model,team)
  for _,look in ipairs(type(model.teams)=='table' and model.teams or {}) do
   if look.team==team then return look end
  end
 end
 local function draw_model(row,owner,roleName,placement,model,hide_retail,team)
  -- flag-stand-pack-model: a role drawn without collision (the flag stand) carries its own scale and pivot.
  local role=row.asset_pack_gameplay.roles[roleName] or type(model.frame)=='table' and model.frame or nil
  local frame=role and module().source_transform(placement)
  local look=team_look(model,team)
  local kind=look and look.mesh and look.kind or model.kind
  if not frame or not MODEL_CLASSES[kind] then return nil,'model_kind' end
  -- The registry can raise on an optional asset. Collision already succeeded and stays in force.
  local loaded,mesh=pcall(env.load_asset,look and look.mesh or model.mesh)
  if not loaded or not valid(mesh) then return nil,'model_mesh' end
  local found,primitive=pcall(env.load_class,'/Script/Engine.PrimitiveComponent')
  if not found or not valid(primitive) then return nil,'model_class' end
  local ready,class=pcall(env.load_class,MODEL_CLASSES[kind])
  if not ready or not valid(class) then return nil,'model_class' end
  local retail=hide_retail and owner:K2_GetComponentsByClass(primitive) or {}
  local component=owner:AddComponentByClass(class,true,{Rotation={X=0,Y=0,Z=0,W=1},
                                            Translation={X=0,Y=0,Z=0},Scale3D={X=1,Y=1,Z=1}},false)
  if not valid(component) then return nil,'model_component' end
  local hidden,overlays={}
  local ok,why=pcall(function()
   local size=frame.scale*row.asset_pack_gameplay.cm_per_unit
   local scale=role.source_scale*size
   local offset=module().rotate(frame.rotation,{role.pivot[1]*size,role.pivot[2]*size,role.pivot[3]*size})
   component:SetCollisionEnabled(0)
   component:SetAbsolute(true,true,true)
   if kind=='skeletal' then
    -- FIX(asset-pack-skeletal-ref-pose) #633
    -- Depends on: SkinnedMeshComponent:SetSkinnedAssetAndUpdate(mesh,true) reinitialising the pose, and the pose
    -- check below (GetNumBones, GetBoneName, GetRefPoseTransform, GetSocketTransform in parent bone space). No
    -- animation evaluates this component's pose before that check passes (vehicle_anim.lua starts only on a
    -- checked, shown station or pad, #638, and falls back to this pose); bound without a pose reset its parts drew
    -- scattered (Blueshift, Dec 20). Retail TRIBES 3 has no SetForceRefPose (a plain C++ call, absent from
    -- TribesRivals.exe; calling it removed every model, Dec 20). The exe does carry the reflected bForceRefpose
    -- flag, set here only as a hint: a failed write never removes a model. The check alone decides.
    -- It stays hidden, retail untouched, until the pose matches the mesh's own reference pose.
    component.VisibilityBasedAnimTickOption=0  -- AlwaysTickPoseAndRefreshBones: refresh while hidden
    component:SetVisibility(false,false)
    pcall(function() component.bForceRefpose=true end)
    component:SetSkinnedAssetAndUpdate(mesh,true)  -- bReinitPose, as the vehicle debris and lights bind theirs
    local shown=component.SkeletalMesh  -- read back as the champion weapon overlay does
    assert(valid(shown) and shown:GetAddress()==mesh:GetAddress(),'model_set_mesh')
   else
    assert(component:SetStaticMesh(mesh)~=false,'model_set_mesh')
   end
   for _,slot in ipairs(look and look.materials or {}) do
    local material=env.load_asset(slot.asset)
    if valid(material) then component:SetMaterial(slot.slot,material)
    else report('ASSET_PACK_TEAM_MATERIAL_MISSING|role='..roleName..'|team='..tostring(team)..'|slot='..tostring(slot.slot)) end
   end
   component:K2_SetWorldTransform({Rotation=frame.rotation,Translation={X=frame.position[1]+offset[1],
     Y=frame.position[2]+offset[2],Z=frame.position[3]+offset[3]},Scale3D={X=scale,Y=scale,Z=scale}},false,{},true)
   -- UE4SS returns this array as remote params; read each with :get() (asset_pack_shapes.native_element).
   -- A skeletal model hides retail only once its pose is checked (check_pose).
   if kind~='skeletal' then
    local parts
    parts,overlays=model_parts(retail,roleName)
    assert(parts,'objective_part_class')
    for _,part in ipairs(parts) do hidden[#hidden+1]=part;part:SetVisibility(false,false) end
   end
  end)
  if not ok then
   for _,part in ipairs(hidden) do if valid(part) then part:SetVisibility(true,false) end end
   if valid(component) then component:K2_DestroyComponent(owner) end
   return nil,'model_'..tostring(why):sub(1,120)
  end
  if overlays then keep_overlays(overlays,component,roleName) end
  return component,nil,retail,kind
 end
 -- The worst bone difference between the component's evaluated pose and the mesh's own reference pose:
 -- (translation cm, rotation 1-|dot|, bones). An exploded draw shows here before anyone sees it.
 local POSE_CM,POSE_TURN,POSE_TICKS=0.5,1e-3,40
 local function pose_error(component)
  local count=component:GetNumBones()
  assert(type(count)=='number' and count>0,'pose_no_bones')
  local cm,turn=0,0
  for index=0,count-1 do
   local name=component:GetBoneName(index)
   local want,have=component:GetRefPoseTransform(index),component:GetSocketTransform(name,3)  -- RTS_ParentBoneSpace
   local a,b=want.Translation,have.Translation
   local distance=math.sqrt((a.X-b.X)^2+(a.Y-b.Y)^2+(a.Z-b.Z)^2)
   local q,r=want.Rotation,have.Rotation
   local angle=math.abs(1-math.abs(q.X*r.X+q.Y*r.Y+q.Z*r.Z+q.W*r.W))
   -- math.max can silently discard a NaN and mark corrupt bones as a match.
   assert(distance<math.huge and angle<math.huge,'pose_nonfinite')
   cm,turn=math.max(cm,distance),math.max(turn,angle)
  end
  return cm,turn,count
 end
 -- FIX(asset-pack-model-states) #776: state changes affect only the checked visual, never collision.
 -- Depends on: asset_packs._model_states, the matched layout team, and the station radar's replicated health.
 local function visual_mesh(item)
  if item.scenery then return item.component:GetSkeletalMeshAsset() end
  if item.base.kind=='static' then return item.component.StaticMesh end
  return item.component.SkeletalMesh
 end
 local function mesh_name(item,path)
  return (item.base.kind=='static' and 'StaticMesh ' or 'SkeletalMesh ')..path
 end
 local function visual_identity(item)
  local c=item.component
  return valid(c) and c:GetAddress()==item.address and c:GetFullName()==item.name
 end
 local function current_mesh(item,address,name)
  local mesh=visual_mesh(item)
  return valid(mesh) and mesh:GetAddress()==(address or item.meshAddress) and mesh:GetFullName()==(name or item.meshName)
 end
 local function follows_state(item,base)
  return base.states or base.destroyed_effects or item.model.turret_effects
 end
 local function capture_visual(item)
  local look=team_look(item.model,item.team)
  local base=look and look.mesh and look or item.model
  if not follows_state(item,base) and not item.model.loop then return end
  item.base=base
  -- Keep values, not a second wrapper that can resolve to a replacement at the same address.
  local ok=pcall(function()
   local c=item.component
   item.address,item.name=c:GetAddress(),c:GetFullName()
   if item.model.loop then
    item.ownerAddress,item.ownerName=item.owner:GetAddress(),item.owner:GetFullName()
    assert(item.ownerAddress and item.ownerName)
   end
   item.meshName=mesh_name(item,base.mesh)
   item.meshAddress=visual_mesh(item):GetAddress()
   assert(item.address and item.name and item.meshAddress and current_mesh(item))
  end)
  item.captured=ok
 end
 local warm_effects
 local function watch_state(item)
  if not item.base then capture_visual(item) end
  if not item.captured then return end
  local base=item.base
  item.shown=base.mesh
  if (base.destroyed_effects or item.model.turret_effects) and item.gameplay and item.placement then
   local role=item.gameplay.roles[item.role]
   local frame=role and module().source_transform(item.placement)
   if frame then
    item.fxScale=role.source_scale*frame.scale*item.gameplay.cm_per_unit
    item.fxRotation=frame.rotation
    if item.model.turret_effects then
     pcall(function() item.cueAddress,item.cueName=item.owner:GetAddress(),item.owner:GetFullName() end)
    end
    local cues,rows=item.model.turret_effects or {},{}
    for _,row in ipairs({cues.muzzle or false,cues.impact or false}) do if row then rows[#rows+1]=row end end
    for _,row in ipairs(base.destroyed_effects or {}) do rows[#rows+1]=row end
    warm_effects(rows,item.component)
   end
  end
  item.retail,item.gameplay,item.placement=nil,nil,nil
  if follows_state(item,base) then changing[#changing+1]=item end
 end
 local function state_of(item)
  local actor=item.owner
  if item.role=='vehicle_station' then
   actor=stationHealth[item.id]
   if valid(actor) and (not valid(actor:GetWorld()) or tostring(actor:GetWorld():GetAddress())~=world) then actor=nil end
  end
  local powered
  if valid(actor) and item.role~='inventory_station' then
   -- As objective-state-reading: the same reading the turret's pose uses.
   local down,power,comp=objective_state(actor)
   if down then return 'destroyed' end
   if comp then powered=power
   elseif item.role=='generator' and actor:IsOnline()==false then return 'destroyed' end
  end
  if powered==nil and (item.team==1 or item.team==2) then powered=team_powered(item.team) end
  return powered==false and 'unpowered' or 'powered'
 end
 local function current_visual(item,address,name)
  local c=item.component
  if not valid(item.owner) or not visual_identity(item) then return false end
  local actor=c:GetOwner()
  if not valid(actor) or actor:GetAddress()~=item.owner:GetAddress() then return false end
  if item.ownerAddress and (actor:GetAddress()~=item.ownerAddress or actor:GetFullName()~=item.ownerName
      or item.owner:GetFullName()~=item.ownerName) then return false end
  local w,drawWorld=item.owner:GetWorld(),c:GetWorld()
  return valid(w) and tostring(w:GetAddress())==world
         and valid(drawWorld) and tostring(drawWorld:GetAddress())==world
         and visual_identity(item) and current_mesh(item,address,name)
 end
 -- FIX(objective-loop-visual) #1174 [MUST STAY ACTIVE]
 -- Depends on: capture_visual checking loop-only models too. Pin this loop to its own mesh
 -- even when a later state change updates item.meshAddress. Repair binds the live mesh again.
 local function bind_loop(item,address,name)
  local function displayed() return current_visual(item,address,name) end
  objective_loop().bind(item.id,item.component,item.model.loop,objective_holds(item.owner),displayed,item)
 end
 local function switch_mesh(item,want)
  local c=item.component
  local mesh=env.load_asset(want)
  assert(valid(mesh),'missing_mesh')
  local name,address=mesh_name(item,want),mesh:GetAddress()
  assert(address and mesh:GetFullName()==name,'state_mesh_type')
  assert(current_visual(item),'stale_owner')
  -- Native setters can fail after writing. Roll back only the exact mesh we installed,
  -- and remember it across a transient rollback failure until a safe retry can run.
  local skeletal=item.base.kind~='static'
  local previous=visual_mesh(item)
  local function install(nextMesh,fromAddress,fromName,toAddress,toName)
   assert(current_visual(item,fromAddress,fromName),'stale_component')
   assert(valid(nextMesh) and nextMesh:GetAddress()==toAddress and nextMesh:GetFullName()==toName,'stale_asset')
   if skeletal then
    pcall(function() c.bForceRefpose=true end)
    assert(current_visual(item,fromAddress,fromName),'stale_component')
    c:SetSkinnedAssetAndUpdate(nextMesh,true)
   else
    assert(current_visual(item,fromAddress,fromName),'stale_component')
    assert(c:SetStaticMesh(nextMesh)~=false,'static_mesh')
   end
   assert(current_visual(item,toAddress,toName),'mesh_readback')
   if skeletal then
    local cm,turn=pose_error(c)
    assert(cm<=POSE_CM and turn<=POSE_TURN,'state_pose')
   end
  end
  local function reveal(path,expectedAddress,expectedName)
   assert(current_visual(item,expectedAddress,expectedName),'state_mesh_changed')
   if not skeletal then return end
   if path==item.base.mesh and item.model.loop then
    bind_loop(item,expectedAddress,expectedName)
   end
   assert(current_visual(item,expectedAddress,expectedName),'stale_owner')
   local handled=item.model.turret and turrets and turrets.set_alternate
                 and turrets.set_alternate(item.owner,c,path~=item.base.mesh)
   if not handled and current_visual(item,expectedAddress,expectedName) then c:SetVisibility(true,false) end
  end
  local ok,why=pcall(function()
   if skeletal then
    assert(current_visual(item),'stale_visual')
    c:SetVisibility(false,false)
   end
   install(mesh,item.meshAddress,item.meshName,address,name)
   reveal(want,address,name)
  end)
  if not ok then
   if not current_visual(item) then
    if not current_visual(item,address,name) then error(why,0) end
    if not item.shown or not pcall(install,previous,address,name,item.meshAddress,item.meshName) then
     if current_visual(item,address,name) then item.meshAddress,item.meshName=address,name end
     item.shown=nil
     error('state_restore_pending',0)
    end
   end
   if item.shown then reveal(item.shown,item.meshAddress,item.meshName) end
   error(why,0)
  end
  item.meshAddress,item.meshName=address,name
  item.shown=want
 end
 -- Destruction is an edge, not a persistent loop. Late joins show the destroyed
 -- mesh without replaying a blast. Effect components belong to a local actor.
 local function stop_blast(item)
  if fx and item.blast then
   for _,record in ipairs(item.blast) do pcall(fx.player.stop,record) end
  end
  item.blast=nil
 end
 local function effect_time()
  return StaticFindObject('/Script/Engine.Default__GameplayStatics'):GetTimeSeconds(objectiveState)
 end
 local function ensure_effect_player(pos)
  if not fx then
   local player=assert(loadfile(directory()..'vehicle_anim.lua'))()({
    effectsOnly=true,valid=valid,world=objectiveState:GetWorld(),load=env.load_asset,report=report})
   assert(player and player.play,'effect_player')
   local actor=env.spawn_actor(objectiveState,{Translation=pos,Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}})
   assert(valid(actor),'effect_actor')
   fx={actor=actor,player=player,address=actor:GetAddress(),name=actor:GetFullName()}
  end
 end
 -- FIX(effect-assets-held) #1158: every pack effect the client plays (turret shots and hits,
 -- destroyed objects, inventory station visits) hangs on fx.actor, the one local effect actor of the match, which
 -- only reset() destroys. An object's effects are queued to be held on it when the object is set up, before they can
 -- play; the player loads them one file per tick, so the first shot in a fight loads nothing.
 -- Depends on: vehicle_anim's effect player keeping holders on the owner it is given (warm, hold); reset() being the
 -- only place that destroys fx.actor.
 local warmReported
 warm_effects=function(rows,component)
  if #rows==0 then return end
  local ok,why=pcall(function()
   assert(valid(objectiveState),'effect_state')
   local at=component:K2_GetComponentLocation()
   ensure_effect_player({X=at.X,Y=at.Y,Z=at.Z})
   if not fx.player.warm then return end
   assert(local_effect_actor(),'effect_actor')
   for _,row in ipairs(rows) do fx.player.warm(row,fx.actor) end
  end)
  -- A warm that fails only means those effects load when they first play, as before: reported once per match.
  if not ok and not warmReported then
   warmReported=true
   report('ASSET_PACK_EFFECT_WARM_UNAVAILABLE|'..tostring(why):gsub('[\r\n|]',' '):sub(1,120))
  end
 end
 -- FIX(turret-cue-effects) #648. The multicast supplies the world hit or muzzle point, never guess a socket.
 -- Depends on: the fourth hook argument being GameplayCueParameters, checked pose records in changing,
 -- and vehicle_anim's local effect player expiring each converted mesh layer.
 turret_effect=function(actor,cue,parameters)
  local address=actor:GetAddress()
  if not address or not valid(objectiveState) then return end
  for _,item in ipairs(changing) do
   if item.cueAddress==address and item.cueName==actor:GetFullName() then
    local row=item.model.turret_effects[cue==FIRE_CUE and 'muzzle' or 'impact']
    if not row or not current_visual(item) then return end
    local function current()
     return not failed and not stopped and valid(actor) and actor:GetAddress()==address
        and actor:GetFullName()==item.cueName and tostring(actor:GetWorld():GetAddress())==world
        and valid(objectiveState) and tostring(objectiveState:GetWorld():GetAddress())==world
        and current_visual(item)
    end
    if not current() then return end
    local params=parameters:get()
    local point=params.Location
    local pos={X=point.X,Y=point.Y,Z=point.Z}
    local function finite(n) return type(n)=='number' and math.abs(n)<math.huge end
    if not (finite(pos.X) and finite(pos.Y) and finite(pos.Z)) then return end
    local rotation=item.fxRotation
    local n=params.Normal
    if n and finite(n.X) and finite(n.Y) and finite(n.Z) and n.X*n.X+n.Y*n.Y+n.Z*n.Z>0.000001 then
     rotation={Yaw=math.deg(math.atan(n.Y,n.X)),Pitch=math.deg(math.atan(n.Z,math.sqrt(n.X*n.X+n.Y*n.Y))),Roll=0}
    end
    local now=effect_time()
    if not current() then return end
    ensure_effect_player(pos)
    if local_effect_actor() and current() then fx.player.play(row,fx.actor,pos,rotation,item.fxScale,now) end
    return
   end
  end
 end
 local function state_blast(item,state)
  if not item.fxScale or not item.base.destroyed_effects then return end
  if item.role=='vehicle_station' and not valid(stationHealth[item.id]) then
   item.lastState=nil
   return
  end
  local previous=item.lastState
  item.lastState=state
  if previous==state then return end
  stop_blast(item)
  if not previous or state~='destroyed' then return end
  local at=item.component:K2_GetComponentLocation()
  local pos={X=at.X,Y=at.Y,Z=at.Z}
  local now=effect_time()
  ensure_effect_player(pos)
  item.blast={}
  for _,row in ipairs(item.base.destroyed_effects) do
   if not local_effect_actor() or not current_visual(item) then return end
   local record=fx.player.play(row,fx.actor,pos,item.fxRotation,item.fxScale,now)
   if record then item.blast[#item.blast+1]=record end
  end
 end
 local function update_states()
  if fx then pcall(function() fx.player.tick(effect_time()) end) end
  for index=#changing,1,-1 do
   local item=changing[index]
   local ok,why=pcall(function()
    if not current_visual(item) then
     stop_blast(item)
     table.remove(changing,index)
     return
    end
    local state=state_of(item)
    if not current_visual(item) then stop_blast(item);table.remove(changing,index);return end
    local played=pcall(state_blast,item,state)
    if not played and not item.effectWarned then
     item.effectWarned=true
     report('ASSET_PACK_EFFECT_SKIPPED|id='..tostring(item.id))
    end
    local want=item.shown and item.base.states and item.base.states[state] or item.base.mesh
    if want==item.shown then item.retry=nil;return end
    if item.retry==want and os.clock()<item.retryAt then return end
    item.retry,item.retryAt=want,os.clock()+2
    local changed,problem=pcall(switch_mesh,item,want)
    if not changed then
     if item.shown~=item.base.mesh and current_visual(item) then switch_mesh(item,item.base.mesh) end
     error(problem,0)
    end
    item.retry=nil
    report('ASSET_PACK_STATE|id='..tostring(item.id)..'|state='..state)
   end)
   if not ok and not item.warned then
    item.warned=true
    report('ASSET_PACK_STATE_SKIPPED|id='..tostring(item.id)..'|reason='..tostring(why):gsub('[\r\n|]',' '):sub(1,120))
   end
  end
 end
 local function await_pose(component,actor,retail,id,role,model,gameplay,parts,team)
  posing[#posing+1]={component=keep(component),owner=keep(actor),retail=retail,id=id,role=role,model=model,ticks=0,team=team,parts=parts,
                     gameplay=gameplay}
 end
 -- FIX(turret-starting-parts) T3BackEndServer#1189: a turret's starting parts (its layout entry's parts = {barrel = ...})
 -- are checked as the host checks them, by the shared asset_pack_shapes.starting_parts on the same runtime rows: a
 -- good choice is mounted; a bad or missing one is logged as the host logs it (ASSET_PACK_PART_SKIPPED) and only that
 -- part is left off, so the Starter never mounts a part the host did not keep. #1187's turret settings are read here
 -- too when they come, so a turret's choice and its settings stay in one place.
 -- Depends on: runtime-fixes/asset_pack_shapes.lua (byte for byte the host's) giving starting_parts; client_entry.py
 -- giving the map's runtime rows as asset_pack_gameplay; turret_anim.lua chosen_parts mounting by swap_group.
 local function turret_choice(item)
  local check=module().starting_parts
  if type(check)~='function' then return nil end
  local chosen,skipped=check(item.gameplay,item.role,{parts=item.parts})
  local id=tostring(item.id)
  id=id:match('^[%w_:-]+$') and id or '?'
  for _,skip in ipairs(skipped or {}) do
   report('ASSET_PACK_PART_SKIPPED|id='..id..'|group='..skip.group..'|reason='..skip.reason)
  end
  return chosen
 end
 -- Show each pending skeletal model once its pose matches, or remove it (retail look) when it never does.
 -- FIX(turret-pose-clock) #640
 -- Depends on: one owned game-thread timer per active turret group and reset invalidating its token.
 local function tick_turrets()
  if not turrets then return end
  local now=os.clock()
  if not turrets.active then
   -- Older optional modules still use the original match tick.
   turrets.tick(turretClock and math.min(now-turretClock,0.25) or 0)
   turretClock=now
   return
  end
  if not turrets.active() then turretTimer=nil;turretClock=nil;return end
  if turretTimer and now-turretClock<0.5 then turretTimer.kept=now;return end
  local token={kept=now}
  turretTimer=token
  local function step()
   if turretTimer~=token then return end
   local t=os.clock()
   if stopped or failed or t-token.kept>2.5 or not pcall(scope) or not turrets.active() then
    turretTimer=nil;turretClock=nil;return
   end
   local dt=turretClock and math.max(0,math.min(t-turretClock,0.25)) or 0
   turretClock=t
   turrets.tick(dt)
   if not turrets.active() then turretTimer=nil;turretClock=nil;return end
   local ok,handle=pcall(ExecuteInGameThreadWithDelay,25,step)
   if not ok or type(handle)~='number' then turretTimer=nil end
  end
  step()
 end
 -- FIX(inventory-visit-playback) #642. Only bind a shown, pose-checked inventory station. No proximity
 -- guesses. The host owns the visit, including power, lockout and accepted visits with nothing to give.
 -- Depends on: station_touch.lua sending T3InventoryVisitV1, map key, placement, team, serial and server ms.
 local function remember(o)
  if not valid(o) then return end
  local name,address=o:GetFullName(),o:GetAddress()
  if type(name)=='string' and name~='' and address then return {o=o,name=name,address=address} end
 end
 local function matches(saved,o)
  return saved and valid(o) and o:GetAddress()==saved.address and o:GetFullName()==saved.name
 end
 local function bind_station(item)
  if not item.visit or not item.visit.clip then return end
  local c=item.component
  stations[item.id]={clip=item.visit.clip,team=item.visit.team,serial=0,actor=remember(item.owner),
                     component=remember(c),mesh=remember(c.SkeletalMesh),world=remember(c:GetWorld())}
  if item.visit.clip.effects then
   local frame=module().source_transform(item.placement)
   local station=stations[item.id]
   station.scale=item.gameplay.roles[item.role].source_scale*frame.scale*item.gameplay.cm_per_unit
   station.origin={X=frame.position[1],Y=frame.position[2],Z=frame.position[3]}
   local rows={}
   for _,cue in ipairs(item.visit.clip.effects) do if type(cue)=='table' then rows[#rows+1]=cue.effect end end
   warm_effects(rows,c)
  end
 end
 local function observe_stations(gs,pc,row)
  if not valid(pc) or not pc:IsLocalPlayerController() or not valid(pc.PlayerState) then return end
  viewer={gs=remember(gs),pc=remember(pc),ps=remember(pc.PlayerState),row=row}
 end
 -- FIX(base-turret-idle-pose) #1012
 -- Depends on: ClientMessage delivery on this connection, the local controller and the checked pack world.
 local function turretTarget(pc,text)
  local current=viewer
  if not current or not turrets or not turrets.target or not matches(current.pc,pc) then return end
  local bound
  turrets.target(text,function(map,pawn)
   bound=bound or remember(pawn)
   if not matches(bound,pawn) or not valid(current.pc.o) or not valid(current.gs.o) or not valid(current.ps.o) then return end
   if not viewer or stopped or failed or descriptors[map]~=current.row or viewer.row~=current.row
      or not matches(current.pc,viewer.pc.o) or not matches(current.ps,pc.PlayerState)
      or not matches(current.gs,viewer.gs.o) or not pc:IsLocalPlayerController() or pc:HasAuthority() then return end
   local gs=viewer.gs.o
   if gs:HasAuthority() then return end
   for _,actor in ipairs({pc,pc.PlayerState,gs,pawn}) do
    if not valid(actor) or not valid(actor:GetWorld()) or tostring(actor:GetWorld():GetAddress())~=world then return end
   end
   return gs:GetServerWorldTimeSeconds()
  end)
 end
 -- FIX(generator-panel-events) #641
 -- Depends on: a measured pack response, the current controller and a complete T3GeneratorPanelsV1 snapshot.
 local function generatorPanels(pc,text)
  if failed or stopped or not viewer or not objectives or not objectives.snapshot
     or type(text)~='string' or #text>300 then return end
  local map,id,team,serial,ms,hp,pairs=text:match(
   '^([%w_%-]+)|([%w_:%-]+)|([12])|([1-9]%d*)|(%d+)|(%d+)|([%d,|]+)$')
  local current=viewer
  if not map or #serial>10 or #ms>11 or #hp>5 or descriptors[map]~=current.row then return end
  local role=current.row.asset_pack_gameplay.roles.generator
  if not role or not role.panel_response then return end
  local gs=current.gs.o
  local function owned()
   return current==viewer and not failed and not stopped and matches(current.pc,pc)
      and pc:IsLocalPlayerController() and not pc:HasAuthority() and matches(current.ps,pc.PlayerState)
      and matches(current.gs,gs) and not gs:HasAuthority() and valid(gs:GetWorld())
      and tostring(gs:GetWorld():GetAddress())==world and valid(pc:GetWorld())
      and tostring(pc:GetWorld():GetAddress())==world and valid(pc.PlayerState:GetWorld())
      and tostring(pc.PlayerState:GetWorld():GetAddress())==world
  end
  if not owned() then return end
  local age=gs:GetServerWorldTimeSeconds()-tonumber(ms)/1000
  if age>=-.25 and age<2 and owned() then
   objectives.snapshot(id,tonumber(team),tonumber(serial),tonumber(hp),pairs,gs:GetWorld(),owned)
  end
 end
 -- FIX(station-lock-notice) #1123: a lockout works even on a model without a use_enter clip.
 -- Depends on: observe_stations remembering the current player and pack world.
 local function inventoryClock(pc,map)
  local current=viewer
  if failed or stopped or not current or descriptors[map]~=current.row then return end
  local gs=current.gs.o
  if not matches(current.pc,pc) or not pc:IsLocalPlayerController() or pc:HasAuthority()
     or not matches(current.ps,pc.PlayerState) or not matches(current.gs,gs) or gs:HasAuthority() then return end
  for _,actor in ipairs({pc,pc.PlayerState,gs}) do
   if not valid(actor:GetWorld()) or tostring(actor:GetWorld():GetAddress())~=world then return end
  end
  return gs:GetServerWorldTimeSeconds()
 end
 -- FIX(inventory-visit-effects) #1136. The immediate opening starts at zero, including for a late visit packet.
 -- Depends on: the selected use_enter clip's local cues, a checked bone and vehicle_anim's local effect player.
 local function visit_effects(station,c,owned)
  local cues=station.clip.effects
  local start=effect_time()
  local active,index,finish={},1,start
  local function cancel()
   if station.cancel~=cancel then return end
   station.cancel=nil
   if fx then for _,record in ipairs(active) do fx.player.stop(record) end end
  end
  local function current()
   return station.cancel==cancel and not stopped and not failed and valid(c) and c:IsVisible()
      and (station.team==255 or team_powered(station.team)) and owned(true) and station.cancel==cancel
  end
  local function emit(cue,at)
   ensure_effect_player(station.origin)
   local player=fx.player
   local function pose()
    assert(current())
    local transform=assert(player.place(c,cue.socket))
    assert(current())
    return transform
   end
   local t=pose()
   if not local_effect_actor() or not current() then return end
   local record=player.play(cue.effect,fx.actor,t.Translation,t.Rotation,station.scale,at)
   if not record then return end
   local ok,ours=pcall(current)
   if not ok or not ours then player.stop(record);return end
   if cue.attach then record.follow=pose end
   active[#active+1]=record
   finish=math.max(finish,record.finish)
  end
  -- The normal map tick is a second apart. Poll only while this visit has pending or visible layers.
  local step
  local function advance()
   scope()
   if not current() then return end
   local now=effect_time()
   if not (now>=start) then return end
   while cues[index] and now>=start+cues[index].time do
    local cue=cues[index]
    index=index+1
    local at=start+cue.time
    if now<at+cue.effect.duration_s then pcall(emit,cue,at) end
   end
   -- Several stations can be active in one frame. Their local effect player is shared.
   if #active>0 and fx and fx.visitTick~=now then fx.visitTick=now;fx.player.tick(now) end
   if station.cancel==cancel and (cues[index] or now<finish) then
    return type(ExecuteInGameThreadWithDelay(25,step))=='number'
   end
  end
  step=function()
   if station.cancel~=cancel then return end
   local ok,more=pcall(advance)
   if not ok or not more then cancel() end
  end
  station.cancel=cancel
  step()
 end
 local function play_visit(pc,text)
  if failed or stopped or not viewer or type(text)~='string' or #text>240 then return end
  local map,id,team,serial,ms=text:match('^([%w_%-]+)|([%w_:%-]+)|(%d+)|([1-9]%d*)|(%d+)$')
  local station=id and stations[id]
  if not station or descriptors[map]~=viewer.row or team~=tostring(station.team)
     or #serial>10 or #ms>11 or tonumber(serial)<=station.serial then return end
  local current=viewer
  local gs=current.gs.o
  local c=station.component.o
  local function owned(later)
   -- observe_stations replaces the viewer table every map tick, even for the same player.
   return (viewer==current or (later and viewer and viewer.row==current.row and matches(current.pc,viewer.pc.o)
       and matches(current.ps,viewer.ps.o) and matches(current.gs,viewer.gs.o)))
       and stations[id]==station and station.serial<=tonumber(serial) and not failed and not stopped
      and matches(current.pc,pc) and pc:IsLocalPlayerController() and not pc:HasAuthority()
      and matches(current.ps,pc.PlayerState) and matches(current.gs,gs) and not gs:HasAuthority()
      and matches(station.world,gs:GetWorld()) and matches(station.world,pc:GetWorld())
      and matches(station.world,pc.PlayerState:GetWorld()) and matches(station.world,c:GetWorld())
      and matches(station.actor,c:GetOwner()) and matches(station.world,station.actor.o:GetWorld())
      and matches(station.mesh,c.SkeletalMesh) and matches(station.component,c)
  end
  if not matches(station.component,c) or not owned() then return end
  local age=gs:GetServerWorldTimeSeconds()-tonumber(ms)/1000
  if not (age>=-0.25 and age<math.min(station.clip.length,2)) or station.serial>=tonumber(serial) then return end
  station.serial=tonumber(serial)
  if station.cancel then station.cancel() end
  if not c:IsVisible() or not owned() then return end
  local clip=station.clip
  local full=clip.asset..'.'..clip.asset:match('([^/]+)$')
  local anim=env.load_asset(full)
  if not valid(anim) or not owned() then return end
  -- UE4SS needs the second SetAnimationMode argument. Drop the reference-pose hint only after the pose check.
  pcall(function() c.bForceRefpose=false end)
  if not owned() then return end
  c:SetAnimationMode(1,true)
  if not owned() then return end
  c:SetAnimation(anim)
  if not owned() then return end
  c:SetPlayRate(1)
  if not owned() then return end
  c:SetPosition(0,false)
  if not owned() then return end
  c:Play(false)
  if clip.effects and station.scale and station.serial==tonumber(serial) and owned() then
   pcall(function()
    if anim:GetFullName()=='AnimSequence '..full then visit_effects(station,c,owned) end
   end)
  end
 end
 local function inventoryVisit(pc,text)
  local ok=pcall(play_visit,pc,text)
  if not ok and viewer and not viewer.warned then
   viewer.warned=true
   report('ASSET_PACK_INVENTORY_VISIT_UNAVAILABLE')
  end
 end
 local function still_posing(item)
  if not valid(item.component) or not valid(item.owner) then return false end
  if not item.base then return true end
  local ok,current=pcall(current_visual,item)
  return item.captured and ok and current
 end
 local function check_pose()
  for index=#posing,1,-1 do
   local item=posing[index]
   item.ticks=item.ticks+1
   local alive=still_posing(item)
   local ok,cm,turn,bones=false,nil,nil,nil
   if alive and item.ticks>=2 then ok,cm,turn,bones=pcall(pose_error,item.component) end
   local good=ok and cm<=POSE_CM and turn<=POSE_TURN and still_posing(item)
   if not alive or good or item.ticks>=POSE_TICKS or (item.ticks>=2 and not ok) then
    table.remove(posing,index)
    local detail=ok and ('|bones='..bones..'|worst_cm='..string.format('%.3f',cm)..'|worst_turn='..string.format('%.6f',turn))
                 or ('|reason='..tostring(cm):gsub('[\r\n|]',' '):sub(1,120))
    local parts,overlays
    if good then
     parts,overlays=model_parts(item.retail,item.role)
     if not parts then detail='|reason=objective_part_class' end
    end
    if parts and still_posing(item) then
     for _,part in ipairs(parts) do part:SetVisibility(false,false) end
     keep_overlays(overlays,item.component,item.role)
     item.component:SetVisibility(true,false)
     if item.role=='vehicle_pad' then padMeshes[item.id]=item.component end
     if item.role=='inventory_station' then pcall(bind_station,item) end
     -- FIX(turret-role-animation) #661
     -- Depends on: asset_packs._model emitting aim only for skeletal turret roles.
     if type(item.model.aim)=='table' then
      -- FIX(turret-mounted-recoil) #785
      -- Depends on: turret_choice resolving the checked swap group on this placement.
      turret_aim().bind(item.id,item.component,item.owner,item.model.aim,item.role,
                        item.model.aim.parts and turret_choice(item),item.team)
     -- FIX(turret-pack-turns) #661 (Tribes3MapTool#430): a turret model without TA's model.aim turns from the pack's
     -- gameplay.turns, with the part its layout entry starts it with (parts = {barrel = ...}), as the host kept it.
     -- Depends on: asset_packs._model giving turns only without aim; turret_anim.lua bind_turns; an older
     -- turret_anim.lua without bind_turns leaving the model still; turret_choice (turret-starting-parts).
     elseif type(item.model.turns)=='table' and turret_aim().bind_turns then
      turret_aim().bind_turns(item.id,item.component,item.owner,item.model.turns,item.role,turret_choice(item))
     elseif item.model.turret then
      -- A turret with turns but a turret_anim.lua without bind_turns says so, apart from one with neither.
      report('ASSET_PACK_TURRET_STATIC|id='..tostring(item.id)..'|role='..item.role..'|reason='
             ..(type(item.model.turns)=='table' and 'missing_turns' or 'missing_aim'))
     end
     if item.scenery then sceneryMeshes[item.id]=item.component end
     if type(item.model.loop)=='table' then
      bind_loop(item,item.meshAddress,item.meshName)
     end
     watch_state(item)
     report('ASSET_PACK_MODEL_POSE|id='..tostring(item.id)..'|role='..item.role..'|ok=1'..detail)
    else
     if still_posing(item) then item.component:K2_DestroyComponent(item.owner) end
     report('ASSET_PACK_MODEL_POSE|id='..tostring(item.id)..'|role='..item.role..'|ok=0'..(alive and detail or '|reason=gone'))
     report('ASSET_PACK_MODEL_RETAIL|pack='..tostring(item.model.pack)..'|role='..item.role..'|reason=model_pose')
    end
   end
  end
 end
 local modelReported={}
 -- Draw a role's model, reporting it per actor, or the retail fallback once per pack and role.
 -- FIX(asset-pack-model-variants) T3BackEndServer#1124: a placement naming a model variant draws that variant's
 -- model, never the role's: a variant this Starter has no model for keeps the retail look, reported once.
 -- Depends on: asset_packs.py writing model.variants[id]; the same variant passed to placement_shapes, as on the host.
 local function show_model(row,owner,id,roleName,placement,hide_retail,team,parts,variant)
  local model=type(row.asset_pack_models)=='table' and row.asset_pack_models[roleName]
  if not model then return end
  if variant~=nil then
   local own=type(model.variants)=='table' and type(variant)=='string' and model.variants[variant]
   if not own then
    local key=roleName..':'..tostring(variant)
    if not modelReported[key] then
     modelReported[key]=true
     report('ASSET_PACK_MODEL_RETAIL|pack='..tostring(model.pack)..'|role='..roleName..'|variant='..tostring(variant)..'|reason=variant_missing')
    end
    return
   end
   local drawn={}
   for key,value in pairs(own) do drawn[key]=value end
   drawn.pack,drawn.version=model.pack,model.version
   model=drawn
  end
  local drawn,missing,retail,kind=draw_model(row,owner,roleName,placement,model,hide_retail,team)
  if drawn then
   if kind=='skeletal' then
    await_pose(drawn,owner,retail,id,roleName,model,row.asset_pack_gameplay,parts,team)
    if roleName=='inventory_station' then
     local look=team_look(model,team)
     local shown=look and look.mesh and look or model
     local events=shown.events
     if type(events)=='table' and type(events.use_enter)=='table' then
      posing[#posing].visit={team=team,clip=events.use_enter}
     end
    end
    posing[#posing].team=team
    posing[#posing].placement=placement
    capture_visual(posing[#posing])
   else
    watch_state({component=drawn,owner=owner,id=id,role=roleName,team=team,model=model,
                 placement=placement,gameplay=row.asset_pack_gameplay})
    if model.turret then
     report('ASSET_PACK_TURRET_STATIC|id='..tostring(id)..'|role='..roleName..'|reason=static_mesh')
    end
   end
   report('ASSET_PACK_MODEL|id='..tostring(id)..'|role='..roleName..'|pack='..tostring(model.pack)..'|version='..tostring(model.version))
  elseif not modelReported[roleName] then
   modelReported[roleName]=true
   report('ASSET_PACK_MODEL_RETAIL|pack='..tostring(model.pack)..'|role='..roleName..'|reason='..tostring(missing))
  end
  return drawn
 end
 -- FIX(flag-stand-pack-model) T3BackEndServer#881: each team's own source-game stand (TA: Blood Eagle and Diamond
 -- Sword, each its own mesh) is drawn on that team's stand: the local stand a Map Tool map gets (#756), at the pose the
 -- map's flag_stands row gives. It is only a look: no collision (stands are no obstacle, DeadManWalking Dec 20), the
 -- retail stand keeps capture, its icon and the Heavy Defense perk, and anything missing leaves the stand as it is.
 -- Its own pcall: a stand that can't be drawn is reported once and never stops the pack runtime.
 -- Depends on: client_entry.py giving editor_layout flag_stands as asset_pack_flag_stands; asset_packs.py giving a
 -- flag_stand model with its frame (source_scale, pivot) and team looks; the local stands (map-tool-local-flag-stands)
 -- carrying TeamNum on this client.
 -- FIX(flag-stand-retail-hidden) T3BackEndServer#881: a map uses its source game's own objects, 1:1 (DeadManWalking's
 -- standing rule), so once the pack stand is really drawn the retail stand's own visible parts are hidden, through the
 -- same path as every pack role (a skeletal stand only once its pose checks out). If the pack stand goes away or
 -- fails, exactly those parts are shown again. Look only: visibility, never collision, so capture, its triggers, the
 -- Heavy Defense perk and the stand's icon (its overlay, never hidden) stay as they are; the flag is its own actor
 -- (TopPickup_Flag) and SetVisibility(false,false) reaches no attached actor, so it is never hidden with the stand.
 -- FIX(flag-stand-search-limit) T3BackEndServer#881: the stands are searched at most once a second, and a team's
 -- stand is drawn at most STAND_TRIES times a world, so a map in a mode without stands searches once a second and
 -- never redraws forever. No engine object is kept between searches (T3BackEndServer#1248): stands, the pack model
 -- and the hidden parts are found again by address each time.
 -- Depends on: show_model returning the drawn component; draw_model and await_pose hiding the owner's visible,
 -- non-overlay primitive components and only those; os.clock.
 local STAND_SEARCH_S,STAND_TRIES=1,3
 local standModels={world=nil,drawn={},tries={},next=0}
 local standReported={}
 local function parts_of(stand)
  local out={}
  local primitive=env.load_class('/Script/Engine.PrimitiveComponent')
  if not valid(primitive) then return out end
  for _,item in ipairs(stand:K2_GetComponentsByClass(primitive) or {}) do
   local part=module().native_element(item)
   if valid(part) then out[tostring(part:GetAddress())]=part end
  end
  return out
 end
 local function stands_of(current)
  local stands={}
  for _,stand in ipairs(FindAllOf('TopFlagStand') or {}) do
   if valid(stand) and stand:GetWorld():GetAddress()==current:GetAddress() and (stand.TeamNum==1 or stand.TeamNum==2) then
    stands[stand.TeamNum]=stands[stand.TeamNum] or stand
   end
  end
  return stands
 end
 -- flag-stand-open-close: the drawn look's Open and Close (the team's own mesh's, else the model's).
 local function stand_events(row,team,variant)
  local model=row.asset_pack_models.flag_stand
  if variant~=nil then model=type(model.variants)=='table' and model.variants[variant] or nil end
  if type(model)~='table' then return nil end
  local look=team_look(model,team)
  local events=look and look.mesh and look.events or not (look and look.mesh) and model.events or nil
  if type(events)=='table' and type(events.flag_taken)=='table' and type(events.flag_home)=='table' then return events end
 end
 -- FIX(flag-stand-clips-held) T3FrontEndClient#1188 (T3BackEndServer#1571): a stand's Open and Close clips were loaded when they first played,
 -- at the first grab and return of each flag (24 to 29 ms frames, .002). Each drawn stand's two clips are now loaded
 -- once, one file a round from when the stand is drawn (before play; a late joiner one a round too), and held for the
 -- match by one hidden, never-played SkeletalMeshComponent each on the match's game state: no mesh, no collision, no
 -- tick, OverrideAnimationData(clip) and nothing else. ASSUMED (engine source not read): its AnimationData.AnimToPlay
 -- is a strong reference. The game says whether it is set: a clip counts as kept only when AnimToPlay reads back as
 -- that clip; a call that throws or reads back otherwise drops that holder, says so once, and holds nothing more this
 -- world. stand_motion() is unchanged: it still finds each clip when it plays (today's load when nothing holds it),
 -- and no holder is ever the stand's own mesh, so the stand's pose and when Open and Close play are as before.
 -- Another world lets them go. FLAG_STAND_CLIPS_HELD|files=<loaded>|kept=<held> once the queue is done.
 -- Depends on: stand_events() giving the drawn look's flag_taken and flag_home clips; stand_clip() finding a clip as
 -- stand_motion() does; lateLoadPreload marking our own loads as |preload (pack-asset-in-memory).
 local MAX_STAND_CLIPS=8
 local standHeld={world=nil,queue={},seen={},holders={},files=0,kept=0,tried=0}
 local function release_stand_clips()
  for _,h in ipairs(standHeld.holders) do
   pcall(function()
    if valid(h.o) and h.o:GetFullName()==h.name then h.o:K2_DestroyComponent(h.o) end
   end)
  end
  standHeld={world=nil,queue={},seen={},holders={},files=0,kept=0,tried=0}
 end
 local function held_world(key)
  if standHeld.world~=key then release_stand_clips();standHeld.world=key end
 end
 local function queue_stand_clips(key,events)
  held_world(key)
  for _,name in ipairs({'flag_taken','flag_home'}) do
   local clip=events[name]
   if type(clip)=='table' and type(clip.asset)=='string' and not standHeld.seen[clip.asset]
      and #standHeld.queue+standHeld.tried<MAX_STAND_CLIPS then
    standHeld.seen[clip.asset]=true
    standHeld.queue[#standHeld.queue+1]=clip
   end
  end
 end
 local function hold_stand_step(gs,key,find)
  held_world(key)
  local clip=table.remove(standHeld.queue,1)
  if not clip then return end
  standHeld.tried=standHeld.tried+1
  if not standHeld.failed and valid(gs) then
   lateLoadPreload=true -- pack-asset-in-memory marks a late load of ours as |preload
   local found,anim=pcall(find,clip)
   lateLoadPreload=nil
   if found and anim then
    standHeld.files=standHeld.files+1
    local holder
    local made,why=pcall(function()
     holder=gs:AddComponentByClass(StaticFindObject('/Script/Engine.SkeletalMeshComponent'),true,
      {Rotation={X=0,Y=0,Z=0,W=1},Translation={X=0,Y=0,Z=0},Scale3D={X=1,Y=1,Z=1}},false)
     assert(valid(holder) and valid(holder:GetOwner()) and holder:GetOwner():GetAddress()==gs:GetAddress(),'holder_unavailable')
     holder.bAutoActivate=false
     holder:SetComponentTickEnabled(false)
     holder:SetCollisionEnabled(0)
     holder:SetVisibility(false,false)
     holder:OverrideAnimationData(anim,false,false,0,1)
     local back=holder.AnimationData.AnimToPlay
     assert(valid(back) and back:GetAddress()==anim:GetAddress(),'not_kept')
     standHeld.holders[#standHeld.holders+1]={o=holder,name=holder:GetFullName()}
    end)
    if made then
     standHeld.kept=standHeld.kept+1
    else
     standHeld.failed=true
     pcall(function() if valid(holder) then holder:K2_DestroyComponent(holder) end end)
     report('FLAG_STAND_CLIP_HOLD_UNAVAILABLE|'..(tostring(why):gsub('[\r\n|]',' ')):sub(1,200))
    end
   end
  end
  if #standHeld.queue==0 then
   report('FLAG_STAND_CLIPS_HELD|files='..standHeld.files..'|kept='..standHeld.kept)
  end
 end
 local function draw_stands(row,current,key)
  local rows=row.asset_pack_flag_stands
  if type(rows)~='table' or type(row.asset_pack_models)~='table' or not row.asset_pack_models.flag_stand then return end
  if standModels.world~=key then standModels={world=key,drawn={},tries={},next=0} end
  local now=os.clock()
  if now<standModels.next then return end
  standModels.next=now+STAND_SEARCH_S
  local ok,why=pcall(function()
   local stands=stands_of(current)
   for _,entry in ipairs(rows) do
    local team=type(entry)=='table' and entry.team
    local stand=stands[team]
    local address=stand and tostring(stand:GetAddress())
    local drawn=address and standModels.drawn[team]
    if drawn and drawn.stand==address then
     local parts=parts_of(stand)
     if not parts[drawn.component] then  -- the pack stand went away or failed its pose: the retail one again
      for part in pairs(drawn.retail) do if parts[part] then parts[part]:SetVisibility(true,false) end end
      standModels.drawn[team]=nil
      report('ASSET_PACK_FLAG_STAND_RETAIL|team='..tostring(team)..'|reason=model_gone')
     end
    elseif address and (standModels.tries[team] or 0)<STAND_TRIES then
     standModels.tries[team]=(standModels.tries[team] or 0)+1
     local retail={}
     for part_address,part in pairs(parts_of(stand)) do
      if part:IsVisible() and not is_overlay(part) then retail[part_address]=true end
     end
     local component=show_model(row,stand,entry.id,'flag_stand',entry.source_transform,true,team,nil,entry.variant)
     if valid(component) then
      local own=tostring(component:GetAddress())
      retail[own]=nil
      standModels.drawn[team]={stand=address,component=own,retail=retail,events=stand_events(row,team,entry.variant)}
      if standModels.drawn[team].events then queue_stand_clips(key,standModels.drawn[team].events) end -- flag-stand-clips-held
     end
    end
   end
  end)
  if not ok and not standReported[key] then
   standReported[key]=true
   report('ASSET_PACK_FLAG_STAND_ERROR|'..(tostring(why):gsub('[\r\n|]',' ')):sub(1,200))
  end
 end
 -- FIX(flag-stand-open-close) T3FrontEndClient#643: the pack stand opens when its flag is taken and closes when the
 -- flag comes home, as TA's TrCTFBase.OnFlagTaken (Open) and OnFlagComesHome (Close) play it. A flag is home only
 -- while its GetHeldBy() says bReturned, the read the flag HUD uses, so a dropped flag keeps the stand open until it
 -- is really back. A stand first seen (a late join, a redraw, a flag already away) is put at the end of the clip its
 -- flag's state calls for, without playing it. It waits for the drawn model to show (a skeletal model shows only
 -- once its pose checks out, and a clip set before would fail that check). Read only: it changes no flag state,
 -- icon, capture or collision. The flags are read four times a second while a drawn stand has clips; a stand is
 -- searched again only when its flag's state differs from the one it shows. Clips are found each time, never kept
 -- (T3BackEndServer#1248). A clip that can't be found leaves that stand still, reported once.
 -- Depends on: asset_packs.py giving flag_stand events {flag_taken, flag_home}; TopPickup_Flag:GetHeldBy().bReturned
 -- and r_TeamId on this client; SkeletalMeshComponent single-node play (SetAnimationMode(1), SetAnimation,
 -- SetPosition, Play) as turret_anim.lua's fire clips use it.
 local STAND_FLAG_S=0.25
 local standMotion={world=nil,next=0}
 local function stand_clip(clip)
  local full=clip.asset..'.'..(clip.asset:match('([^/]+)$') or '')
  local anim=StaticFindObject(full)
  if not valid(anim) then anim=env.load_asset(full) end
  if valid(anim) then return anim end
 end
 local function stand_motion(current,key)
  if standMotion.world~=key then standMotion={world=key,next=0} end
  if standModels.world~=key then return end
  local any=false
  for _,drawn in pairs(standModels.drawn) do if drawn.events then any=true end end
  if not any then return end
  local now=os.clock()
  if now<standMotion.next then return end
  standMotion.next=now+STAND_FLAG_S
  local ok,why=pcall(function()
   local home,seen={},{}
   for _,flag in ipairs(FindAllOf('TopPickup_Flag') or {}) do
    if valid(flag) and flag:GetWorld():GetAddress()==current:GetAddress() then
     local team=flag.r_TeamId
     local info=(team==1 or team==2) and flag:GetHeldBy() or nil
     if info and type(info.bReturned)=='boolean' then
      -- Two flags of one team (a flag actor being replaced): leave that stand as it is.
      if seen[team] then home[team]=nil else home[team]=info.bReturned end
      seen[team]=true
     end
    end
   end
   local stands=nil
   for team,drawn in pairs(standModels.drawn) do
    local want=home[team]==true and 'flag_home' or home[team]==false and 'flag_taken' or nil
    if drawn.events and want and drawn.state~=want then
     stands=stands or stands_of(current)
     local stand=stands[team]
     local c=stand and tostring(stand:GetAddress())==drawn.stand and parts_of(stand)[drawn.component] or nil
     if c and c:IsVisible() then
      local clip=drawn.events[want]
      local anim=stand_clip(clip)
      if not anim then
       drawn.events=nil
       report('ASSET_PACK_FLAG_STAND_STILL|team='..tostring(team)..'|reason=clip_missing|event='..want)
      else
       c:SetAnimationMode(1,true)
       c:SetAnimation(anim)
       c:SetPlayRate(1)
       if drawn.state==nil then
        c:SetPosition(clip.length,false)
       else
        c:SetPosition(0,false)
        c:Play(false)
       end
       drawn.state=want
      end
     end
    end
   end
  end)
  if not ok and not standReported['motion:'..key] then
   standReported['motion:'..key]=true
   report('ASSET_PACK_FLAG_STAND_ERROR|motion|'..(tostring(why):gsub('[\r\n|]',' ')):sub(1,200))
  end
 end
 local function tick(gs,pc)
  if failed or not valid(gs) then return end
  local ok,why=pcall(function()
   local row=map_row(gs)
   if not row or row.asset_pack_gameplay==nil then return end
   local current=gs:GetWorld()
   local key=valid(current) and tostring(current:GetAddress()) or nil
   if key~=world then
    reset()
    world,built,used,actorsPlaced,vehiclePads,padMeshes,sceneryMeshes,posing,teamWait=key,{},{},false,{},{},{},{},{}
    stationShapes={}
    stations={}
    changing,stationHealth={},{}
   end
   objectiveState=gs
   check_pose()
   if turrets or next(stations) or (objectives and row.asset_pack_gameplay.roles.generator
                          and row.asset_pack_gameplay.roles.generator.panel_response) then
    viewer=nil
    pcall(observe_stations,gs,pc,row)
   end
   tick_turrets()
   -- FIX(station-hud-units) #876: the fallback marker and aim distance are both in TA HUD units.
   -- Depends on: the fleet supplying rule_cm when its movement rules and model geometry use different units.
   local fleet=row.asset_pack_gameplay.vehicles
   local objectiveUnit=type(fleet)=='table' and fleet.rule_cm or row.asset_pack_gameplay.cm_per_unit
   if bars and valid(pc) then bars.tick(pc,objectiveUnit) end
   if objectives then
    local now=os.clock()
    objectives.tick(objectiveClock and math.min(now-objectiveClock,0.25) or 0)
    objectiveClock=now
   end
   -- This client's own plain actors for the station and pad (never replicated), once per world.
   if not actorsPlaced and row.asset_pack_actors~=nil then
    actorsPlaced=true
    local ue={valid=valid,report=report,load_class=env.load_class,spawn=function(transform)
     return env.spawn_actor(gs,transform)
    end}
    -- asset-pack-plain-actor-skip: the same actors the host skips, from the same rows, each with a named line.
    local _,_,_,skipped=module().pack_actors(row.asset_pack_gameplay,row.asset_pack_actors)
    for _,packActor in ipairs(row.asset_pack_actors) do
     local why=(skipped or {})[packActor.id]
     if why then report('ASSET_PACK_ACTOR_SKIPPED|id='..tostring(packActor.id)..'|role='..tostring(packActor.role)..'|reason='..why) end
    end
    for _,packActor in ipairs(module().kept_actors(row.asset_pack_actors,skipped)) do
     local actor,problem=module().place_actor(ue,row.asset_pack_gameplay,packActor)
     if not actor and (module().PLAIN_ROLES[packActor.role] or packActor.dressing==true) then
      -- An engine failure on this side only: reported, the match goes on. The host still blocks there, so draw the
      -- model on a bare actor with no collision: the player sees what stops them, never an invisible wall.
      report('ASSET_PACK_ACTOR_SKIPPED|id='..tostring(packActor.id)..'|role='..packActor.role..'|reason=spawn_'..tostring(problem):sub(1,120))
      local frame=module().source_transform(packActor.source_transform)
      local p=frame and frame.position
      local bare=p and ue.spawn({Rotation=frame.rotation,Translation={X=p[1],Y=p[2],Z=p[3]},Scale3D={X=1,Y=1,Z=1}})
      if valid(bare) then show_model(row,bare,packActor.id,packActor.role,packActor.source_transform,false,packActor.team,nil,packActor.variant) end
      goto next_actor
     end
     assert(actor,'actor_failed='..tostring(packActor.id)..'|'..tostring(problem))
     if packActor.role=='vehicle_station' then stationShapes[packActor.id]=problem end
     -- FIX(asset-pack-neutral-team) T3BackEndServer#1112: stations and neutral objects are plain actors too. Only the
     -- vehicle station and pad take the vehicle scenery; every other plain actor draws its pack model as it stands.
     -- Depends on: asset_pack_shapes ACTOR_ROLES naming only the station and pad.
     -- FIX(asset-pack-dressing-pad) T3BackEndServer#1125: a dressing pad (no station) draws its pack model as it
     -- stands and never joins the vehicle pads (lights, debris, shots, spawn): it is decoration, as in TA.
     -- Depends on: asset_pack_shapes.pack_actors accepting dressing only on an exact neutral vehicle_pad.
     local vehicleScenery=module().ACTOR_ROLES[packActor.role]~=nil and packActor.dressing~=true
     if row.asset_pack_gameplay.vehicles and vehicleScenery then
      local draw=assert(loadfile(directory()..'vehicle_scenery.lua'))()
      local mesh=draw({valid=valid,report=report,load=env.load_asset,rows=row.asset_pack_gameplay,
                       shapes=module()},actor,packActor)
      -- The plain actor owns collision and pad effects even if the decorative mesh fails.
      if mesh then
       -- The fleet draws its own station. Only bind state art for its exact installed mesh.
       local model=row.asset_pack_models and row.asset_pack_models[packActor.role]
       await_pose(mesh,actor,{},packActor.id,packActor.role,model or {},row.asset_pack_gameplay)
       posing[#posing].scenery=true
       posing[#posing].team=packActor.team
       posing[#posing].placement=packActor.source_transform
       capture_visual(posing[#posing])
      end
      if packActor.role=='vehicle_pad' then vehiclePads[packActor.id]=actor end
     end
     report('ASSET_PACK_PLACEMENT|id='..tostring(packActor.id)..'|kind='..tostring(packActor.role)..'|shapes='..#problem)
     -- FIX(vehicle-stations-off-keep-pads) #644: with "Enable vehicle stations" off, TA's station and pad stay
     -- drawn and solid, as TA left them (TA had only per-vehicle limits, no station or pad hide switch; DeadManWalking
     -- chose to keep that, Dec 20). Their plain actor and its collision above, and this model, never test the setting.
     -- Depends on: the host's apply_asset_pack_collision placing the same plain actors without gameplay.vehicles
     -- (asset-pack-plain-actors), and asset_pack_shapes.pack_actors never reading gameplay.vehicles.
     if not row.asset_pack_gameplay.vehicles or not vehicleScenery then
      local drawn=show_model(row,actor,packActor.id,packActor.role,packActor.source_transform,false,packActor.team,nil,packActor.variant)
      if packActor.role=='vehicle_station' then sceneryMeshes[packActor.id]=drawn end
     end
     ::next_actor::
    end
   end
   if row.asset_pack_gameplay.vehicles and valid(pc) and pc:IsLocalPlayerController() then
    if vehicles and (not valid(owner) or owner:GetAddress()~=pc:GetAddress()
       or not valid(vehicleState) or vehicleState:GetAddress()~=gs:GetAddress()) then reset() end
    -- FIX(vehicle-runtime-restart) T3BackEndServer#1107: one error no longer leaves the vehicles off for the rest of
    -- the match. Vehicles that stopped on an error and cleaned up fully start again 2 s later, at most 3 times in one
    -- match. Vehicles that could not clean up stay off, as before: a second start would find their parts.
    -- Depends on: vehicle_runtime.lua setting service.failed only after a complete close.
    local restartPilot
    if vehicles and vehicles.failed then
     local match=gs:GetAddress()
     if restartMatch~=match then restartMatch,restarts,restartAt,restartRefused=match,0,nil,nil end
     -- FIX(vehicle-driver-restart) #860: only this clean stop can pass a confirmed ride to its replacement.
     -- Depends on: vehicle_client.lua retiring the ride on a changed seat during the restart delay.
     if restarts<3 and vehicles.restartPilot then restartPilot=vehicles.restartPilot() end
     if restarts>=3 then
      if not restartRefused then restartRefused=true;report('VEHICLE_RESTART_REFUSED|limit') end
     elseif not restartAt then restartAt=os.clock()+2
     elseif os.clock()>=restartAt then
      restarts,restartAt=restarts+1,nil
      report('VEHICLE_RESTART|'..restarts)
      vehicles,owner,vehicleState=nil,nil,nil
     end
    end
    -- Startup immediately scans replicated models. Wait for this controller's
    -- state before binding the existing fleet, including on a late join.
    if not vehicles and valid(pc.PlayerState) then
     owner,vehicleState=pc,gs
     local start=assert(loadfile(directory()..'vehicle_runtime.lua'))()
     -- FIX(client-rules) T3BackEndServer#992: the host's values for the vehicle settings this game reads itself; nil
     -- means a lobby on its defaults. The vehicle files read them from env.vehicle_rules, as on the host.
     -- Depends on: client_entry writing --client-rules into this line.
     local clientRules=nil
     -- FIX(vehicle-key-setting) T3FrontEndClient#859: the player's key for getting in and out; client_entry writes the
     -- Starter's choice here. Depends on: this local staying in scope of vehicleEnv below.
     local vehicleKey=nil
     local vehicleBindings=nil
     -- FIX(vehicle-deleted-replica) T3BackEndServer#1107 [MUST STAY ACTIVE]: UE4SS calls a deleted actor valid until
     -- the engine frees it; the engine's own IsValid tells a hull the host has removed from one still here. Looked up
     -- the first time it is asked; if the engine has none, that is reported once and only UE4SS's word is left.
     -- Depends on: vehicle_spawn.lua unbind_replica asking env.destroyed before it touches a replica's parts.
     local validSystem,engineValid,validityMissing
     local function destroyed(o)
      if not valid(o) then return true end
      if not engineValid and not validityMissing then
       local ok,why=pcall(function()
        local path='/Script/Engine.KismetSystemLibrary:IsValid'
        signature(path,{{'Object','ObjectProperty',0},{'ReturnValue','BoolProperty',8}})
        validSystem,engineValid=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary'),StaticFindObject(path)
        assert(valid(validSystem) and valid(engineValid),'vehicle_native_validity_required')
       end)
       if not ok then
        validityMissing,engineValid=true,nil
        report('VEHICLE_VALIDITY_UNAVAILABLE|'..tostring(why):sub(1,160))
       end
      end
      return engineValid~=nil and engineValid(validSystem,o)~=true
     end
     local vehicleEnv
     vehicleEnv={world=current,gs=gs,pc=pc,host=false,valid=valid,scope=scope,signature=signature,destroyed=destroyed,
      restartPilot=restartPilot,vehicle_rules=(clientRules or {}).vehicle,test_logging=testLogging,
      -- test-hit-counts: the vehicle shot log's stops come from the one shared registration (test channel only)
      shot_stops=testEvents and testEvents.on_stop,
      -- T3FrontEndClient#859: the player's key for getting in and out (the Starter's vehicle-key.json).
      vehicle_exit=vehicleExit,
      vehicle_bindings=vehicleBindings,
      -- FIX(vehicle-seat-keys) T3BackEndServer#1463
      -- Depends on: client_entry filling these optional choices before the vehicle service starts.
      vehicle_seat_keys=nil,
      vehicle_key=vehicleKey or 'G',
      -- vehicle-station-stop (T3BackEndServer#991): a station stops a player only while its team has power, as on the host.
      powered=team_powered,
      -- FIX(vehicle-force-field-pass) T3BackEndServer#995: the fields this client's prediction sweep leaves out, for
      -- the vehicle's own team as its fleet record holds it (as the host). No record, or a failure, leaves out none;
      -- a failure is reported once.
      -- Depends on: force_field_access's env.vehicle_ignores and the runtime's env.fleet.lookup.
      fieldIgnores=function(pawn,_,boxes,delta)
       local ok,result=pcall(function()
        local row=mirrorFieldEnv and mirrorFieldEnv.vehicle_ignores and vehicleEnv.fleet and vehicleEnv.fleet.lookup(pawn)
        if not row then return {} end
        -- FIX(vehicle-takeover) #1115 [MUST STAY ACTIVE]: empty and foreign hulls have no field exception.
        -- Depends on: vehicle_fleet checking the driver's current team and acknowledged pawn.
        if not vehicleEnv.fleet.driven(row) then return {} end
        return mirrorFieldEnv.vehicle_ignores(row.team,boxes,delta)
       end)
       if ok then return result end
       if not vehicleFieldFailed then
        vehicleFieldFailed=true
        report('VEHICLE_FORCE_FIELD_UNAVAILABLE|'..tostring(result):sub(1,200))
       end
       return {}
      end,
      report=vehicle_report_for(gs:GetAddress(),key),directory=directory(),shapes=module(),
      -- FIX(vehicle-exit-notice) #862: keep the feedback file local to this run.
      -- Depends on: client_entry setting OUTPUT to this game's events.txt.
      events_path=OUTPUT,
      rows=row.asset_pack_gameplay,actors=row.asset_pack_actors,
      load=env.load_asset,resolveSound=row.resolve_vehicle_sound or row.resolve_sound,
      pads=vehiclePads,padMeshes=padMeshes,sceneryMeshes=sceneryMeshes,player=SPECTATOR_ROLE=='player',
      infantry=function(p)
       local cls=StaticFindObject('/Script/Valhalla.ValCharacter')
       return valid(cls) and p:IsA(cls)
      end,
      live=function()return not stopped and valid(pc) and valid(pc:GetWorld())
                       and pc:GetWorld():GetAddress()==current:GetAddress() end}
     vehicles=start(vehicleEnv)
    end
   end
   local live=gs.r_Generators
   local count=live and live:GetArrayNum() or 0
   for index=1,count do
    local weak=live[index]
    local generator=weak and weak:Get()
    if valid(generator) and generator:GetClass():GetFullName()==GENERATOR then
     local address=tostring(generator:GetAddress())
     if not built[address] then
      local slot=entry_for(row,generator,'generator',generator.r_TeamId)
      assert(slot,'generator_unmatched='..address)
      local entry=row.asset_pack_layout[slot]
      local made=pack_made(row,entry,'generator',generator)
      local components,problem
      if made then components,problem=module().apply({valid=valid,report=report,load_class=env.load_class},generator,made) end
      used[slot],built[address]=true,true
      if components then
       report('ASSET_PACK_PLACEMENT|id='..tostring(entry.id)..'|kind=generator|shapes='..#components)
       show_model(row,generator,entry.id,'generator',entry.source_transform,true,entry.team,nil,entry.variant)
       objective_bars().bind(entry.id,'generator',generator,components,module().source_transform(entry.source_transform),
                             row.asset_pack_gameplay.cm_per_unit)
      elseif made then
       -- FIX(asset-pack-object-fallback) T3BackEndServer#903: one object stays retail (look and collision) and is
       -- logged, as on the host; the other pack objects are still built. Depends on: apply leaving it fully retail.
       report('ASSET_PACK_COLLISION_FALLBACK|id='..tostring(entry.id)..'|kind=generator|reason='..tostring(problem))
      end
     end
    end
   end
   -- FIX(asset-pack-turret-collision) T3BackEndServer#872: each replicated retail base turret gets its pack
   -- collision and TA model, as the generator does, once the pack carries turret gameplay.
   -- Depends on: asset_pack_contract.role_gameplay building base_turret rows; the host's base kit spawning each
   -- BP_Topaz_BaseTurret at its layout entry's anchor on that entry's team; LAYOUT_ROLES turret=base_turret.
   -- A map with packs but no role rows (vehicles only) has no turret pass: test_startup_audio late join (#652 CI).
   local packRoles=row.asset_pack_gameplay.roles
   -- FIX(deployed-sentry-pack) #661
   -- Depends on: the shared scan invoking the model callback only after successful collision setup.
   if type(packRoles)=='table' and packRoles.sentry_turret then
    module().deployed_sentries({valid=valid,report=report,load_class=env.load_class},
      row.asset_pack_gameplay,current,sentries,function(actor,id,placement,team)
       show_model(row,actor,id,'sentry_turret',placement,true,team)
      end)
   end
   if type(packRoles)=='table' and packRoles.base_turret then
    for _,turret in ipairs(FindAllOf('BP_Topaz_BaseTurret_C') or {}) do
     if valid(turret) and valid(turret:GetWorld()) and turret:GetWorld():GetAddress()==current:GetAddress()
        and turret:GetClass():GetFullName()==TURRET then
      local address=tostring(turret:GetAddress())
      -- FIX(turret-team-wait) T3BackEndServer#872: a turret is matched only once its team is set.
      -- Depends on: the retail turret reporting its team through GetTeamId() or its PlayerState's r_TeamId; the P1
      -- match (Dec 20) saw GetTeamId() -1 on turrets 15 s after load. Until it reads 1 or 2 the turret waits for a
      -- later pass: matching it to no team's layout entry would stop the match (turret_unmatched).
      local team=-1
      pcall(function() team=turret:GetTeamId() end)
      if team~=1 and team~=2 then pcall(function() team=turret.PlayerState.r_TeamId end) end
      if not built[address] and team~=1 and team~=2 and not teamWait[address] then
       teamWait[address]=true
       report('ASSET_PACK_TURRET_TEAM_WAIT|turret='..address)
      end
      if not built[address] and (team==1 or team==2) then
       local slot=entry_for(row,turret,'turret',team)
       assert(slot,'turret_unmatched='..address)
       local entry=row.asset_pack_layout[slot]
       local made=pack_made(row,entry,'turret',turret)
       local components,problem
       if made then components,problem=module().apply({valid=valid,report=report,load_class=env.load_class},turret,made) end
       used[slot],built[address]=true,true
       if components then
        report('ASSET_PACK_PLACEMENT|id='..tostring(entry.id)..'|kind=turret|shapes='..#components)
        show_model(row,turret,entry.id,'base_turret',entry.source_transform,true,entry.team,entry.parts,entry.variant)
        objective_bars().bind(entry.id,'base_turret',turret,components,module().source_transform(entry.source_transform),
                              row.asset_pack_gameplay.cm_per_unit)
       elseif made then
        -- FIX(asset-pack-object-fallback) T3BackEndServer#903: as for the generator above.
        -- Depends on: apply leaving the turret fully retail.
        report('ASSET_PACK_COLLISION_FALLBACK|id='..tostring(entry.id)..'|kind=turret|reason='..tostring(problem))
       end
      end
     end
    end
   end
   -- FIX(client-station-radar) T3BackEndServer#947: a station's health radar, recognised before the radar layout
   -- match below (built[] then skips it), so it never asserts radar_unmatched.
   -- Depends on: station_for above; the plain station actors placed earlier in this tick (stationShapes).
   if type(row.asset_pack_actors)=='table' then
    for _,radar in ipairs(FindAllOf('BP_Objective_RadarSensor_C') or {}) do
     if valid(radar) and valid(radar:GetWorld()) and radar:GetWorld():GetAddress()==current:GetAddress()
        and radar:GetClass():GetFullName()==RADAR and not built[tostring(radar:GetAddress())] then
      local team=-1
      pcall(function() team=radar:GetTeamId() end)
      if team~=1 and team~=2 then pcall(function() team=radar.r_TeamId end) end
      local station=station_for(row,team,radar:K2_GetActorLocation())
      if station then
       built[tostring(radar:GetAddress())]=true
       hide_station_radar(radar,station)
       stationHealth[station.id]=keep(radar)
       -- FIX(station-model-lift) #876: share the overlay height and the live station mesh lookup.
       -- Depends on: sceneryMeshes receiving the drawn model after the pose check or on plain station placement.
       objective_bars().bind(station.id,'vehicle_station',radar,stationShapes[station.id] or {},
                             module().source_transform(station.source_transform),objectiveUnit,sceneryMeshes,OVERLAY_LIFT_CM)
      end
     end
    end
   end
   -- FIX(asset-pack-sensor-client) T3BackEndServer#877: each replicated retail radar gets the TA sensor's collision
   -- and model, as the host builds them (asset-pack-own-receiver: the radar has no weapon hit box).
   -- Depends on: the host's base kit spawning each radar placement as BP_Objective_RadarSensor_C at its layout
   -- anchor on that entry's team; the radar reporting its team through GetTeamId() (1 and 2 on host and client in
   -- the Dec 21 probe) or r_TeamId. A radar without a team yet waits for a later pass, as a turret does.
   if type(packRoles)=='table' and packRoles.sensor then
    for _,radar in ipairs(FindAllOf('BP_Objective_RadarSensor_C') or {}) do
     if valid(radar) and valid(radar:GetWorld()) and radar:GetWorld():GetAddress()==current:GetAddress()
        and radar:GetClass():GetFullName()==RADAR then
      local address=tostring(radar:GetAddress())
      local team=-1
      pcall(function() team=radar:GetTeamId() end)
      if team~=1 and team~=2 then pcall(function() team=radar.r_TeamId end) end
      if not built[address] and team~=1 and team~=2 and not teamWait[address] then
       teamWait[address]=true
       report('ASSET_PACK_RADAR_TEAM_WAIT|radar='..address)
      end
      if not built[address] and (team==1 or team==2) then
       local slot=entry_for(row,radar,'radar',team)
       assert(slot,'radar_unmatched='..address)
       local entry=row.asset_pack_layout[slot]
       local made=pack_made(row,entry,'radar',radar)
       local components,problem
       if made then components,problem=module().apply({valid=valid,report=report,load_class=env.load_class},radar,made) end
       used[slot],built[address]=true,true
       if components then
        report('ASSET_PACK_PLACEMENT|id='..tostring(entry.id)..'|kind=radar|shapes='..#components)
        show_model(row,radar,entry.id,'sensor',entry.source_transform,true,entry.team,nil,entry.variant)
        objective_bars().bind(entry.id,'sensor',radar,components,module().source_transform(entry.source_transform),
                              row.asset_pack_gameplay.cm_per_unit)
       elseif made then
        -- FIX(asset-pack-object-fallback) T3BackEndServer#903: as for the generator above.
        -- Depends on: apply leaving the radar fully retail.
        report('ASSET_PACK_COLLISION_FALLBACK|id='..tostring(entry.id)..'|kind=radar|reason='..tostring(problem))
       end
      end
     end
    end
   end
   update_states()
   draw_stands(row,current,key)
   stand_motion(current,key)
   hold_stand_step(gs,key,stand_clip) -- flag-stand-clips-held
  end)
  if not ok then fail(why) end
 end
 local function optIn(gs)
  if not valid(gs) then return false end
  local row=map_row(gs)
  return row and row.asset_pack_gameplay and row.asset_pack_gameplay.vehicles~=nil
 end
 local function crewHull(pc,pawn)
  if vehicles and vehicles.hull then return vehicles.hull(pc,pawn) end
 end
 local function vehiclePad(pc,text)
  if vehicles and vehicles.pad then vehicles.pad(pc,text) end
 end
 local function vehicleShot(pc,text)
  if vehicles and vehicles.shot then vehicles.shot(pc,text) end
 end
 local function vehicleBoard(pc,text)
  if vehicles and vehicles.board then vehicles.board(pc,text) end
 end
 local function vehicleWreck(pc,text)
  if vehicles and vehicles.wreck then vehicles.wreck(pc,text) end
 end
 local function vehicleSpawn(pc,text,tag)
  if vehicles and vehicles.spawned then vehicles.spawned(pc,text,tag) end
 end
 local function vehicleShape(pc,text)
  if vehicles and vehicles.shape then vehicles.shape(pc,text) end
 end
 local function crewHealth(pc,text)
  if vehicles and vehicles.health then vehicles.health(pc,text) end
 end
 local function stationReply(pc,text)
  if vehicles and vehicles.stationReply then vehicles.stationReply(pc,text) end
 end
 return {check=check,tick=tick,reset=reset,vehicles=optIn,crewHull=crewHull,crewHealth=crewHealth,
         vehicleShot=vehicleShot,vehicleSpawn=vehicleSpawn,vehicleWreck=vehicleWreck,vehiclePad=vehiclePad,vehicleBoard=vehicleBoard,vehicleShape=vehicleShape,stationReply=stationReply,
         station_radar=station_radar,inventoryClock=inventoryClock,inventoryVisit=inventoryVisit,generatorPanels=generatorPanels,turretTarget=turretTarget,
         inventoryMap=function(gs)
          local row=valid(gs) and map_row(gs)
          local roles=row and row.asset_pack_gameplay and row.asset_pack_gameplay.roles
          return row and row.asset_pack_models and (row.asset_pack_models.inventory_station~=nil
            or (roles and roles.generator and roles.generator.panel_response~=nil))
         end}
end
-- FIX(station-hud-strip) #876: share the current player's score bar list with the station.
-- Depends on: refresh_ctf_score_bar replacing scoreBars when the HUD or world changes.
local scoreBars={}
local assetPacks=asset_pack_runtime({valid=valid,report=report,descriptors=mapDefinitions,shapes_path=@@ASSET_PACK_SHAPES@@,
 score_bars=function() return scoreBars end,
 load_asset=load_community_asset,load_class=function(path)
  local class=StaticFindObject(path);if not valid(class) then class=LoadAsset(path) end;return class
 end,spawn_actor=function(context,transform)
  local api=StaticFindObject('/Script/Engine.Default__GameplayStatics')
  local class=StaticFindObject('/Script/Engine.Actor')
  assert(valid(api) and valid(class),'actor_class_required')
  local actor=api:BeginDeferredActorSpawnFromClass(context,class,transform,1,nil,0)
  if not valid(actor) then return nil end
  local finished=api:FinishSpawningActor(actor,transform,0)
  assert(valid(finished) and finished:GetAddress()==actor:GetAddress(),'actor_finish_identity')
  return actor
 end})
assetPacks.check()
local configure_base_lighting=(function()
 local current
 local tags
 local function blink_interval(actor)
  local interval=actor:ActorHasTag(FName('CwBlink')) and .5 or nil
  local configured
  local names=actor.Tags
  if names then
   for i=1,names:GetArrayNum() do
    local tag=names[i]
    local name=type(tag)=='string' and tag or tag:ToString()
    local ms=tonumber(name:lower():match('^cwblink_(%d+)$'))
    if ms and ms>0 and ms<=60000 then
     if configured then return interval end
     configured=ms/1000
    end
   end
  end
  return configured or interval
 end
 local function same_world(actor,world)
  if not valid(actor) then return false end
  local own=actor:GetWorld()
  return valid(own) and own:GetAddress()==world:GetAddress()
 end
 local function scan(gs,world)
  local teams={{normal={},alarm={},blinking={}},{normal={},alarm={},blinking={}}}
  local prefix=gs:GetFullName():match(' (/Game/.+:)PersistentLevel%.')
  if not prefix then return teams,false end
  for _,row in pairs(mapDefinitions) do
   if row.world==prefix and row.emergency_lighting==false then return teams,false end
  end
  tags=tags or {{FName('CwPwr_T1_Normal'),1,'normal'},{FName('CwPwr_T1_Alarm'),1,'alarm'},
                {FName('CwPwr_T2_Normal'),2,'normal'},{FName('CwPwr_T2_Alarm'),2,'alarm'}}
  local any=false
  for _,actor in ipairs(FindAllOf('Actor') or {}) do
   -- FIX(base-lighting-tag-filter) T3FrontEndClient#1146: an actor whose tag list is empty can carry no power tag, so it
   -- is passed over before the world, name and four tag calls. Most of a map's actors have no tags.
   -- Depends on: ActorHasTag matching only names in the actor's Tags list; an unreadable list keeps the full check.
   local names=valid(actor) and actor.Tags
   if not (names and names:GetArrayNum()==0)
      and same_world(actor,world) and actor:GetFullName():find(prefix..'PersistentLevel.',1,true) then
    local group
    for _,match in ipairs(tags) do
     if actor:ActorHasTag(match[1]) then
      if group then group=nil;break end
      group=match
     end
    end
    -- FIX(base-light-identity) #1145: a power change or blink can follow an object collection.
    -- Depends on: keep and valid checking both cached objects, including after the actor changes visibility.
    local held=group and keep(actor)
    if held then
     local component=held.LightComponent
     local hasLight=valid(component)
     local light=hasLight and keep(component)
     if not hasLight or light then
      local team=teams[group[2]]
      local half=group[3]=='alarm' and blink_interval(held)
      local set=half and team.blinking or team[group[3]]
      set[#set+1]={actor=held,light=light,half=half}
      any=true
     end
    end
   end
  end
  return teams,any
 end
 local function power(gs,world)
  local generators=gs.r_Generators
  if not generators then return end
  local count=generators:GetArrayNum()
  if count>64 then return end
  local totals,online={0,0},{false,false}
  local seen={}
  for i=1,count do
   -- An unresolved weak reference can arrive before its generator on late join.
   local weak=generators[i]
   local actor=weak and weak:Get()
   if not same_world(actor,world) then return end
   local team,active=actor.r_TeamId,actor:IsOnline()
   if (team~=1 and team~=2) or type(active)~='boolean' then return end
   local id=actor:GetAddress()
   if not seen[id] then
    totals[team]=totals[team]+1
    online[team]=online[team] or active
    seen[id]=true
   end
  end
  return {totals[1]==0 or online[1],totals[2]==0 or online[2]}
 end
 local function still_owned(row,world)
  local actor,light=row.actor,row.light
  if not same_world(actor,world) then return false end
  if not light then return not valid(actor.LightComponent) end
  if not valid(light) then return false end
  local owner=light:GetOwner()
  if not valid(owner) or not valid(actor) or owner:GetAddress()~=actor:GetAddress() then return false end
  local current=actor.LightComponent
  return valid(current) and valid(light) and current:GetAddress()==light:GetAddress() and same_world(actor,world)
 end
 local function update_light(row,world,visible)
  if not still_owned(row,world) then return end
  row.actor:SetActorHiddenInGame(not visible)
  if row.light and still_owned(row,world) then row.light:SetVisibility(visible,true) end
 end
 local function set_visible(row,world,visible)
  -- Travel can remove a light while we check its owner. Keep updating its neighbors.
  local ok=pcall(update_light,row,world,visible)
  if not ok and not row.warned then
   row.warned=true
   report('BASE_LIGHTING|unavailable')
  end
 end
 local function show(set,world,visible)
  for _,row in ipairs(set) do set_visible(row,world,visible) end
 end
 return function(gs)
  local world=gs:GetWorld()
  if not valid(world) then return end
  local context=gs:GetAddress()
  if not current or current.address~=world:GetAddress() or current.context~=context then
   local teams,any=scan(gs,world)
   current={address=world:GetAddress(),context=context,teams=teams,any=any}
  end
  if not current.any then return end
  local states=power(gs,world)
  if not states then return end
  for team,lights in ipairs(current.teams) do
   local powered=states[team]
   if lights.powered~=powered and (#lights.normal>0 or #lights.alarm>0 or #lights.blinking>0) then
    show(lights.normal,world,powered)
    show(lights.alarm,world,not powered)
    lights.powered=powered
    if #lights.blinking>0 then
     lights.blink_started=not powered and gs:GetServerWorldTimeSeconds() or nil
     for _,alarm in ipairs(lights.blinking) do
      alarm.visible=not powered
      set_visible(alarm,world,alarm.visible)
     end
    end
    report('BASE_LIGHTING|team='..team..'|powered='..tostring(powered))
   end
   if not powered and lights.blink_started then
    local elapsed=math.max(0,gs:GetServerWorldTimeSeconds()-lights.blink_started)
    for _,alarm in ipairs(lights.blinking) do
     local visible=math.floor(elapsed/alarm.half)%2==0
     if alarm.visible~=visible then
      set_visible(alarm,world,visible)
      alarm.visible=visible
     end
    end
   end
  end
 end
end)()
-- FIX(map-sound-assets-kept) T3FrontEndClient#1059: the map sounds hold each sound they load for the match; keep
-- lets them tell a gone game state or holder from a new object in its slot.
-- Depends on: keep and valid from kept-object-identity, defined above.
local configure_water=assert(loadfile(@@DAMNATION_WATER@@))()({
    valid=valid,keep=keep,report=report,descriptors=mapDefinitions,signature=signature,load_asset=load_community_asset})
-- FIX(t2-lighting-from-map-data) #577, #137: emergency lighting follows the descriptor's interior_power and
-- the replicated generators, never the map id.
-- Depends on: client_entry.py giving Map Tool exports their interior_power from editor_layout (map data,
-- not the id); the game state replicating r_Generators with each generator's team and IsOnline.
local configure_draft_interior_lighting=(function()
 local current
 local generatorClass='BlueprintGeneratedClass /Game/Topaz/Game/Objectives/BP_Objective_Generator.BP_Objective_Generator_C'
 -- Native placement can move a reviewed marker horizontally. Never choose
 -- a circuit from an ambiguous or incompletely replicated registry.
 local horizontal,vertical=425,650
 local function same(a,b)
  return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()
 end
 local function position(value)
  return type(value)=='table' and #value==3 and math.abs(value[1])<=2e6
   and math.abs(value[2])<=2e6 and math.abs(value[3])<=2e6
 end
 local function prepare(descriptor)
  local source=descriptor.interior_power
  assert(type(source.interiors)=='table' and #source.interiors>=1 and #source.interiors<=128
         and type(source.groups)=='table' and type(source.entries)=='table' and #source.entries<=60,
         'draft_interior_lighting_contract')
  local providers,counts,rooms,total={}, {}, {}, 0
  for _,entry in ipairs(source.entries) do
   if entry.role=='generator' then
    local id=entry.power_group
    local group=source.groups[id]
    assert(type(id)=='string' and id:match('^T2Group[1-9]%d*$') and group and group.mode=='generators'
           and (entry.team==1 or entry.team==2) and group.team==entry.team
           and position(entry.anchor_position_cm),'draft_interior_lighting_generator')
    providers[#providers+1]={team=entry.team,group=id,point=entry.anchor_position_cm}
    counts[id]=(counts[id] or 0)+1
   end
  end
  for _,room in ipairs(source.interiors) do
   assert(type(room.actor)=='string' and room.actor:match('^[%w_]+$') and #room.actor<=128 and not rooms[room.actor]
          and type(room.asset)=='string' and room.asset:match('^/Game/Community/[%w_/]+%.[%w_]+$')
          and counts[room.power_group] and type(room.materials)=='table' and #room.materials>0,
          'draft_interior_lighting_room')
   local seen={}
   for _,row in ipairs(room.materials) do
    assert(math.type(row.slot)=='integer' and row.slot>=0 and row.slot<=1023 and not seen[row.slot]
           and type(row.asset)=='string'
           -- At the T2ModelTextures root, or in a declared cook's folder C<12 hex> (Map Tool shared_assets.py).
           and (row.asset:match('^/Game/Community/T2ModelTextures/(M_T2Baked_%x+)%.%1$')
                or row.asset:match('^/Game/Community/T2ModelTextures/C'..string.rep('%x',12)..'/(M_T2Baked_%x+)%.%1$')),
           'draft_interior_lighting_material')
    seen[row.slot]=true
    total=total+1
    assert(total<=1024,'draft_interior_lighting_slot_limit')
   end
   rooms[room.actor]=room
  end
  return {providers=providers,counts=counts,rooms=rooms,powered={}}
 end
 local function read_power(gs,world,state)
  local live=gs.r_Generators
  local count=live and live:GetArrayNum() or 0
  if count<#state.providers or count>128 then return end
  local counts,powered,seen={},{},{}
  for index=1,count do
   local weak=live[index]
   local generator=weak and weak:Get()
   if not valid(generator) or not same(generator:GetWorld(),world)
      or generator:GetClass():GetFullName()~=generatorClass then return end
   local id=generator:GetAddress()
   -- The original client can append a second set of references after warmup.
   -- Count each native actor once, then require the authored count per circuit.
   if not seen[id] then
    seen[id]=true
    local place=generator:K2_GetActorLocation()
    local group
    for _,row in ipairs(state.providers) do
     local dx,dy=place.X-row.point[1],place.Y-row.point[2]
     if row.team==generator.r_TeamId and dx*dx+dy*dy<=horizontal*horizontal
        and math.abs(place.Z-row.point[3])<=vertical then
      if group and group~=row.group then return end
      group=row.group
     end
    end
    if not group then return end
    local online=generator:IsOnline()
    if type(online)~='boolean' then return end
    counts[group]=(counts[group] or 0)+1
    powered[group]=powered[group] or online
   end
  end
  for group,count in pairs(state.counts) do if counts[group]~=count then return end end
  return powered
 end
 local function bind_rooms(descriptor,world,state)
  local prefix=descriptor.world..'PersistentLevel.'
  local found={}
  for _,actor in ipairs(FindAllOf('StaticMeshActor') or {}) do
   if valid(actor) and same(actor:GetWorld(),world) then
    local name=actor:GetFullName()
    local start=name:find(prefix,1,true)
    if start then
     local key=name:sub(start+#prefix)
     if state.rooms[key] then
      assert(not found[key],'draft_interior_lighting_duplicate_actor')
      found[key]=actor
     end
    end
   end
  end
  for key in pairs(state.rooms) do if not found[key] then return false end end
  local library=loaded('/Script/Engine.Default__KismetMaterialLibrary',
                       'KismetMaterialLibrary /Script/Engine.Default__KismetMaterialLibrary')
  local bindings={}
  for key,room in pairs(state.rooms) do
   local component=found[key].StaticMeshComponent
   assert(valid(component) and same(component:GetOwner(),found[key]) and valid(component.StaticMesh)
          and component.StaticMesh:GetFullName()=='StaticMesh '..room.asset,'draft_interior_lighting_mesh_identity')
   for _,row in ipairs(room.materials) do
    local parent=component:GetMaterial(row.slot)
    assert(valid(parent) and parent:GetFullName()=='Material '..row.asset,'draft_interior_lighting_material_identity')
    local clone=library:CreateDynamicMaterialInstance(component,parent,FName('None'),0)
    assert(valid(clone),'draft_interior_lighting_material_instance')
    bindings[#bindings+1]={component=component,index=row.slot,clone=clone,group=room.power_group}
   end
  end
  for _,row in ipairs(bindings) do row.component:SetMaterial(row.index,row.clone) end
  state.assets=bindings
  return true
 end
 return function(gs)
  local world=gs:GetWorld()
  if not valid(world) then return end
  if not current or not same(current.world,world) or not same(current.gs,gs) then
   current={world=world,gs=gs}
   local prefix=gs:GetFullName():match(' (/Game/.+:)PersistentLevel%.')
   for _,descriptor in pairs(mapDefinitions) do
    if descriptor.world==prefix and descriptor.interior_power then current.descriptor=descriptor;break end
   end
  end
  local descriptor=current.descriptor
  if not descriptor or current.failed then return end
  local ok,why=pcall(function()
   if not current.state then current.state=prepare(descriptor) end
   local state=current.state
   local power=read_power(gs,world,state)
   if not power then return end
   if not state.assets then
    local now=os.time()
    if current.lastScan==now then return end
    current.lastScan=now
    if not bind_rooms(descriptor,world,state) then return end
   end
   local changed={}
   local parameter=FName('T2 Alarm Blend')
   for _,row in ipairs(state.assets) do
    local powered=power[row.group]
    if state.powered[row.group]~=powered then
     assert(valid(row.component) and same(row.component:GetMaterial(row.index),row.clone),
            'draft_interior_lighting_material_replaced')
     local value=powered and 0 or 1
     row.clone:SetScalarParameterValue(parameter,value)
     assert(row.clone:K2_GetScalarParameterValue(parameter)==value,'draft_interior_lighting_readback')
     changed[row.group]=powered
    end
   end
   for group,value in pairs(changed) do
    state.powered[group]=value
    report('DRAFT_INTERIOR_LIGHTING|group='..group..'|alarm='..tostring(not value))
   end
  end)
  if not ok then
   current.failed=true
   report('DRAFT_INTERIOR_LIGHTING_UNAVAILABLE|'..tostring(why):sub(1,300))
  end
 end
end)()
local configure_force_field_colors=(function()
 local class='BP_Deployed_ForceField_C'
 local class_name='BlueprintGeneratedClass /Game/Topaz/Abilities/Packs/ForceField/BP_Deployed_ForceField.'..class
 local colors={team={.28,.89,.31},all={1,.4,0},enemy={.55,.55,.55},none={0,.55,.99}}
 local current

 local function same(a,b)
  return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()
 end
 -- FIX(client-field-full-rotation) #764: a field is matched by its whole rotation (pitch, yaw and
 -- roll), so a tilted field gets its team colour too (TA's Permafrost fields are rolled -39.4 degrees). The root sits
 -- along the field's own up axis, as the host places it; a field with no pitch or roll matches as before.
 -- Depends on: the host's powered_shields.lua building the pose as quaternion(pitch,yaw,roll) and putting the root
 -- -half+height-143*zScale up the field's own Z axis.
 local function quaternion(pitch,yaw,roll)
  local p,y,r=math.rad(pitch)*.5,math.rad(yaw)*.5,math.rad(roll)*.5
  local sp,cp,sy,cy,sr,cr=math.sin(p),math.cos(p),math.sin(y),math.cos(y),math.sin(r),math.cos(r)
  return {X=cr*sp*sy-sr*cp*cy,Y=-cr*sp*cy-sr*cp*sy,Z=cr*cp*sy-sr*sp*cy,W=cr*cp*cy+sr*sp*sy}
 end
 local function rotate(q,v)
  local tx,ty,tz=2*(q.Y*v[3]-q.Z*v[2]),2*(q.Z*v[1]-q.X*v[3]),2*(q.X*v[2]-q.Y*v[1])
  return {v[1]+q.W*tx+q.Y*tz-q.Z*ty,v[2]+q.W*ty+q.Z*tx-q.X*tz,v[3]+q.W*tz+q.X*ty-q.Y*tx}
 end
 local SAME_TURN=math.cos(math.rad(1)*.5)  -- Within one degree, the tolerance the yaw-only match had.
 local function matches_pose(gate,point,scale,rotation,height_factor)
  -- Match the grouped host shield's transform, including the weakened height.
  local anchor,half=gate.position_cm,gate.half_size_cm
  local height=half[2]*height_factor
  local z_scale=height/160
  local want=quaternion(gate.pitch_degrees or 0,gate.yaw_degrees,gate.roll_degrees or 0)
  local have=quaternion(rotation.Pitch,rotation.Yaw,rotation.Roll)
  local turn=math.abs(want.X*have.X+want.Y*have.Y+want.Z*have.Z+want.W*have.W)
  local root=rotate(want,{0,0,-half[2]+height-143*z_scale})
  return turn>=SAME_TURN and math.abs(point.X-anchor[1]-root[1])<=3
      and math.abs(point.Y-anchor[2]-root[2])<=3 and math.abs(point.Z-anchor[3]-root[3])<=3
      and math.abs(scale.X-1)<.02 and math.abs(scale.Y-half[1]/200)<.02
      and math.abs(scale.Z-z_scale)<.02
 end
 local function color_actor(actor,world,gates,parameter)
  if not valid(actor) or actor:HasAuthority() or not same(actor:GetWorld(),world)
      or actor:GetClass():GetFullName()~=class_name or valid(actor:GetOwner())
      or valid(actor:GetInstigator()) then return end
  local point,scale=actor:K2_GetActorLocation(),actor:GetActorScale3D()
  local rotation,team=actor:K2_GetActorRotation(),actor:GetTeamId()
  local matched
  for _,gate in ipairs(gates) do
   if gate.team==team and (matches_pose(gate,point,scale,rotation,1)
       or (gate.on_power_loss=='weaken' and matches_pose(gate,point,scale,rotation,.5))) then
    if matched then return end
    matched=gate
   end
  end
  local color=matched and colors[matched.passable]
  if not color then return end
  local mesh,material=actor.ForceFieldMesh,actor.CachedMID
  if not valid(mesh) or not same(mesh:GetOwner(),actor) or not same(material,mesh:GetMaterial(0)) then return end
  local previous=material:K2_GetVectorParameterValue(parameter)
  if math.abs(previous.R-color[1])<.001 and math.abs(previous.G-color[2])<.001
      and math.abs(previous.B-color[3])<.001 then return end
  material:SetVectorParameterValue(parameter,{R=color[1],G=color[2],B=color[3],A=previous.A})
 end

 return function(gs,find)
  local world=gs:GetWorld()
  if not valid(world) then return end
  if not current or not same(current.world,world) or not same(current.gs,gs) then
   current={world=world,gs=gs}
   local prefix=gs:GetFullName():match(' (/Game/.+:)PersistentLevel%.')
   for _,descriptor in pairs(mapDefinitions) do
    if descriptor.world==prefix and descriptor.force_fields then
     if current.gates then current.gates=nil;break end
     current.gates=descriptor.force_fields
    end
   end
  end
  if not current.gates then return end
  local parameter=FName('Outline_Color')
  for _,actor in ipairs((find or FindAllOf)(class) or {}) do
   local ok,why=pcall(color_actor,actor,world,current.gates,parameter)
   if not ok and not current.reported then
    current.reported=true
    report('DRAFT_FORCE_FIELD_COLOR_UNAVAILABLE|'..tostring(why):sub(1,300))
   end
  end
 end
end)()
local allowedMaps={}
for name,row in pairs(mapDefinitions)do
 assert(name==row.name,"map_descriptor_identity_disagreement");allowedMaps[#allowedMaps+1]=row
end
local function state()
    local all=FindAllOf("ValGameState") or {};if #all~=1 or not valid(all[1]) then return nil end
    -- FIX(client-tick-lookups) #1061: read the engine name once per lookup, even with a large catalog.
    -- Depends on: the game state keeping its name during this synchronous search. Read it again after travel.
    local name=all[1]:GetFullName()
    for _,entry in ipairs(allowedMaps) do
        if name:find(entry.world,1,true) then return all[1] end
    end
    return nil
end
local markerService=nil
local inputService=nil
-- BEGIN_WEAPON_INPUT_RECOVERY_V1|sha256=79010bc71d2a744516f9ba8730df2a73ef40dde3696c3c4cd24aebd2f810f29c
local weaponInputFactory=(function()
-- Client-side completion of original weapon input and cancellation protocols.
-- Projectile creation, ammo, per-weapon last-shot times and cooldowns stay native.
return function(env)
 local valid,scope,signature,report=assert(env.valid),assert(env.scope),assert(env.signature),assert(env.report)
 signature('/Script/GameplayAbilities.AbilitySystemComponent:ServerSetInputReleased',{{'AbilityHandle','StructProperty',0}})
 signature('/Script/GameplayAbilities.GameplayAbility:K2_CancelAbility',{})
 signature('/Script/Valhalla.ValCharacter:GetActiveEquippedAbility',{{'ReturnValue','StructProperty',0}})
 local masterPath='/Game/Abilities/Devices/Gun/GA_Gun_Master.GA_Gun_Master_C'
 local reloadPath='/Game/Abilities/Devices/Gun/GA_Gun_Master_Reload.GA_Gun_Master_Reload_C'
 local master=nil;local reloadMaster=nil;local state;local stopped=false;local visualObserver=env.observeVisuals
 -- FIX(weapon-input-garbage) T3FrontEndClient#1059: the pulse runs 40 times a second, so it reads no names and
 -- builds no lists it can avoid: the gun classes are checked by name when found and then kept, the pawn is kept
 -- instead of named on each pulse, one scan function and one grant list serve every pulse, and the reload grants
 -- are listed only when the weapon changed, the only time they are used.
 -- Depends on: keep and valid (kept-object-identity) reading a kept object's name again after an engine collection.
 local keep=env.keep or function(o)return o end
 local function same(a,b)return valid(a)and valid(b)and a:GetAddress()==b:GetAddress()end
 local function owned(s)
  return valid(s.pc)and s.pc:IsLocalPlayerController()and not s.pc:HasAuthority()
   and same(s.pc.Pawn,s.pawn)and same(s.pawn.Controller,s.pc)
   and same(s.pawn.AbilitySystemComponent,s.asc)and same(s.asc:GetOwner(),s.pawn)
   and same(s.pawn:GetWorld(),s.world)
 end
 local grants,reloads={},{}
 local scan={count=0,pressed=false}
 local function grant(_,param)
  scan.count=scan.count+1;assert(scan.count<=256,'weapon_input_grant_bound')
  local spec=param:get()
  if spec.InputID==5 and valid(spec.Ability)and spec.Ability:IsA(master)then
   scan.pressed=scan.pressed or spec.InputPressed
   grants[#grants+1]=spec
  end
 end
 local function reload(_,param)
  scan.count=scan.count+1;assert(scan.count<=256,'weapon_input_grant_bound')
  local spec=param:get()
  if valid(spec.Ability)and spec.Ability:IsA(reloadMaster)then reloads[#reloads+1]=spec end
 end
 local function pulse()
  local s=state;if not s then return end
  if not owned(s)then state=nil;return end
  if not valid(master)then
   master=StaticFindObject(masterPath)
   if not valid(master)then return end
   assert(master:GetFullName()=='BlueprintGeneratedClass '..masterPath,'weapon_input_master_identity_changed')
   master=keep(master)
  end
  local selected=s.pawn:GetActiveEquippedAbility().Handle
  if visualObserver then
   local ok,why=pcall(visualObserver,s.pc,s.pawn,s.asc,selected)
   if not ok then visualObserver=nil;report('HEAVY_BOLT_VISUAL_ERROR|'..tostring(why):sub(1,500))end
  end
  for i=#grants,1,-1 do grants[i]=nil end
  scan.count,scan.pressed=0,false
  s.asc.ActivatableAbilities.Items:ForEach(grant)
  local pressed=scan.pressed
  if #grants==0 then return end
  -- GAS can end the local predicted ability before key-up. Its ordinary
  -- release path can then omit the still-active server counterpart.
  if not pressed and s.pressed==true then
   for _,spec in ipairs(grants)do s.asc:ServerSetInputReleased(spec.Handle)end
   report('WEAPON_INPUT_RELEASE_SYNC|handles='..#grants)
  end
  s.pressed=pressed
  if selected==s.selected then return end
  local previous=s.selected;s.selected=selected
  if not previous or previous==0 then return end
  for i=#reloads,1,-1 do reloads[i]=nil end
  if not valid(reloadMaster)then
   reloadMaster=StaticFindObject(reloadPath)
   if valid(reloadMaster)then
    assert(reloadMaster:GetFullName()=='BlueprintGeneratedClass '..reloadPath,'weapon_input_reload_identity_changed')
    reloadMaster=keep(reloadMaster)
   end
  end
  if valid(reloadMaster)then scan.count=0;s.asc.ActivatableAbilities.Items:ForEach(reload)end
  local oldInstances={}
  for _,spec in ipairs(grants)do
   if spec.Handle.Handle==previous and spec.Handle.Handle~=selected then
    local cancelled={}
    for _,arrayName in ipairs({'NonReplicatedInstances','ReplicatedInstances'})do
     spec[arrayName]:ForEach(function(_,param)
      local ability=param:get()
      if valid(ability)and ability:IsA(master)and same(ability.SourceCharacter,s.pawn)and not cancelled[ability:GetAddress()]then
       cancelled[ability:GetAddress()]=true
       oldInstances[ability:GetAddress()]=true
       if spec.ActiveCount>0 then
        assert(ability.bServerRespectsRemoteAbilityCancellation==true,'weapon_input_native_cancel_contract_required')
        ability.InputBuffered=false;ability.ListeningForInput=false
        ability:K2_CancelAbility()
        report('WEAPON_INPUT_SWAP_CANCEL|oldHandle='..previous..'|newHandle='..selected..'|weapon='..ability:GetClass():GetFullName())
       end
      end
     end)
    end
   end
  end
  for _,spec in ipairs(reloads)do
   if spec.ActiveCount>0 then
    local cancelled={}
    for _,arrayName in ipairs({'NonReplicatedInstances','ReplicatedInstances'})do
     spec[arrayName]:ForEach(function(_,param)
      local ability=param:get()
      if valid(ability)and ability:IsA(reloadMaster)and same(ability.OwningCharacter,s.pawn)
       and valid(ability.GA_Gun)and oldInstances[ability.GA_Gun:GetAddress()]and not cancelled[ability:GetAddress()]then
       cancelled[ability:GetAddress()]=true
       assert(ability.bServerRespectsRemoteAbilityCancellation==true,'weapon_input_native_reload_cancel_contract_required')
       ability:K2_CancelAbility()
       report('WEAPON_INPUT_OLD_RELOAD_CANCEL|oldHandle='..previous..'|newHandle='..selected..'|reloadHandle='..spec.Handle.Handle)
      end
     end)
    end
   end
  end
 end
 local schedule
 local function run()scope();pulse();schedule()end
 local function tick()
  if stopped then return end
  local ok,why=pcall(run)
  if not ok then stopped=true;report('WEAPON_INPUT_ERROR|'..tostring(why):sub(1,500))end
 end
 schedule=function()ExecuteInGameThreadWithDelay(25,tick)end
 schedule();report('WEAPON_INPUT_READY|nativeFire=true|nativeAmmo=true|perWeaponCooldowns=true')
 return function(pc,ps)
  local pawn=pc.Pawn
  if not valid(pawn)or not pawn.bInitialized or not same(pawn.PlayerState,ps)then return end
  if state and same(state.pawn,pawn)and state.name==pawn:GetFullName()then return end
  local asc=pawn.AbilitySystemComponent;if not valid(asc)then return end
  state={pc=pc,pawn=keep(pawn),asc=asc,world=pawn:GetWorld(),name=pawn:GetFullName()}
 end
end


end)()
local heavyBoltVisualFactory=(function()
-- Keep the local Heavy Bolt's flight and reload effects out of the camera.
return function(env)
 local valid,scope,report=env.valid,env.scope,env.report
 local weapon='/Game/Topaz/Abilities/Weapons/HeavyBoltLauncher/'
 local gun='BlueprintGeneratedClass '..weapon..'GA_Topaz_HeavyBoltLauncher.GA_Topaz_HeavyBoltLauncher_C'
 local visualPath=weapon..'AV_Topaz_HeavyBoltLauncher.AV_Topaz_HeavyBoltLauncher'
 local trail='/Game/VFX/Weapons/BoltLauncher/Heavy/Projectile/NS_BoltLauncher_Heavy_Projectile_'
 local one='NiagaraSystem '..trail..'1P.NS_BoltLauncher_Heavy_Projectile_1P'
 local three='NiagaraSystem '..trail..'3P.NS_BoltLauncher_Heavy_Projectile_3P'
 local reload='NiagaraSystem /Game/VFX/Weapons/BoltLauncher/Heavy/Reload/'
 local reloadSockets={
  [reload..'NS_BoltLauncher_Heavy_Bolt_Reload.NS_BoltLauncher_Heavy_Bolt_Reload']='EnergyBullet_Socket',
  [reload..'NS_BoltLauncher_Heavy_EnergyTether_Reload.NS_BoltLauncher_Heavy_EnergyTether_Reload']='MuzzleSocket',
 }
 local configured
 local function same(a,b)return valid(a)and valid(b)and a:GetAddress()==b:GetAddress()end

 return function(pc,pawn,asc)
  scope()
  if valid(configured) then return end
  if not valid(pc)or not pc:IsLocalPlayerController()or pc:HasAuthority()or not same(pc.Pawn,pawn)or not same(pawn.Controller,pc)or not same(pawn.AbilitySystemComponent,asc)or not same(asc:GetOwner(),pawn)then return end
  local hasBolt=false
  asc.ActivatableAbilities.Items:ForEach(function(_,p)
   local spec=p:get()
   if spec.InputID==5 and valid(spec.Ability)and spec.Ability:GetClass():GetFullName()==gun then hasBolt=true end
  end)
  if not hasBolt then return end

  local visual=StaticFindObject(visualPath)
  if not valid(visual)or visual:GetFullName()~='ValDeviceAudioVisual '..visualPath then return end
  local first,world=visual.ProjectileTrail1P,visual.ProjectileTrail3P
  if not valid(first)or not valid(world)or world:GetFullName()~=three then return end
  if not same(first,world)and first:GetFullName()~=one then return end

  local targets={}
  local seen={}
  visual.ReloadActions:ForEach(function(_,param)
   local action=param:get()
   local system=action.ParticleSystem
   if not valid(system) then return end
   local name=system:GetFullName()
   local socket=reloadSockets[name]
   if socket and action.SocketName:ToString()==socket then
    assert(not seen[name],'heavy_bolt_duplicate_camera_reload_action')
    seen[name]=true
    targets[#targets+1]=action
   end
  end)
  if #targets~=2 then return end

  -- The original projectile reads this slot when assigning its trail. A single
  -- asset selection also covers bolts that impact before the player stows the gun.
  -- The two first-person reload emitters can outlive the weapon attachment.
  -- Retire their particle systems while preserving the original reload itself.
  for _,action in ipairs(targets)do
   action.ParticleSystem=nil
   assert(not valid(action.ParticleSystem),'heavy_bolt_camera_reload_readback_failed')
  end
  visual.ProjectileTrail1P=world
  assert(same(visual.ProjectileTrail1P,world),'heavy_bolt_world_trail_readback_failed')
  configured=visual
  report('HEAVY_BOLT_CAMERA_EFFECTS_READY|trail=original_3P|reload_emitters=2|stage=before_projectile')
 end
end
end)()
local heavyBoltVisual=heavyBoltVisualFactory({valid=valid,scope=scope,signature=signature,report=report})
local weaponInput=weaponInputFactory({valid=valid,keep=keep,scope=scope,signature=signature,report=report,observeVisuals=heavyBoltVisual})
-- END_WEAPON_INPUT_RECOVERY_V1
local projectileLaunchVisualFactory=(function()
-- Start a player's shot at the shooter as this game shows them, then ease it onto the real flight path.
return function(env)
 local valid,scope,signature,report=env.valid,env.scope,env.signature,env.report
 local world=env.world
 local active,shown,skipped=true,0,0
 local blends,count,pumping={},0,false
 local function same(a,b)return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()end
 local function vec(v)
  assert(v~=nil,'projectile_visual_vector_required')
  local x,y,z=v.X,v.Y,v.Z
  assert(type(x)=='number' and type(y)=='number' and type(z)=='number'
   and math.abs(x)<1e8 and math.abs(y)<1e8 and math.abs(z)<1e8,'projectile_visual_vector_bounds')
  return {X=x,Y=y,Z=z}
 end
 local function add(a,b,k)k=k or 1;return {X=a.X+b.X*k,Y=a.Y+b.Y*k,Z=a.Z+b.Z*k}end
 local function sub(a,b)return {X=a.X-b.X,Y=a.Y-b.Y,Z=a.Z-b.Z}end
 local function dot(a,b)return a.X*b.X+a.Y*b.Y+a.Z*b.Z end
 local function len(a)return math.sqrt(dot(a,a))end
 local function near(a,b)return math.abs(a.X-b.X)<.001 and math.abs(a.Y-b.Y)<.001 and math.abs(a.Z-b.Z)<.001 end
 local function forward(r)
  local p,y=math.rad(r.Pitch),math.rad(r.Yaw)
  return {X=math.cos(p)*math.cos(y),Y=math.cos(p)*math.sin(y),Z=math.sin(p)}
 end
 signature('/Script/Engine.GameplayStatics:GetTimeSeconds',{{'WorldContextObject','ObjectProperty',0},{'ReturnValue','DoubleProperty',8}})
 signature('/Script/Engine.Actor:K2_GetComponentsByClass',{{'ComponentClass','ClassProperty',0},{'ReturnValue','ArrayProperty',8}})
 signature('/Script/Engine.PrimitiveComponent:GetCollisionEnabled',{{'ReturnValue','ByteProperty',0}})
 signature('/Script/Engine.SceneComponent:K2_GetComponentLocation',{{'ReturnValue','StructProperty',0}})
 signature('/Script/Engine.SceneComponent:GetAttachParent',{{'ReturnValue','ObjectProperty',0}})
 for _,method in ipairs({'K2_SetWorldLocation','K2_SetRelativeLocation'}) do
  signature('/Script/Engine.SceneComponent:'..method,{{'NewLocation','StructProperty',0},
   {'bSweep','BoolProperty',24},{'SweepHitResult','StructProperty',32},{'bTeleport','BoolProperty',264}})
 end
 signature('/Script/Engine.Controller:GetControlRotation',{{'ReturnValue','StructProperty',0}})
 signature('/Script/Engine.Pawn:GetBaseAimRotation',{{'ReturnValue','StructProperty',0}})
 local statics=StaticFindObject('/Script/Engine.Default__GameplayStatics')
 local sys=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
 local projectileClass=StaticFindObject('/Script/Valhalla.ValProjectile')
 local characterClass=StaticFindObject('/Script/Engine.Character')
 local primitiveClass=StaticFindObject('/Script/Engine.PrimitiveComponent')
 assert(valid(statics) and valid(sys) and valid(projectileClass) and valid(characterClass) and valid(primitiveClass),
  'projectile_visual_native_classes_required')
 local NO_COLOUR={R=0,G=0,B=0,A=0}
 -- FIX(projectile-launch-eye) T3BackEndServer#740: Pawn:GetPawnViewLocation is plain C++ in the retail build, not a
 -- function Lua can find, so asking for it switched the whole module off at load in every match. Another player's
 -- eye comes from Actor:GetActorEyesViewPoint (reflected; the pawn's override returns its view location), else from
 -- the body's place plus Pawn.BaseEyeHeight, which is what APawn::GetPawnViewLocation returns. A missing or changed
 -- source only moves the eye to the other one; the own shot needs no eye.
 -- Depends on: Actor:GetActorEyesViewPoint being a checked retail name (retail_native_names.json), UE4SS filling the
 -- out-parameter tables of a reflected call, and Pawn.BaseEyeHeight with K2_GetActorLocation for the second source.
 local eyesReadable=pcall(signature,'/Script/Engine.Actor:GetActorEyesViewPoint',
  {{'OutLocation','StructProperty',0},{'OutRotation','StructProperty',24}})
 local eyeFrom={view=0,height=0}
 local function eye_of(pawn)
  if eyesReadable then
   local ok,at=pcall(function()
    local loc,rot={},{}
    pawn:GetActorEyesViewPoint(loc,rot)
    return vec(loc)
   end)
   if ok then eyeFrom.view=eyeFrom.view+1;return at end
  end
  local at,h=vec(pawn:K2_GetActorLocation()),pawn.BaseEyeHeight
  assert(type(h)=='number' and math.abs(h)<1000,'projectile_visual_eye_height')
  eyeFrom.height=eyeFrom.height+1
  return {X=at.X,Y=at.Y,Z=at.Z+h}
 end
 -- FIX(projectile-launch-held) T3BackEndServer#740, #1248: the shot, its root, its shooter and its moved parts are
 -- kept from one frame to the next and used only while each is still that object: valid and with the same full name.
 -- A destroyed object's slot can come back as another object that valid() accepts; such a shot counts as gone and
 -- its parts are never touched again.
 -- Depends on: full object names being unique, and every kept object going through keep and every later use
 -- through held.
 local function name_of(o)
  local ok,n=pcall(function() return o:GetFullName() end)
  return ok and type(n)=='string' and n or nil
 end
 local function keep(o)
  local n=valid(o) and name_of(o)
  if n then return {o=o,name=n} end
 end
 local function held(k)
  if type(k)=='table' and valid(k.o) and name_of(k.o)==k.name then return k.o end
 end
 -- Other players' shots: up to 8 m from the real path at launch, shrinking to 0 by 0.25 s.
 local OTHER_GAP,OTHER_BLEND=800,.25
 -- The socket the weapons' own muzzle effects attach to (Heavy Bolt and Shock Lance effect actions).
 local MUZZLE=FName('MuzzleSocket')
 -- The muzzle path uses only declared native calls; any layout that does not match leaves others at the eye.
 local gunReadable=pcall(signature,'/Script/Valhalla.ValCharacter:GetGunMesh3P',{{'ReturnValue','ObjectProperty',0}})
  and pcall(signature,'/Script/Engine.SceneComponent:DoesSocketExist',
   {{'InSocketName','NameProperty',0},{'ReturnValue','BoolProperty',8}})
  and pcall(signature,'/Script/Engine.SceneComponent:GetSocketLocation',
   {{'InSocketName','NameProperty',0},{'ReturnValue','StructProperty',8}})
 -- Where other players' shots started this match: written after the first 32 and again at map end.
 local starts,startsLogged={muzzle=0,eye=0,no_mesh=0,no_socket=0,far=0,error=0,undeclared=0},false
 local function report_starts()
  -- FIX(test-logging-channel) T3BackEndServer#1512: a Starter on the test channel only.
  -- Depends on: client.lua passing testLogging on as env.test_logging.
  if env.test_logging~=true then return end
  report(string.format('PROJECTILE_LAUNCH_VISUAL_MUZZLE|muzzle=%d|eye=%d|reasons=no_mesh:%d,no_socket:%d,far:%d,error:%d,undeclared:%d|eyeFrom=view:%d,height:%d',
   starts.muzzle,starts.eye,starts.no_mesh,starts.no_socket,starts.far,starts.error,starts.undeclared,eyeFrom.view,eyeFrom.height))
 end
 -- Another player's shot starts at the muzzle of their third-person gun as shown here. Without a readable
 -- muzzle, or with a pose that is not on the shooter (a mesh not yet posed), it starts at their eye.
 local function start_point(pawn)
  local eye=eye_of(pawn)
  local reason='undeclared'
  if gunReadable then
   local ok,point,why=pcall(function()
    local gun=pawn:GetGunMesh3P()
    if not valid(gun) or not same(gun:GetOwner(),pawn) then return nil,'no_mesh' end
    if gun:DoesSocketExist(MUZZLE)~=true then return nil,'no_socket' end
    local at=vec(gun:GetSocketLocation(MUZZLE))
    if len(sub(at,eye))>300 then return nil,'far' end
    return at
   end)
   if ok and point then return point,'muzzle' end
   reason=ok and why or 'error'
  end
  return eye,'eye',reason
 end
 local function count_start(from,reason)
  starts[from]=starts[from]+1
  if reason then starts[reason]=starts[reason]+1 end
  if not startsLogged and starts.muzzle+starts.eye>=32 then startsLogged=true;report_starts() end
 end
 local function now()return statics:GetTimeSeconds(world)end

 -- FIX(projectile-launch-visual) Tribes3-Modded/T3BackEndServer#740 #1174: a shot leaves the shooter as this
 -- game shows them. Only non-colliding parts below the projectile root move; the root, its collision,
 -- its flight and its hits stay where the game puts them, and nothing is sent.
 -- Depends on: the first game frame after projectile creation, the predicted own shot (the replicated own copy
 -- stays hidden), the shooter as Instigator, the third-person gun's MuzzleSocket for others' shots (else
 -- their eye), and native code leaving the moved parts' relative offsets alone.
 -- Parts are looked up at the shot's start and on its first two frames (the trail can be added a frame
 -- late), then kept for the rest of the blend.
 local function consider(row,c)
  if not valid(c) or same(c,row.root) then return end
  local address=c:GetAddress()
  local pending=row.seen[address]
  if pending==true then return end
  row.seen[address]=true
  if not same(c:GetOwner(),row.p) then return end
  local parent=c:GetAttachParent()
  local attached=same(parent,row.root)
  if not attached and (row.who~='own' or valid(parent)) then return end
  if c:GetCollisionEnabled()~=0 then return end
  local k=keep(c)
  if not k or (pending and (not held(pending) or k.name~=pending.name)) then return end
  -- #549: the own trail can be listed before attachment. Retry only that same component
  -- within the existing three lookups. Never move it before it attaches directly to the root.
  if not attached then row.seen[address]=k;return end
  local home=vec(c.RelativeLocation)
  row.parts[#row.parts+1]={k=k,home=home,last=home}
 end
 local function parts(row)
  if row.lookups>=3 then return end
  row.lookups=row.lookups+1
  local list=row.p:K2_GetComponentsByClass(primitiveClass)
  if type(list)~='table' or #list>32 then return end
  for _,item in ipairs(list) do
   local c=item.get and item:get() or item
   consider(row,c)
  end
 end
 local function owned(row,part)
  local c=held(part.k)
  if c and same(c:GetOwner(),row.p) and same(c:GetAttachParent(),row.root) and c:GetCollisionEnabled()==0 then return c end
 end
 local function place(row,offset)
  for _,part in ipairs(row.parts) do
   local c=owned(row,part)
   if c then
    local rel=vec(c.RelativeLocation)
    -- A native move of the part is its new home; the offset is added on top of it.
    if not near(rel,part.last) then part.home=rel;row.native=row.native+1 end
    c:K2_SetRelativeLocation(part.home,false,{},true)
    if offset then c:K2_SetWorldLocation(add(vec(c:K2_GetComponentLocation()),offset),false,{},true) end
    part.last=vec(c.RelativeLocation)
   end
  end
 end
 local function finish(id,reason)
  local row=blends[id]
  if not row then return end
  blends[id]=nil;count=count-1
  pcall(function()
   row.p,row.root=held(row.pk),held(row.rootk)
   if row.p and row.root then place(row,nil) end
  end)
  if row.logged then
   report(string.format('PROJECTILE_LAUNCH_VISUAL_DONE|who=%s|reason=%s|ms=%d|parts=%d|nativeMoved=%d',
    row.who,reason,math.floor((row.lastT or 0)*1000+.5),#row.parts,row.native))
  end
 end
 local function ping_seconds()
  local ok,ms=pcall(function()
   local pc=env.controller();local ps=pc.PlayerState
   local value=ps.CompressedPing
   assert(type(value)=='number' and value>=0)
   return value*4
  end)
  return ok and ms/1000 or .25
 end
 -- The shooter's own blend time grows with the gap it closes, so no speed or ping makes the ease a jump;
 -- other players' shots are held to OTHER_BLEND (below).
 -- It always ends before the first surface on the path, so the shot is on its real path where it lands.
 local function plan(row,t)
  local v=vec(row.p:GetVelocity())
  local speed=len(v)
  local movement=row.p.ProjectileMovement
  local launch=valid(movement) and movement.InitialSpeed
  if type(launch)~='number' or launch<=0 then launch=speed end
  local a,vs=row.aim,row.vs
  local along=dot(vs,a)
  local lateral=add(vs,a,-along)
  local pa=dot(v,a)
  local lat2=dot(lateral,lateral)
  local l=lat2>1 and math.max(0,math.min(1,dot(add(v,a,-pa),lateral)/lat2)) or 0
  local f=along>1 and math.max(0,math.min(1,(pa-launch)/along)) or 0
  -- The part of the shooter's velocity this shot did not take over.
  row.inherited=add({X=lateral.X*l,Y=lateral.Y*l,Z=lateral.Z*l},a,f*math.max(along,0))
  local missing=len(sub(vs,row.inherited))
  local wanted=.12+len(row.gap)/4000+missing/50000
  local capped=false
  if speed>1 then
   local from=vec(row.root:K2_GetComponentLocation())
   local reach=speed*wanted+100
   local hit={}
   local ok,blocked=pcall(function()
    -- FIX(projectile-launch-visual) #957: the ignore list has no empty slot when the shooter is already gone.
    -- Depends on: the trace taking the ignore list as an array that ends at its first empty slot.
    local ignore={row.p}
    if valid(row.pawn) then ignore[2]=row.pawn end
    return sys:LineTraceSingleForObjects(row.p,from,add(from,v,reach/speed),{0,1,2},true,ignore,0,hit,true,
     NO_COLOUR,NO_COLOUR,0)
   end)
   if ok and blocked==true then
    local time=type(hit.Time)=='number' and hit.Time>=0 and hit.Time<=1 and hit.Time or .5
    local arrive=t+time*reach/speed
    if arrive*.8<wanted then wanted=math.max(t,arrive*.8);capped=true end
   end
  end
  -- Another player's shot is a target's warning: it is shown at most OTHER_GAP from its real path at launch
  -- (plus the shooter's own motion since the shot that it did not take over), about half that at the
  -- midpoint, and exactly on its real path by OTHER_BLEND. The shooter's own shots keep the full blend.
  local othersCapped=false
  if row.who=='other' and wanted>OTHER_BLEND then wanted=OTHER_BLEND;othersCapped=true end
  row.T=wanted
  if shown<16 then
   shown=shown+1;row.logged=true
   report(string.format('PROJECTILE_LAUNCH_VISUAL|who=%s|from=%s|class=%s|missingCms=%d|gapCm=%d|blendMs=%d|hitCapped=%s|othersCapped=%s|parts=%d',
    row.who,row.from,row.class,math.floor(missing+.5),math.floor(len(row.gap)+.5),math.floor(wanted*1000+.5),tostring(capped),tostring(othersCapped),#row.parts))
  end
 end
 local function step(id,row)
  row.p,row.root,row.pawn=held(row.pk),held(row.rootk),held(row.pawnk)
  if not row.p or not row.root or not same(row.p:GetWorld(),world) or not same(row.p.RootComponent,row.root) then
   return 'gone'
  end
  if row.p.bStopped==true then return 'stopped' end
  local t=now()-row.t0
  if t<0 then return 'clock' end
  parts(row)
  if not row.T then plan(row,t) end
  -- FIX(launch-visual-no-parts) T3FrontEndClient#1188: after its last part lookup a shot with no part to move moves
  -- nothing for the rest of its blend; it ends there instead of reading the shooter and the shot every frame.
  -- Depends on: parts() looking up at most three times, so no part is added after that.
  if row.lookups>=3 and #row.parts==0 then return 'no_parts' end
  if t>=row.T then return 'blended' end
  row.lastT=t
  -- The shooter's own motion that the shot did not inherit, measured on the shooter as shown here.
  if not row.frozen then
   local pawn=row.pawn
   if valid(pawn) and same(pawn:GetWorld(),world) then
    local s=vec(pawn:K2_GetActorLocation())
    local jump=len(sub(s,row.sLast))
    local dt=math.max(t-(row.tLast or 0),1/240)
    -- Teleport guard only (respawn, map reset): an ordinary step at any speed passes.
    if jump>2000+3*len(vec(pawn:GetVelocity()))*dt then row.frozen=true
    else row.drift=add(sub(s,row.s0),row.inherited,-t);row.sLast=s end
   else row.frozen=true end
  end
  row.tLast=t
  local x=t/row.T
  local w=1-x*x*(3-2*x)
  place(row,{X=(row.gap.X+row.drift.X)*w,Y=(row.gap.Y+row.drift.Y)*w,Z=(row.gap.Z+row.drift.Z)*w})
 end
 local pump
 pump=function()
  pumping=false
  if not active then return end
  for id,row in pairs(blends) do
   local ok,why=pcall(step,id,row)
   if not ok then
    finish(id,'error')
    if skipped<8 then skipped=skipped+1;report('PROJECTILE_LAUNCH_VISUAL_SKIPPED|'..tostring(why):sub(1,200)) end
   elseif why then finish(id,why) end
  end
  if next(blends) and not pumping then pumping=true;ExecuteInGameThreadAfterFrames(1,pump) end
 end
 local function begin(p)
  if not active or count>=64 or not valid(p) or not p:IsA(projectileClass) or not same(p:GetWorld(),world) then return end
  if p.bHidden==true then return end
  local pawn=p.Instigator
  if not valid(pawn) or not pawn:IsA(characterClass) or not same(pawn:GetWorld(),world) then return end
  local pc=env.controller()
  local own=valid(pc) and same(pc.Pawn,pawn)
  -- Our own shot: only the predicted copy is shown. Others' shots: only the replicated copy exists here.
  if own~=(p:HasAuthority()==true) then return end
  local root=p.RootComponent
  if not valid(root) then return end
  scope()
  local at=vec(root:K2_GetComponentLocation())
  local vs=vec(pawn:GetVelocity())
  local gap={X=0,Y=0,Z=0}
  local aim,from='own_gun'
  if own then
   -- The predicted shot starts at our own camera and the game already draws its trail from the gun.
   aim=forward(pc:GetControlRotation())
  else
   aim=forward(pawn:GetBaseAimRotation())
   local point,reason
   point,from,reason=start_point(pawn)
   count_start(from,reason)
   gap=sub(point,at)
   -- A shot that comes into view mid-flight, far from its shooter, is left where it is.
   local limit=(len(vec(p:GetVelocity()))+len(vs))*(ping_seconds()+.25)+500
   if len(gap)>limit then return end
   -- A larger slide inside OTHER_BLEND would look worse than none, so such a shot stays native.
   if len(gap)>OTHER_GAP then
    if skipped<8 then
     skipped=skipped+1
     report(string.format('PROJECTILE_LAUNCH_VISUAL_SKIPPED|reason=gap_over_limit|gapCm=%d|limitCm=%d',
      math.floor(len(gap)+.5),OTHER_GAP))
    end
    return
   end
  end
  local s0=vec(pawn:K2_GetActorLocation())
  local class=p:GetClass():GetFullName():match('([%w_]+)$') or 'unknown'
  local pk,rootk,pawnk=keep(p),keep(root),keep(pawn)
  if not pk or not rootk or not pawnk then return end
  local row={p=p,root=root,pawn=pawn,pk=pk,rootk=rootk,pawnk=pawnk,who=own and 'own' or 'other',from=from,class=class,t0=now(),s0=s0,sLast=s0,vs=vs,aim=aim,
   gap=gap,drift={X=0,Y=0,Z=0},inherited={X=0,Y=0,Z=0},parts={},seen={},native=0,lookups=0}
  local id=p:GetAddress()
  if blends[id] then finish(id,'reused') end
  blends[id]=row;count=count+1
  parts(row)
  -- The first frame already shows another player's shot at that player.
  if not own then place(row,gap) end
  if not pumping then pumping=true;ExecuteInGameThreadAfterFrames(1,pump) end
 end
 -- A shot that fails is left native and named (up to 8 lines); only FAILS_OFF failures in a world switch the module off.
 local failed,FAILS_OFF=0,16
 local function launch(projectile)
  if not active then return end
  local ok,why=pcall(begin,projectile)
  if not ok then
   failed=failed+1
   if failed<FAILS_OFF then
    if skipped<8 then skipped=skipped+1;report('PROJECTILE_LAUNCH_VISUAL_SKIPPED|reason=begin|'..tostring(why):sub(1,200)) end
    return
   end
   active=false
   for id in pairs(blends) do finish(id,'unavailable') end
   report('PROJECTILE_LAUNCH_VISUAL_UNAVAILABLE|failures='..failed..'|'..tostring(why):sub(1,250))
  end
 end
 report('PROJECTILE_LAUNCH_VISUAL_READY|parts=non_colliding|root=unchanged|eye='..(eyesReadable and 'view' or 'height'))
 return {launch=launch,retire=function()
  active=false
  for id in pairs(blends) do finish(id,'retired') end
  if starts.muzzle+starts.eye>0 then pcall(report_starts) end
  return true
 end}
end
end)()
local projectileLaunchService,projectileLaunchWorld,projectileLaunchHooked,projectileLaunchController,projectileLaunchWorldName
local function ensure_projectile_launch_visual(gs,pc)
 projectileLaunchController=pc
 local world=gs:GetWorld()
 -- FIX(projectile-launch-visual) #957: the service is kept only for the same world, by address and full name.
 -- Depends on: the service using its world only to compare worlds and read the time, so a reloaded world at the
 -- same address with the same full name may keep it.
 local worldName=world:GetFullName()
 if valid(projectileLaunchWorld) and projectileLaunchWorld:GetAddress()==world:GetAddress()
  and projectileLaunchWorldName==worldName then return end
 if projectileLaunchService then projectileLaunchService.retire();projectileLaunchService=nil end
 projectileLaunchWorld,projectileLaunchWorldName=world,worldName
 local ok,service=pcall(projectileLaunchVisualFactory,{valid=valid,scope=scope,signature=signature,report=report,world=world,
  test_logging=testLogging,
  controller=function() return projectileLaunchController end})
 if not ok then report('PROJECTILE_LAUNCH_VISUAL_UNAVAILABLE|'..tostring(service):sub(1,250));return end
 projectileLaunchService=service
 -- FIX(projectile-launch-visual) #1007/#1008: shipped HookBeginPlay is off.
 -- Depends on: ValProjectile creation notifications and the match-owned game frame scheduler.
 -- Object construction precedes the instigator/root setup. Never inspect the actor in the notification.
 if not projectileLaunchHooked then
  local registered,why=pcall(function()
   NotifyOnNewObject("/Script/Valhalla.ValProjectile",function(projectile)
    local current=projectileLaunchService
    if current then
     ExecuteInGameThreadAfterFrames(1,function()
      if current==projectileLaunchService then current.launch(projectile) end
     end)
    end
   end)
  end)
  projectileLaunchHooked=registered
  if not registered then
   report('PROJECTILE_LAUNCH_VISUAL_UNAVAILABLE|notify|'..tostring(why):sub(1,200))
  end
 end
end

-- BEGIN_DIRECT_PLAYTEST_PRESENTATION
local shockLanceVisual
local function configure_shock_lance()
    if valid(shockLanceVisual) then return end
    local path='/Game/Topaz/Abilities/Weapons/Shocklance/AV_Topaz_Shocklance.AV_Topaz_Shocklance'
    local visual=StaticFindObject(path)
    if not valid(visual) or visual:GetFullName()~='ValDeviceAudioVisual '..path then return end

    local prefix='NiagaraSystem /Game/VFX/Weapons/ShockLance/'
    local targets={}
    local function select_action(actions,expected)
        local count=0
        actions:ForEach(function(_,param)
            local action=param:get()
            local system=action.ParticleSystem
            if valid(system) and system:GetFullName()==prefix..expected and action.SocketName:ToString()=='MuzzleSocket' then
                count=count+1
                targets[#targets+1]=action
            end
        end)
        return count==1
    end
    if not select_action(visual.RemainingAmmoActions,'Ammo/NS_ShockLance_Standard_Ammo_1P.NS_ShockLance_Standard_Ammo_1P') then return end
    if not select_action(visual.ReloadActions,'Reload/NS_ShockLance_Standard_Reload_1P.NS_ShockLance_Standard_Reload_1P') then return end

    -- These attached effects contain local-space lightning ribbons. The
    -- muzzle flash, world-space tracers and impacts use separate slots.
    for _,action in ipairs(targets) do
        action.ParticleSystem=nil
        assert(not valid(action.ParticleSystem),'shock_lance_camera_effect_readback_failed')
    end
    shockLanceVisual=visual
    report('SHOCK_LANCE_CAMERA_EFFECTS_READY|charge=false|reload=false')
end

local scoreBarClass='WidgetBlueprintGeneratedClass /Game/UI/Components/Game/WBP_Game_ScoreBar_CTF.WBP_Game_ScoreBar_CTF_C'
local scoreboards={}
local scoreBarWorld,scoreBarController,scoreBarState,scoreBarReported
local scoreBarScanDelay=0
local scoreBarErrors={}
local lastScoreBoundary
local function same_object(a,b)
    return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()
end
-- FIX(music-objects-held) T3FrontEndClient#922: the match music keeps its world, its spawned components, the game's
-- own music components it paused, and the music bus from one tick to a later one, and uses each only while it is still that
-- object: valid and with the same full name, as runtime-fixes/vehicle_audio.lua does. A collected object's slot can
-- come back as another object that valid() accepts (T3BackEndServer#1248); such an object counts as gone.
-- Depends on: full object names being unique; every kept music object going through keep_object and every use
-- through held_object.
local function object_name(o)
    local ok,n=pcall(function() return o:GetFullName() end)
    return ok and type(n)=='string' and n or nil
end
local function keep_object(o)
    local n=valid(o) and object_name(o)
    if n then return {o=o,name=n} end
end
local function held_object(k)
    if type(k)=='table' and valid(k.o) and object_name(k.o)==k.name then return k.o end
end

local function reconcile_score_bar(section,work)
    local ok,why=pcall(work)
    if not ok and not scoreBarErrors[section] then
        scoreBarErrors[section]=true
        report('CTF_SCORE_BAR_ERROR|'..section..'|'..tostring(why):sub(1,300))
    end
    return ok
end

local function prune_generator_icons(panel,world)
    if not valid(panel) then return end
    local count=panel:GetChildrenCount()
    if count<2 or count>32 then return end
    local seen,duplicates={},{}
    for index=0,count-1 do
        local icon=panel:GetChildAt(index)
        if valid(icon) and icon:GetClass():GetFullName()==
                'WidgetBlueprintGeneratedClass /Game/UI/Components/Game/WBP_Game_GeneratorIcon.WBP_Game_GeneratorIcon_C' then
            local generator=icon.CachedActor
            if valid(generator) and same_object(generator:GetWorld(),world) then
                local key=generator:GetAddress()
                if seen[key] then duplicates[#duplicates+1]=index end
                seen[key]=true
            end
        end
    end
    for index=#duplicates,1,-1 do panel:RemoveChildAt(duplicates[index]) end
end

local carriedFlagBorder=(function()
    local flagIconClass='WidgetBlueprintGeneratedClass /Game/UI/Components/Game/WBP_Game_ScoreBar_CTF_FlagIcon.WBP_Game_ScoreBar_CTF_FlagIcon_C'
    local frames={}
    local color={R=0.9,G=0.018,B=0.025,A=1}
    local edges={
        {anchors={Minimum={X=0,Y=0},Maximum={X=1,Y=0}},offsets={Left=0,Top=0,Right=0,Bottom=2}},
        {anchors={Minimum={X=0,Y=1},Maximum={X=1,Y=1}},offsets={Left=0,Top=-2,Right=0,Bottom=2}},
        {anchors={Minimum={X=0,Y=0},Maximum={X=0,Y=1}},offsets={Left=0,Top=2,Right=2,Bottom=2}},
        {anchors={Minimum={X=1,Y=0},Maximum={X=1,Y=1}},offsets={Left=-2,Top=2,Right=2,Bottom=2}},
    }

    local function enemy_carries(flag,team,world)
        if not valid(flag) or flag.r_TeamId~=team or not same_object(flag:GetWorld(),world) then return false end
        local held=flag:GetHeldBy()
        if held.bReturned~=false or not valid(held.Holder) then return false end
        local holder=held.Holder
        if not same_object(holder:GetWorld(),world) or not holder:IsAlive() then return false end
        local ps=holder.PlayerState
        if not valid(ps) or ps.r_TeamId~=3-team then return false end
        -- A replicated holder can still name the thrower after detachment.
        local root=flag.RootComponent
        local attached=valid(root) and root:GetAttachParent() or nil
        return valid(attached) and same_object(attached:GetOwner(),holder)
    end

    local function create_frame(icon,parent)
        local canvasClass=StaticFindObject('/Script/UMG.CanvasPanel')
        local borderClass=StaticFindObject('/Script/UMG.Border')
        local tree=icon.WidgetTree
        if not valid(canvasClass) or not valid(borderClass) or not valid(tree) then return end
        local frame=StaticConstructObject(canvasClass,tree)
        if not valid(frame) then return end
        frame:SetVisibility(3) -- Hit-test invisible, including its children.
        for _,edge in ipairs(edges) do
            local line=StaticConstructObject(borderClass,tree)
            if not valid(line) then return end
            line:SetBrushColor(color)
            local slot=frame:AddChildToCanvas(line)
            if not valid(slot) then return end
            slot:SetAnchors(edge.anchors)
            slot:SetOffsets(edge.offsets)
        end
        local slot=parent:AddChildToOverlay(frame)
        local ok,why=pcall(function()
            assert(valid(slot),'carried_flag_border_overlay_slot')
            slot:SetHorizontalAlignment(0) -- Fill the native icon overlay.
            slot:SetVerticalAlignment(0)
        end)
        if not ok then
            frame:RemoveFromParent()
            error(why,0)
        end
        return frame
    end

    return function(bars,team,world)
        local seen={}
        for _,bar in ipairs(bars) do
            local panel=valid(bar) and bar.FriendlyObjectives or nil
            if valid(panel) then
                for index=0,math.min(panel:GetChildrenCount(),32)-1 do
                    local icon=panel:GetChildAt(index)
                    if valid(icon) and icon:GetClass():GetFullName()==flagIconClass and valid(icon.Icon) then
                        local key=icon:GetAddress()
                        local parent=icon.Icon:GetParent()
                        local frame=frames[key]
                        if valid(frame) and not same_object(frame:GetParent(),parent) then
                            frame:RemoveFromParent()
                            frame=nil
                            frames[key]=nil
                        end
                        if valid(parent) and parent:GetClass():GetFullName()=='Class /Script/UMG.Overlay' then
                            local taken=enemy_carries(icon.CachedActor,team,world)
                            if taken and not valid(frame) then
                                frame=create_frame(icon,parent)
                                frames[key]=frame
                            end
                            if valid(frame) then
                                seen[key]=true
                                local visibility=taken and 3 or 1
                                if frame:GetVisibility()~=visibility then frame:SetVisibility(visibility) end
                            end
                        end
                    end
                end
            end
        end
        for key,frame in pairs(frames) do
            if not seen[key] then
                if valid(frame) then frame:RemoveFromParent() end
                frames[key]=nil
            end
        end
    end
end)()

local scoreTarget=(function()
    local labels={}

    local function find_panel(bar)
        local panel,kind
        local child=bar.FriendlyObjectives
        for _=1,12 do
            if not valid(child) then break end
            local class=child:GetClass():GetFullName()
            if class=='Class /Script/UMG.CanvasPanel' or class=='Class /Script/UMG.Overlay' then
                panel,kind=child,class
            end
            child=child:GetParent()
        end
        return panel,kind
    end

    local function add_label(bar,panel,kind)
        local class=StaticFindObject('/Script/UMG.TextBlock')
        if not valid(class) then return end
        local label=StaticConstructObject(class,bar)
        if not valid(label) then return end
        local ok,why=pcall(function()
            label:SetVisibility(3) -- HitTestInvisible
            label:SetColorAndOpacity({SpecifiedColor={R=1,G=1,B=1,A=1},ColorUseRule=0})
            label:SetShadowColorAndOpacity({R=0,G=0,B=0,A=0.9})
            label:SetShadowOffset({X=1,Y=1})
            if kind=='Class /Script/UMG.CanvasPanel' then
                local slot=panel:AddChildToCanvas(label)
                assert(valid(slot),'ctf_score_target_canvas_slot')
                local anchor={X=0.5,Y=1}
                slot:SetAnchors({Minimum=anchor,Maximum=anchor})
                slot:SetAlignment({X=0.5,Y=0})
                slot:SetAutoSize(true)
                slot:SetPosition({X=0,Y=3})
                slot:SetZOrder(10)
            else
                local slot=panel:AddChildToOverlay(label)
                assert(valid(slot),'ctf_score_target_overlay_slot')
                slot:SetHorizontalAlignment(2) -- Centre
                slot:SetVerticalAlignment(3) -- Bottom
                label:SetRenderTranslation({X=0,Y=16})
            end
        end)
        if not ok then
            label:RemoveFromParent()
            error(why,0)
        end
        return label
    end

    local function remove(key)
        local row=labels[key]
        if row and valid(row.label) then row.label:RemoveFromParent() end
        labels[key]=nil
    end

    return function(bars,limit)
        local text
        if limit==-1 then
            text='No score limit'
        elseif type(limit)=='number' and limit>0 and limit%1==0 then
            text=string.format('Target: %d',limit)
        end
        local seen={}
        if text then
            for _,bar in ipairs(bars) do
                if valid(bar) and bar:IsVisible() then
                    local key=bar:GetAddress()
                    local panel,kind=find_panel(bar)
                    local row=labels[key]
                    if row and (not valid(row.label) or not same_object(row.label:GetParent(),panel)) then
                        remove(key)
                        row=nil
                    end
                    if not row and valid(panel) then
                        local label=add_label(bar,panel,kind)
                        if valid(label) then
                            row={label=label}
                            labels[key]=row
                        end
                    end
                    if row then
                        seen[key]=true
                        if row.text~=text then
                            row.label:SetText(FText(text))
                            row.text=text
                        end
                    end
                end
            end
        end
        for key in pairs(labels) do
            if not seen[key] then remove(key) end
        end
    end
end)()

-- A rounds mode (TA Arena) sets the native goal to ROUNDS_GOAL_BASE plus what its HUD shows (community_maps.py
-- rounds_goal, M10), and its team scores are each team's respawns left, as in TA's own Arena HUD. The retail TDM score
-- bar would print the goal as "1,000,002 Kills to Win."; show the round, rounds won and rounds to win instead. Like TA:
-- a 10:00 clock per round from "Fight!" (in the bar's "SUDDEN DEATH" line, which Arena has no use for, over the
-- native match clock), and a team with no respawns left shows its players instead of its number: O alive, X out.
-- The bar's flag icons carry a retail "TEST" label in every TDM match.
local ROUNDS_GOAL_BASE,ROUNDS_GOAL_LIVE,ROUND_SECONDS=1000000,1000000000,600
local function read_rounds_goal(limit)
    if type(limit)~='number' or limit%1~=0 or limit<=ROUNDS_GOAL_BASE then return nil end
    local value=limit-ROUNDS_GOAL_BASE
    if value<=1000 then return value,0,0,0,false end
    local live=value>=ROUNDS_GOAL_LIVE
    if live then value=value-ROUNDS_GOAL_LIVE end
    local round,rest=value//1000000,value%1000000
    local team2,team1,rounds=rest//10000,(rest%10000)//100,rest%100
    if round<1 or round>999 or rounds<1 then return nil end
    return rounds,team1,team2,round,live
end
-- TA Arena's between-round flow and respawn announcements (TrArenaMessage, TrGameNextRoundMessage; docs/GAME_MODES.md),
-- shown as a centre-screen notice. The host's own messages are ClientMessages, which TRIBES 3 never draws. Everything
-- here comes from what the client already reads: the rounds goal (round, rounds won, live) and the team scores (each
-- team's respawns left). observe() returns the notice to show now: {title,detail} or nil, and a short-lived {line}.
local COUNTDOWN_SECONDS,ROUND_END_SECONDS,FIGHT_SECONDS,LINE_SECONDS=20,5,2,3
local function arena_round_notices()
    local seen,phase,phaseAt,last=nil,nil,nil,nil
    local line,lineUntil,said=nil,0,{}
    local result=nil -- 'won'|'lost'|'drawn' of the last round
    local function say(key,text,now)
        if said[key] then return end
        said[key]=true;line,lineUntil=text,now+LINE_SECONDS
    end
    local function score(s) return string.format('Rounds %d - %d',s.mine,s.theirs) end
    local tracker={}
    -- s: {round,live,rounds,mine,theirs (rounds won),ownLeft,enemyLeft (respawns),alive (own pawn),others (own team
    -- players still alive besides this one)}, or nil when the goal no longer carries rounds (the match ended).
    function tracker.observe(s,now)
        if s==nil then
            if not last or phase=='over' then
                if phase=='over' then return {title=result,detail=last and score(last) or nil,over=true} end
                return nil
            end
            -- The host ends the match with the winner's score at its rounds won and the loser at 0.
            local mine,theirs=last.mine,last.theirs
            if last.ownLeft~=nil and last.enemyLeft~=nil and (last.ownLeft>0)~=(last.enemyLeft>0) then
                if last.ownLeft>last.enemyLeft then mine=math.max(mine,last.rounds) else theirs=math.max(theirs,last.rounds) end
            end
            last={mine=mine,theirs=theirs,rounds=last.rounds}
            phase,result='over',(mine>theirs and 'YOUR TEAM WINS THE MATCH' or mine<theirs and 'YOUR TEAM LOSES THE MATCH' or 'MATCH OVER')
            return {title=result,detail=score(last),over=true}
        end
        if s.round<1 then seen,last=s,s;return nil end
        if not seen then
            phase=s.live and 'live' or 'joined'
            phaseAt=now
        elseif s.round~=seen.round and not s.live then
            phase,phaseAt,said=('countdown'),now,{}
        elseif s.round==seen.round and seen.live and not s.live then
            phase,phaseAt='round_over',now
            if s.mine>seen.mine then result='won' elseif s.theirs>seen.theirs then result='lost' else result='drawn' end
        elseif not seen.live and s.live then
            phase,phaseAt='fight',now
        end
        seen,last=s,s
        if (s.mine>=s.rounds or s.theirs>=s.rounds) and not s.live then
            phase,result='over',(s.mine>s.theirs and 'YOUR TEAM WINS THE MATCH' or 'YOUR TEAM LOSES THE MATCH')
        end
        local notice=nil
        local elapsed=now-(phaseAt or now)
        if phase=='over' then
            notice={title=result,detail=score(s),over=true}
        elseif phase=='round_over' then
            local left=math.max(1,math.ceil(ROUND_END_SECONDS-elapsed))
            notice={title=string.format(result=='won' and 'ROUND %d WON' or result=='lost' and 'ROUND %d LOST' or 'ROUND %d DRAWN',s.round),
                    detail=score(s)..'   ·   next round in '..left}
        elseif phase=='countdown' then
            local left=math.max(1,math.ceil(COUNTDOWN_SECONDS-elapsed))
            notice={title=string.format('ROUND %d',s.round),detail='begins in '..left..'   ·   '..score(s),urgent=left<=5}
        elseif phase=='joined' then
            notice={title=string.format('ROUND %d',s.round),detail='begins shortly   ·   '..score(s)}
        elseif phase=='fight' and elapsed<FIGHT_SECONDS then
            notice={title='FIGHT!'}
        end
        -- TA's respawn announcements, for the player's own team during a live round.
        if s.live and s.ownLeft~=nil then
            if s.ownLeft<=10 and s.ownLeft>5 then say('10','10 team respawns remain',now)
            elseif s.ownLeft<=5 and s.ownLeft>0 then say('5','5 team respawns remain',now)
            elseif s.ownLeft==0 then
                say('0','Team respawns depleted   ·   No respawns remain',now)
                if s.alive and s.others==0 then say('last','You are the last man standing',now) end
            end
        end
        if notice then return notice end
        if line and now<lineUntil then return {line=line} end
        return nil
    end
    return tracker
end

local refresh_rounds_goal=(function()
    local class='WidgetBlueprintGeneratedClass /Game/UI/Components/Game/WBP_Game_ScoreBar_TDM.WBP_Game_ScoreBar_TDM_C'
    local bar,goal,suddenDeath,icons,timers,scoreTexts,delay=nil,nil,nil,{},{},{},0
    local clockRound,liveSince,clockText,clockShown=nil,nil,nil,false
    local notices,noticeWorld,overlay,overlayCanvas=nil,nil,{},nil

    -- The bar's own widgets (probes, Dec 9), named under "<bar path>.WidgetTree_<n>.":
    -- TextBlock_134 (goal line); UI_Game_TimeRemaining.WidgetTree_<n>.TextBlock_47 (SUDDEN DEATH), .TimerText and
    -- .TimerText_UrgentFlash (native clock); ScoreFriendly/ScoreEnemy.WidgetTree_<n>.ScoreText and .ScoreText_anim
    -- (team numbers); WBP_Game_ScoreBar_TDM_FlagIcon_C_<n>.WidgetTree_<n>.Text (flag icon labels).
    local function find(pc,world)
        bar,goal,suddenDeath,icons,timers,scoreTexts=nil,nil,nil,{},{},{Friendly={},Enemy={}}
        clockShown=false
        for _,widget in ipairs(FindAllOf('WBP_Game_ScoreBar_TDM_C') or {}) do
            if valid(widget) and widget:GetClass():GetFullName()==class
                and same_object(widget:GetWorld(),world) and same_object(widget:GetOwningPlayer(),pc) then
                local path=widget:GetFullName():match('^%S+ (.+)$')
                for _,text in ipairs(path and FindAllOf('TextBlock') or {}) do
                    local name=valid(text) and text:GetFullName():match('^TextBlock (.+)$')
                    local rest=name and name:sub(1,#path+11)==path..'.WidgetTree' and name:sub(#path+12)
                    local side=rest and rest:match('^_%d+%.Score(%a+)%.WidgetTree_%d+%.ScoreText$')
                        or rest and rest:match('^_%d+%.Score(%a+)%.WidgetTree_%d+%.ScoreText_anim$')
                    if rest and rest:match('^_%d+%.TextBlock_134$') then goal=text
                    elseif rest and rest:match('^_%d+%.UI_Game_TimeRemaining%.WidgetTree_%d+%.TextBlock_47$') then
                        suddenDeath=text
                    elseif rest and rest:match('^_%d+%.UI_Game_TimeRemaining%.WidgetTree_%d+%.TimerText$')
                        or rest and rest:match('^_%d+%.UI_Game_TimeRemaining%.WidgetTree_%d+%.TimerText_UrgentFlash$') then
                        timers[#timers+1]=text
                    elseif side and scoreTexts[side] then
                        scoreTexts[side][#scoreTexts[side]+1]=text
                    elseif rest and rest:match('^_%d+%.WBP_Game_ScoreBar_TDM_FlagIcon_C_%d+%.WidgetTree_%d+%.Text$') then
                        icons[#icons+1]=text
                    end
                end
                if goal then bar=widget;return end
            end
        end
    end

    local function set_text(text,value)
        if valid(text) and text:GetText():ToString()~=value then text:SetText(FText(value)) end
    end
    local function show_clock(shown)
        for _,timer in ipairs(timers) do
            if valid(timer) and timer:GetRenderOpacity()~=(shown and 0 or 1) then timer:SetRenderOpacity(shown and 0 or 1) end
        end
        clockShown=shown
    end

    -- The round clock and Arena notices are our own TextBlocks on the visor's Content canvas, the outermost plain
    -- CanvasPanel above the bar. The bar's own timer line sits in a collapsed group under a transparent widget and
    -- never shows (HUD probe, Dec 10); a TextBlock on Content showed centred on screen.
    local LAYOUT={clock={size=28,y=0.105},line={size=30,y=0.22},title={size=48,y=0.3},detail={size=24,y=0.36}}
    local function visor_canvas()
        local canvas,node=nil,bar
        for _=1,14 do
            if not valid(node) then break end
            if node:GetClass():GetFullName()=='Class /Script/UMG.CanvasPanel' then canvas=node end
            local ok,parent=pcall(function() return node:GetParent() end)
            if not ok or not valid(parent) then break end
            node=parent
        end
        return canvas
    end
    local function overlay_text(name)
        local block=overlay[name]
        if valid(block) then return block end
        overlayCanvas=valid(overlayCanvas) and overlayCanvas or visor_canvas()
        if not valid(overlayCanvas) then return nil end
        local layout=LAYOUT[name]
        block=StaticConstructObject(StaticFindObject('/Script/UMG.TextBlock'),overlayCanvas)
        block:SetShadowColorAndOpacity({R=0,G=0,B=0,A=0.9})
        block:SetShadowOffset({X=2,Y=2})
        local font=block.Font;font.Size=layout.size;block:SetFont(font)
        block:SetJustification(1)
        local slot=overlayCanvas:AddChildToCanvas(block)
        slot:SetAnchors({Minimum={X=0.5,Y=layout.y},Maximum={X=0.5,Y=layout.y}})
        slot:SetAlignment({X=0.5,Y=0.5})
        slot:SetAutoSize(true)
        block:SetVisibility(1)
        overlay[name]=block
        return block
    end
    local function draw(name,value)
        local block=value and overlay_text(name) or overlay[name]
        if not valid(block) then return end
        if value then set_text(block,value) end
        local visibility=value and 3 or 1 -- HitTestInvisible or Collapsed
        if block:GetVisibility()~=visibility then block:SetVisibility(visibility) end
    end
    local function draw_notice(notice)
        draw('title',notice and notice.title or nil)
        draw('detail',notice and notice.detail or nil)
        draw('line',notice and notice.line or nil)
    end

    -- TA's round clock: 10:00 from each round's start, counting down from "Fight!" (the goal's live flag); it stops
    -- when the round ends. While a round is live the time left is the host's own round phase: the shared host round
    -- phases (round_phases.lua, #700) end the native gameplay phase each round's length after its "Fight!", round 1
    -- included. Round 1 goes live on the host tick its countdown starts, so the client first sees it already live and
    -- cannot time it itself (#741); a player who joins mid-round gets the real time left the same way.
    -- A host without round phases leaves the whole match's phase (60:00) there: then the clock counts from the live
    -- flag the client saw, and a round whose start was missed keeps the native clock until the next round.
    local function phase_left(gs,now)
        local info=gs.r_GameplayPhaseInfo
        if not info or info.Phase.TagName:ToString()~='GamePhase.GameplayStartPhase' then return nil end
        local left=info.PhaseTimeRemaining-now -- PhaseTimeRemaining is the phase's end time
        if left>ROUND_SECONDS+2 then return nil end
        return math.max(0,left)
    end
    local function round_clock(round,live,now,gs)
        if round~=clockRound then
            clockRound,liveSince=round,nil
            clockText=not live and '10:00' or nil
        end
        if live then
            local left=phase_left(gs,now)
            if not left and clockText then
                liveSince=liveSince or now
                left=math.max(0,ROUND_SECONDS-(now-liveSince))
            end
            if left then
                left=math.ceil(left)
                clockText=string.format('%d:%02d',left//60,left%60)
            end
        end
        return clockText
    end

    -- A team with no respawns left shows up to five of its players: O alive on a last life, X out of the round.
    local function players_left(gs,team)
        local alive,out=0,0
        gs.PlayerArray:ForEach(function(_,element)
            local ps=element:get()
            if valid(ps) and ps.r_TeamId==team then
                if valid(ps:GetPawn()) then alive=alive+1 else out=out+1 end
            end
        end)
        local marks={}
        for i=1,math.min(alive+out,5) do marks[i]=i<=alive and 'O' or 'X' end
        return #marks>0 and table.concat(marks,' ') or nil
    end
    local function team_scores(gs)
        local scores={}
        gs.r_CurrentTeamScores:ForEach(function(_,element) local row=element:get();scores[row.TeamNum]=row.Score end)
        return scores
    end

    return function(pc,gs)
        local world=pc:GetWorld()
        if not (valid(bar) and valid(goal) and same_object(bar:GetWorld(),world) and same_object(bar:GetOwningPlayer(),pc)) then
            draw_notice(nil);draw('clock',nil)
            -- FIX(tdm-bar-not-on-ctf) T3FrontEndClient#1074: a match that shows the CTF score bar has no TDM bar, so the
            -- TDM bar is not searched for (a walk of every engine object every fourth second) while this world's CTF
            -- bar is bound. Without a CTF bar (TDM, Arena, or before the HUD is built) the search runs as before.
            -- Depends on: refresh_ctf_score_bar (client-tick stage 6, before this call) keeping scoreBars to the bars
            -- of this world and controller; the retail HUD never showing both bars in one match.
            local ctfBar=scoreBars[1]
            if valid(ctfBar) and same_object(ctfBar:GetWorld(),world) then return end
            if delay>0 then delay=delay-1;return end
            delay=3
            find(pc,world)
            if not goal then return end
            overlay,overlayCanvas={},nil -- the old blocks were hidden above; draw on this bar's visor
        end
        for _,icon in ipairs(icons) do
            if valid(icon) and icon:GetText():ToString()=='TEST' then icon:SetText(FText('')) end
        end
        if not same_object(noticeWorld,world) then noticeWorld,notices=world,arena_round_notices() end
        local now=gs:GetServerWorldTimeSeconds()
        local rounds,team1,team2,round,live=read_rounds_goal(gs.r_ScoreToWin)
        local own=valid(pc.PlayerState) and pc.PlayerState.r_TeamId==2 and 2 or 1
        if not rounds then
            if clockShown then show_clock(false) end
            clockRound,liveSince,clockText=nil,nil,nil
            draw('clock',nil)
            -- After the host ends an Arena match the goal leaves the rounds range: keep the result on screen.
            local notice=notices.observe(nil,now)
            draw_notice(notice)
            if notice and notice.over then set_text(goal,'Match over  |  '..notice.detail) end
            return
        end
        local text
        if round==0 then
            text=string.format(rounds==1 and '%d Round to Win.' or '%d Rounds to Win.',rounds)
        else
            -- The player's own team first, as TA's ArenaStats friendly/enemy round score.
            local mine,other=team1,team2
            if own==2 then mine,other=team2,team1 end
            text=string.format('Round %d  |  Rounds %d-%d  |  First to %d',round,mine,other,rounds)
        end
        set_text(goal,text)
        local clock=round>0 and round_clock(round,live,now,gs) or nil
        show_clock(clock~=nil)
        draw('clock',clock)
        local scores=team_scores(gs)
        local mine,theirs=team1,team2
        if own==2 then mine,theirs=team2,team1 end
        local alive,others=valid(pc.Pawn),0
        gs.PlayerArray:ForEach(function(_,element)
            local ps=element:get()
            if valid(ps) and ps.r_TeamId==own and not same_object(ps,pc.PlayerState) and valid(ps:GetPawn()) then
                others=others+1
            end
        end)
        local notice=notices.observe({round=round,live=live,rounds=rounds,mine=mine,theirs=theirs,
            ownLeft=scores[own],enemyLeft=scores[3-own],alive=alive,others=others},now)
        draw_notice(notice)
        if notice and notice.over then
            set_text(goal,'Match over  |  '..notice.detail)
        end
        if round>0 then
            for side,team in pairs({Friendly=own,Enemy=3-own}) do
                local marks=scores[team]==0 and players_left(gs,team)
                if marks then for _,score in ipairs(scoreTexts[side] or {}) do set_text(score,marks) end end
            end
        end
    end
end)()

local matchServerLabel=nil
local refresh_match_server_label=(function()
    local labels={}
    local class='WidgetBlueprintGeneratedClass /Game/UI/Components/Game/UI_Game_Scoreboard.UI_Game_Scoreboard_C'

    local function find_canvas(board)
        local child,panel=board.ScoreText_Friendly,nil
        for _=1,12 do
            if not valid(child) then break end
            if child:GetClass():GetFullName()=='Class /Script/UMG.CanvasPanel' then panel=child end
            child=child:GetParent()
        end
        return panel
    end

    local function remove(key)
        local label=labels[key]
        if valid(label) then pcall(label.RemoveFromParent,label) end
        labels[key]=nil
    end

    local function attach(board,panel)
        local textClass=StaticFindObject('/Script/UMG.TextBlock')
        if not valid(textClass) then return end
        local label=StaticConstructObject(textClass,board)
        if not valid(label) then return end
        local ok,reason=pcall(function()
            label:SetText(FText(matchServerLabel))
            label:SetVisibility(3) -- HitTestInvisible
            label:SetShadowColorAndOpacity({R=0,G=0,B=0,A=0.9})
            label:SetShadowOffset({X=1,Y=1})
            local slot=panel:AddChildToCanvas(label)
            assert(valid(slot),'match_server_label_canvas_slot_required')
            local anchor={X=1,Y=0}
            slot:SetAnchors({Minimum=anchor,Maximum=anchor})
            slot:SetAlignment({X=1,Y=0})
            slot:SetAutoSize(true)
            slot:SetPosition({X=-22,Y=14})
        end)
        if not ok then label:RemoveFromParent();error(reason,0) end
        return label
    end

    return function(pc,world)
        if not matchServerLabel then return end
        local seen={}
        if valid(pc) and valid(world) then
            for _,board in ipairs(FindAllOf('UI_Game_Scoreboard_C') or {}) do
                if valid(board) and board:GetClass():GetFullName()==class
                    and same_object(board:GetWorld(),world) and same_object(board:GetOwningPlayer(),pc) then
                    local key=board:GetAddress()
                    local panel=find_canvas(board)
                    if valid(panel) then
                        local label=labels[key]
                        if not valid(label) or not same_object(label:GetParent(),panel) then
                            remove(key)
                            labels[key]=attach(board,panel)
                        end
                        seen[key]=true
                    end
                end
            end
        end
        for key in pairs(labels) do if not seen[key] then remove(key) end end
    end
end)()

local function refresh_ctf_score_bar(pc,ps,gs)
    local team=ps.r_TeamId
    if team~=1 and team~=2 then carriedFlagBorder({});scoreTarget({});return end
    local world=pc:GetWorld()
    if not same_object(world,gs:GetWorld()) then scoreTarget({});return end
    if not same_object(scoreBarWorld,world) or not same_object(scoreBarController,pc)
        or not same_object(scoreBarState,gs) then
        scoreBarWorld,scoreBarController,scoreBarState=world,pc,gs
        scoreBarScanDelay=0
        scoreBarReported=false
        scoreBarErrors={}
        lastScoreBoundary=nil
    end
    if scoreBarScanDelay==0 then
        scoreBars={}
        for _,widget in ipairs(FindAllOf('WBP_Game_ScoreBar_CTF_C') or {}) do
            if valid(widget) and widget:GetClass():GetFullName()==scoreBarClass
                and same_object(widget:GetWorld(),world) and same_object(widget:GetOwningPlayer(),pc) then
                scoreBars[#scoreBars+1]=widget
            end
        end
        reconcile_score_bar('scoreboard_scan',function()
            scoreboards={}
            local class='WidgetBlueprintGeneratedClass /Game/UI/Components/Game/UI_Game_Scoreboard.UI_Game_Scoreboard_C'
            for _,widget in ipairs(FindAllOf('UI_Game_Scoreboard_C') or {}) do
                if valid(widget) and widget:GetClass():GetFullName()==class
                    and same_object(widget:GetWorld(),world) and same_object(widget:GetOwningPlayer(),pc) then
                    scoreboards[#scoreboards+1]=keep_object(widget)
                end
            end
        end)
        scoreBarScanDelay=3
    end
    scoreBarScanDelay=scoreBarScanDelay-1
    reconcile_score_bar('carried_flag_border',function()
        carriedFlagBorder(scoreBars,team,world)
    end)
    reconcile_score_bar('score_target',function()
        scoreTarget(scoreBars,gs.r_ScoreToWin)
    end)
    local scores,malformed={},false
    local read=reconcile_score_bar('replication',function()
        local rows=gs.r_CurrentTeamScores
        if not rows then return end
        local count=rows:GetArrayNum()
        if count<2 or count>4 then return end
        rows:ForEach(function(_,param)
            local row=param:get()
            local id,score=row.TeamNum,row.Score
            if id~=1 and id~=2 then return end
            if scores[id]~=nil or type(score)~='number' or score<0 or score%1~=0 then malformed=true;return end
            scores[id]=score
        end)
    end)
    if not read or malformed or scores[1]==nil or scores[2]==nil then scores={} end
    local friendly,enemy=scores[team],scores[3-team]
    -- Arena keeps respawn pools in the native scores for the live HUD.
    -- Tab needs round wins, carried in the goal until native results take over.
    local boardFriendly,boardEnemy=friendly,enemy
    local rounds,one,two,round=read_rounds_goal(gs.r_ScoreToWin)
    if rounds and round>0 then
        boardFriendly,boardEnemy=team==1 and one or two,team==1 and two or one
    end
    -- FIX(scoreboard-label-readback) #986: UpdateScore can change the fill without the text.
    -- Depends on: the current local board still owning the same label after each native call.
    local function current_board(ref)
        local board=held_object(ref)
        if board and same_object(board:GetWorld(),world) and same_object(board:GetOwningPlayer(),pc) then
            return board
        end
    end
    if boardFriendly~=nil then
        local function sync_score(ref,score,field,fill)
            local board=current_board(ref)
            if not board then return end
            local label=board[field]
            if not valid(label) then return end
            local saved=keep_object(label)
            local function bound()
                return current_board(ref) and same_object(held_object(saved),board[field])
            end
            if tonumber(label:GetText():ToString())~=score and bound() then
                board:UpdateScore(score,label,board[fill])
                if bound() and tonumber(label:GetText():ToString())~=score and bound() then
                    label:SetText(FText(string.format('%d',score)))
                end
            end
        end
        -- The Tab and Results scenes use UI_Game_Scoreboard, a separate widget
        -- from the in-match HUD. Keep its native team-result data and row stats.
        for _,ref in ipairs(scoreboards) do
            reconcile_score_bar('scoreboard_friendly',function()
                sync_score(ref,boardFriendly,'ScoreText_Friendly','FriendlyScoreFill')
            end)
            reconcile_score_bar('scoreboard_enemy',function()
                sync_score(ref,boardEnemy,'ScoreText_Enemy','EnemyScoreFill')
            end)
        end
    end
    for _,widget in ipairs(scoreBars) do
        if valid(widget) then
            reconcile_score_bar('generators',function()
                prune_generator_icons(widget.FriendlyGenerators,world)
                prune_generator_icons(widget.EnemyGenerators,world)
            end)
            local updated=false
            local function sync_counter(score,fill,counter)
                if score==nil or not valid(fill) or not valid(counter) or not valid(counter.ScoreText) then return end
                if counter.CachedScore~=score or tonumber(counter.ScoreText:GetText():ToString())~=score then
                    -- Use the original fill and counter update with the absolute
                    -- replicated score for this side, independent of the delta.
                    widget:UpdateScore(score,fill,counter)
                    if tonumber(counter.ScoreText:GetText():ToString())~=score then
                        counter.ScoreText:SetText(FText(string.format('%d',score)))
                    end
                    updated=true
                end
            end
            reconcile_score_bar('friendly',function()
                sync_counter(friendly,widget.FriendlyScoreFill,widget.UI_Game_Scorebar_ScoreCount)
            end)
            reconcile_score_bar('enemy',function()
                sync_counter(enemy,widget.EnemyScoreFill,widget.UI_Game_Scorebar_ScoreCount_1)
            end)
            if updated and not scoreBarReported then
                scoreBarReported=true
                report('CTF_SCORE_BAR_REFRESHED|team='..team..'|friendly='..tostring(friendly)..'|enemy='..tostring(enemy))
            end
        end
    end
    if friendly~=nil then reconcile_score_bar('round_boundary',function()
        local info=gs.r_GameplayPhaseInfo
        if not info then return end
        local tag=info.Phase.TagName:ToString()
        local now=gs:GetServerWorldTimeSeconds()
        local remaining=info.PhaseTimeRemaining-now
        local boundary
        if tag=='GamePhase.GameplayEndedPhase' then boundary='result'
        elseif tag=='GamePhase.OvertimePhase' or tag=='GamePhase.SuddenDeath' then boundary='overtime'
        elseif tag=='GamePhase.GameplayStartPhase' and remaining<=2 then boundary='time_limit' end
        if not boundary then return end
        local shownFriendly,shownEnemy='unavailable','unavailable'
        for _,bar in ipairs(scoreBars) do
            if valid(bar) and bar:IsVisible() then
                local a,b=bar.UI_Game_Scorebar_ScoreCount,bar.UI_Game_Scorebar_ScoreCount_1
                if valid(a) and valid(b) and valid(a.ScoreText) and valid(b.ScoreText) then
                    shownFriendly=a.ScoreText:GetText():ToString()
                    shownEnemy=b.ScoreText:GetText():ToString()
                    break
                end
            end
        end
        local resultFriendly,resultEnemy='unavailable','unavailable'
        for _,ref in ipairs(scoreboards) do
            local board=current_board(ref)
            if board and board:IsVisible() and current_board(ref)
                and valid(board.ScoreText_Friendly) and valid(board.ScoreText_Enemy) then
                resultFriendly=board.ScoreText_Friendly:GetText():ToString()
                resultEnemy=board.ScoreText_Enemy:GetText():ToString()
                break
            end
        end
        local key=table.concat({boundary,tag,team,scores[1],scores[2],shownFriendly,shownEnemy,resultFriendly,resultEnemy},'|')
        if key==lastScoreBoundary then return end
        lastScoreBoundary=key
        report(('CTF_CLIENT_ROUND_SCORE|boundary=%s|phase=%s|team=%d|team1=%d|team2=%d|hudFriendly=%s|hudEnemy=%s|scoreboardFriendly=%s|scoreboardEnemy=%s|worldTime=%.3f'):format(
            boundary,tag,team,scores[1],scores[2],shownFriendly,shownEnemy,resultFriendly,resultEnemy,now))
    end) end
end
-- END_DIRECT_PLAYTEST_PRESENTATION

local generatorIconClass='WidgetBlueprintGeneratedClass /Game/UI/Components/Game/WBP_Game_GeneratorIcon.WBP_Game_GeneratorIcon_C'
local generatorsReadyPath='/Game/UI/Components/Game/WBP_Game_ScoreBar_CTF.WBP_Game_ScoreBar_CTF_C:OnGeneratorsReady'
local generatorIconRepairs={}

local function replicated_generators(gs,world)
    local generators=gs.r_Generators
    if not generators then return end
    local count=generators:GetArrayNum()
    -- Wait for every weak reference and its team before touching either panel.
    if count==0 or count>32 then return end
    local teams={{},{}}
    local keys={}
    for i=1,count do
        local weak=generators[i]
        local actor=weak and weak:Get()
        if not valid(actor) or not same_object(actor:GetWorld(),world) then return end
        local team=actor.r_TeamId
        if team~=1 and team~=2 then return end
        local key=actor:GetAddress()
        if not teams[team][key] then
            teams[team][key]=true
            keys[#keys+1]=team..':'..tostring(key)
        end
    end
    table.sort(keys)
    return teams,table.concat(keys,',')
end

local function inspect_generator_panel(panel,world,expected)
    if not valid(panel) then return end
    local count=panel:GetChildrenCount()
    -- A native rebuild can briefly append a second batch before pruning.
    if count<0 or count>64 then return end
    local seen,duplicates,stale={},{},{}
    for index=0,count-1 do
        local icon=panel:GetChildAt(index)
        if valid(icon) and icon:GetClass():GetFullName()==generatorIconClass then
            local generator=icon.CachedActor
            local key=valid(generator) and same_object(generator:GetWorld(),world) and generator:GetAddress()
            if key and expected[key] then
                if seen[key] then duplicates[#duplicates+1]=index end
                seen[key]=true
            else
                stale[#stale+1]=index
            end
        end
    end
    for key in pairs(expected) do
        if not seen[key] then return false,duplicates,stale end
    end
    return true,duplicates,stale
end

local function prune_generator_panels(widget,world,teams,team)
    local friendly,enemy=widget.FriendlyGenerators,widget.EnemyGenerators
    local haveFriendly,friendlyDuplicates,friendlyStale=inspect_generator_panel(friendly,world,teams[team])
    local haveEnemy,enemyDuplicates,enemyStale=inspect_generator_panel(enemy,world,teams[3-team])
    if haveFriendly==nil or haveEnemy==nil then return end
    local complete=haveFriendly and haveEnemy
    local function remove_known_icons(panel,duplicates,stale)
        if complete then
            for _,index in ipairs(stale) do duplicates[#duplicates+1]=index end
        end
        table.sort(duplicates,function(a,b)return a>b end)
        for _,index in ipairs(duplicates) do panel:RemoveChildAt(index) end
    end
    remove_known_icons(friendly,friendlyDuplicates,friendlyStale)
    remove_known_icons(enemy,enemyDuplicates,enemyStale)
    return complete
end

local function refresh_generator_icons(widget,gs,world,team)
    local teams,key=replicated_generators(gs,world)
    if not teams then return end
    local complete=prune_generator_panels(widget,world,teams,team)
    if complete==nil then return end
    local address=widget:GetAddress()
    if complete then
        generatorIconRepairs[address]=nil
        return
    end

    local now=gs:GetServerWorldTimeSeconds()
    key=team..':'..key
    local attempt=generatorIconRepairs[address]
    if not attempt or attempt.key~=key then
        attempt={key=key,nextAt=now+.5,tries=0}
        generatorIconRepairs[address]=attempt
    end
    if now<attempt.nextAt then return end
    attempt.tries=attempt.tries+1
    attempt.nextAt=now+(attempt.tries>=3 and 5 or 1)
    local ready=StaticFindObject(generatorsReadyPath)
    if not valid(ready) or ready:GetFullName()~='Function '..generatorsReadyPath then return end
    local initialized=widget.bGeneratorsInitialized
    if type(initialized)~='boolean' then return end

    -- Reuse the original widget builder without re-registering its game-state delegate.
    local ok,why=pcall(function()
        widget.bGeneratorsInitialized=false
        widget:OnGeneratorsReady()
    end)
    if not ok then
        widget.bGeneratorsInitialized=initialized
        if attempt.tries==1 then report('CTF_GENERATOR_HUD_REBIND_FAILED|'..tostring(why)) end
    elseif prune_generator_panels(widget,world,teams,team) then
        generatorIconRepairs[address]=nil
    end
end

-- FIX(minimap-flag-handoff) #34, #250, #524: follow both flags through carry, release and return.
-- Depends on: the HUD seeing holder, death and attachment changes even when the owner is stale.
local function flag_hud_holder(flag,info,previousAttachment)
    local holder=info.Holder
    if info.bReturned or not valid(holder) then return end
    if holder.bInitialized==true and holder:IsAlive()==false then return nil,nil,true end

    local address=holder:GetAddress()
    local root=flag.RootComponent
    local attached=valid(root) and root:GetAttachParent() or nil
    if valid(attached) and same_object(attached:GetOwner(),holder) then
        return holder,address,false,true
    end
    if valid(root) and not valid(attached) and previousAttachment==address then
        -- Attachment can clear before the replicated flag owner or holder.
        return nil,address,true
    end
    -- A new holder can replicate before its attachment or owner.
    return holder,previousAttachment==address and address or nil,false,same_object(flag:GetOwner(),holder)
end

local ctfFlagHud=(function()
    local keep=keep or function(o) return o end  -- kept-object-identity: client.lua's keep (plain where a test cuts this out)
    local directory='/Game/UI/Components/Game/'
    local scoreIconClass='WidgetBlueprintGeneratedClass '..directory..'WBP_Game_ScoreBar_CTF_FlagIcon.WBP_Game_ScoreBar_CTF_FlagIcon_C'
    local mapClass='WidgetBlueprintGeneratedClass '..directory..'UI_Game_Map.UI_Game_Map_C'
    local mapMarkerClass='WidgetBlueprintGeneratedClass '..directory..'UI_Game_Minimap_Flag.UI_Game_Minimap_Flag_C'
    local mapIconClass='WidgetBlueprintGeneratedClass '..directory..'WBP_Game_MinimapFlagIcon.WBP_Game_MinimapFlagIcon_C'
    local mapPlayerClass='WidgetBlueprintGeneratedClass '..directory..'UI_Game_Minimap_Player.UI_Game_Minimap_Player_C'
    -- #524: the minimap shows the flag at all times (DMW, Dec 14). Retail hides a carried flag's
    -- icon and badges the carrier's marker; we keep both. Retail shows nothing on your own arrow
    -- while you carry; DMW wants the flag there too. This one switch controls that case.
    local CARRIED_FLAG_ON_OWN_ARROW=true
    local worldIdentity,controllerIdentity
    local retry={}
    local mapWidgets={}
    local observedAttachments,previousFlag={},{}
    local playerSnapshots={}
    local mapStateKey,mapPawnKey,mapStateName,mapPawnName
    local overlayWidgets,overlayBindings={},{}
    local relationSet=false  -- driver-neutral-markers: HUD_TEAM_RELATION_SET is reported once per session
    -- FIX(team-answer-lines) T3BackEndServer#1138: every wrong team answer and every player the marker correction
    -- skips is logged with its values, once per distinct line, at most TEAM_LINES_MAX lines a match. DeadManWalking's
    -- matches logged no HUD_TEAM_RELATION_SET at all, so the correction either never saw a bot or never found it wrong.
    -- Depends on: report writing the client event log; APlayerState.bIsABot replicating to the client.
    local TEAM_LINES_MAX=96
    local teamLines,teamLineCount={},0
    local function team_line(text)
        if teamLines[text] or teamLineCount>=TEAM_LINES_MAX then return end
        teamLines[text]=true
        teamLineCount=teamLineCount+1
        report(text)
    end
    local function is_bot(state)
        local ok,bot=pcall(function() return state.bIsABot end)
        return ok and bot==true and 1 or 0
    end
    -- FIX(team-lines-no-turrets) T3BackEndServer#1138: a base turret is the game's own bot pawn with a PlayerState on
    -- a team, so it is in the player list; its marker is the turret's own (BP_OverlayWidget_Turret_C), never a
    -- player's. The team lines leave it out, so a line with bot=1 is always a player bot.
    -- Depends on: the retail base turret's class BP_Topaz_BaseTurret_C (/Game/Topaz/Game/AI/BotPawns).
    local function is_base_turret(pawn)
        local ok,name=pcall(function() return pawn:GetClass():GetFName():ToString() end)
        return ok and name=='BP_Topaz_BaseTurret_C'
    end
    -- FIX(team-hidden-lines) T3BackEndServer#1138: an enemy whose marker holds the right relation, in the viewer's clear
    -- sight, but whose marker or bar may not be drawn (GS01 .004: "I still don't see enemy IFF or heath bars"). Once
    -- a second per enemy, the marker's state is one line, once per distinct line: path (overhead component or screen
    -- marker), the component's visibility and hidden flag, the widget's visibility and opacity, how far, and the
    -- viewer's pawn kind (body or hull). Line of sight is the viewer's own (PlayerController.LineOfSightTo).
    -- Depends on: team_line's cap; refresh_chevron reaching every enemy marker with the roster's pc.
    local hiddenNext={}
    local function state_of(read)
        local ok,value=pcall(read)
        if not ok or value==nil then return '?' end
        if value==true then return 1 elseif value==false then return 0 end
        if type(value)=='number' then return value==math.floor(value) and value or ('%.1f'):format(value) end
        return '?'
    end
    local function hidden_line(icon,component,row,roster)
        -- FIX(team-hidden-after-cap) T3FrontEndClient#1074: once the match's team lines are full, no line can be
        -- written, so the sight trace and the marker reads that only feed a line stop too.
        -- Depends on: team_line's cap (TEAM_LINES_MAX, teamLineCount) being the only way a line is written.
        if teamLineCount>=TEAM_LINES_MAX then return end
        local pc,now=roster.pc,os.clock()
        if not valid(pc) or (hiddenNext[row.state] or 0)>now then return end
        hiddenNext[row.state]=now+1
        local ok,sight=pcall(function() return pc:LineOfSightTo(row.actor,{X=0,Y=0,Z=0},false) end)
        if not ok or sight~=true then return end
        local band='?'
        pcall(function()
            local eye,at=pc.PlayerCameraManager:GetCameraLocation(),row.actor:K2_GetActorLocation()
            local m=math.sqrt((eye.X-at.X)^2+(eye.Y-at.Y)^2+(eye.Z-at.Z)^2)/100
            band=m<25 and 'near' or m<75 and 'mid' or 'far'
        end)
        local visible=component and state_of(function() return component:IsVisible() end) or '-'
        local hidden=component and state_of(function() return component.bHiddenInGame end) or '-'
        local shown=state_of(function() return icon:GetVisibility() end)
        local okOpacity,opacity=pcall(function() return icon:GetRenderOpacity() end)
        -- FIX(team-hidden-lines) T3BackEndServer#1138: only a marker that isn't drawn is a line: its component not
        -- visible or hidden in game, its widget Collapsed (1) or Hidden (2), or its opacity about 0. A drawn marker
        -- (SelfHitTestInvisible, 4, is drawn) or one whose state can't be read says nothing (#900).
        -- Depends on: state_of() giving 1 and 0 for true and false and the widget's ESlateVisibility as a number.
        local faint=okOpacity and type(opacity)=='number' and opacity==opacity and opacity<.01
        if not (visible==0 or hidden==1 or shown==1 or shown==2 or faint) then return end
        team_line('HUD_TEAM_HIDDEN|bot='..row.bot..'|team='..row.team..'|kind='..tostring(roster.kind)
            ..'|path='..(component and 'overhead' or 'screen')
            ..'|component_visible='..visible
            ..'|hidden_in_game='..hidden
            ..'|widget_visibility='..shown
            ..'|opacity='..state_of(function() return opacity end)
            ..'|distance='..band)
    end
    local overlayClass='WidgetBlueprintGeneratedClass '..directory..'Overlays/UI_Game_Overlays.UI_Game_Overlays_C'
    local characterClass,characterConfig
    local scanDelay=0

    local function class_is(widget,expected)
        return valid(widget) and widget:GetClass():GetFullName()==expected
    end

    local function snapshot(world)
        local flags,teams,attachments,ambiguous={},{},{},{}
        for _,flag in ipairs(FindAllOf('TopPickup_Flag') or {}) do
            if valid(flag) and same_object(flag:GetWorld(),world) then
                local team=flag.r_TeamId
                if team~=1 and team~=2 then goto next_flag end
                local info=flag:GetHeldBy()
                if type(info.bReturned)~='boolean' then goto next_flag end
                local key=flag:GetAddress()
                if teams[team] and teams[team]~=key then ambiguous[team]=true end
                teams[team]=key
                local holder,attachment,released=flag_hud_holder(flag,info,observedAttachments[key])
                attachments[key]=attachment
                if released then info={bReturned=false} end
                flags[key]={flag=flag,team=team,info=info,holder=holder}
            end
            ::next_flag::
        end
        local markers={}
        for team=1,2 do
            local key=teams[team]
            if ambiguous[team] then key=previousFlag[team] end
            local row=flags[key]
            if row and row.team==team then markers[key]=row else key=nil end
            previousFlag[team]=key
        end
        observedAttachments=attachments
        -- Keep pruning stale minimap widgets while a flag actor is replaced.
        if previousFlag[1] and previousFlag[2] and not ambiguous[1] and not ambiguous[2] then
            return markers,markers
        end
        return nil,markers
    end

    local function inspect(panel,expected,flags,team)
        if not valid(panel) then return end
        local count=panel:GetChildrenCount()
        if count<0 or count>32 then return end
        local view={panel=panel,icons={},remove={},other=false}
        for index=0,count-1 do
            local child=panel:GetChildAt(index)
            if class_is(child,expected) then
                local actor=child.CachedActor
                local key=valid(actor) and actor:GetAddress() or nil
                local row=flags[key]
                if row and (not team or team==row.team) and not view.icons[key] then
                    view.icons[key]=child
                else
                    view.remove[#view.remove+1]=index
                end
            else
                view.other=true
            end
        end
        return view
    end

    local function remove_stale(view)
        for i=#view.remove,1,-1 do view.panel:RemoveChildAt(view.remove[i]) end
    end

    local function retry_binding(widget,now)
        local key=widget:GetAddress()
        local due=retry[key]
        if due and due>now then return false end
        retry[key]=now+3
        return true
    end

    local function matches(icon,row)
        local current=icon.CachedHolderInfo
        if current.bReturned~=row.info.bReturned then return false end
        if row.info.bReturned then return true end
        if valid(row.holder) then return same_object(current.Holder,row.holder) end
        return not valid(current.Holder)
    end

    -- FIX(flag-score-late-drop) T3BackEndServer#937
    -- Depends on: flag_hud_holder and the native score icon rendering localized drop text.
    -- CachedHolderInfo can settle before Text, or a late name can overwrite Text alone.
    local previousDrops,drops
    local function score_text(icon,row,now)
        local changed=not matches(icon,row)
        local name
        if valid(row.holder) then
            local player=row.holder.PlayerState
            if valid(player) then
                local value=player:GetPlayerName()
                name=type(value)=='string' and value or value:ToString()
            else
                name=''
            end
        elseif row.info.bReturned then
            name=''
        end
        local label=icon.Text
        local wrongText=false
        local key,drop
        if valid(label) then
            local currentText=label:GetText():ToString()
            if name~=nil then
                wrongText=currentText~=name
            else
                key=icon:GetAddress()
                drop=previousDrops and previousDrops[key]
                if drop and drop.flag~=row.flag:GetAddress() then drop=nil end
                -- Learn this icon's native text once per drop. Limit repeat repairs
                -- if a competing callback keeps writing a different nonempty label.
                wrongText=not drop or currentText=='' or
                    (currentText~=drop.text and (now<drop.at or now-drop.at>=1))
            end
        end
        if changed or wrongText then
            icon:OnFlagHeldChanged(row.flag,row.info,row.info)
            if key and valid(label) then
                drop={flag=row.flag:GetAddress(),text=label:GetText():ToString(),at=now}
            elseif name=='' and valid(label) and label:GetText():ToString()~='' then
                label:SetText(FText(''))
            end
        end
        if drop then
            drops=drops or {}
            drops[key]=drop
        end
    end

    local runtime={}
    function runtime.prepare(pc,world)
        if not same_object(controllerIdentity,pc) or not same_object(worldIdentity,world) then
            drops=nil
            controllerIdentity,worldIdentity=pc,world
            previousFlag,playerSnapshots,overlayWidgets,overlayBindings={},{},{},{}
            teamLines,teamLineCount={},0
            mapStateKey,mapPawnKey,mapStateName,mapPawnName=nil,nil,nil,nil
            hiddenNext={}
            characterClass,characterConfig=nil,nil
            retry,mapWidgets,observedAttachments,previousFlag,scanDelay={},{},{},{},0
        end
        previousDrops,drops=drops,nil
        runtime.scan(pc,world)
        return snapshot(world)
    end

    function runtime.score(widget,flags,team,now)
        local friendly=inspect(widget.FriendlyObjectives,scoreIconClass,flags,team)
        local enemy=inspect(widget.EnemyObjectives,scoreIconClass,flags,3-team)
        if not friendly or not enemy then return end
        remove_stale(friendly);remove_stale(enemy)
        local missing=false
        for key,row in pairs(flags) do
            local view=row.team==team and friendly or enemy
            local icon=view.icons[key]
            if icon then
                score_text(icon,row,now)
            else
                missing=true
            end
        end
        if not missing or not retry_binding(widget,now) then return end
        -- BindFlags always appends a fresh set. Remove only the verified flag
        -- icons before rebinding, leaving unrelated objective widgets alone.
        for _,view in ipairs({friendly,enemy}) do
            for _,icon in pairs(view.icons) do
                icon:RemoveFromParent()
            end
        end
        widget:BindFlags()
        -- Late names and the settled attachment state are read on the next tick.
    end

    -- The native map caches player widgets by PlayerState. Rebuild from its
    -- own team data after a settled change, including a replacement pawn.
    local function player_snapshot(gs,world,viewer)
        local members={}
        local count,settled=0,true
        local players=gs.PlayerArray
        players:ForEach(function(_,param)
            local state=param:get()
            if not valid(state) or not same_object(state:GetWorld(),world) then return end
            local team=state.r_TeamId
            if team~=1 and team~=2 then return end
            local pawn=state.PawnPrivate
            if not valid(pawn) then return end
            local pawnTeam,kind=pawn_team(pawn)
            if not same_object(pawn.PlayerState,state) or not same_object(pawn:GetWorld(),world)
                or pawnTeam~=team then
                settled=false
                if is_base_turret(pawn) then return end
                team_line('HUD_TEAM_SKIP|reason='..(pawnTeam~=team and 'pawn_team' or 'pawn_state')..'|bot='..is_bot(state)
                          ..'|team='..team..'|pawn_team='..tostring(pawnTeam)..'|kind='..tostring(kind)
                          ..'|viewer='..tostring(viewer))
                return
            end
            local key=state:GetAddress()
            members[key]={state=key,team=team,pawn=pawn:GetAddress(),actor=pawn,bot=is_bot(state),
                          turret=is_base_turret(pawn)}
            count=count+1
        end)
        return {members=members,count=count,viewer=viewer,settled=settled}
    end

    -- Only the map found at the last scan can receive a delayed player refresh.
    -- A native reset can also destroy or transfer the widget before the next call.
    local function bound_map(key,binding,pc,world)
        local widget=held_object(binding.widget)
        if not widget or widget:GetAddress()~=key or not class_is(widget,mapClass)
            or not same_object(widget:GetWorld(),world) or not same_object(widget:GetOwningPlayer(),pc) then
            binding.roster=nil
            return
        end
        return widget
    end

    local function current_map(key,binding,pc,world)
        local widget=bound_map(key,binding,pc,world)
        if not widget then return end
        local visibility=widget:GetVisibility()
        -- The visibility read itself can transfer the map to another player.
        local current=bound_map(key,binding,pc,world)
        if visibility~=1 and visibility~=2 then return current end
    end

    local function refresh_players(key,binding,roster,world)
        local widget=current_map(key,binding,roster.pc,world)
        if not widget then return end
        local old=binding.roster
        if old and old.viewer==roster.viewer and old.count==roster.count then
            local changed=false
            for id,row in pairs(roster.members) do
                local before=old.members[id]
                if not before or before.team~=row.team or before.pawn~=row.pawn then
                    changed=true
                    break
                end
            end
            if not changed then return end
        end
        -- If either call fails, even a rollback to the old roster needs a rebuild.
        binding.roster=nil
        widget:ResetPlayers()
        if not current_map(key,binding,roster.pc,world) then return end
        widget:FlagAllTeamsNeedUpdate()
        if current_map(key,binding,roster.pc,world) then binding.roster=roster end
    end

    local function owned_widgets(name,class,pc,world)
        local widgets={}
        for _,widget in ipairs(FindAllOf(name) or {}) do
            if class_is(widget,class) and same_object(widget:GetWorld(),world)
                and same_object(widget:GetOwningPlayer(),pc) then widgets[#widgets+1]=widget end
        end
        return widgets
    end

    function runtime.scan(pc,world)
        if scanDelay==0 then
            mapWidgets=owned_widgets('UI_Game_Map_C',mapClass,pc,world)
            overlayWidgets=owned_widgets('UI_Game_Overlays_C',overlayClass,pc,world)
            local retained={}
            for _,widget in ipairs(mapWidgets) do
                local held=keep_object(widget)
                if held then
                    local key=widget:GetAddress()
                    local old=playerSnapshots[key]
                    local binding={widget=held}
                    if old and old.widget.name==held.name and same_object(held_object(old.widget),widget) then
                        binding.roster=old.roster
                    end
                    retained[key]=binding
                end
            end
            playerSnapshots=retained
            scanDelay=3
        end
        scanDelay=scanDelay-1
    end

    -- FIX(ctf-chevrons-reconcile) #141: overhead chevrons are rebound when the viewer, a player's settled
    -- team, pawn or state changes (lost in the Nov 25 rollback, archived dd2becf and 7950208).
    -- Depends on: the replicated PlayerState team and PawnPrivate; the native overlay widget keeping
    -- CachedTeamRelation; reconcile_score_bar running each tick.
    local function refresh_chevron(icon,row,roster,bindings,config,component)
        local viewer=roster.viewer
        local key=icon:GetAddress()
        if bindings[key] then return end
        local old=overlayBindings[key]
        -- ETeamRelation: Neutral=0, Friendly=1, Enemy=2. Leave visibility,
        -- neutral indicators and the actual palette to the native widget.
        -- FIX(driver-neutral-markers) T3BackEndServer#1138: a player with a team (every roster row is on 1 or 2, and so
        -- is the viewer) is never shown Neutral. While the viewer rides, the game's widget judges the team-less hull
        -- and answers Neutral for everyone; a Neutral marker counts as wrong like a wrong Friendly or Enemy. Rebinding
        -- asks the game again; when its answer is still not the expected one, the expected relation is set on the
        -- widget. Truly neutral things (an uncaptured outpost) are never roster rows, so they stay neutral.
        -- Depends on: player_snapshot listing only team 1 and 2 players; runtime.players running only for a viewer
        -- on 1 or 2 whose pawn_team (pawn-team-shared) answers the rider's team.
        local relation=icon.CachedTeamRelation
        local expected=row.team==viewer and 1 or 2
        local known=relation==0 or relation==1 or relation==2
        local wrong=known and relation~=expected
        if not old or old.viewer~=viewer or old.team~=row.team or old.pawn~=row.pawn
            or old.state~=row.state or (wrong and not old.wrong) then
            icon:SetOwningConfig(row.actor,config)
        end
        local answer=icon.CachedTeamRelation
        local stuck=wrong and answer==relation
        -- team-answer-lines: each wrong answer, with what the widget had, what a rebind gave and what is set.
        if (wrong and old) or answer~=expected then
            team_line('HUD_TEAM_WRONG|bot='..row.bot..'|team='..row.team..'|viewer='..tostring(viewer)..'|kind='
                      ..tostring(roster.kind)..'|had='..tostring(relation)..'|rebound='..tostring(answer)..'|expected='..expected)
        end
        if (answer==0 or answer==1 or answer==2) and answer~=expected then
            icon.CachedTeamRelation=expected
            if not relationSet then
                relationSet=true
                report('HUD_TEAM_RELATION_SET|from='..tostring(answer)..'|to='..expected)
            end
        end
        bindings[key]={viewer=viewer,team=row.team,pawn=row.pawn,state=row.state,wrong=stuck}
        -- team-hidden-lines: an enemy player's marker, now holding Enemy, is checked for being drawn.
        if expected==2 and not row.turret then hidden_line(icon,component,row,roster) end
    end

    local function refresh_overlays(roster,pc)
        characterClass=characterClass or StaticFindObject('/Script/Topaz.TopOverlayWidget_Character')
        if not valid(characterClass) then characterClass=nil;return end
        local bindings,skipped,reached={},{},{}
        local selfKey=pc.PlayerState:GetAddress()
        for key,row in pairs(roster.members) do
            if key~=selfKey then
                local component=row.actor.TopOverlayComponent
                local skip
                if valid(component) and same_object(component:GetOwner(),row.actor) then
                    local icon,config=component.OverlayWidget,component.OverlayConfig
                    if valid(config) and valid(icon) and icon:IsA(characterClass) then
                        refresh_chevron(icon,row,roster,bindings,config,component)
                    elseif not valid(icon) then skip='no_widget'
                    elseif not valid(config) then skip='no_config'
                    else
                        local ok,name=pcall(function() return icon:GetClass():GetFName():ToString() end)
                        skip='widget_class_'..(ok and tostring(name) or '?')
                    end
                else
                    skip=valid(component) and 'component_owner' or 'no_component'
                end
                -- team-lines-no-turrets: a base turret's own marker is no player's.
                if not row.turret then skipped[key]=skip end
            end
        end
        -- Some HUD layouts reattach a screen-space widget by PlayerState.
        -- Use the same character config as UI_Game_Overlays.ReattachPlayerWidget.
        for _,widget in ipairs(overlayWidgets) do
            if valid(widget) and valid(widget.Players) then
                local panel=widget.Players
                for i=0,panel:GetChildrenCount()-1 do
                    local icon=panel:GetChildAt(i)
                    if valid(icon) and icon:IsA(characterClass) then
                        local state=icon:GetOwningPlayerState()
                        local key=valid(state) and state:GetAddress() or nil
                        local row=roster.members[key]
                        if row and key~=selfKey then reached[key]=true end
                        if row and key~=selfKey and not bindings[icon:GetAddress()] then
                            if characterConfig and not valid(characterConfig) then characterConfig=nil end
                            characterConfig=characterConfig or keep(StaticFindObject('/Game/Topaz/Common/Overlays/Config/OverlayConfig_Character.OverlayConfig_Character'))
                            if valid(characterConfig) then refresh_chevron(icon,row,roster,bindings,characterConfig)
                            else characterConfig=nil end
                        end
                    end
                end
            end
        end
        -- team-answer-lines: a player neither marker path reached, with why the overhead one skipped it.
        for key,skip in pairs(skipped) do
            local row=roster.members[key]
            if not reached[key] then
                team_line('HUD_TEAM_SKIP|reason='..skip..'|bot='..row.bot..'|team='..row.team..'|viewer='
                          ..tostring(roster.viewer)..'|kind='..tostring(roster.kind))
            end
        end
        overlayBindings=bindings
    end

    function runtime.players(pc,world,gs,viewer)
        if #mapWidgets==0 and #overlayWidgets==0 then return end
        local state,pawn=pc.PlayerState,pc.Pawn
        if not valid(state) or not valid(pawn) then return end
        local pawnTeam,kind=pawn_team(pawn)
        local gate=not same_object(pawn,state.PawnPrivate) and 'pawn_private'
            or not same_object(pawn.PlayerState,state) and 'pawn_state' or pawnTeam~=viewer and 'pawn_team'
        if gate then
            team_line('HUD_TEAM_GATE|reason='..gate..'|viewer='..tostring(viewer)..'|pawn_team='..tostring(pawnTeam)
                      ..'|kind='..tostring(kind))
            return
        end
        -- FIX(minimap-local-possession) #820: a ride can start and end on the same body
        -- while another team row is unsettled. Forget the old bindings on each confirmed
        -- change, even for a hidden map. Only the settled, visible path rebuilds them.
        -- Depends on: the viewer checks above and refresh_players caching only after both native calls.
        -- A replacement can reuse an address. Compare the last known full names too,
        -- without mistaking new Lua wrappers or a failed read for a possession change.
        local stateKey,pawnKey=state:GetAddress(),pawn:GetAddress()
        local stateName,pawnName=object_name(state),object_name(pawn)
        if mapStateKey~=stateKey or mapPawnKey~=pawnKey
            or (mapStateName and stateName and mapStateName~=stateName)
            or (mapPawnName and pawnName and mapPawnName~=pawnName) then
            mapStateKey,mapPawnKey=stateKey,pawnKey
            mapStateName,mapPawnName=nil,nil
            for _,binding in pairs(playerSnapshots) do binding.roster=nil end
        end
        mapStateName,mapPawnName=stateName or mapStateName,pawnName or mapPawnName
        local roster=player_snapshot(gs,world,viewer)
        roster.kind,roster.pc=kind,pc
        if roster.settled then
            for key,binding in pairs(playerSnapshots) do
                reconcile_score_bar('minimap_players',function() refresh_players(key,binding,roster,world) end)
            end
        end
        reconcile_score_bar('player_chevrons',function() refresh_overlays(roster,pc) end)
    end

    local function refresh_carrier_badges(widget,carriers)
        local players=widget.Players
        if not valid(players) then return end
        for index=0,players:GetChildrenCount()-1 do
            local marker=players:GetChildAt(index)
            if class_is(marker,mapPlayerClass) then
                local player,badge=marker.CachedPlayerState,marker.FlagHolder
                if valid(player) and valid(badge) then
                    local held=same_object(carriers[player:GetAddress()],player)
                    local opacity=held and 1 or 0
                    -- Seed the retail badge even when the player widget was built after the pickup event.
                    if badge:GetRenderOpacity()~=opacity then marker:OnFlagStatusChanged(held) end
                end
            end
        end
    end

    function runtime.minimap(pc,world,flags,now,complete)
        local carriers={}
        if complete then
            for _,row in pairs(flags) do
                local player=valid(row.holder) and row.holder.PlayerState or nil
                if valid(player) then carriers[player:GetAddress()]=player end
            end
        end
        for _,widget in ipairs(mapWidgets) do
            if valid(widget) and widget:GetVisibility()~=1 and widget:GetVisibility()~=2
                and type(widget.MapScale)=='number' and widget.MapScale>0 then
                local view=inspect(widget.Flags,mapMarkerClass,flags)
                if view then
                    remove_stale(view)
                    local missing=false
                    for key in pairs(flags) do
                        if not view.icons[key] then missing=true;break end
                    end
                    -- The native minimap binder clears its canvas before
                    -- building it. Never clear a layer with unrelated children.
                    if missing and not view.other and retry_binding(widget,now) then
                        widget:BindFlags()
                        view=inspect(widget.Flags,mapMarkerClass,flags)
                        if not view then goto next_widget end
                        remove_stale(view)
                    end
                    for key,marker in pairs(view.icons) do
                        local row=flags[key]
                        local icon=marker.WBP_Game_MinimapFlagIcon
                        if class_is(icon,mapIconClass) and same_object(icon.CachedActor,row.flag) then
                            local loose=not valid(row.holder)
                            local show=loose or CARRIED_FLAG_ON_OWN_ARROW or not same_object(row.holder,pc.Pawn)
                            if not matches(icon,row) or (show and (not icon.ShouldUpdateLocation or not icon:IsVisible()))
                                or (not show and (icon.ShouldUpdateLocation or icon:IsVisible())) then
                                icon:OnFlagHeldChanged(row.flag,row.info,row.info)
                            end
                            if show and not loose then
                                -- The native update hides a carried flag. Keep it shown and let
                                -- UpdateFlags move it with the attached flag (d10ab58, Nov 29).
                                if not icon.ShouldUpdateLocation then icon.ShouldUpdateLocation=true end
                                if not icon:IsVisible() then icon:SetVisibility(4) end
                            end
                        end
                    end
                    widget:UpdateFlags()
                end
                -- Keep the native player's visibility, team filtering and map position.
                if complete then refresh_carrier_badges(widget,carriers) end
            end
            ::next_widget::
        end
    end

    return runtime
end)()

-- #416: flag icon size and home-stand lift, built on the retail widgets as a native probe
-- recorded them (Dec 13, Katabatic):
-- * The game places an icon by writing the slot position of the widget's inner "Container"
--   panel during ValRHUIGameOverlay:UpdatePosition_Vector. It never moves the widget's own
--   slot, and it never calls the actor overload UpdatePosition.
-- * Home stand widgets (UI_Game_Overlay_FlagBase_C) find their flag through CachedFlag and
--   centre the icon on a target just above the stand. Moving flag widgets
--   (UI_Game_Overlay_FlagObjective_C) use CachedActor and already draw the icon above it.
-- The saved marker size scales Container about its own alignment point, which is the point
-- the game places, so the icon changes size without moving. A home stand icon is raised so its
-- bottom edge sits just above the top of the flag mesh. Each lift is worked out from the game's
-- latest position, never added to an earlier lift, and both run right after every native write
-- before the frame is drawn.
-- FIX(flag-marker-hook-garbage) T3FrontEndClient#1059: the placement (since #1072 only where the game ignores the
-- stand offset, flag-stand-lift-on-state) runs after every native placement, two to three times a frame, so it
-- makes no garbage it can avoid: a read is a pcall without a new closure, a widget's kind comes from its class object
-- (kept, so a reused slot is read again) instead of the class name, the owning player is read once, and screen points
-- and lifts are plain numbers. A table is built only for an engine call.
-- Depends on: keep and valid (kept-object-identity); flag-marker-hook-per-match; the #416, #491 and #522 rules below.
local function flag_marker_placement(env)
    local valid,report=env.valid,env.report
    local remember=env.keep or function(o) return o end
    local margin=8 -- UI units between the flag top and the icon's bottom edge
    local prefix='WidgetBlueprintGeneratedClass /Game/UI/Components/Game/Overlays/'
    local classes={
        [prefix..'UI_Game_Overlay_FlagObjective.UI_Game_Overlay_FlagObjective_C']='flag',
        [prefix..'UI_Game_Overlay_FlagBase.UI_Game_Overlay_FlagBase_C']='stand',
    }
    env.signature('/Script/Engine.KismetSystemLibrary:GetComponentBounds',{{'Component','ObjectProperty',0},
        {'Origin','StructProperty',8},{'BoxExtent','StructProperty',32},{'SphereRadius','FloatProperty',56}})
    local layout=StaticFindObject('/Script/UMG.Default__WidgetLayoutLibrary')
    local system=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
    assert(valid(layout) and valid(system),'flag_marker_placement_libraries_required')
    local missing={}

    local function index(object,key) return object[key] end
    local function read(object,key)
        local ok,value=pcall(index,object,key)
        if ok then return value end
    end
    local kinds={} -- class address -> {class=the kept class, kind='flag', 'stand' or false}
    local function kind_of(widget)
        local class=widget:GetClass()
        local address=class:GetAddress()
        local known=kinds[address]
        if known and valid(known.class) then return known.kind end
        local kind=classes[class:GetFullName()] or false
        kinds[address]={class=remember(class),kind=kind}
        return kind
    end
    local function unavailable(class,name)
        if missing[class..name] then return end
        missing[class..name]=true
        report('FLAG_MARKER_UNAVAILABLE|class='..class..'|missing='..name)
    end

    -- The size can change during a match (#491), so 100% also restores the native scale.
    -- FIX(flag-marker-size-once) T3FrontEndClient#1074: the size is set once per widget and size, not checked on
    -- every placement. The game never writes Container's render scale (it places the icon through the slot), so a
    -- size once set stays. A new widget, a reused one in a freed slot, or a new size sets it again.
    -- Depends on: keep and valid (kept-object-identity) telling a new widget from the one sized; retail writing only
    -- Container's slot (#416 probe), never its render scale.
    -- FIX(flag-stand-kept-lift) #1076: the placement hook gets a fresh wrapper on each Container read.
    -- Depends on: keep and valid retiring reused widget and panel addresses (kept-object-identity).
    local sized={} -- widget address -> kept widget and size, plus the hook's stand panel and lift
    local function apply_size(widget,container,slot,markerScale)
        markerScale=markerScale or 1
        local address=widget:GetAddress()
        local done=sized[address]
        local same=done and valid(done.widget)
        if same and done.container then
            local panel=done.container
            same=valid(panel) and (panel==container or panel:GetAddress()==container:GetAddress())
        end
        if same and done.scale==markerScale then return done end
        if done or markerScale~=1 then
            local pivot=slot:GetAlignment()
            container:SetRenderTransformPivot({X=pivot.X,Y=pivot.Y})
            container:SetRenderScale({X=markerScale,Y=markerScale})
        end
        if not same then
            done={widget=remember(widget)}
            sized[address]=done
        end
        done.scale=markerScale
        return done
    end
    local function retire_sizes()
        for address,row in pairs(sized) do
            if not valid(row.widget) or (row.container and not valid(row.container)) then sized[address]=nil end
        end
    end

    local top={X=0,Y=0,Z=0} -- the flag top, rewritten by each flag_top call and only read in that placement
    local function flag_top(flag)
        local mesh=read(flag,'Mesh')
        if not valid(mesh) then unavailable('BP_TopazPickup_Flag','Mesh');return end
        local origin,extent={},{}
        system:GetComponentBounds(mesh,origin,extent,{})
        origin,extent=origin.Origin or origin,extent.BoxExtent or extent
        if type(origin.Z)~='number' or type(extent.Z)~='number' or extent.Z<=0 then return end
        top.X,top.Y,top.Z=origin.X,origin.Y,origin.Z+extent.Z
        return top
    end
    -- A world point in UI units (x, y); nil behind the camera. With width and height, nil off screen too.
    local function on_screen(pc,point,dpi,width,height)
        local out={}
        if not pc:ProjectWorldLocationToScreen(point,out,true) then return end
        local screen=out.ScreenLocation or out
        if type(screen.X)~='number' or type(screen.Y)~='number' then return end
        local x,y=screen.X/dpi,screen.Y/dpi
        if not width or (x>=0 and x<=width and y>=0 and y<=height) then return x,y end
    end
    -- The stand's flag, while it sits on this stand.
    -- #522: home is the flag's own state (returned, not held). Distance alone lifted the icon
    -- over a flag carried or dropped within 4 m of its stand; it stays only as a guard
    -- against a flag that is not this stand's. nil and a reason when the state is unreadable.
    local function home_flag(widget,target)
        local flag=read(widget,'CachedFlag')
        if not valid(flag) then unavailable('UI_Game_Overlay_FlagBase_C','CachedFlag');return end
        local info=flag:GetHeldBy()
        local returned=info and read(info,'bReturned')
        if type(returned)~='boolean' then return nil,'held_state' end
        if not returned then return end
        local at=flag:K2_GetActorLocation()
        if (at.X-target.X)^2+(at.Y-target.Y)^2>400^2 then return end
        return flag
    end
    -- The stand icon's unscaled bottom edge below the point the game places, and its half height.
    -- The icon is centred on that point, and retail draws the distance text below it
    -- (DistanceText at +24). The lowest of the two is the bottom edge. nil when unreadable.
    local function icon_bottom(widget,container)
        local size=container:GetDesiredSize()
        if type(size.Y)~='number' or size.Y<=0 then return end
        local bottom=size.Y/2
        local text=read(widget,'DistanceText')
        local textSlot=valid(text) and read(text,'Slot')
        if valid(textSlot) then
            local shown=text:GetVisibility()
            if shown~=1 and shown~=2 then
                local at,textSize=textSlot:GetPosition(),text:GetDesiredSize()
                if type(at.Y)=='number' and type(textSize.Y)=='number' then
                    bottom=math.max(bottom,at.Y+textSize.Y)
                end
            end
        end
        return bottom,size.Y/2
    end
    -- How far, in UI units, the stand icon must move so its bottom edge clears the flag.
    -- Returns the lift's parts, or nil and a reason. 'away' (flag off its stand) and
    -- 'off_screen' (native edge clamp) mean no lift; any other reason is a failed read.
    local function stand_lift(widget,container,target,pc,previous)
        local flag,why=home_flag(widget,target)
        if not flag then return nil,why or 'away' end
        local top=flag_top(flag)
        if not top then return nil,'flag_bounds' end
        local viewport=layout:GetViewportSize(pc)
        local dpi=layout:GetViewportScale(pc)
        if type(dpi)~='number' or dpi<=0 or viewport.X<=0 or viewport.Y<=0 then return nil,'viewport' end
        local width,height=viewport.X/dpi,viewport.Y/dpi
        local fromX,fromY=on_screen(pc,target,dpi,width,height)
        if not fromX then return nil,'off_screen' end
        -- The flag top only has to be in front of the camera. Close to the stand (as at a
        -- spawn by your own flag) it is often above the top edge while the stand target is on
        -- screen; requiring it on screen dropped the lift there (#491).
        local toX,toY=on_screen(pc,top,dpi)
        if not toX then return nil,'flag_top_behind' end
        local bottom,half=icon_bottom(widget,container)
        if not bottom then
            if not previous then return nil,'icon_size' end
            -- A fading icon can lose its size while the camera still moves. Keep the new projection.
            bottom,half,why=previous.bottom,previous.half,'icon_size'
        end
        -- The lift in parts that do not depend on the size: the gap from the stand target up
        -- to the flag top, and the icon's unscaled bottom edge. lift = gap + bottom * size.
        return {X=toX-fromX,gap=fromY-toY+margin,bottom=bottom,top=fromY,half=half},why
    end
    local function lift_for(parts,markerScale)
        local scale=markerScale or 1
        local lift=parts.gap+parts.bottom*scale
        if lift<=0 then return 0,0 end
        -- Keep the icon's top edge on screen when the flag reaches above it.
        lift=math.min(lift,math.max(0,parts.top-parts.half*scale))
        return parts.X,-lift
    end

    -- The placement hook's handler: used only when the game does not apply a stand's VectorOffset (check_stand).
    local function place(widget,target,markerScale)
        if not valid(widget) then return end
        local kind=kind_of(widget)
        if not kind then return end
        local pc=widget:GetOwningPlayer()
        if not valid(pc) or not pc:IsLocalPlayerController() then return end
        local container=read(widget,'Container')
        local slot=valid(container) and read(container,'Slot')
        if not valid(slot) then unavailable(kind=='flag' and 'UI_Game_Overlay_FlagObjective_C' or 'UI_Game_Overlay_FlagBase_C','Container');return end
        local row=apply_size(widget,container,slot,markerScale)
        if kind~='stand' or type(target)~='table' or type(target.X)~='number' then return end
        local transform=read(container,'RenderTransform')
        -- Lift with Container's render translation, as the size uses its render scale.
        -- The game owns Container's slot position and can rewrite it after this update,
        -- which undid the earlier slot lift at range (#416); retail never sets this
        -- translation. It is absolute, so it cannot build up.
        -- A failed read keeps the last lift rather than dropping the icon onto the flag
        -- (#491); each such reason is reported once.
        if not row.container then row.container=remember(container) end
        local parts,why=stand_lift(widget,container,target,pc,row.parts)
        local current=transform and read(transform,'Translation')
        local x,y
        if why=='away' or why=='off_screen' then
            row.parts=nil
            x,y=0,0
        else
            if why and not missing['lift'..why] then
                missing['lift'..why]=true
                report('FLAG_STAND_LIFT_KEPT|reason='..why)
            end
            if parts and row.container then row.parts=parts end
            parts=parts or row.parts
            if not parts then return end
            x,y=lift_for(parts,markerScale)
        end
        if current and type(current.X)=='number' and current.X==x and current.Y==y then return end
        container:SetRenderTranslation({X=x,Y=y})
        return true
    end

    -- FIX(flag-stand-lift-on-state) T3FrontEndClient#1072: the home-stand lift is set when something changes, never
    -- per placement: the stand's flag taken, dropped, returned or captured (its replication, in the frame it arrives),
    -- a stand icon appearing, a new size, the game holding a lifted icon at the screen edge or letting it go (read each
    -- frame while an icon is lifted), and a once-a-second pass as backstop. The game places the stand icon at its stand plus the
    -- widget's VectorOffset. With that offset moved to the flag top (world units, measured once per stand widget the
    -- first time its flag is home on it), the game's own projection keeps the placed point on the flag top at every
    -- range and view, and one render translation, the icon's bottom edge plus the margin at this size, lifts it clear.
    -- A flag away puts the widget's own offset back and no translation: the stand icon at the ground (#522). At the
    -- screen edge there is no translation, so the native clamp keeps the icon on screen (#491).
    -- Depends on: the game adding VectorOffset to the stand's location when it places the icon, checked once a match
    -- (check_stand; the placement hook takes over when it isn't); #522 (home by held state, a failed read keeps what is
    -- set); #491 (a new size applies in the match); retail never writing Container's render translation (#416);
    -- flag-release-handoff's Actor:OnRep_AttachmentReplication and OnRep_ReplicatedMovement hooks passing each flag
    -- actor's address to flagStandEvents; bIsOffScreen as the game's own edge state (read by #534's wake too).
    local standLifts={} -- stand widget address -> {widget, original offset, home offset, applied, y, scale, edge}
    local function vector_of(value)
        if value==nil then return end
        local ok,x,y,z=pcall(function() return value.X,value.Y,value.Z end)
        if ok and type(x)=='number' and type(y)=='number' and type(z)=='number' then return {X=x,Y=y,Z=z} end
    end
    local function stand_entry(widget)
        local address=widget:GetAddress()
        local entry=standLifts[address]
        if entry and valid(entry.widget) then return entry end
        local original=vector_of(read(widget,'VectorOffset'))
        if not original then unavailable('UI_Game_Overlay_FlagBase_C','VectorOffset');return end
        entry={widget=remember(widget),original=original}
        standLifts[address]=entry
        return entry
    end
    -- The offset that puts the placed point on the flag top, from the stand's location.
    local function home_offset(widget,entry)
        local stand=read(widget,'CachedTopFlagStandActor')
        if not valid(stand) then unavailable('UI_Game_Overlay_FlagBase_C','CachedTopFlagStandActor');return nil,'stand' end
        -- The offset belongs to the stand it was measured on: a widget the overlay gives to another stand measures again.
        local standAddress=stand:GetAddress()
        if entry.offset and entry.stand==standAddress then return entry.offset end
        entry.offset,entry.base,entry.stand=nil,nil,nil
        if entry.applied=='home' then entry.applied=nil end
        local base=vector_of(stand:K2_GetActorLocation())
        if not base then return nil,'stand' end
        local own=entry.original
        local flag,why=home_flag(widget,{X=base.X+own.X,Y=base.Y+own.Y,Z=base.Z+own.Z})
        if not flag then return nil,why or 'away' end
        local top=flag_top(flag)
        if not top then return nil,'flag_bounds' end
        entry.base=base
        entry.offset={X=top.X-base.X,Y=top.Y-base.Y,Z=top.Z-base.Z}
        entry.stand=standAddress
        return entry.offset
    end
    local function lift_once(why)
        if missing['lift'..why] then return end
        missing['lift'..why]=true
        report('FLAG_STAND_LIFT_KEPT|reason='..why)
    end
    -- Sets what a stand icon needs for its flag's state. Returns true once it is set; false while the flag says home
    -- but isn't on its stand yet (its place can arrive after its state), so the next pass sets it.
    local function set_stand(widget,home,markerScale)
        local entry=stand_entry(widget)
        if not entry then return end
        local container=read(widget,'Container')
        if not valid(container) then unavailable('UI_Game_Overlay_FlagBase_C','Container');return end
        local scale=markerScale or 1
        local offset,why
        if home then
            offset,why=home_offset(widget,entry)
            if not offset then
                if why~='away' then lift_once(why) end
                return false
            end
            -- The icon has no size until the game first lays it out; the next try reads it. Said only when that fails too.
            local bottom=icon_bottom(widget,container)
            if bottom then entry.bottom,entry.sizeMisses=bottom,nil
            elseif not entry.bottom then
                entry.sizeMisses=(entry.sizeMisses or 0)+1
                if entry.sizeMisses>=2 then lift_once('icon_size') end
            end
        end
        -- Away, the edge doesn't matter and isn't watched; coming home reads it fresh.
        if home or entry.edge==nil then entry.edge=read(widget,'bIsOffScreen')==true end
        local state=home and 'home' or 'away'
        if entry.applied~=state then
            widget.VectorOffset=home and {X=offset.X,Y=offset.Y,Z=offset.Z} or entry.original
            entry.applied=state
        end
        local y=0
        if home and not entry.edge then y=-(margin+(entry.bottom or 0)*scale) end
        if entry.y~=y then
            container:SetRenderTranslation({X=0,Y=y})
            entry.y=y
        end
        entry.scale=scale
        entry.done=entry.bottom~=nil or not home
        return entry.done
    end
    local function stand_state(widget)
        local entry=standLifts[widget:GetAddress()]
        if not entry or not valid(entry.widget) then return end
        if entry.stand then
            -- A widget the overlay gave to another stand is set again, with the offset measured there.
            local stand=read(widget,'CachedTopFlagStandActor')
            if valid(stand) and stand:GetAddress()~=entry.stand then return nil,entry.scale,false end
        end
        return entry.applied,entry.scale,entry.done
    end
    -- The game holds the icon at the screen edge, or lets it go: no lift at the edge. Only a stand icon this sets is
    -- read. True when a lifted icon changed, the only change anyone sees.
    local function set_edge(widget)
        local entry=standLifts[widget:GetAddress()]
        if not entry or not valid(entry.widget) then return end
        local off=read(widget,'bIsOffScreen')==true
        if entry.edge==off then return false end
        entry.edge=off
        if entry.applied~='home' then return false end
        entry.applied=nil
        set_stand(widget,true,entry.scale)
        return true
    end
    -- The frame step's edge read: every lifted stand icon (at most one per team, level or local). Returns how many
    -- are lifted; none means the step can stop. One bool read per lifted icon, a write only when it flips.
    local function watch_edges()
        local lifted=0
        for _,entry in pairs(standLifts) do
            if entry.applied=='home' and valid(entry.widget) then
                lifted=lifted+1
                set_edge(entry.widget)
            end
        end
        return lifted
    end
    -- Once a match, after a home lift: 'used' when the game drew the icon at the flag top, 'unused' when at the
    -- stand's own target. nil while it can't tell (either point off screen, or the two too close on screen).
    local function check_stand(widget,pc)
        local entry=standLifts[widget:GetAddress()]
        if not entry or not valid(entry.widget) or entry.applied~='home' or entry.edge then return end
        local container=read(widget,'Container')
        local slot=valid(container) and read(container,'Slot')
        if not valid(slot) then return end
        local viewport=layout:GetViewportSize(pc)
        local dpi=layout:GetViewportScale(pc)
        if type(dpi)~='number' or dpi<=0 or viewport.X<=0 or viewport.Y<=0 then return end
        local width,height=viewport.X/dpi,viewport.Y/dpi
        local base,lift,own=entry.base,entry.offset,entry.original
        local topX,topY=on_screen(pc,{X=base.X+lift.X,Y=base.Y+lift.Y,Z=base.Z+lift.Z},dpi,width,height)
        local ownX,ownY=on_screen(pc,{X=base.X+own.X,Y=base.Y+own.Y,Z=base.Z+own.Z},dpi,width,height)
        if not topX or not ownX then return end
        local apart=math.sqrt((topX-ownX)^2+(topY-ownY)^2)
        if apart<16 then return end
        local at=slot:GetPosition()
        if type(at.X)~='number' or type(at.Y)~='number' then return end
        local fromTop=math.sqrt((at.X-topX)^2+(at.Y-topY)^2)
        local fromOwn=math.sqrt((at.X-ownX)^2+(at.Y-ownY)^2)
        if fromTop<apart*0.25 then return 'used' end
        if fromOwn<apart*0.25 then return 'unused' end
        return nil,fromTop,fromOwn
    end
    -- Every stand icon back to the game's own offset and no translation (before the placement hook takes over).
    local function restore_stands()
        for address,entry in pairs(standLifts) do
            local widget=entry.widget
            if valid(widget) then
                widget.VectorOffset=entry.original
                local container=read(widget,'Container')
                if valid(container) and entry.y~=0 then container:SetRenderTranslation({X=0,Y=0}) end
            end
            standLifts[address]=nil
        end
    end
    -- The size, for any flag icon: once per widget and size (flag-marker-size-once).
    local function size_widget(widget,markerScale)
        local kind=kind_of(widget)
        if not kind then return end
        local container=read(widget,'Container')
        local slot=valid(container) and read(container,'Slot')
        if not valid(slot) then unavailable(kind=='flag' and 'UI_Game_Overlay_FlagObjective_C' or 'UI_Game_Overlay_FlagBase_C','Container');return end
        apply_size(widget,container,slot,markerScale)
        return kind
    end

    return place,{size=size_widget,stand=set_stand,state=stand_state,edge=set_edge,edges=watch_edges,check=check_stand,
        restore=restore_stands,retire=retire_sizes}
end

-- Use the retail Blueprint to own objective updates and the flag stand handoff.
-- FIX(flag-marker-hook-per-match) #848: the marker hooks belong to this runtime, not the game process: the placement
-- hook where it is used, and the flag events table (flag-stand-lift-on-state). The retail home loads a fresh runtime
-- per match and removes its hooks when the match ends, so a process-wide flag kept the next match from registering
-- the hook again and its flag markers were never placed.
-- Depends on: one runtime per match in the retail home (phoenix_retail_menu.lua install_match_runtime) and one
-- marker service per runtime, so this stays one hook per match (#416).
local flagMarkerPlacementHook=nil
-- flag-stand-lift-on-state: stand flag address -> the marker service's handler, one table per runtime. The flag
-- handoff's replication hooks look each actor up here; the marker service fills it once a second.
local flagStandEvents={}
local function flag_marker_policy(env)
    local valid,report=env.valid,env.report
    local keep=keep or function(o) return o end  -- kept-object-identity: client.lua's keep (plain where a test cuts this out)
    local markerScale=1.0
    -- The Starter's saved size, {"sizePercent": 37} (25-100), reread once a second so a change made
    -- during a match applies to it (#491). nil when the size was fixed at launch.
    local markerSizeFile=nil
    local sizeCheckedAt
    local function follow_saved_size()
        if not markerSizeFile then return end
        local second=os.time()
        if second==sizeCheckedAt then return end
        sizeCheckedAt=second
        local file=io.open(markerSizeFile,'rb')
        if not file then return end
        local text=file:read(64)
        file:close()
        local percent=tonumber(type(text)=='string' and text:match('^%s*{%s*"sizePercent"%s*:%s*(%d+)%s*}%s*$'))
        if not percent or percent<25 or percent>100 then return end
        if percent/100==markerScale then return end
        markerScale=percent/100
        report('FLAG_MARKER_SIZE_CHANGED|size='..markerScale)
    end
    local prefix='WidgetBlueprintGeneratedClass /Game/UI/Components/Game/Overlays/'
    local objectiveClass=prefix..'UI_Game_Overlay_FlagObjective.UI_Game_Overlay_FlagObjective_C'
    local standClass=prefix..'UI_Game_Overlay_FlagBase.UI_Game_Overlay_FlagBase_C'
    local activeOverlay,objectiveRetry,standRetry
    local standState,pickupState
    local localStandState={name='local_stands'}

    local function is_widget(widget,class)
        return valid(widget) and widget:GetClass():GetFullName()==class
    end

    local function owned_overlay(pc,world)
        local overlay
        for _,candidate in ipairs(FindAllOf('UI_Game_Overlays_C') or {}) do
            if valid(candidate) and same_object(candidate:GetWorld(),world)
                and same_object(candidate:GetOwningPlayer(),pc)
                and (valid(candidate.Flags) or valid(candidate.FlagStands)) then
                if overlay then return end
                overlay=candidate
            end
        end
        return overlay
    end

    -- The pinned map helper only hides pickups. Retail uses a second
    -- canvas for GRAB and DEFEND, independent of the moving flag widgets.
    if not env.enabled then
        local hidden={}
        local function collapse(panel,world,key)
            if not valid(panel) or not same_object(panel:GetWorld(),world) then return end
            panel:SetVisibility(1) -- ESlateVisibility::Collapsed
            if not same_object(hidden[key],panel) then
                hidden[key]=panel
                report('FLAG_MARKERS_HIDDEN|scope=floating_flag_overlay_container|widgetsCreated=0|projectionHooks=0|canvas='..key)
            end
        end
        return function(pc,ps,gs)
            env.scope()
            if not valid(pc) or not valid(ps) or not valid(gs) or pc:HasAuthority()
                or not pc:IsLocalPlayerController() or not same_object(pc.PlayerState,ps) then return end
            local world=pc:GetWorld()
            if not same_object(world,gs:GetWorld()) then return end
            local overlay=owned_overlay(pc,world)
            if not overlay then return end
            collapse(overlay.Flags,world,'Flags')
            collapse(overlay.FlagStands,world,'FlagStands')
        end
    end

    local function ctf_flags(world,gs)
        -- Match BindFlagObjectives. A replaced pickup can still exist in the world.
        local pickups=gs:GetFlagPickups()
        if type(pickups)~='table' or #pickups~=2 then return end
        local teams={}
        for _,ref in ipairs(pickups) do
            local flag=ref:get()
            if not valid(flag) or not same_object(flag:GetWorld(),world) then return end
            local team=flag.r_TeamId
            if (team~=1 and team~=2) or teams[team] then return end
            teams[team]=flag
        end
        return teams
    end

    local function needs_binding(panel,class,actors)
        -- Native binders rebuild the canvas. Never clear unrelated widgets.
        local bound={}
        local stale=false
        for index=0,panel:GetChildrenCount()-1 do
            local child=panel:GetChildAt(index)
            if not is_widget(child,class) then return false end
            local actor,team
            if class==standClass then
                actor=child.CachedTopFlagStandActor
                if valid(actor) then team=actor.TeamNum end
            else
                actor=child.CachedActor
                if valid(actor) then team=actor.r_TeamId end
            end
            if not team or not same_object(actor,actors[team]) or bound[team] then
                stale=true
            else
                bound[team]=true
            end
        end
        return stale or (actors[1] and not bound[1]) or (actors[2] and not bound[2])
    end

    local function flag_stands(world,snapshot)
        local teams={}
        for _,stand in ipairs(snapshot or FindAllOf('TopFlagStand') or {}) do
            if valid(stand) and same_object(stand:GetWorld(),world) then
                local team=stand.TeamNum
                if (team~=1 and team~=2) or teams[team] then return end
                teams[team]=stand
            end
        end
        if teams[1] or teams[2] then return teams end
    end

    -- #416: on maps whose objectives the host spawns while the match runs (every Map Tool map),
    -- the server's flag stands never reach the client, so the retail binders build no home or
    -- moving flag icons (local probe, Dec 14: 0 widgets after binding by hand). The game state
    -- still replicates each stand's place and team (r_FlagStandData), as retail keeps it. Give
    -- the client the stand a level would have: one local BP_FlagStand per listed team that has
    -- none, created once per map, collision off. The retail stand blueprint holds only trigger
    -- volumes and no mesh, so it adds nothing visible; scoring stays on the server's own stand.
    -- Retail maps place their stands in the level, so nothing is created while the client has
    -- any stand of the map's own; one that reaches the client later replaces the local ones.
    -- FIX(map-tool-local-flag-stands) #416, #554: Map Tool maps get a local stand per team so the retail
    -- binders build home and moving flag icons, and each local stand widget is fed the held state.
    -- Depends on: the host spawning Map Tool objectives at run time, so their stands never replicate (#756);
    -- the game state replicating r_FlagStandData (place and team). The host's flag-stand-perk-recovery
    -- (T3BackEndServer regression_guards/fixes.json) relies on these local stands too.
    local standAsset='/Game/Topaz/Game/Objectives/BP_FlagStand.BP_FlagStand_C'
    local localStands={byTeam={},checkAt=nil}
    local function each(array,action)
        if type(array)=='table' then
            for _,item in ipairs(array) do action(item) end
        elseif array then
            array:ForEach(function(_,item) action(item:get()) end)
        end
    end
    local function listed_stands(gs)
        local rows={}
        each(gs.r_FlagStandData,function(row)
            local team,at=row.TeamId,row.Location
            if (team==1 or team==2) and not rows[team] and at
                and type(at.X)=='number' and type(at.Y)=='number' and type(at.Z)=='number' then
                rows[team]={X=at.X,Y=at.Y,Z=at.Z}
            end
        end)
        return rows
    end
    local function remove_local_stand(team)
        local stand=localStands.byTeam[team]
        localStands.byTeam[team]=nil
        if valid(stand) then pcall(function() stand:K2_DestroyActor() end) end
    end
    local function spawn_local_stand(pc,team,at)
        local class=StaticFindObject(standAsset)
        if not valid(class) then class=LoadAsset(standAsset) end
        assert(valid(class),'flag_stand_class_required')
        local api=StaticFindObject('/Script/Engine.Default__GameplayStatics')
        assert(valid(api),'flag_stand_spawner_required')
        local transform={Rotation={X=0,Y=0,Z=0,W=1},Translation=at,Scale3D={X=1,Y=1,Z=1}}
        local stand=api:BeginDeferredActorSpawnFromClass(pc,class,transform,1,nil,0)
        assert(valid(stand),'flag_stand_spawn_failed')
        stand.TeamNum=team
        stand.TeamDefinition=FName(team==1 and 'TeamA' or 'TeamB')
        stand:SetActorEnableCollision(false)
        stand=api:FinishSpawningActor(stand,transform,0)
        assert(valid(stand),'flag_stand_finish_failed')
        stand:SetActorEnableCollision(false)
        return stand
    end
    local function ensure_local_stands(pc,world,gs,now)
        if not same_object(localStands.world,world) then
            for team in pairs(localStands.byTeam) do remove_local_stand(team) end
            localStands={world=keep(world),byTeam={},checkAt=nil}
        end
        if localStands.checkAt and now<localStands.checkAt then return end
        localStands.checkAt=now+1
        -- Any stand of the map's own means its stands reach this client. Retail level stands
        -- read TeamNum 0 here, as the host writes it on the server only (#511), so
        -- the team is never used to decide this.
        -- FIX(retail-stands-no-local-copies) #511: retail maps keep only their own stands; #503's TeamNum check
        -- doubled them.
        -- Depends on: map-tool-local-flag-stands; FindAllOf('TopFlagStand') seeing the level's stands; TeamNum
        -- never being read here, as the host writes it on the server only.
        -- FIX(client-tick-lookups) #1061: the adjacent HUD binding can reuse this search until a stand changes.
        -- Depends on: both checks running in this callback. Never share stands across frames or a spawn/removal.
        local snapshot=FindAllOf('TopFlagStand') or {}
        local mapStands=false
        for _,stand in ipairs(snapshot) do
            if valid(stand) and same_object(stand:GetWorld(),world)
                and not same_object(stand,localStands.byTeam[1])
                and not same_object(stand,localStands.byTeam[2]) then
                mapStands=true
                break
            end
        end
        for team in pairs(localStands.byTeam) do
            if mapStands or not valid(localStands.byTeam[team]) then
                snapshot=nil
                remove_local_stand(team)
                if mapStands then report('FLAG_STAND_LOCAL_REPLACED|team='..team) end
            end
        end
        if mapStands then return snapshot end
        for team,at in pairs(listed_stands(gs)) do
            if not localStands.byTeam[team] then
                snapshot=nil
                localStands.byTeam[team]=keep(spawn_local_stand(pc,team,at))
                report(('FLAG_STAND_LOCAL|team=%d|at=%.0f,%.0f,%.0f'):format(team,at.X,at.Y,at.Z))
            end
        end
        return snapshot
    end

    -- During replication either native canvas may fail independently. Keep
    -- its retry delay local to that canvas and overlay.
    local function guarded(state,action,...)
        if state.retryAt and os.time()<state.retryAt then return end
        local ok,result=pcall(action,...)
        if ok then
            state.retryAt=nil
            return result
        else
            state.retryAt=os.time()+3
            if not state.reported then
                state.reported=true
                report('OPTIONAL_FLAG_MARKER_ERROR|'..state.name..'|'..tostring(result):sub(1,500))
            end
        end
    end

    local standSeen={} -- local stand address -> last held state passed to it (#526)
    local function refresh_stands(overlay,world,now,snapshot)
        local stands=overlay.FlagStands
        if valid(stands) and (not standRetry or now>=standRetry) then
            local actors=flag_stands(world,snapshot)
            standRetry=now+0.5
            if actors and needs_binding(stands,standClass,actors) then
                standRetry=now+3
                overlay:UpdateFlagStands()
                standSeen={} -- new stand widgets get the current state again (#526)
            end
        end
    end

    -- #416: the retail moving-flag widget switches between home, carried and dropped only
    -- when OnFlagHeldChanged is called, and in our matches nothing calls it on a drop.
    -- The replicated holder can still name the thrower after the flag detaches, so the
    -- widget stays in its last carried state and draws nothing (no icon on a dropped flag
    -- since dbaa3de, Dec 4). Refresh it from the same corrected holder state the minimap
    -- uses. A matching cache can still hide the dropped icon (#516).
    -- FIX(dropped-flag-icon-refresh) #416, #516, #534: a dropped flag gets its moving icon back without
    -- the native OnFlagHeldChanged call (dbaa3de removed this refresh on Dec 4).
    -- Depends on: minimap-flag-handoff, the native held-state switcher and camera distance for hidden icons.
    -- Track native addresses across temporary Lua wrappers, pruning each pass.
    local heldSeen={}
    local holderUnreadable=false
    -- #534: retail hides a loose flag's icon while it is on screen within about 1.5 m of the
    -- camera (just after a throw or drop) and shows it again only on a held-state change or a
    -- view change; a flag thrown forward stays on screen and can stay hidden for its whole
    -- flight and on the ground (Drydock probe, Dec 14). Deliberately better than retail: show
    -- it again once it is on screen and clear of the near zone, through the same native call.
    -- The 3 m margin keeps clear of the native near hide, which stays.
    local wakeDistance=300
    local function hidden_far(widget,flag,camera)
        if not camera then return false end
        local ok,displayed,offScreen=pcall(function() return widget.bIsDisplayed,widget.bIsOffScreen end)
        if not ok or displayed~=false or offScreen==true then return false end
        local at=flag:K2_GetActorLocation()
        local dx,dy,dz=at.X-camera.X,at.Y-camera.Y,at.Z-camera.Z
        return dx*dx+dy*dy+dz*dz>wakeDistance*wakeDistance
    end

    -- FIX(flag-objective-viewer-team) #1069: retail UpdateTeamAffiliation can
    -- redraw from raw GetHeldBy without changing CachedHolderInfo. Check the
    -- actual action image as well as the cache. Home and unknown widgets stay native.
    -- Depends on: retail FlagObjective action images and a confirmed local team.
    local function wrong_action(widget,flag,viewerTeam,dropped)
        local team=flag.r_TeamId
        if team~=1 and team~=2 then return false end
        local friendly=team==viewerTeam
        if type(widget.CachedFriendly)~='boolean' then return false end
        if widget.CachedFriendly~=friendly then
            widget.CachedFriendly=friendly
            return true
        end
        local switch=widget.BackgroundSwitcher
        if not valid(switch) then return false end
        local active=switch:GetActiveWidget()
        if not valid(active) then return false end
        local expected
        if dropped then
            expected=friendly and widget.BlueGoTo or widget.RedGoTo
        else
            expected=friendly and widget.RedGoTo or widget.BlueDefend
        end
        return valid(expected) and not same_object(active,expected) and
            (same_object(active,widget.RedGoTo) or same_object(active,widget.BlueGoTo)
                or same_object(active,widget.BlueDefend))
    end

    local function sync_held_state(widget,seen,seed,camera,now,viewerTeam)
        local flag=widget.CachedActor
        if not valid(flag) then return end
        local info=flag:GetHeldBy()
        if type(info.bReturned)~='boolean' then return end
        local holder,attachment=env.flag_holder(flag,info,seen.attachment)
        seen.attachment=attachment
        local dropped=not info.bReturned and not valid(holder)
        if dropped then info={bReturned=false} end
        local ok,current=pcall(function() return widget.CachedHolderInfo end)
        local stale
        if ok and current~=nil and type(current.bReturned)=='boolean' then
            if current.bReturned~=info.bReturned then stale=true
            elseif info.bReturned then stale=false
            elseif valid(holder) then stale=not same_object(current.Holder,holder)
            else stale=valid(current.Holder) end
        else
            if not holderUnreadable then
                holderUnreadable=true
                report('FLAG_MARKER_UNAVAILABLE|class=UI_Game_Overlay_FlagObjective_C|missing=CachedHolderInfo')
            end
            local key=tostring(info.bReturned)..'|'..(valid(holder) and tostring(holder:GetAddress()) or '')
            stale=seen.key~=key
            seen.key=key
        end
        -- FIX(flag-hud-late-state) T3BackEndServer#937
        -- Depends on: flag_hud_holder resolving detachment before the replicated
        -- holder clears. A late widget callback can undo the first clean release.
        -- Only retry a conflicting cache, never a matching near-hidden icon.
        if not dropped or not stale then seen.dropRetry=nil end
        local retry=dropped and stale and (not seen.dropRetry or now>=seen.dropRetry)
        -- FIX(flag-objective-viewer-team) T3BackEndServer#937
        -- Depends on: refresh passing a confirmed local team. The same holder
        -- can become friendly or hostile without a new pickup event.
        local switched=not info.bReturned and seen.viewerTeam and seen.viewerTeam~=viewerTeam
        local repaint=false
        if info.bReturned then
            seen.checkAction=nil
        elseif switched or seen.dropped~=dropped or not seen.checkAction or now>=seen.checkAction then
            local read,wrong=pcall(wrong_action,widget,flag,viewerTeam,dropped)
            repaint=read and wrong
            seen.checkAction=now+(repaint and 1 or 0.2)
        end
        if repaint or switched or seed or (dropped and not seen.dropped) or (not dropped and stale) or retry then
            widget:OnFlagHeldChanged(flag,info,info)
            seen.wokeAt=now
            if retry and seen.dropped then seen.dropRetry=now+1 end
        elseif dropped and (not seen.wokeAt or now-seen.wokeAt>=1) and hidden_far(widget,flag,camera) then
            widget:OnFlagHeldChanged(flag,info,info)
            seen.wokeAt=now
        end
        seen.viewerTeam=viewerTeam
        seen.dropped=dropped
    end

    -- Map Tool stands exist only on this client. Leave the game-state registry alone.
    local fallback={}
    -- FIX(local-stand-flag-pair) T3BackEndServer#937: a local stand can keep the
    -- other pickup from an earlier native bind or show the opposite taken label.
    -- Depends on: map-tool-local-flag-stands, two validated CTF pickups and the
    -- retail FlagBase friendly/enemy taken switchers (slots 7 and 8, #554).
    local function repair_local_stands(panel,teams)
        if not valid(panel) or not teams or not next(localStands.byTeam) then return end
        for i=0,panel:GetChildrenCount()-1 do
            local w=panel:GetChildAt(i)
            if is_widget(w,standClass) then
                local stand=w.CachedTopFlagStandActor
                local team=valid(stand) and stand.TeamNum
                if team and same_object(stand,localStands.byTeam[team]) then
                    local repaired=not same_object(w.CachedFlag,teams[team])
                    if repaired then w.CachedFlag=teams[team] end
                    -- Older widgets may not expose the second reference. Keep the
                    -- stand and moving marker updates independent of that field.
                    local ok,opposite=pcall(function() return w.CachedEnemyFlag end)
                    if ok and not same_object(opposite,teams[3-team]) then
                        local wrote,matched=pcall(function()
                            w.CachedEnemyFlag=teams[3-team]
                            return same_object(w.CachedEnemyFlag,teams[3-team])
                        end)
                        repaired=repaired or (wrote and matched)
                    end
                    local seen=standSeen[stand:GetAddress()]
                    if repaired and seen then seen.pending=true end
                end
            end
        end
    end

    -- #526: real stands get each held change from the game state (TopFlagStand:
    -- OnFlagHeldByChanged), and their widget picks the flag icon (home) or the stand
    -- icon (away) from it. Local stands are not in that registry, so pass the same
    -- corrected state through the stand's own handler: once when it is spawned, then on
    -- every change. Without it a home flag showed the away icon (Arx Novena, Dec 15).
    -- #545: the game can create or replace a stand's widget after that call (it ran before
    -- the pawn and HUD were ready on GS01), and the new widget keeps the away default. So
    -- each widget bound to a local stand gets the current state once, whenever it appears.
    local resyncReported={}
    local function bound_widget(panel,stand)
        if not valid(panel) then return end
        for i=0,panel:GetChildrenCount()-1 do
            local w=panel:GetChildAt(i)
            if is_widget(w,standClass) and same_object(w.CachedTopFlagStandActor,stand) then
                return w
            end
        end
    end

    -- #554: UpdateFlagState reads HolderInfo from the widget's own map keyed by
    -- CachedFlag. The stand actor callback does not populate that map. Replay
    -- the native widget event, leaving scoring, labels and art to the Blueprint.
    local function refresh_stand_icon(w,flag,state,seen,changed,now)
        if not valid(w) or not same_object(w.CachedFlag,flag) then
            seen.iconAt=nil
            return
        end
        if not changed and seen.iconAt and now<seen.iconAt then return end
        seen.iconAt=now+0.5
        -- A new widget may not yet expose its switcher or team getter. Seed
        -- it first, and retry a failed delivery without replaying healthy icons.
        if changed or seen.pending then
            seen.pending=true
            w:OnFlagHeldChanged(flag,state,state)
            seen.pending=false
            seen.friendly=w:IsFriendly()
            return
        end
        local friendly=w:IsFriendly()
        local stale=false
        if w.CachedCTFType==0 and valid(w.BackgroundSwitcher) then
            local index=w.BackgroundSwitcher:GetActiveWidgetIndex()
            if index==7 or index==8 then
                stale=state.bReturned or (friendly==true and index==8) or (friendly==false and index==7)
            end
        end
        -- The previous sample was taken before the repair. It cannot tell us
        -- whether another late callback reversed the label again. The iconAt
        -- gate above limits these checks to twice a second per unchanged stand.
        if friendly~=seen.friendly or stale then
            w:OnFlagHeldChanged(flag,state,state)
        end
        seen.friendly=friendly
    end

    local function sync_local_stands(panel,teams,now)
        local prior=standSeen
        standSeen={}
        if not teams then return end
        for team,stand in pairs(localStands.byTeam) do
            local flag=teams[team]
            if valid(stand) and valid(flag) then
                local key=stand:GetAddress()
                local seen=prior[key]
                if not seen or not same_object(seen.flag,flag) then seen={flag=flag} end
                standSeen[key]=seen
                local w=bound_widget(panel,stand)
                local widget=w and w:GetAddress()
                local info=flag:GetHeldBy()
                if type(info.bReturned)=='boolean' then
                    local holder,attachment=env.flag_holder(flag,info,seen.attachment)
                    seen.attachment=attachment
                    local state
                    if info.bReturned then state={bReturned=true}
                    elseif valid(holder) then state={bReturned=false,Holder=holder}
                    else state={bReturned=false} end
                    local id=tostring(state.bReturned)..'|'..(valid(holder) and tostring(holder:GetAddress()) or '')
                    local newWidget=seen.id~=nil and widget~=nil and widget~=seen.widget
                    local changed=seen.id~=id or newWidget
                    if changed then
                        stand:OnFlagHeldByChanged(flag,state,state)
                        if newWidget and seen.id==id and not resyncReported[team] then
                            resyncReported[team]=true
                            report('FLAG_STAND_LOCAL_RESYNC|team='..team..'|reason=widget')
                        end
                        seen.id=id
                    end
                    seen.widget=widget
                    local ok,why=pcall(refresh_stand_icon,w,flag,state,seen,changed,now)
                    if not ok and not seen.iconError then
                        seen.iconError=true
                        report('FLAG_STAND_ICON_ERROR|team='..team..'|'..tostring(why):sub(1,180))
                    end
                end
            end
        end
    end

    local function retire_fallbacks(panel,teams)
        for team,w in pairs(fallback) do
            local keep=valid(w) and valid(panel) and teams and valid(localStands.byTeam[team])
                and same_object(w.CachedActor,teams[team])
            local present=false
            if keep then
                for i=0,panel:GetChildrenCount()-1 do
                    local child=panel:GetChildAt(i)
                    if same_object(child,w) then present=true
                    elseif is_widget(child,objectiveClass) and same_object(child.CachedActor,teams[team]) then
                        keep=false -- native binder caught up
                    end
                end
            end
            if not keep or not present then
                if valid(w) then w:RemoveFromParent() end
                fallback[team]=nil
            end
        end
    end

    local function fill_missing(overlay,teams)
        local panel=overlay.Flags
        if not valid(panel) or not next(localStands.byTeam) then return end
        local bound={}
        for i=0,panel:GetChildrenCount()-1 do
            local child=panel:GetChildAt(i)
            if not is_widget(child,objectiveClass) then return end
            local actor=child.CachedActor
            local team=valid(actor) and actor.r_TeamId
            if not team or not same_object(actor,teams[team]) or bound[team] then return end
            bound[team]=true
        end
        for team=1,2 do
            if not bound[team] and valid(localStands.byTeam[team]) then
                local path=objectiveClass:match('^%S+ (.+)$')
                local class=StaticFindObject(path)
                if not valid(class) then class=LoadAsset(path) end
                local library=StaticFindObject('/Script/UMG.Default__WidgetBlueprintLibrary')
                if not valid(class) or not valid(library) then return end
                local pc=overlay:GetOwningPlayer()
                local w=library:Create(pc,class,pc)
                if not is_widget(w,objectiveClass) then return end
                w.CachedActor=teams[team]
                local slot=panel:AddChildToCanvas(w)
                if valid(slot) then
                    fallback[team]=keep(w)
                    -- The retail binder's slot: 100x30, not auto-sized (probe, Dec 13). The icon
                    -- panel is anchored to the widget's bottom edge, which an auto-sized (empty)
                    -- widget moves, so the native placement would not land as on retail (#517).
                    slot:SetSize({X=100,Y=30})
                end
            end
        end
    end

    local function refresh_pickups(overlay,world,now,gs,viewerTeam)
        local teams=ctf_flags(world,gs)
        repair_local_stands(overlay.FlagStands,teams)
        sync_local_stands(overlay.FlagStands,teams,now)
        retire_fallbacks(overlay.Flags,teams)
        if teams and valid(overlay.Flags) and (not objectiveRetry or now>=objectiveRetry)
            and needs_binding(overlay.Flags,objectiveClass,teams) then
            objectiveRetry=now+3
            overlay:BindFlagObjectives()
            report('FLAG_MARKERS_NATIVE_REBOUND')
            retire_fallbacks(overlay.Flags,teams)
            fill_missing(overlay,teams)
        end
        local flags=overlay.Flags
        local prior=heldSeen
        local camera
        local manager=overlay:GetOwningPlayer().PlayerCameraManager
        if valid(manager) then camera=manager:GetCameraLocation() end
        heldSeen={}
        if valid(flags) then
            for index=0,flags:GetChildrenCount()-1 do
                local widget=flags:GetChildAt(index)
                if is_widget(widget,objectiveClass) and valid(widget.CachedActor) then
                    local key=widget:GetAddress()
                    local seen=prior[key]
                    if not seen or not same_object(seen.flag,widget.CachedActor) then
                        seen={flag=widget.CachedActor}
                    end
                    heldSeen[key]=seen
                    local seed=not seen.seeded and same_object(widget,fallback[widget.CachedActor.r_TeamId])
                    sync_held_state(widget,seen,seed,camera,now,viewerTeam)
                    if seen.dropped~=nil then seen.seeded=true end
                end
            end
        end
    end

    local function refresh(pc,ps,gs)
        if not valid(pc) or not valid(ps) or not valid(gs) or pc:HasAuthority()
            or not pc:IsLocalPlayerController() or (ps.r_TeamId~=1 and ps.r_TeamId~=2) then return end
        local world=pc:GetWorld()
        if not same_object(world,gs:GetWorld()) then return end
        local overlay=owned_overlay(pc,world)
        if not same_object(overlay,activeOverlay) then
            heldSeen={}
            standSeen={}
            resyncReported={} -- report it again for a rejoin in the same game process
            retire_fallbacks(nil,nil)
            activeOverlay,objectiveRetry,standRetry=overlay,nil,nil
            standState={name='stands'}
            pickupState={name='pickups'}
        end
        if not valid(overlay) then return end

        local now=gs:GetServerWorldTimeSeconds()
        local snapshot=guarded(localStandState,ensure_local_stands,pc,world,gs,now)
        guarded(standState,refresh_stands,overlay,world,now,snapshot)
        guarded(pickupState,refresh_pickups,overlay,world,now,gs,ps.r_TeamId)
    end

    local overlayState={name='overlay'}
    local placementState={name='placement'}
    local liftState={name='stand_lift'}
    local place,lifts
    -- flag-stand-lift-on-state: nil until the first home lift on screen shows whether the game applies the stand's
    -- VectorOffset: 'used', 'unused' (the placement hook takes over) or 'unchecked' (no verdict in 30 tries).
    local offsetCheck
    local checkTries=0
    local lateReported=false
    local edgeLateReported,eventSeen=false,false
    -- The placement hook: only when the game ignores the stand offset (offsetCheck 'unused').
    local function install_placement()
        -- One hook per runtime: a later service in the same runtime replaces the
        -- handler instead of adding a second hook (seen as duplicate registrations, #416).
        local shared=flagMarkerPlacementHook
        if type(shared)~='table' then
            shared={}
            flagMarkerPlacementHook=shared
            local register=env.register or RegisterHook
            register('/Script/ValhallaUI.ValRHUIGameOverlay:UpdatePosition_Vector',function() end,
                function(context,_,location)
                    local handler=shared.handler
                    if handler then handler(context,location) end
                end)
        end
        -- flag-marker-hook-garbage: one body and one target table for every call; place only reads the target.
        local target={X=0,Y=0,Z=0}
        local function placed(context,location)
            env.scope()
            local v=location:get()
            target.X,target.Y,target.Z=v.X,v.Y,v.Z
            place(context:get(),target,markerScale)
        end
        shared.handler=function(context,location)
            guarded(placementState,placed,context,location)
        end
        report('FLAG_MARKER_PLACEMENT_READY|owner=after_native_update_position_vector|size='..markerScale)
    end

    -- flag-stand-lift-on-state: the stand's flag is home (true), away (false) or unreadable (nil).
    local function stand_home(widget)
        local flag=widget.CachedFlag
        if not valid(flag) then return end
        local info=flag:GetHeldBy()
        local home=info and info.bReturned
        if type(home)=='boolean' then return home end
    end
    local function local_stand(widget)
        local stand=widget.CachedTopFlagStandActor
        return same_object(stand,localStands.byTeam[1]) or same_object(stand,localStands.byTeam[2])
    end
    -- Sets a stand icon for its flag's state when that differs from what is set. False while it isn't settled: the
    -- state unreadable, or home but the flag not on its stand yet (its place and state can come in separate packets).
    local function settle_stand(widget)
        local home=stand_home(widget)
        if home==nil then return false end
        local applied,scale,done=lifts.state(widget)
        if applied==(home and 'home' or 'away') and scale==markerScale and done then return true end
        return lifts.stand(widget,home,markerScale)==true
    end

    -- The frame step: what must not wait for the once-a-second pass. Each frame while a stand icon is lifted it reads
    -- the game's edge state of the lifted icons (lifts.edges), and for SETTLE_S after a stand flag's replication it
    -- sets that stand from its state each frame: the held state can arrive in a later update than the attachment or
    -- the move. It stops when neither has work and starts again from an event or the pass, so an error or a skipped
    -- frame never ends it for good.
    local stepState={name='stand_step'}
    local SETTLE_S=0.5
    local clock=env.clock or os.clock
    local settling={} -- stand widget address -> {widget, endAt}
    local standByFlag={} -- stand flag address -> its stand widget, refreshed by the pass
    local stepping=false -- os.clock when the queued step was asked for; false when none is queued
    local step
    -- Only the newest queued step runs: a step taken as lost may only be late (a frame over a second), and two
    -- running would each queue again, two chains for the rest of the match. A new callback is made only then.
    local stepGen=0
    local function step_for(gen) return function() if gen==stepGen then step() end end end
    local queuedStep=step_for(0)
    local function schedule()
        -- A step queued over a second ago and never run is taken as lost (a failed queue, a torn-down frame).
        if stepping and clock()-stepping<1 then return end
        if stepping then
            stepGen=stepGen+1
            queuedStep=step_for(stepGen)
        end
        local after=env.after_frames or ExecuteInGameThreadAfterFrames
        after(1,queuedStep)
        stepping=clock()
    end
    local function frame_step()
        env.scope()
        if not lifts or offsetCheck=='unused' then return end
        if next(settling) then
            local now=clock()
            for address,row in pairs(settling) do
                if now>row.endAt or not valid(row.widget) then settling[address]=nil else settle_stand(row.widget) end
            end
        end
        if lifts.edges()>0 or next(settling) then schedule() end
    end
    -- Not guarded(): its wait after an error would stop the step for seconds. An error is reported once and the step
    -- is queued again; after three in a row it waits for the pass (a match being left fails the same way each frame).
    local stepErrors=0
    step=function()
        stepping=false
        local ok,why=pcall(frame_step)
        if ok then stepErrors=0 else
            stepErrors=stepErrors+1
            if not stepState.reported then
                stepState.reported=true
                report('OPTIONAL_FLAG_MARKER_ERROR|'..stepState.name..'|'..tostring(why):sub(1,500))
            end
            if stepErrors<3 then schedule() end
        end
    end
    -- A stand flag's attachment or movement replicated (taken, dropped, thrown, returned, captured): its stand is set
    -- now, and from its state each frame for SETTLE_S more. The window opens first, so a failed read here is retried.
    local function flag_event(id)
        env.scope()
        local widget=standByFlag[id]
        if not widget or offsetCheck=='unused' then return end
        if not eventSeen then eventSeen=true;report('FLAG_STAND_FLAG_EVENT_SEEN') end
        if not valid(widget) then return end
        local address=widget:GetAddress()
        local row=settling[address]
        if row then row.endAt=clock()+SETTLE_S else settling[address]={widget=widget,endAt=clock()+SETTLE_S} end
        schedule()
        settle_stand(widget)
    end
    local eventState={name='stand_flag_event'}
    local function on_flag_event(id)
        guarded(eventState,flag_event,id)
    end
    local function offset_verdict(widget,pc)
        local verdict,fromTop,fromOwn=lifts.check(widget,pc)
        if verdict=='used' then
            offsetCheck='used'
            report('FLAG_STAND_OFFSET|used')
        elseif verdict=='unused' then
            offsetCheck='unused'
            lifts.restore()
            report('FLAG_STAND_OFFSET|unused|placement=hook')
            install_placement()
        elseif fromTop then
            checkTries=checkTries+1
            if checkTries>=30 then
                offsetCheck='unchecked'
                report(('FLAG_STAND_OFFSET|unchecked|fromTop=%.0f|fromOwn=%.0f'):format(fromTop,fromOwn))
            end
        end
    end
    -- Once a second, with the overlay refresh: size icons that appeared, set stand icons that appeared or whose state
    -- or size changed, the one verdict on the stand offset, and which flag belongs to which stand for the flag events.
    -- A state change or an edge the frame step should have set first, found here instead, is reported once a match.
    local function lift_pass(pc)
        if offsetCheck=='unused' then lifts.retire() end
        local overlay=activeOverlay
        if not valid(overlay) then return end
        local flags=overlay.Flags
        if valid(flags) then
            for index=0,flags:GetChildrenCount()-1 do lifts.size(flags:GetChildAt(index),markerScale) end
        end
        local stands=overlay.FlagStands
        if not valid(stands) then return end
        for address in pairs(standByFlag) do standByFlag[address]=nil end
        for address in pairs(flagStandEvents) do flagStandEvents[address]=nil end
        for index=0,stands:GetChildrenCount()-1 do
            local widget=stands:GetChildAt(index)
            if lifts.size(widget,markerScale)=='stand' and offsetCheck~='unused' then
                local flag=widget.CachedFlag
                if valid(flag) then
                    local id=flag:GetAddress()
                    standByFlag[id]=widget
                    flagStandEvents[id]=on_flag_event
                end
                local home=stand_home(widget)
                local applied,scale,done=lifts.state(widget)
                local want=home and 'home' or 'away'
                if home~=nil and (applied~=want or scale~=markerScale or not done) then
                    if applied~=nil and applied~=want and done and not lateReported then
                        lateReported=true
                        report('FLAG_STAND_LIFT_LATE|from='..applied..'|to='..want..'|stand='..
                            (local_stand(widget) and 'local' or 'level'))
                    end
                    lifts.stand(widget,home,markerScale)
                end
                if lifts.edge(widget) and not edgeLateReported then
                    edgeLateReported=true
                    report('FLAG_STAND_EDGE_LATE')
                end
                if offsetCheck==nil then offset_verdict(widget,pc) end
            end
            if testEvents then  -- test-event-lines: every stand's flag, whatever the icon's own state
                local flag=widget.CachedFlag
                if valid(flag) then testEvents.flag(flag,flagStandEvents,on_flag_event) end
            end
        end
        if offsetCheck~='unused' and lifts.edges()>0 then schedule() end
    end
    local function install_markers()
        place,lifts=flag_marker_placement(env)
        if env.placement=='hook' then
            offsetCheck='unused'
            install_placement()
            return
        end
        -- No hook of its own: the flag's replication reaches it through flagStandEvents (flag-release-handoff's hooks)
        -- and the edge through the frame step.
        report('FLAG_MARKER_STATE_READY|owner=flag_replication_and_stand_offset|size='..markerScale)
    end
    return function(pc,ps,gs)
        follow_saved_size()
        if not lifts then guarded(placementState,install_markers) end
        guarded(overlayState,refresh,pc,ps,gs)
        if lifts then guarded(liftState,lift_pass,pc) end
    end
end

local shockLanceVisualFailed
local function update_flag_markers(pc,ps,gs)
 if not markerService then
  markerService=flag_marker_policy({valid=valid,keep=keep,report=report,scope=scope,signature=signature,flag_holder=flag_hud_holder,enabled=@@SHOW_FLAG_INDICATORS@@})
 end
 markerService(pc,ps,gs)
end

-- FIX(t2-lightning-client) T3BackEndServer#1283: Starter half of Tribes 2 lightning storms.
-- Lazy-loaded only on maps whose objectives.lua descriptor carries a lightning table.
-- Depends on: client_entry.py staging @@LIGHTNING_CLIENT@@, copying row.lightning and resolving row.lightning_cues.
local lightning_client=(function()
 local path,service,failed=@@LIGHTNING_CLIENT@@,nil,false
 local function descriptor_for(gs)
  if not valid(gs) then return nil end
  local name=gs:GetFullName()
  if not name:find('/Game/Maps/Community/',1,true) then return nil end
  for _,row in pairs(mapDefinitions) do
   if type(row)=='table' and type(row.world)=='string' and name:find(row.world,1,true) then
    return row
   end
  end
  return nil
 end
 local function clear()
  if service then service.clear() end
 end
 local function ensure()
  if service then return service end
  if path==nil or failed then return nil end
  local api=assert(loadfile(path))()
  service=api({valid=valid,report=report,scope=scope,load_asset=load_community_asset})
  return service
 end
 local function observe(pc,gs)
  if path==nil or failed then return false end
  if not valid(pc) or not valid(gs) then clear();return false end
  local row=descriptor_for(gs)
  if not row or row.lightning==nil then clear();return false end
  local ok,active=pcall(function()
   local svc=ensure()
   return svc~=nil and svc.sync(gs,pc,row) or false
  end)
  if not ok then
   failed=true
   pcall(clear)
   report('LIGHTNING_CLIENT_UNAVAILABLE|'..tostring(active):sub(1,400))
   return false
  end
  return active==true
 end
 local function receive(pc,text)
  if not service or failed then return end
  local ok,why=pcall(service.receive,pc,text)
  if not ok then
   failed=true
   pcall(clear)
   report('LIGHTNING_CLIENT_UNAVAILABLE|'..tostring(why):sub(1,400))
  end
 end
 return {observe=observe,receive=receive}
end)()

-- TA launchers (T3BackEndServer#883, Tribes3MapTool#398): the host sets the velocity of a player who touches a
-- map's launcher; the same shared module launches the local pawn at once so it does not snap back.
-- FIX(ta-launchers) #630
-- Depends on: one local controller, pawn and game state in the same world, as for lift zones. Passing nil rows
-- removes the old pawn from the shared service's delayed poll.
-- FIX(ta-velocity-zones) Tribes3MapTool#485, #486, T3BackEndServer#1009: the map's velocity_zones go to the same
-- service, on the game clock, so a host correction after a predicted fling never flings the local pawn again.
-- Depends on: client_entry.py carrying velocity_zones and launchers.lua measuring this pawn's jet limit.
local observe_launchers=(function()
 local path,service,failed=@@LAUNCHERS@@,nil,false
 local gameplay
 local function now(actor)
  if not gameplay then
   gameplay=StaticFindObject('/Script/Engine.Default__GameplayStatics')
   assert(valid(gameplay),'launchers_native_clock_owner_required')
  end
  return gameplay:GetTimeSeconds(actor)
 end
 local owner
 local function clear()
  if owner then
   service(owner.pawn,nil)
   owner=nil
  end
 end
 local function owns(pc,pawn,gs,world)
  return not stopped and valid(pc) and valid(gs) and valid(pawn) and pawn.bInitialized
   and pc:IsLocalPlayerController() and not pc:HasAuthority() and not gs:HasAuthority() and not pawn:HasAuthority()
   and same_object(pc.Pawn,pawn) and same_object(pawn.Controller,pc)
   and same_object(world,pc:GetWorld()) and same_object(world,gs:GetWorld()) and same_object(world,pawn:GetWorld())
 end
 local function poll_scope()
  scope()
  -- Possession can change between the one-second observations.
  if owner and not owns(owner.pc,owner.pawn,owner.gs,owner.world) then clear() end
 end
 local function observe(pc,gs)
  if not valid(pc) then clear();return end
  local pawn,world=pc.Pawn,pc:GetWorld()
  if not owns(pc,pawn,gs,world) then clear();return end
  local name,rows,zones=gs:GetFullName()
  if name:find('/Game/Maps/Community/',1,true) then
   for _,row in pairs(mapDefinitions) do
    if type(row)=='table' and type(row.world)=='string' and name:find(row.world,1,true) then
     rows,zones=row.launchers,row.velocity_zones;break
    end
   end
  end
  if not rows and not zones then clear();return end
  if owner and not (same_object(owner.pawn,pawn) and same_object(owner.pc,pc)
      and same_object(owner.gs,gs) and same_object(owner.world,world)) then clear() end
  if not service then
   service=assert(loadfile(path))()({valid=valid,report=report,signature=signature,scope=poll_scope,side='client',now=now})
  end
  owner={pc=pc,pawn=pawn,gs=gs,world=world}
  service(pawn,rows,zones)
 end
 return function(pc,gs)
  if path==nil or failed then return end
  local ok,why=pcall(observe,pc,gs)
  if not ok then
   failed=true
   pcall(clear)
   report('LAUNCHERS_UNAVAILABLE|'..tostring(why):sub(1,400))
  end
 end
end)()

-- TA conduits (T3BackEndServer#376): the host refunds jet energy inside a map's lift_zones; the same shared
-- module refunds the local pawn's predicted energy so the bar does not dip and snap back.
-- FIX(lift-zone-ownership) #609
-- Depends on: one local controller, pawn and game state in the same world. Passing
-- nil rows removes the old pawn from the shared service's delayed refund loop.
local observe_lift_zones=(function()
 local path,service,failed=@@LIFT_ZONES@@,nil,false
 local owner
 local function clear()
  if owner then
   service(owner.pawn,nil)
   owner=nil
  end
 end
 local function owns(pc,pawn,gs,world)
  return not stopped and valid(pc) and valid(gs) and valid(pawn) and pawn.bInitialized
   and pc:IsLocalPlayerController() and not pc:HasAuthority() and not gs:HasAuthority() and not pawn:HasAuthority()
   and same_object(pc.Pawn,pawn) and same_object(pawn.Controller,pc)
   and same_object(world,pc:GetWorld()) and same_object(world,gs:GetWorld()) and same_object(world,pawn:GetWorld())
 end
 local function poll_scope()
  scope()
  -- Possession can change between the one-second observations.
  if owner and not owns(owner.pc,owner.pawn,owner.gs,owner.world) then clear() end
 end
 local function observe(pc,gs)
  if not valid(pc) then clear();return end
  local pawn,world=pc.Pawn,pc:GetWorld()
  if not owns(pc,pawn,gs,world) then clear();return end
  local name,rows=gs:GetFullName()
  if name:find('/Game/Maps/Community/',1,true) then
   for _,row in pairs(mapDefinitions) do
    if type(row)=='table' and type(row.world)=='string' and name:find(row.world,1,true) then rows=row.lift_zones;break end
   end
  end
  if not rows then clear();return end
  if owner and not (same_object(owner.pawn,pawn) and same_object(owner.pc,pc)
      and same_object(owner.gs,gs) and same_object(owner.world,world)) then clear() end
  if not service then
   service=assert(loadfile(path))()({valid=valid,report=report,signature=signature,scope=poll_scope,side='client'})
  end
  owner={pc=pc,pawn=pawn,gs=gs,world=world}
  service(pawn,rows)
 end
 return function(pc,gs)
  if path==nil or failed then return end
  local ok,why=pcall(observe,pc,gs)
  if not ok then
   failed=true
   pcall(clear)
   report('LIFT_ZONES_UNAVAILABLE|'..tostring(why):sub(1,400))
  end
 end
end)()

local bind_blink_movement=(function()
 local blink='BlueprintGeneratedClass /Game/Topaz/Abilities/Packs/Blink/GA_Pack_Blink.GA_Pack_Blink_C'
 local commit='/Script/GameplayAbilities.GameplayAbility:K2_CommitAbility'
 local move='/Script/Engine.Actor:K2_SetActorLocation'
 local controller,pending,installed,failed

 local function same(a,b)
  return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()
 end

 local function local_pawn(pawn)
  return valid(pawn) and valid(controller) and controller:IsLocalPlayerController()
   and not pawn:HasAuthority() and same(controller.Pawn,pawn) and same(pawn.Controller,controller)
 end

 local visuals=(function()
  local ability='/Script/GameplayAbilities.GameplayAbility:'
  local add=ability..'K2_AddGameplayCueWithParams'
  local execute=ability..'K2_ExecuteGameplayCueWithParams'
  local alpha='/Script/Valhalla.ValCharacter:GetThirdPersonCameraAlpha'
  local remote='/Script/GameplayAbilities.AbilitySystemComponent:NetMulticast_InvokeGameplayCueExecuted_WithParams'
  local startCue,endCue='GameplayCue.Blink.Start','GameplayCue.Blink.End'
  local active,replaying,installed,failed,gameplay

  local function point(value)
   return {X=value.X,Y=value.Y,Z=value.Z}
  end

  local function distance(a,b)
   return math.sqrt((a.X-b.X)^2+(a.Y-b.Y)^2+(a.Z-b.Z)^2)
  end

  local function along(value,axis)
   return value.X*axis.X+value.Y*axis.Y+value.Z*axis.Z
  end

  local function current()
   local cast=active
   if cast and os.clock()<cast.expires and local_pawn(cast.pawn)
    and same(cast.pawn.AbilitySystemComponent,cast.asc) then return cast end
   active=nil
  end

  local function hide_cue(tag)
   tag:set({TagName=FName('None')})
  end

  local function outgoing(context,tag,executed)
   local cast=replaying or active
   if not cast or not same(context:get(),cast.ability) or (not replaying and current()~=cast) then return end
   local name=tag:get().TagName:ToString()
   if name~=startCue and name~=endCue then return end
   hide_cue(tag)
   if executed and name==endCue and cast.predictionFrame and not replaying then cast.skipFlash=true end
  end

  local function local_departure(cast)
   if current()~=cast or cast.departurePlayed then return end
   replaying=cast
   local ok,reason=pcall(function()
    local params={Location=cast.origin,GameplayEffectLevel=1,AbilityLevel=1}
    cast.asc:NetMulticast_InvokeGameplayCueExecuted_WithParams({TagName=FName(startCue)},{Current=0},params)
   end)
   replaying=nil
   if ok then
    cast.departurePlayed=true
    report('BLINK_LOCAL_DEPARTURE|source=input')
   else
    report('BLINK_LOCAL_DEPARTURE_ERROR|'..tostring(reason):sub(1,400))
   end
  end

  local function pulse(cast)
   if current()~=cast or cast.finished then return end
   local pawn=cast.pawn
   local position=point(pawn:K2_GetActorLocation())
   local now=gameplay:GetTimeSeconds(pawn)
   local speed=along(pawn:GetVelocity(),cast.axis)
   local progress=along(position,cast.axis)
   local elapsed=math.max(0,now-cast.sampleTime)
   -- Movement replay can carry a skier many meters beyond the host's cue
   -- position. Count the Blink step after accounting for ordinary motion.
   local ordinary=math.max(0,speed,cast.speed)*elapsed
   cast.warp=math.max(cast.warp,progress-cast.progress-ordinary)
   cast.progress,cast.speed,cast.sampleTime=progress,speed,now
   local span=cast.departure and cast.landing and distance(cast.departure,cast.landing)
   if span and span<25 then cast.finished=true;return end
   if not span or cast.warp<span*.55 then
    ExecuteInGameThreadWithDelay(16,function()pulse(cast)end)
    return
   end
   cast.finished=true
   replaying=cast
   local ok,reason=pcall(function()
    local params={Location=position,GameplayEffectLevel=1,AbilityLevel=1}
    cast.asc:NetMulticast_InvokeGameplayCueExecuted_WithParams({TagName=FName(endCue)},{Current=0},params)
    if valid(cast.ability) and pawn:IsLocallyViewed() then cast.ability:PlayFX(cast.departure,position) end
    report('BLINK_LOCAL_ARRIVAL|source=host')
   end)
   replaying=nil
   if not ok then report('BLINK_VISUAL_REPLAY_ERROR|'..tostring(reason):sub(1,400)) end
  end

  local function incoming(context,tag,_,params)
   if replaying or not active or not same(context:get(),active.asc) then return end
   local cast=current()
   if not cast then return end
   local name=tag:get().TagName:ToString()
   if name==startCue then
    if cast.departure then hide_cue(tag);return end
    cast.departure=point(params:get().Location)
    if cast.departurePlayed then hide_cue(tag) else cast.departurePlayed=true end
   elseif name==endCue then
    hide_cue(tag)
    if cast.landing then return end
    cast.landing=point(params:get().Location)
   else
    return
   end
  end

  local function defer_flash(context)
   if not active or not active.skipFlash then return end
   local cast=current()
   if cast and same(context:get(),cast.pawn) then
    cast.skipFlash=false
    return 1
   end
  end

  local function install()
   gameplay=loaded('/Script/Engine.Default__GameplayStatics','GameplayStatics /Script/Engine.Default__GameplayStatics')
   signature(add,{{'GameplayCueTag','StructProperty',0},{'GameplayCueParameter','StructProperty',8},
    {'bRemoveOnAbilityEnd','BoolProperty',224}})
   signature(execute,{{'GameplayCueTag','StructProperty',0},{'GameplayCueParameters','StructProperty',8}})
   signature(alpha,{{'ReturnValue','FloatProperty',0}})
   signature(remote,{{'GameplayCueTag','StructProperty',0},{'PredictionKey','StructProperty',8},
    {'GameplayCueParameters','StructProperty',32}})
   local hooks={}
   local function hook(path,before,after)
    local pre,post=RegisterHook(path,before,after)
    hooks[#hooks+1]={path,pre,post}
   end
   local function noop()end
   local ok,why=pcall(function()
    hook(add,outgoing,noop)
    hook(execute,function(context,tag)outgoing(context,tag,true)end,noop)
    hook(alpha,noop,defer_flash)
    hook(remote,incoming,noop)
   end)
   if ok then return end
   for _,entry in ipairs(hooks)do UnregisterHook(table.unpack(entry))end
   error(why)
  end

  return {
   bind=function()
    if installed or failed then return end
    local ok,reason=pcall(install)
    installed,failed=ok,not ok
    if not ok then report('BLINK_VISUAL_HOOKS_UNAVAILABLE|'..tostring(reason):sub(1,400)) end
   end,
   hold=function(pawn,instance,origin,target)
    if not installed or not valid(pawn.AbilitySystemComponent) then return end
    local length=math.max(1,distance(target,origin))
    local axis={X=(target.X-origin.X)/length,Y=(target.Y-origin.Y)/length,Z=(target.Z-origin.Z)/length}
    local cast={pawn=pawn,asc=pawn.AbilitySystemComponent,ability=instance,
     origin=point(origin),
     expires=os.clock()+2.5,predictionFrame=true,axis=axis,warp=0,progress=along(origin,axis),
     speed=along(pawn:GetVelocity(),axis),sampleTime=gameplay:GetTimeSeconds(pawn)}
    active=cast
    ExecuteInGameThreadWithDelay(1,function()
     cast.predictionFrame,cast.skipFlash=false,false
     local_departure(cast)
    end)
    ExecuteInGameThreadWithDelay(1,function()pulse(cast)end)
   end,
   clear=function()active=nil end,
  }
 end)()

 local function on_commit(context)
  local ability=context:get()
  if not valid(ability) or ability:GetClass():GetFullName()~=blink or ability:K2_HasAuthority() then return end
  pending=nil
  local pawn=ability.CharCached
  if not local_pawn(pawn) or not same(pawn,ability:GetAvatarActorFromActorInfo()) then return end
  local target=ability.CurrentStepLocation
  if not target or type(target.X)~='number' or type(target.Y)~='number' or type(target.Z)~='number' then return end
  pending={pawn=pawn,ability=ability,x=target.X,y=target.Y,z=target.Z,expires=os.clock()+.1}
 end

 local function on_move(context,destination,sweep,_,teleport)
  local attempt=pending
  if not attempt then return end
  if os.clock()>attempt.expires then pending=nil;return end
  local pawn=context:get()
  if not same(pawn,attempt.pawn) or not local_pawn(pawn) or sweep:get()~=false or teleport:get()~=true then return end
  local target=destination:get()
  if target.X~=attempt.x or target.Y~=attempt.y or target.Z~=attempt.z then return end
  pending=nil
  -- Blink already submitted its target. Let the owning client's normal
  -- movement channel apply the authoritative result instead of jumping twice.
  local origin=pawn:K2_GetActorLocation()
  destination:set({X=origin.X,Y=origin.Y,Z=origin.Z})
  teleport:set(false)
  visuals.hold(pawn,attempt.ability,origin,{X=attempt.x,Y=attempt.y,Z=attempt.z})
 end

 local function install()
  signature(commit,{{'ReturnValue','BoolProperty',0}})
  signature(move,{{'NewLocation','StructProperty',0},{'bSweep','BoolProperty',24},
   {'SweepHitResult','StructProperty',32},{'bTeleport','BoolProperty',264},{'ReturnValue','BoolProperty',265}})
  local pre,post=RegisterHook(move,on_move,function()end)
  local ok,reason=pcall(RegisterHook,commit,on_commit,function()end)
  if not ok then UnregisterHook(move,pre,post);error(reason) end
 end

 return function(pc)
  if not same(pc,controller) then controller,pending=pc,nil;visuals.clear() end
  visuals.bind()
  if installed or failed then return end
  local ok,reason=pcall(install)
  installed,failed=ok,not ok
  if not ok then report('BLINK_MOVEMENT_UNAVAILABLE|'..tostring(reason):sub(1,400)) end
 end
end)()

-- Force-field styles (T3BackEndServer#338, docs/FORCE_FIELD_STYLES.md): draw each field the host spawned in its
-- map's source-game style, from the style pack the Map Tool builds out of that game's own files. The host still
-- spawns, powers and removes every field and decides who passes; this only changes how it looks. Anything
-- missing (no rows, no style, no pack, no matching gate) leaves the retail shield.
-- T3_FORCE_FIELD_STYLES_V1
-- FORCE_FIELD_STYLES_BEGIN
local force_field_styles=function(env)
 local valid,report,descriptors,load=env.valid,env.report,env.descriptors,env.load
 -- kept-object-identity: every engine object kept here for a later call goes through keep.
 local keep=env.keep or function(o) return o end
 -- force_field_style: Source Game Default is the only value; a later lobby mutator adds others (#338).
 local SETTING='source_game_default'
 -- FIX(force-field-style-ta) T3BackEndServer#1246: a TA map is drawn only through its force_field_types (TA's look
 -- is a material graph with a viewer parameter, material_kind 'graph'); a TA map without them keeps the retail
 -- shield, as an older Starter does for every TA map.
 -- FIX(force-field-graph-kind) T3BackEndServer#1246: each field is drawn by its type's kind from the map's
 -- force_field_types: 'frames' is T2's flipbook, 'graph' the source game's own material on the slab with unit UV.
 -- An unknown kind, uv or viewer parameter keeps the retail shield, so no Starter draws what it doesn't know.
 -- Depends on: client_entry.py passing force_field_types; the Map Tool copying each type's kind from its pack
 -- (validate_force_field_style.py check_map_fields); resolve() returning nil for a style not in STYLES.
 -- untyped: the kind a map with no force_field_types is drawn with. Only T2's exports predate the table.
 local STYLES={T2={untyped='frames'},TA={}}  -- Styles with a pack this Starter draws. T3 is the retail shield.
 local VIEWER_KEYS={name=true,own_team=true,other_team=true,default=true,set_on=true}
 local MATCH_CM,POLL_S,DEPTH_CM=150,0.5,6
 local decided,assets,reported={},{},{}
 local nextPoll,failed
 -- Inside a field, T2 washed the whole view in the field's colour. The slab's faces can't: its ends and floor sit
 -- behind walls ("inside is still not filled", DeadManWalking, Dec 8), so the camera fade tints the screen instead.
 local styled,inside_of,tintFailed={},nil,false
 -- FIX(force-field-viewer-parameter) T3BackEndServer#1246: a graph field's viewer parameter (TA's bBlocker) is set
 -- from the local player's team on each local spawn, as TA's ClientRestart does: own team's field own_team, the
 -- other's other_team. A field drawn later takes the value of the last spawn; before the first spawn, and for a
 -- spectator who never had a pawn, every field keeps the default. A team switch shows from the next spawn.
 -- FIX(force-field-viewer-late-team) T3BackEndServer#1246: a spawned pawn counts once its team is known: one that
 -- arrives before PlayerState.r_TeamId is 1 or 2 is looked at again on the next tick, so the fields never keep the
 -- default for that life.
 -- FIX(force-field-viewer-no-kept-material) T3BackEndServer#1248: no engine object is kept between ticks. A field's
 -- entry holds its actor's full name and address, its viewer and team, and the full name of the material drawn on
 -- it; at a spawn the live field is found again and its mesh's current material set only while it is still that
 -- material. Everything is forgotten on a world change, before the spawn is looked at, so a reused address in the
 -- next map is never written.
 -- Depends on: the PlayerController's Pawn changing on each spawn, and PlayerState.r_TeamId giving the local team;
 -- env.find('BP_Deployed_ForceField_C') and ForceFieldMesh:GetMaterial(0) returning the drawn dynamic material.
 local viewers,spawn={},{pawn=nil,team=nil}
 local function viewer_value(viewer,team)
  local at=spawn.team
  if at~=1 and at~=2 then return viewer.default end
  return at==team and viewer.own_team or viewer.other_team
 end
 local function set_viewer(material,entry)
  material:SetScalarParameterValue(FName(entry.viewer.name),viewer_value(entry.viewer,entry.team))
 end
 local function apply_viewers()
  if next(viewers)==nil then return end
  for _,actor in ipairs(env.find('BP_Deployed_ForceField_C') or {}) do
   local entry=valid(actor) and viewers[actor:GetFullName()..'|'..tostring(actor:GetAddress())]
   if entry then
    local mesh=actor.ForceFieldMesh
    local material=valid(mesh) and mesh:GetMaterial(0) or nil
    if valid(material) and material:GetFullName()==entry.material then set_viewer(material,entry) end
   end
  end
 end
 local function local_spawn(pc)
  if not valid(pc) then return end
  local ok,pawn,team=pcall(function()
   local ps=pc.PlayerState
   return pc.Pawn,valid(ps) and ps.r_TeamId or nil
  end)
  if not ok then return end
  local address=valid(pawn) and tostring(pawn:GetAddress()) or nil
  if address==spawn.pawn then return end
  if address==nil then spawn.pawn=nil return end  -- no pawn: keep the last value
  if team~=1 and team~=2 then return end  -- a team not known yet (or a spectator): look again next tick
  spawn.pawn,spawn.team=address,team
  apply_viewers()
 end
 -- A map whose own material stands in for Unreal's tonemapper (an Ascend map: it draws TA's picture) never shows
 -- the camera's fade, because Unreal mixes that in inside the colour table such a map does not use. Those maps
 -- carry a parameter collection their material reads (Tribes3MapTool environment_ue5.py, MPC_ViewFade), so the
 -- fade is set there too, the same colour and amount. Any other map has no collection and needs nothing.
 local fadedMap,mapFadeFailed
 local function map_fade(pc,amount,colour)
  local id=valid(pc) and pc:GetFullName():match('/Game/Maps/Community/([%w_]+)/')
  if not id then return end
  local collection=env.object('/Game/Community/'..id..'/Environment/MPC_ViewFade.MPC_ViewFade')
  if not valid(collection) then return end
  env.library():SetVectorParameterValue(pc,collection,FName('ViewFade'),{R=colour.R,G=colour.G,B=colour.B,A=amount})
  return true
 end

 local function map_row(gs)
  local name=gs:GetFullName()
  if not name:find('/Game/Maps/Community/',1,true) then return nil end
  for _,row in pairs(descriptors) do
   if type(row)=='table' and type(row.world)=='string' and name:find(row.world,1,true) then return row end
  end
 end
 -- The setting, then the map's source game, then the retail shield.
 local function resolve(row)
  if SETTING~='source_game_default' then return nil end
  local style=row.force_field_source
  if type(style)~='string' or not STYLES[style] or type(row.force_fields)~='table' then return nil end
  return style
 end
 -- How a field type is drawn: 'frames', or 'graph' with its viewer parameter; nil keeps the retail shield.
 local function kind_of(row,style,gate)
  local types=row.force_field_types
  if types==nil then return STYLES[style].untyped end
  local entry=type(types)=='table' and types[gate.field_type]
  if type(entry)~='table' then return nil end
  if entry.material_kind=='frames' then return 'frames' end
  if entry.material_kind~='graph' or entry.uv~='unit' then return nil end
  local viewer=entry.viewer_parameter
  if viewer==nil then return 'graph' end
  if type(viewer)~='table' or viewer.set_on~='local_spawn' or type(viewer.name)~='string'
     or not viewer.name:match('^[A-Za-z][A-Za-z0-9_]*$') then return nil end
  for key in pairs(viewer) do if not VIEWER_KEYS[key] then return nil end end
  for _,key in ipairs({'own_team','other_team','default'}) do
   local v=viewer[key]
   if type(v)~='number' or v~=v or math.abs(v)>1000 then return nil end
  end
  return 'graph',viewer
 end
 local function pack_asset(style,name)
  local path='/Game/Community/ForceFieldStyle'..style..'/'..name..'.'..name
  -- kept-object-identity: a cached asset that is no longer the one loaded is loaded again by its path.
  if assets[path]==nil or (assets[path] and not valid(assets[path])) then
   local ok,found=pcall(load,path)
   assets[path]=ok and valid(found) and keep(found) or false
   if not assets[path] and not reported[path] then
    reported[path]=true
    report('FORCE_FIELD_STYLE_MISSING|asset='..path)
   end
  end
  return assets[path] or nil
 end
 local function gate_for(rows,location)
  local best,nearest
  for _,row in ipairs(rows) do
   local p=type(row)=='table' and row.position_cm
   if type(p)=='table' and type(p[1])=='number' and type(p[2])=='number' and type(row.field_type)=='string'
      and row.field_type:match('^[a-z][a-z0-9_]*$') then
    local d=math.sqrt((p[1]-location.X)^2+(p[2]-location.Y)^2)
    if d<=MATCH_CM and (not nearest or d<nearest) then best,nearest=row,d end
   end
  end
  return best
 end
 local function draw(style,actor,gate,kind,viewer)
  local box,mesh=actor.Box,actor.ForceFieldMesh
  if not valid(box) or not valid(mesh) or (kind~='frames' and kind~='graph') then return false end
  local parent=pack_asset(style,'MI_'..gate.field_type)
  local slab=parent and pack_asset(style,'SM_ForceFieldSlab')
  if not slab then return false end
  local clone=env.library():CreateDynamicMaterialInstance(mesh,parent,FName('None'),0)
  if not valid(clone) then return false end
  local extent=box:GetScaledBoxExtent()
  if kind=='frames' then
   clone:SetScalarParameterValue(FName('FieldWidthM'),2*extent.Y/100)
   clone:SetScalarParameterValue(FName('FieldHeightM'),2*extent.Z/100)
  elseif viewer then  -- graph, unit UV: the slab face's own 0..1 runs across the field, so nothing is sized
   local entry={viewer=viewer,team=gate.team,material=clone:GetFullName()}
   set_viewer(clone,entry)
   viewers[actor:GetFullName()..'|'..tostring(actor:GetAddress())]=entry
  end
  mesh:SetStaticMesh(slab)
  mesh:SetMaterial(0,clone)
  -- The slab is a 100 cm cube centred on its origin: fill the field's own box, whatever the mesh's parent.
  mesh:K2_SetWorldLocationAndRotation(box:K2_GetComponentLocation(),box:K2_GetComponentRotation(),false,{},false)
  -- Tribes 2's field is a box as deep as its scale says (half_depth_cm); a row without it keeps a thin slab.
  local depth=gate.half_depth_cm
  depth=type(depth)=='number' and depth>0 and depth<=1000 and 2*depth or DEPTH_CM
  mesh:SetWorldScale3D({X=depth/100,Y=2*extent.Y/100,Z=2*extent.Z/100})
  -- The screen tint inside uses the field's own colour and translucency (T2's scene x (1 - t) + colour x t).
  local got,amount,colour=pcall(function()
   return clone:K2_GetScalarParameterValue(FName('Translucency')),clone:K2_GetVectorParameterValue(FName('Colour'))
  end)
  if got and type(amount)=='number' and amount>0 and amount<1 and type(colour)=='table' then
   styled[actor:GetFullName()..'|'..tostring(actor:GetAddress())]={actor=keep(actor),mesh=keep(mesh),gate=gate,amount=amount,
    colour={R=colour.R,G=colour.G,B=colour.B,A=1}}
  end
  return true
 end
 -- FIX(force-field-style-tilted-inside) T3BackEndServer#1246: a tilted field's row (TA's Bella Omega fields are
 -- rolled -39.4 degrees) carries pitch_degrees and roll_degrees; the tint inside is measured in the field's own frame,
 -- so the tint and the hidden slab follow the tilted field. A row without them is measured on yaw as before.
 -- Depends on: the host's powered_shields.lua posing the field as quaternion(pitch,yaw,roll) about position_cm
 -- (client-field-full-rotation); tools/validate_force_field_style.py accepting both keys.
 local function turn(pitch,yaw,roll)
  local p,y,r=math.rad(pitch)*.5,math.rad(yaw)*.5,math.rad(roll)*.5
  local sp,cp,sy,cy,sr,cr=math.sin(p),math.cos(p),math.sin(y),math.cos(y),math.sin(r),math.cos(r)
  -- The conjugate of the field's rotation takes a world offset into the field's own axes.
  return -(cr*sp*sy-sr*cp*cy),-(-cr*sp*cy-sr*cp*sy),-(cr*cp*sy-sr*sp*cy),cr*cp*cy+sr*sp*sy
 end
 local function local_offset(gate,dx,dy,dz)
  local qx,qy,qz,qw=turn(gate.pitch_degrees or 0,gate.yaw_degrees,gate.roll_degrees or 0)
  local tx,ty,tz=2*(qy*dz-qz*dy),2*(qz*dx-qx*dz),2*(qx*dy-qy*dx)
  return dx+qw*tx+qy*tz-qz*ty,dy+qw*ty+qz*tx-qx*tz,dz+qw*tz+qx*ty-qy*tx
 end
 -- FIX(force-field-ta-box-match) #753: a tilted field's actor root can be metres from its centre in XY.
 -- Match one TA gate by the live box. A weakened field keeps its bottom and loses half its height.
 -- Depends on: powered_shields.create placing the box along the gate's up axis and the exported style rows
 -- carrying the same centre, rotation and half extents. Keep legacy T2 matching separate.
 local SAME_TURN=math.cos(math.rad(1)*.5)
 local function ta_gate(rows,actor)
  if valid(actor:GetOwner()) or valid(actor:GetInstigator()) then return false end
  local box=actor.Box
  if not valid(box) or not valid(actor.ForceFieldMesh) then return end
  local centre,extent,rot=box:K2_GetComponentLocation(),box:GetScaledBoxExtent(),box:K2_GetComponentRotation()
  local x,y,z,w=turn(rot.Pitch,rot.Yaw,rot.Roll)
  local team,matched=actor:GetTeamId(),nil
  for _,gate in ipairs(rows) do
   local p=type(gate)=='table' and gate.position_cm
   local h=p and gate.half_size_cm
   if type(p)=='table' and type(h)=='table' and gate.team==team and (team==1 or team==2)
      and type(gate.field_type)=='string' and gate.field_type:match('^[a-z][a-z0-9_]*$')
      and type(p[1])=='number' and type(p[2])=='number' and type(p[3])=='number'
      and type(h[1])=='number' and type(h[2])=='number' and type(gate.yaw_degrees)=='number'
      and type(gate.pitch_degrees or 0)=='number' and type(gate.roll_degrees or 0)=='number'
      and math.abs(h[1]-extent.Y)<=3 then
    local a,b,c,d=turn(gate.pitch_degrees or 0,gate.yaw_degrees,gate.roll_degrees or 0)
    local across,along,up=local_offset(gate,centre.X-p[1],centre.Y-p[2],centre.Z-p[3])
    if math.abs(a*x+b*y+c*z+d*w)>=SAME_TURN and math.abs(across)<=3 and math.abs(along)<=3
       and ((math.abs(h[2]-extent.Z)<=3 and math.abs(up)<=3)
         or (math.abs(h[2]*.5-extent.Z)<=3 and math.abs(up+h[2]*.5)<=3)) then
     if matched then return end
     matched=gate
    end
   end
  end
  return matched
 end
 -- Whether a point is inside a field's own box, from its row: across its depth, along its width, within its height.
 local function contains(gate,p)
  local point,half=gate.position_cm,gate.half_size_cm
  if type(point)~='table' or type(half)~='table' or type(gate.yaw_degrees)~='number' then return false end
  local depth=gate.half_depth_cm
  depth=type(depth)=='number' and depth>0 and depth<=1000 and depth or DEPTH_CM/2
  local pitch,roll=gate.pitch_degrees,gate.roll_degrees
  if (type(pitch)=='number' and pitch~=0) or (type(roll)=='number' and roll~=0) then
   local across,along,up=local_offset(gate,p.X-point[1],p.Y-point[2],p.Z-point[3])
   return math.abs(across)<=depth and math.abs(along)<=half[1] and math.abs(up)<=half[2]
  end
  local yaw=math.rad(gate.yaw_degrees)
  local dx,dy=p.X-point[1],p.Y-point[2]
  return math.abs(dx*math.cos(yaw)+dy*math.sin(yaw))<=depth and math.abs(-dx*math.sin(yaw)+dy*math.cos(yaw))<=half[1]
     and math.abs(p.Z-point[3])<=half[2]
 end
 local function leave(camera)
  if not inside_of then return end
  if valid(inside_of.mesh) then inside_of.mesh:SetVisibility(true,false) end
  if valid(camera) then camera:StopCameraFade() end
  if fadedMap then
   local pc=fadedMap
   fadedMap=nil
   local ok,why=pcall(map_fade,pc,0,{R=0,G=0,B=0})
   if not ok and not mapFadeFailed then
    mapFadeFailed=true;report('FORCE_FIELD_MAP_FADE_FAILED|'..tostring(why):sub(1,300))
   end
  end
  inside_of=nil
 end
 local function tint(pc)
  if tintFailed or not valid(pc) then return end
  local ok,why=pcall(function()
   local camera=pc.PlayerCameraManager
   if not valid(camera) then return end
   local eye,found=camera:GetCameraLocation(),nil
   for _,entry in pairs(styled) do
    if valid(entry.actor) and contains(entry.gate,eye) then found=entry break end
   end
   if found==inside_of then return end
   leave(camera)
   if not found then return end
   camera:SetManualCameraFade(found.amount,found.colour,false)
   -- The map's own fade never stops the tint: a map it fails on keeps Unreal's, which is all it had before.
   local ok,set=pcall(map_fade,pc,found.amount,found.colour)
   if ok and set then fadedMap=keep(pc)
   elseif not ok and not mapFadeFailed then
    mapFadeFailed=true;report('FORCE_FIELD_MAP_FADE_FAILED|'..tostring(set):sub(1,300))
   end
   -- The slab's faces would tint a second time, so it hides while the whole view is tinted.
   if valid(found.mesh) then found.mesh:SetVisibility(false,false) end
   inside_of=found
   report('FORCE_FIELD_INSIDE|gate='..tostring(found.gate.id))
  end)
  if not ok then tintFailed=true;report('FORCE_FIELD_INSIDE_TINT_FAILED|'..tostring(why):sub(1,300)) end
 end
 -- The host spawns a map's gates itself (powered_shields.lua) and sets their team colours and deploy animation on its
 -- own copy only, so a client kept the bare mesh: an untextured thin line (TWL Minotaur, DeadManWalking, Dec 8). A
 -- field a player deploys has an owner and runs that path on every machine, so it is left alone.
 local function show_retail(actor)
  local owned,skip=pcall(function() return valid(actor:GetOwner()) or valid(actor:GetInstigator()) end)
  if not owned or skip then return end
  local ok,why=pcall(function()
   actor:UpdateTeamColors()
   actor:StartForceFieldAnimIn()
   local mesh=actor.ForceFieldMesh
   if valid(mesh) then mesh:SetVisibility(true,true) end
  end)
  -- FIX(force-field-retail-scale) T3BackEndServer#1246: the line names how far the host stretched the stock field, so
  -- an oversized retail field (Bella Omega's 63 x 23 m: x15.85 by x7.06) shows in the log.
  -- Depends on: powered_shields.lua sizing a field by its actor scale (Y width, Z height).
  local scaled,scale=pcall(function() local s=actor:GetActorScale3D() return ('%.2f,%.2f,%.2f'):format(s.X,s.Y,s.Z) end)
  if ok then report('FORCE_FIELD_RETAIL_SHOWN|actor='..actor:GetFullName():sub(1,200)..'|scale='..(scaled and scale or '?'))
  else report('FORCE_FIELD_RETAIL_FAILED|'..tostring(why):sub(1,300)) end
 end

 local worldKey
 return function(gs,pc)
  if failed or not valid(gs) then return end
  -- force-field-viewer-no-kept-material: a new map (a new game state) forgets every field of the last one.
  local key=gs:GetFullName()..'|'..tostring(gs:GetAddress())
  if key~=worldKey then
   worldKey=key
   viewers,styled,decided,spawn={},{},{},{pawn=nil,team=nil}
   inside_of,fadedMap,nextPoll=nil,nil,nil
  end
  local spawned,why=pcall(local_spawn,pc)
  if not spawned and not spawn.failed then spawn.failed=true;report('FORCE_FIELD_VIEWER_FAILED|'..tostring(why):sub(1,300)) end
  tint(pc)
  local now=env.now()
  if nextPoll and now<nextPoll then return end
  nextPoll=now+POLL_S
  local ok,why=pcall(function()
   local row=map_row(gs)
   local style=row and resolve(row)
   local present={}
   for _,actor in ipairs(env.find('BP_Deployed_ForceField_C') or {}) do
    if valid(actor) then
     local key=actor:GetFullName()..'|'..tostring(actor:GetAddress())
     present[key]=true
     -- FIX(force-field-ta-late-replication) #753: a late join can see the actor before its team, box or mesh.
     -- Depends on: the normal half-second field poll pruning missing actors and clearing decisions on world change.
     -- Show retail once while waiting. Retry only the live match, never the animation or a completed draw.
     if decided[key]~=true then
      local waiting=decided[key]=='waiting'
      decided[key]=true
      local gate
      if style=='TA' then
       local ok,found=pcall(ta_gate,row.force_fields,actor)
       if not ok or found==nil then decided[key]='waiting' else gate=found end
      elseif style then
       gate=gate_for(row.force_fields,actor:K2_GetActorLocation())
      end
      local kind,viewer
      if gate then kind,viewer=kind_of(row,style,gate) end
      if gate and kind and draw(style,actor,gate,kind,viewer) then
       report('FORCE_FIELD_STYLED|style='..style..'|gate='..tostring(gate.id)..'|type='..gate.field_type..'|kind='..kind)
      elseif not waiting then
       show_retail(actor)
      end
     end
    end
   end
   for key in pairs(decided) do if not present[key] then decided[key]=nil end end
   for key in pairs(viewers) do if not present[key] then viewers[key]=nil end end
   for key,entry in pairs(styled) do
    if not present[key] then
     if inside_of==entry then leave(valid(pc) and pc.PlayerCameraManager or nil) end
     styled[key]=nil
    end
   end
  end)
  if not ok then failed=true;report('FORCE_FIELD_STYLES_UNAVAILABLE|'..tostring(why):sub(1,400)) end
 end
end
-- FORCE_FIELD_STYLES_END
-- Who may pass a map's powered field, and how it slows them (T3BackEndServer#338). The host sets the field's
-- blocking and slows pawns only on its own copy: collision settings don't replicate, and a server-only velocity
-- cap fights the player's predicted movement. So the client's copy blocked nobody (enemies ran ahead and were
-- snapped back, "rollercoaster jitter only on enemy side") and the slow snapped back ("jitter and snap back" on
-- TWL Minotaur, DeadManWalking, Dec 8). This applies the host's rules to the client's copy of each host-spawned
-- field and slows the local pawn the way the host does; the host takes this client's position inside a slow field.
-- T3_FORCE_FIELD_ACCESS_V1
-- FORCE_FIELD_ACCESS_BEGIN
local force_field_access=function(env)
 local valid,report,descriptors=env.valid,env.report,env.descriptors
 -- FIX(force-field-client-rules) T3BackEndServer#995: the lobby's rules (env.rules, filled from the host's
 -- T3ForceFieldRulesV1 notice) override each row as on the host, and a field that stops shots gets the host's Box
 -- responses, so this client predicts what the host enforces and an owner doesn't rubber-band at the field.
 -- Depends on: host powered_shields.lua effective() and create() (passable, shots; ECC_Pawn 2, explosion 15).
 local rules=env.rules or {}
 local applied
 local function effective(gate)
  local row={}
  for key,value in pairs(gate) do row[key]=value end
  row.passable=rules.players or gate.passable or 'team'
  row.shots=rules.shots or gate.shots or 'all'
  row.flags=rules.flags or gate.flags or 'blocked'
  row.vehicles=(rules.players~=nil or gate.vehicles=='players') and 'players' or nil
  return row
 end
 local MATCH_CM=150
 -- The host's slow (host/lua/powered_shields.lua): the same zone and rule. Tribes 2's PhysicalZone multiplied the
 -- velocity of anything inside by velocityMod (0.1) every 32 ms tick; each step here does the same for its own
 -- interval. Nobody is held below 100 cm/s, so a field can always be crossed.
 local SLOW_MS,T2_TICK_MS,SLOW_FLOOR_CM_S=25,32,100
 local CAPSULE_RADIUS_CM,CAPSULE_HALF_HEIGHT_CM=42,96
 local SLOW_DEPTH_CM,SLOW_REACH_CM=120,120
 local fields,failed,slowing,looping,reported={},false,{},false,{}
 local pawnRef
 local function permits(gate,team)
  local passable=gate.passable or 'team'
  if passable=='all' then return true end
  if passable=='none' then return false end
  if passable=='enemy' then return team~=gate.team end
  return team==gate.team
 end
 local function map_row(gs)
  local name=gs:GetFullName()
  if not name:find('/Game/Maps/Community/',1,true) then return nil end
  for _,row in pairs(descriptors) do
   if type(row)=='table' and type(row.world)=='string' and name:find(row.world,1,true) then return row end
  end
 end
 -- FIX(upright-field-team) #1143, #1171: match an upright field as its team and position arrive.
 -- Depends on: upright actors sharing the gate's X and Y and the field poll dropping absent actors.
 local POSITION_POLL_S=0.25
 local waiting,fieldGates={}
 local function upright_gate(gates,actor,key)
  local last,now=waiting[key],os.clock()
  -- A nearby field can get its team on the very next tick. Distant actors only need a periodic check.
  if last and now<last.retry and not last.watchTeam then return end
  local team=actor:GetTeamId()
  if last and now<last.retry and team==last.team then return end
  local location=actor:K2_GetActorLocation()
  if last and last.team==team and last.x==location.X and last.y==location.Y then
   last.retry=now+POSITION_POLL_S
   return
  end
  local unknown=team~=1 and team~=2
  local best,nearest,nearTeam
  for _,gate in ipairs(gates) do
   local p=type(gate)=='table' and gate.position_cm
   if type(p)=='table' and type(p[1])=='number' and type(p[2])=='number' and (gate.team==team or unknown) then
    local d=math.sqrt((p[1]-location.X)^2+(p[2]-location.Y)^2)
    if d<=MATCH_CM then
     if gate.team==team and (not nearest or d<nearest) then best,nearest=gate,d end
     if gate.team==1 or gate.team==2 then nearTeam=true end
    end
   end
  end
  if not best then
   -- Give a newly arrived team field one quick confirmation, then only rescan gates for changed values.
   waiting[key]={team=team,x=location.X,y=location.Y,watchTeam=unknown and nearTeam,
                 retry=not last and not unknown and now or now+POSITION_POLL_S}
   return
  end
  waiting[key]=nil
  if not valid(actor) or actor:GetTeamId()~=team or actor:HasAuthority()
     or actor:GetFullName()..'|'..tostring(actor:GetAddress())~=key or not valid(actor.Box)
     or valid(actor:GetOwner()) or valid(actor:GetInstigator()) then return end
  return best
 end
 local function usable(value,default)
  return type(value)=='number' and value==value and value>0 and value<1000 and value or default
 end
 -- FIX(slow-field-crossing) T3BackEndServer#1496: a fast body can pass the entire zone between polls.
 -- Depends on: consecutive positions of the same body and movement, in the same active field.
 -- Use the same 50 ms speed threshold on both sides, even on the 25 ms client. Count the
 -- fraction inside on entry and exit too, or a client sampling halfway charges a whole tick.
 local function clip_axis(a,d,lo,hi,first,last)
  if math.abs(d)<1e-9 then
   if a<lo or a>hi then return 1,0 end
   return first,last
  end
  local u,v=(lo-a)/d,(hi-a)/d
  return math.max(first,math.min(u,v)),math.min(last,math.max(u,v))
 end
 local function slow_zone(gate,p,radius,height,weak,margin,old,velocity,ms,sample)
  local o,e=gate.position_cm,gate.half_size_cm
  local yaw=math.rad(gate.yaw_degrees)
  local c,s=math.cos(yaw),math.sin(yaw)
  local x,y,z=p.X-o[1],p.Y-o[2],p.Z-o[3]
  local across,along=x*c+y*s,-x*s+y*c
  local depth=(gate.half_depth_cm or SLOW_DEPTH_CM)+radius+margin
  local width=e[1]+radius+margin
  local bottom,top=-e[2]-height-margin,(weak and 0 or e[2])+height+margin
  local inside=math.abs(across)<=depth and math.abs(along)<=width and z>=bottom and z<=top
  local sampled=inside and 1 or 0
  if not old then return inside,sampled end
  local dx,dy,dz=p.X-old.X,p.Y-old.Y,p.Z-old.Z
  local vx,vy=dx*c+dy*s,-dx*s+dy*c
  if math.abs(across)>depth+math.abs(vx) then return false,0 end
  -- An intermediate client poll can already have reduced this body's speed. Count a
  -- straight pass by distance at entry speed so that subdividing it doesn't charge
  -- extra time. Stop on reversal, a stationary sample or after half a second.
  local rate,age=nil,0
  if old.rate and old.rate*vx>0 and old.age<500 then
   rate,age=old.rate,old.age+ms
  elseif not old.inside and vx~=0 then
   local entry=old.vx*c+old.vy*s
   local observed=vx*1000/ms
   if entry*vx>0 and math.abs(entry)>math.abs(observed) then observed=entry end
   if math.abs(observed)*0.05>2*depth then rate=observed end
  end
  if not rate and (inside or old.inside) then return inside,sampled end
  -- Avoid joining a respawn, correction or teleport across the map. Allow a late poll
  -- and the pre-slow velocity on departure. This never authorizes a position change.
  local dot=dx*velocity.X+dy*velocity.Y+dz*velocity.Z
  if dot>0 then dot=math.max(dot,dx*old.vx+dy*old.vy+dz*old.vz) end
  if not (dot>0 and dot<math.huge and dx*dx+dy*dy+dz*dz<=2*dot*ms/1000) then return inside,sampled end
  local first,last=clip_axis(across-vx,vx,-depth,depth,0,1)
  first,last=clip_axis(along-vy,vy,-width,width,first,last)
  first,last=clip_axis(z-dz,dz,bottom,top,first,last)
  if inside and rate then sample.rate,sample.age=rate,age end
  local elapsed=rate and math.min(1,vx*1000/(rate*ms)) or 1
  return inside,math.max(0,last-first)*elapsed
 end

 local samples={}
 local function slow_step(pc)
  local previous=samples
  samples={}
  local pawn=valid(pc) and pc.Pawn or nil
  if not valid(pawn) or tostring(pawn:GetAddress())~=pawnRef then return end
  local team,kind=pawn_team(pawn)
  if kind~='body' then return end
  local movement,capsule=pawn.CharacterMovement,pawn.CapsuleComponent
  if not valid(movement) then return end
  local key=movement.GetAddress and movement:GetAddress() or movement
  local p=pawn:K2_GetActorLocation()
  local v=movement.Velocity
  local incoming={X=v.X,Y=v.Y,Z=v.Z}
  for _,entry in ipairs(slowing) do
   local gate=entry.gate
   if valid(entry.actor) and permits(gate,team) and not samples[gate] and type(gate.position_cm)=='table'
      and type(gate.half_size_cm)=='table' and type(gate.yaw_degrees)=='number' then
    local radius,height=0,SLOW_REACH_CM
    if type(gate.half_depth_cm)=='number' then
     local ok,r,h=pcall(function()
      return capsule:GetScaledCapsuleRadius(),capsule:GetScaledCapsuleHalfHeight()
     end)
     radius,height=usable(ok and r,CAPSULE_RADIUS_CM),usable(ok and h,CAPSULE_HALF_HEIGHT_CM)
    end
    local old=previous[gate]
    if old and (old.key~=key or old.pawn~=pawnRef or old.team~=team) then old=nil end
    samples[gate]={X=p.X,Y=p.Y,Z=p.Z,pawn=pawnRef,key=key,team=team,
                   vx=incoming.X,vy=incoming.Y,vz=incoming.Z}
    local present,portion=slow_zone(gate,p,radius,height,false,0,old,incoming,SLOW_MS,samples[gate])
    samples[gate].inside=present
    local v=movement.Velocity
    local speed=math.sqrt(v.X*v.X+v.Y*v.Y+v.Z*v.Z)
    if portion>0 and speed>SLOW_FLOOR_CM_S and speed<math.huge then
     local k=math.max(gate.slow^(portion*SLOW_MS/T2_TICK_MS),SLOW_FLOOR_CM_S/speed)
     movement.Velocity={X=v.X*k,Y=v.Y*k,Z=v.Z*k}
     if not reported[gate] then
      reported[gate]=true
      report('FORCE_FIELD_SLOW|gate='..tostring(gate.id)..'|velocity_mod='..tostring(gate.slow))
     end
    end
   end
  end
 end
 -- The 1 s client tick is too slow to catch a pawn crossing a field, so slowing runs on its own short loop
 -- while this player has a field that slows them.
 local function loop(pc)
  if looping then return end
  looping=true
  local function step()
   if failed or #slowing==0 or not pawnRef or not valid(pc) then looping,samples=false,{} return end
   local ok,why=pcall(function() env.scope() slow_step(pc) end)
   if not ok then
    failed,looping=true,false
    report('FORCE_FIELD_SLOW_UNAVAILABLE|'..tostring(why):sub(1,400))
    return
   end
   env.schedule(SLOW_MS,step)
  end
  env.schedule(SLOW_MS,step)
 end
 -- The host's blocker (powered_shields.lua create): blocks pawns only, queries only, off for 'all'.
 -- FIX(force-field-flag-block) T3BackEndServer#1001 [MUST STAY ACTIVE]: as the host, a field
 -- blocks each flag sphere's own object type (read from this client's flags every tick, never guessed or cached as a
 -- failure) unless its row or the lobby lets flags pass, and takes part in physics so a simulated flag is stopped too.
 -- The box's side is harmless on its own, so a type is blocked as soon as it is seen, whatever the flag answers
 -- (at home, carried or loose); the host reports a loose flag that ignores the box. The client predicts what the host
 -- enforces.
 -- Depends on: host powered_shields.lua block_flags (the same refusals: Pawn on a field everyone passes, the
 -- explosion channel 15, and the disc 1 or mortar 23 on a field that passes shots) and TopPickup_Flag's CollisionComp
 -- root.
 local SHOT_CHANNELS={[1]='disc',[23]='mortar'}
 local function flag_once(entry,key,line)
  entry.flagReported=entry.flagReported or {}
  if entry.flagReported[key] then return end
  entry.flagReported[key]=true
  report(line)
 end
 local function block_flags(entry)
  local gate=entry.gate
  if gate.flags~='blocked' then return end
  local ok,flags=pcall(env.find,'TopPickup_Flag')
  if not ok then
   flag_once(entry,'read','FORCE_FIELD_FLAG_UNBLOCKED|gate='..tostring(gate.id)..'|read_failed|'..tostring(flags):sub(1,200))
   return
  end
  entry.flagChannels=entry.flagChannels or {}
  for _,flag in ipairs(flags or {}) do
   -- A flag that can't be read this tick (mid-reset) is read again next tick; it never stops the mirror.
   local read,channel=pcall(function()
    local root=valid(flag) and flag.CollisionComp
    if valid(root) and root:GetAddress()==flag.RootComponent:GetAddress() then return root:GetCollisionObjectType() end
   end)
   if not read then
    flag_once(entry,'read','FORCE_FIELD_FLAG_UNBLOCKED|gate='..tostring(gate.id)..'|read_failed|'..tostring(channel):sub(1,200))
   elseif type(channel)=='number' and channel%1==0 and channel>=0 and channel<32 and entry.flagChannels[channel]==nil then
    local why=(channel==2 and gate.passable=='all' and 'conflict_pawn') or (channel==15 and 'conflict_explosion')
     or (gate.shots~='none' and SHOT_CHANNELS[channel] and 'conflict_shots_'..SHOT_CHANNELS[channel]) or nil
    if why then
     entry.flagChannels[channel]=false
     report('FORCE_FIELD_FLAG_UNBLOCKED|gate='..tostring(gate.id)..'|channel='..channel..'|'..why)
    else
     entry.actor.Box:SetCollisionResponseToChannel(channel,2)
     entry.flagChannels[channel]=true
    end
   end
  end
 end
 local function configure(entry)
  local box,gate=entry.actor.Box,entry.gate
  -- FIX(neutral-field-depth) #963: Match the authored world depth without stretching the other axes.
  -- Depends on: the validated neutral rows from client_entry.py and the replicated field scale.
  if gate.team==0 and gate.half_depth_cm then
   local scaled=box:GetScaledBoxExtent().X
   local extent=box:GetUnscaledBoxExtent()
   assert(scaled>0 and extent.X>0,'neutral_field_invalid_box_scale')
   box:SetBoxExtent({X=gate.half_depth_cm*(extent.X/scaled),Y=extent.Y,Z=extent.Z},false)
  end
  box:SetCollisionObjectType(0)
  if gate.shots=='none' then
   box:SetCollisionResponseToAllChannels(2)
   box:SetCollisionResponseToChannel(15,0)
  else
   box:SetCollisionResponseToAllChannels(0)
  end
  local stops=not (gate.passable=='all' and gate.shots~='none')
  local stands=stops or gate.flags=='blocked'
  box:SetCollisionResponseToChannel(2,(gate.passable=='all' and stands) and 0 or 2)
  box:SetCollisionEnabled(gate.flags=='blocked' and 3 or stops and 1 or 0)
  entry.flagChannels,entry.flagReported=nil,nil
  block_flags(entry)
  report('FORCE_FIELD_ACCESS|gate='..tostring(gate.id)..'|passable='..tostring(gate.passable or 'team')
         ..'|slow='..tostring(gate.slow or 'none')..(gate.shots=='none' and '|shots=none' or '')
         ..(gate.flags=='blocked' and '|flags=blocked' or ''))
 end
 -- FIX(vehicle-force-field-pass) T3BackEndServer#995 [MUST STAY ACTIVE]: the fields this client's
 -- vehicle sweep leaves out, as the
 -- host's powered_shields vehicle_ignores: every field the vehicle's team may pass, and any the hull is inside while
 -- the move never heads toward that field's centre on any axis (leave through the nearer side, never drive through).
 -- Depends on: the shared vehicle_ground.lua appending env.fieldIgnores to its ActorsToIgnore, and client.lua handing
 -- this to the vehicle runtime with the vehicle's fleet team, which is every occupant's only while the host's seat rules
 -- keep anyone of another team off a vehicle (vehicle_host.lua riding(), guarded on the backend).
 local function quaternion(r)
  local p,y,w=math.rad(r.Pitch)*.5,math.rad(r.Yaw)*.5,math.rad(r.Roll)*.5
  local sp,cp,sy,cy,sr,cr=math.sin(p),math.cos(p),math.sin(y),math.cos(y),math.sin(w),math.cos(w)
  return {X=cr*sp*sy-sr*cp*cy,Y=-cr*sp*cy-sr*cp*sy,Z=cr*cp*sy-sr*sp*cy,W=cr*cp*cy+sr*sp*sy}
 end
 local function unrotate(q,v)
  local x,y,z,w=-q.X,-q.Y,-q.Z,q.W
  local tx,ty,tz=2*(y*v[3]-z*v[2]),2*(z*v[1]-x*v[3]),2*(x*v[2]-y*v[1])
  return {v[1]+w*tx+y*tz-z*ty,v[2]+w*ty+z*tx-x*tz,v[3]+w*tz+x*ty-y*tx}
 end
 local function leaving(q,l,delta)
  if not delta then return false end
  local d=unrotate(q,{delta.X or 0,delta.Y or 0,delta.Z or 0})
  for k=1,3 do if d[k]*l[k]<0 then return false end end
  return true
 end
 function env.vehicle_ignores(team,boxes,delta)
  local out={}
  if team~=1 and team~=2 then return out end
  for _,entry in pairs(fields) do
   if entry and entry.gate.vehicles=='players' and valid(entry.actor) and valid(entry.actor.Box) then
    if permits(entry.gate,team) then
     out[#out+1]=entry.actor
    else
     local box=entry.actor.Box
     local c,e,q=box:K2_GetComponentLocation(),box:GetScaledBoxExtent(),quaternion(box:K2_GetComponentRotation())
     local inside
     for _,hull in ipairs(boxes or {}) do
      local p,x=hull.component:K2_GetComponentLocation(),hull.extent
      local reach=math.sqrt(x.X*x.X+x.Y*x.Y+x.Z*x.Z)
      local l=unrotate(q,{p.X-c.X,p.Y-c.Y,p.Z-c.Z})
      if math.abs(l[1])<=e.X+reach and math.abs(l[2])<=e.Y+reach and math.abs(l[3])<=e.Z+reach then
       if not leaving(q,l,delta) then inside=false;break end
       inside=true
      end
     end
     if inside then out[#out+1]=entry.actor end
    end
   end
  end
  return out
 end
 -- FIX(tilted-field-access) #1128: match one field by the live box in the gate's frame, including the
 -- half-height stage with the same bottom. A field can arrive before its team or box is ready.
 -- Depends on: powered_shields.create placing the box at the declared pose and client_entry keeping shield_access.
 local SAME_TURN=math.cos(math.rad(1)*.5)
 local function posed_gate(gates,actor)
  local box,team=actor.Box,actor:GetTeamId()
  local c,e,q=box:K2_GetComponentLocation(),box:GetScaledBoxExtent(),quaternion(box:K2_GetComponentRotation())
  if not (e.Y>0 and e.Z>0) then return end
  local matched
  for _,gate in ipairs(gates) do
   local p,h=gate.position_cm,gate.half_size_cm
   if gate.team==team and math.abs(e.Y-h[1])<=3 then
    local turn=quaternion({Pitch=gate.pitch_degrees or 0,Yaw=gate.yaw_degrees,Roll=gate.roll_degrees or 0})
    local alignment=math.abs(turn.X*q.X+turn.Y*q.Y+turn.Z*q.Z+turn.W*q.W)
    local offset=unrotate(turn,{c.X-p[1],c.Y-p[2],c.Z-p[3]})
    if alignment>=SAME_TURN and math.abs(offset[1])<=3 and math.abs(offset[2])<=3
       and ((math.abs(e.Z-h[2])<=3 and math.abs(offset[3])<=3)
         or (gate.on_power_loss=='weaken' and math.abs(e.Z-h[2]*.5)<=3 and math.abs(offset[3]+h[2]*.5)<=3)) then
     if matched then return end
     matched=gate
    end
   end
  end
  if matched and valid(actor) and actor:GetTeamId()==team and not actor:HasAuthority()
     and not valid(actor:GetOwner()) and not valid(actor:GetInstigator()) then return matched end
 end
 local function gate_for(gates,actor,key)
  if waiting[key] then return upright_gate(gates,actor,key) end
  for _,gate in ipairs(gates) do
   if (gate.pitch_degrees or 0)~=0 or (gate.roll_degrees or 0)~=0 then
    -- Consider upright neighbours too. Only remember a positive match while the pose is arriving.
    return posed_gate(gates,actor)
   end
  end
  return upright_gate(gates,actor,key)
 end
 local function pass(entry,capsule,team)
  if entry.gate.passable=='all' or not valid(capsule) then return end
  local key=tostring(capsule:GetAddress())
  local want=permits(entry.gate,team)
  if entry.capsule==key and entry.ignored==want then return end
  if entry.capsule~=key then entry.ignored=nil end
  if want or entry.ignored then capsule:IgnoreActorWhenMoving(entry.actor,want) end
  entry.capsule,entry.ignored=key,want
 end
 return function(gs,pc)
  if failed then return end
  if not valid(gs) then fieldGates=nil;return end
  local ok,why=pcall(function()
   local row=map_row(gs)
   local gates=row and row.shield_access
   if gates~=fieldGates then fields,waiting,fieldGates={},{},gates end
   if type(gates)~='table' then slowing,samples={},{} return end
   local pawn=valid(pc) and pc.Pawn or nil
   local capsule=valid(pawn) and pawn.CapsuleComponent or nil
   local team=pawn_team(pawn)
   local present,nextSlowing={},{}
   local key=tostring(rules.players)..'|'..tostring(rules.shots)..'|'..tostring(rules.flags)
   if key~=applied then
    applied=key
    for _,entry in pairs(fields) do
     if entry then entry.gate=effective(entry.base);configure(entry) end
    end
   end
   for _,actor in ipairs(env.find('BP_Deployed_ForceField_C') or {}) do
    if valid(actor) and not actor:HasAuthority() and not valid(actor:GetOwner())
        and not valid(actor:GetInstigator()) and valid(actor.Box) then
     local key=actor:GetFullName()..'|'..tostring(actor:GetAddress())
     present[key]=true
     local entry=fields[key]
     if entry==nil then
      local ok,gate=pcall(gate_for,gates,actor,key)
      if ok then entry=gate and {actor=actor,base=gate,gate=effective(gate)} end
      fields[key]=entry
      if entry then configure(entry) end
     end
     if entry then
      block_flags(entry)  -- Every tick: a flag that arrives, or a type not seen before.
      pass(entry,capsule,team)
      local slow=entry.gate.slow
      if type(slow)=='number' and slow>0 and slow<1 and permits(entry.gate,team) then
       nextSlowing[#nextSlowing+1]=entry
      end
     end
    end
   end
   for key in pairs(fields) do if not present[key] then fields[key]=nil end end
   for key in pairs(waiting) do if not present[key] then waiting[key]=nil end end
   slowing=nextSlowing
   if #slowing==0 then samples={} end
   pawnRef=valid(pawn) and tostring(pawn:GetAddress()) or nil
   if #slowing>0 and valid(pawn) then loop(pc) end
  end)
  if not ok then failed=true;report('FORCE_FIELD_ACCESS_UNAVAILABLE|'..tostring(why):sub(1,400)) end
 end
end
-- FORCE_FIELD_ACCESS_END
-- The lobby's force field rules, when the host sends them (T3ForceFieldRulesV1); empty keeps each field's row.
local forceFieldRules={}
local FORCE_FIELD_PLAYERS={team=true,enemy=true,none=true,all=true}
local FORCE_FIELD_SHOTS={all=true,none=true}
local FORCE_FIELD_FLAGS={blocked=true,pass=true}
local function receive_force_field_rules(_,text)
 text=tostring(text)
 -- '|flags=' is sent only when the lobby chose it (T3BackEndServer#1001).
 local players,shots,flags=text:match('^players=(%a*)|shots=(%a*)|flags=(%a+)$')
 if players==nil then players,shots=text:match('^players=(%a*)|shots=(%a*)$') end
 if players==nil or (players~='' and not FORCE_FIELD_PLAYERS[players]) or (shots~='' and not FORCE_FIELD_SHOTS[shots])
    or (flags~=nil and not FORCE_FIELD_FLAGS[flags]) then
  report('FORCE_FIELD_RULES_REJECTED')
  return
 end
 players,shots=players~='' and players or nil,shots~='' and shots or nil
 -- The host repeats the notice for each new pawn: a repeat changes nothing.
 if forceFieldRules.received and forceFieldRules.players==players and forceFieldRules.shots==shots
    and forceFieldRules.flags==flags then return end
 forceFieldRules.players,forceFieldRules.shots,forceFieldRules.flags,forceFieldRules.received=players,shots,flags,true
 report('FORCE_FIELD_RULES_RECEIVED|players='..tostring(players or '')..'|shots='..tostring(shots or '')
        ..(flags and '|flags='..flags or ''))
end
-- FIX(force-field-one-search) T3FrontEndClient#1074: the field colours, styles and access each searched every engine
-- object for the fields, up to three walks a tick. observe_markers now runs all three in one synchronous call and the
-- first of them to ask searches once for all; any other class, and any search outside that call, is the engine's own.
-- The client's own shield preview is a field too, so this is not a round-long shared search (client-tick-shared-searches).
-- Without a ready pawn observe_markers doesn't run, and stage 3 colours with its own search.
-- Depends on: the three passes running back to back in observe_markers with nothing between them that spawns or
-- destroys a field; each pass skipping fields it does not own as before.
local fieldSearch=nil
local function find_fields(name,...)
 if name~='BP_Deployed_ForceField_C' or not fieldSearch or select('#',...)>0 then return FindAllOf(name,...) end
 if fieldSearch.found==nil then fieldSearch.found=FindAllOf(name) or false end
 return fieldSearch.found or nil
end
mirrorFieldEnv={valid=valid,report=report,descriptors=mapDefinitions,rules=forceFieldRules,
 find=find_fields,scope=scope,schedule=function(ms,fn) ExecuteInGameThreadWithDelay(ms,fn) end}
local mirror_field_access=force_field_access(mirrorFieldEnv)

local style_force_fields=force_field_styles({valid=valid,keep=keep,report=report,descriptors=mapDefinitions,
 load=load_community_asset,find=find_fields,object=StaticFindObject,now=os.clock,
 library=function()
  return loaded('/Script/Engine.Default__KismetMaterialLibrary','KismetMaterialLibrary /Script/Engine.Default__KismetMaterialLibrary')
 end})

local function observe_markers(pc,ps,gs)
 bind_blink_movement(pc)
 -- force-field-one-search: the three field passes share one search; it ends before anything else runs.
 fieldSearch={}
 local colored,why=pcall(configure_force_field_colors,gs,find_fields)
 -- The shared list never outlives this call, an error included: the scheduled searches in mirrorFieldEnv search again.
 local passed,failed=pcall(function()
  style_force_fields(gs,pc)
  mirror_field_access(gs,pc)
 end)
 fieldSearch=nil
 if not passed then error(failed,0) end
 if not colored then error(why,0) end
 if not assetPacks.vehicles(gs) then
  assetPacks.tick(gs,pc)
 end
 weaponInput(pc,ps)
 if not inputService then inputService=assert(loadfile(@@JETPACK_INPUT@@))()({valid=valid,report=report,signature=signature,scope=scope}) end
 inputService(pc,ps)
 update_flag_markers(pc,ps,gs)
end

local clientWorld=nil
local lastJoin=0
-- client_entry sets this false for --no-boundary-warning (lobby boundary warn_players=false, #96).
local configurePerimeter=(function()
local blockPerimeter=nil
local applied
-- BEGIN lobby perimeter
local function apply_perimeter(world,block,valid,signature,report)
 local function same(a,b)
  return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() and a:GetFullName()==b:GetFullName()
 end
 local plans={}
 local tag=FName('T3MissionPerimeter')
 for _,kind in ipairs({{'TriggerBox','CollisionComponent'},{'StaticMeshActor','StaticMeshComponent'}}) do
  for _,actor in ipairs(FindAllOf(kind[1]) or {}) do
   if valid(actor) and same(actor:GetWorld(),world) and actor:ActorHasTag(tag) then
    assert(actor:GetClass():GetFullName()=='Class /Script/Engine.'..kind[1],'boundary_wall_class')
    local component=actor[kind[2]]
    assert(valid(component) and same(component:GetOwner(),actor) and same(component:GetWorld(),world),
           'boundary_wall_component')
    plans[#plans+1]={component=component}
   end
  end
 end
 if #plans==0 then report('BOUNDARY_WALL_UNAVAILABLE|reason=no_perimeter');return end
 local prefix='/Script/Engine.PrimitiveComponent:'
 signature(prefix..'GetCollisionObjectType',{{'ReturnValue','ByteProperty',0}})
 signature(prefix..'GetCollisionResponseToChannel',{{'Channel','ByteProperty',0},{'ReturnValue','ByteProperty',1}})
 signature(prefix..'SetCollisionResponseToChannel',{{'Channel','ByteProperty',0},{'NewResponse','ByteProperty',1}})
 -- Map Tool mission_perimeter_collision.lua: change only the pawn channel. Keep vehicle and trace settings.
 local pawn,desired=2,block and 2 or 0
 for _,plan in ipairs(plans) do
  assert(plan.component:GetCollisionObjectType()==0,'boundary_wall_not_static')
  plan.previous=plan.component:GetCollisionResponseToChannel(pawn)
  assert(plan.previous==0 or plan.previous==1 or plan.previous==2,'boundary_wall_response')
 end
 local changed={}
 local ok,err=pcall(function()
  for _,plan in ipairs(plans) do
   if plan.previous~=desired then
    changed[#changed+1]=plan
    plan.component:SetCollisionResponseToChannel(pawn,desired)
    assert(plan.component:GetCollisionResponseToChannel(pawn)==desired,'boundary_wall_readback')
   end
  end
 end)
 if not ok then
  for _,plan in ipairs(changed) do
   pcall(function() plan.component:SetCollisionResponseToChannel(pawn,plan.previous) end)
  end
  error(err)
 end
 report(('BOUNDARY_WALL_READY|block=%s|faces=%d|changed=%d'):format(tostring(block),#plans,#changed))
end
-- END lobby perimeter
return function(world)
 if blockPerimeter==nil or same_object(applied,world) then return end
 applied=world
 local ok,why=pcall(apply_perimeter,world,blockPerimeter,valid,signature,report)
 if not ok then report('BOUNDARY_WALL_ERROR|'..tostring(why):sub(1,180)) end
end
end)()

local missionBoundaryWarnings=true
-- Embedded in the signed client script so an update needs no new package path.
local receiveInheritance
local refresh_match_notices=(function()
-- BEGIN SHARED mission_boundary_warning.lua
-- Local HUD notices share one ClientMessage hook. No match state is changed.
return function(env)
 local valid,scope,report=assert(env.valid),assert(env.scope),assert(env.report)
 local now=env.now or os.time
 local state
 local prefix='T3MissionWarning'
 local max_vertices=32
 local out_of_bounds='OUT OF BOUNDS  ·  RETURN TO THE PLAY AREA'
 local flag_grace='RETURN TO THE FLAG AREA  ·  FLAG RETURN TIMER ACTIVE'
 local player_grace_format='OUT OF BOUNDS  ·  RETURN WITHIN %d s'
 local flag_messages={
  t3flagboundarydrop='FLAG DROPPED AT THE MISSION BOUNDARY',
  t3flagboundaryreturn='FLAG RETURNED HOME  ·  OUT OF BOUNDS',
 }
 local hook_attempted=false
 local function same(a,b)
  return a~=nil and b~=nil and valid(a) and valid(b)
     and a:GetAddress()==b:GetAddress() and a:GetFullName()==b:GetFullName()
 end
 local function tagged(actor,name)return actor:ActorHasTag(FName(prefix..name))end
 local function signature(path,fields)
  local fn=StaticFindObject(path)
  assert(valid(fn) and fn:GetFullName()=='Function '..path,'boundary_warning_function_required='..path)
  local count=0
  fn:ForEachProperty(function(prop)
   count=count+1
   local field=assert(fields[count],'boundary_warning_signature_changed='..path)
   assert(prop:GetFullName()==field[2]..' '..path..':'..field[1] and prop:GetOffset_Internal()==field[3],
          'boundary_warning_signature_changed='..path)
  end)
  assert(count==#fields,'boundary_warning_signature_changed='..path)
 end
 local function numbered(actor,prefix,min)
  local number
  for i=min,max_vertices do
   if tagged(actor,prefix..i)then
    assert(not number,'ambiguous_boundary_warning_marker')
    number=i
   end
  end
  return assert(number,'missing_boundary_warning_marker')
 end
 local function point(actor)
  local p=actor:K2_GetActorLocation()
  for _,axis in ipairs({'X','Y','Z'})do
   assert(type(p[axis])=='number' and math.abs(p[axis])<=1e7,'invalid_boundary_warning_location')
  end
  return {X=p.X,Y=p.Y,Z=p.Z}
 end
 local function cross(ax,ay,bx,by)return ax*by-ay*bx end
 local function next_index(i,vertices)return i%#vertices+1 end
 local function contains(zone,p)
  if (zone.floor and p.Z<zone.floor) or (zone.ceiling and p.Z>zone.ceiling) then return false end
  local vertices,inside=zone.vertices,false
  for i,a in ipairs(vertices)do
   local b=vertices[next_index(i,vertices)]
   local side=cross(b.X-a.X,b.Y-a.Y,p.X-a.X,p.Y-a.Y)
   if side==0 and p.X>=math.min(a.X,b.X) and p.X<=math.max(a.X,b.X)
      and p.Y>=math.min(a.Y,b.Y) and p.Y<=math.max(a.Y,b.Y) then return true end
   if (a.Y>p.Y)~=(b.Y>p.Y) and (side>0)==(b.Y>a.Y) then inside=not inside end
  end
  return inside
 end
 local function crossed_notch(zone,a,b)
  -- The endpoints may both be in bounds on a fast pass through a concave notch.
  local dx,dy=b.X-a.X,b.Y-a.Y
  if dx==0 and dy==0 then return false end
  local vertices,cuts=zone.vertices,{0,1}
  for i,c in ipairs(vertices) do
   local d=vertices[next_index(i,vertices)]
   local ex,ey=d.X-c.X,d.Y-c.Y
   local denominator=cross(dx,dy,ex,ey)
   if denominator~=0 then
    local t=cross(c.X-a.X,c.Y-a.Y,ex,ey)/denominator
    local u=cross(c.X-a.X,c.Y-a.Y,dx,dy)/denominator
    if t>0 and t<1 and u>=0 and u<=1 then cuts[#cuts+1]=t end
   end
  end
  table.sort(cuts)
  for i=2,#cuts do
   if cuts[i]-cuts[i-1]>1e-7 then
    local t=(cuts[i-1]+cuts[i])/2
    if not contains(zone,{X=a.X+t*dx,Y=a.Y+t*dy,Z=a.Z+t*(b.Z-a.Z)}) then return true end
   end
  end
  return false
 end
 local function read_zone(world)
  local cue
  for _,actor in ipairs(FindAllOf('AmbientSound') or {})do
   if valid(actor) and same(actor:GetWorld(),world) and (tagged(actor,'Cue') or tagged(actor,'FilteredCue'))then
    assert(not cue,'duplicate_boundary_warning_cue')
    cue=actor
   end
  end
  if not cue then return end
  local component=cue.AudioComponent
  assert(valid(component) and same(component:GetOwner(),cue) and valid(component.Sound),
         'boundary_warning_cue_required')
  local size=numbered(cue,'Count',3)
  local zone={vertices={},cue=cue,audio=component,character=StaticFindObject('/Script/Valhalla.ValCharacter')}
  local filtered=tagged(cue,'FilteredCue')
  local foot,vehicle=tagged(cue,'WarnFoot'),tagged(cue,'WarnVehicle')
  assert(filtered~=tagged(cue,'Cue') and (filtered and foot~=vehicle or not filtered and not foot and not vehicle),
         'invalid_boundary_warning_audience')
  if filtered then
   signature('/Script/Engine.Actor:GetAttachParentActor',{{'ReturnValue','ObjectProperty',0}})
   signature('/Script/Engine.PrimitiveComponent:GetCollisionObjectType',{{'ReturnValue','ByteProperty',0}})
   zone.audience=foot and 'foot' or 'vehicle'
   zone.pawn=StaticFindObject('/Script/Engine.Pawn')
   zone.primitive=StaticFindObject('/Script/Engine.PrimitiveComponent')
   zone.wheeled=StaticFindObject('/Script/ChaosVehicles.WheeledVehiclePawn')
   assert(valid(zone.character) and valid(zone.pawn) and valid(zone.primitive),
          'boundary_warning_audience_types_required')
  end
  for _,actor in ipairs(FindAllOf('TargetPoint') or {})do
   if valid(actor) and same(actor:GetWorld(),world) and tagged(actor,'')then
    if tagged(actor,'Floor') or tagged(actor,'Ceiling')then
     local cap=tagged(actor,'Floor') and 'floor' or 'ceiling'
     assert(not zone[cap],'duplicate_boundary_warning_cap')
     zone[cap]=point(actor).Z
    else
     local i=numbered(actor,'Vertex',1)
     assert(i<=size and not zone.vertices[i],'duplicate_boundary_warning_vertex')
     zone.vertices[i]=point(actor)
    end
   end
  end
  for i=1,size do assert(zone.vertices[i],'missing_boundary_warning_vertex') end
  assert(tagged(cue,'Floor')==(zone.floor~=nil) and tagged(cue,'Ceiling')==(zone.ceiling~=nil),
         'missing_boundary_warning_cap')
  assert(not zone.floor or not zone.ceiling or zone.floor<zone.ceiling,'invalid_boundary_warning_height')
  return zone
 end
 local function is_vehicle(zone,world,actor)
  if not valid(actor) or not same(actor:GetWorld(),world) or not actor:IsA(zone.pawn) then return false end
  if valid(zone.wheeled) and actor:IsA(zone.wheeled) then return true end
  local root=actor.RootComponent
  return valid(root) and root:IsA(zone.primitive) and same(root:GetOwner(),actor) and root:GetCollisionObjectType()==6
 end
 local function boundary_actor(zone,world,pawn,pc)
  -- The TA driver and passenger are Engine.Character pawns, not wheeled
  -- vehicles. Sample the same verified hull as the host for either seat.
  if env.crewHull then
   local ok,car=pcall(env.crewHull,pc,pawn)
   if ok and valid(car) and same(car:GetWorld(),world) then return car,'vehicle' end
  end
  if not zone.audience then return pawn end
  if pawn:IsA(zone.character) then
   local parent=pawn:GetAttachParentActor()
   if is_vehicle(zone,world,parent) then return parent,'vehicle' end
   return pawn,'foot'
  end
  if is_vehicle(zone,world,pawn) then return pawn,'vehicle' end
 end
 local function detach(row)
  if row and row.label and valid(row.label)then row.label:RemoveFromParent()end
  if row then row.label,row.text=nil,nil end
 end
 local function canvas(world,owner)
  local cls=StaticFindObject('/Script/UMG.CanvasPanel')
  if not valid(cls)then return end
  for _,overlay in ipairs(FindAllOf('UI_Game_Overlays_C') or {})do
   if valid(overlay) and overlay:GetFullName():find('/Engine/Transient.',1,true)
      and same(overlay:GetWorld(),world) and (not owner or same(overlay:GetOwningPlayer(),owner))then
    local child=overlay.Flags
    if owner and not valid(child) then child=overlay.Players end
    local parent=valid(child) and child:GetParent() or nil
    for _=1,12 do
     if not valid(parent)then break end
     if parent:IsA(cls)then return parent,overlay end
     parent=parent:GetParent()
    end
   end
  end
 end
 local function show(row,text)
  local panel,overlay=canvas(row.world,row.owner)
  if not panel then detach(row);return end
  if valid(row.label) and same(row.label:GetParent(),panel)then
   if row.text~=text then row.label:SetText(FText(text));row.text=text end
   return
  end
  detach(row)
  local cls=StaticFindObject('/Script/UMG.TextBlock')
  assert(valid(cls),'boundary_warning_text_block_required')
  local label=StaticConstructObject(cls,overlay)
  assert(valid(label),'boundary_warning_create_failed')
  row.label,row.text=label,text
  label:SetText(FText(text))
  label:SetColorAndOpacity({SpecifiedColor={R=1,G=0.65,B=0.19,A=1},ColorUseRule=0})
  label:SetShadowColorAndOpacity({R=0,G=0,B=0,A=0.95})
  label:SetShadowOffset({X=2,Y=2})
  label:SetVisibility(4) -- SelfHitTestInvisible
  local slot=panel:AddChildToCanvas(label)
  assert(valid(slot),'boundary_warning_canvas_slot_required')
  -- Keep safety warnings below the match-start announcement. Team news has its own lower label.
  local anchor={X=0.5,Y=row.anchor or (row.owner and 0.70 or 0.36)}
  slot:SetAnchors({Minimum=anchor,Maximum=anchor})
  slot:SetAlignment({X=0.5,Y=0.5})
  slot:SetAutoSize(true)
  slot:SetPosition({X=0,Y=0})
  slot:SetZOrder(50)
 end
 -- FIX(confirmed-team-switch) #566
 -- Depends on: the host's confirmed T3TeamSwitch sequence per world and the local HUD canvas.
 -- The recipient may be respawning, or watching a teammate switch. Never infer a move from a pawn.
 local schedule
 local function team_switch(row,message)
  local text=message and message:get()
  if not text then return end
  if type(text)~='string' then text=text:ToString() end
  if type(text)~='string' or #text>108 then return end
  local seq,side,name=text:match('^([1-9][0-9]*)|([AB])|(.+)$')
  if not seq or #seq>9 or #name>96 or name:find('[%z\1-\31\127<>|]') or name:find('^ ')
     or name:find(' $') or not utf8.len(name) then return end
  local number=tonumber(seq)
  if number<=row.sequence then return end
  row.sequence=number
  local team=row.team or {world=row.world,owner=row.pc}
  team.line,team.expires=name..' switched to Team '..side,now()+4
  row.team=team
  schedule(row)
 end
 local function clear_news(row,key)
  if row and row[key] then
   pcall(detach,row[key])
   row[key]=nil
  end
 end
 local function clear_all_news(row)
  clear_news(row,'team')
  clear_news(row,'station')
  clear_news(row,'wait')
 end
 local function update_news(row,key,ps)
  local item=row[key]
  if item and (now()>=item.expires or not same(ps:GetWorld(),row.world)
      or not pcall(show,item,item.line)) then clear_news(row,key) end
 end
 -- FIX(station-lock-notice) #1123, T3BackEndServer#1103: show a short countdown only to the
 -- player whose own touch was refused. Never draw server text or start another timer.
 -- Depends on: inventoryClock validating the local pack viewer and reading the host's match clock.
 local function remaining(row,item,fresh)
  if row.ps.r_bDead==true or not same(row.pc.Pawn,item.pawn) or not same(item.pawn:GetWorld(),row.world)
     or not same(row.ps:GetWorld(),row.world) then return end
  local clock=env.inventoryClock(row.pc,item.map)
  if type(clock)~='number' then return end
  local ms=clock*1000
  if ms>=item.sent-250 and ms<item.deadline and (not fresh or ms<item.sent+2000) then
   return math.ceil((item.deadline-math.max(ms,item.sent))/1000)
  end
 end
 local function station_wait(row,message)
  local text=message:get()
  if type(text)~='string' then text=text:ToString() end
  if type(text)~='string' or #text>154 then return end
  local map,sent,deadline=text:match('^([%w_%-]+)|(%d+)|(%d+)$')
  if not map or #map>128 or #sent>11 or #deadline>12 then return end
  sent,deadline=tonumber(sent),tonumber(deadline)
  if sent<=(row.waitSent or -1) or deadline<=sent or deadline-sent>120000 then return end
  local item={world=row.world,owner=row.pc,anchor=0.54,pawn=row.pc.Pawn,map=map,sent=sent,deadline=deadline}
  local ok,left=pcall(remaining,row,item,true)
  if not ok or not left then return end
  clear_news(row,'wait')
  row.waitSent=sent
  item.expires,item.ticks=now()+4,40
  row.wait=item
  schedule(row)
 end
 local function tick(row)
  local pc,ps,zone=row.pc,row.ps,row.zone
  if not valid(pc) or not valid(ps) or not pc:IsLocalPlayerController() or not same(pc.PlayerState,ps)
     or not same(pc:GetWorld(),row.world)then
   clear_all_news(row);detach(row);return false
  end
  update_news(row,'team',ps)
  update_news(row,'station',ps)
  if row.wait then
   local ok,left=pcall(remaining,row,row.wait)
   if ok and left and row.wait.ticks>0 then
    row.wait.ticks=row.wait.ticks-1
    row.wait.line=('Inventory station ready in %d s'):format(left)
    update_news(row,'wait',ps)
   else clear_news(row,'wait') end
  end
  if not zone and not row.flag_notices then return row.team~=nil or row.station~=nil or row.wait~=nil end
  local pawn=pc.Pawn
  if not valid(pawn) or not same(pawn:GetWorld(),row.world) or ps.r_bDead==true then
   row.pawn,row.warning_actor,row.last,row.hold,row.notice,row.grace=nil,nil,nil,nil,nil,nil
   row.player_grace=nil
   if ps.r_bDead==true then row.character,row.entered=nil,nil end
   detach(row);return true
  end
  if not same(row.pawn,pawn)then
   row.pawn,row.warning_actor,row.last,row.hold=pawn,nil,nil,nil
   detach(row)
  end
  local warning
  if zone and valid(zone.cue) and same(zone.cue:GetWorld(),row.world)then
   -- Like Tribes 2, warn only after leaving: a life that starts outside (a spawn bunker beyond the
   -- source mission area) stays quiet until the player has been inside once, on foot or mounted.
   if valid(zone.character) and pawn:IsA(zone.character) and not same(row.character,pawn) then
    if row.character then row.notice,row.grace=nil,nil end
    row.character,row.entered=pawn,nil
   end
   local actor,audience=boundary_actor(zone,row.world,pawn,pc)
   local at=actor and point(actor)
   local inside=at and contains(zone,at)
   if inside then row.entered=true end
   local sampled=actor
   if zone.audience and zone.audience~=audience then sampled=nil end
   if not same(row.warning_actor,sampled) then
    row.warning_actor,row.last,row.hold=sampled,nil,nil
   end
   if sampled then
    if row.last and row.inside and (not inside or crossed_notch(zone,row.last,at))then
     if inside then row.hold=now()+3 end
     assert(valid(zone.audio) and same(zone.audio:GetOwner(),zone.cue),'boundary_warning_cue_changed')
     zone.audio:Play(0)
     report('MISSION_BOUNDARY_WARNING|crossed=true')
    end
    row.last,row.inside=at,inside
    if row.entered and (not inside or row.hold and now()<row.hold) then warning=out_of_bounds end
   end
  end
  if row.grace then warning=flag_grace end
  local player_grace=row.player_grace
  if player_grace then
   local seconds=math.ceil(player_grace.expires-now())
   if seconds>0 and same(player_grace.pawn,pawn) then warning=player_grace_format:format(seconds)
   else row.player_grace=nil end
  end
  local notice=row.notice
  if notice and now()<notice.expires then warning=notice.text else row.notice=nil end
  if warning then show(row,warning) else detach(row)end
  return true
 end
 local function has_flag_limits(world)
  for _,marker in ipairs(FindAllOf('TargetPoint') or {})do
   if valid(marker) and same(marker:GetWorld(),world)
      and (marker:ActorHasTag(FName('T3MissionFlagMin')) or marker:ActorHasTag(FName('T3MissionFlagPolygon')))then
    return true
   end
  end
  return false
 end
 local function hook_notices()
  if not hook_attempted then
   hook_attempted=true
   local installed,why=pcall(function()
    local path='/Script/Engine.PlayerController:ClientMessage'
    signature(path,{{'S','StrProperty',0},{'Type','NameProperty',16},{'MsgLifeTime','FloatProperty',24}})
    local pre,post=RegisterHook(path,function()end,function(context,message,kind)
     local row=state
     if not row then return end
     local ok,problem=pcall(function()
      scope()
      local pc=context:get()
      if not same(pc,row.pc) or not same(pc:GetWorld(),row.world) or not pc:IsLocalPlayerController()
         or not same(pc.PlayerState,row.ps) then return end
      local tag=kind:get():ToString():lower()
      local visual=tag=='t3vehicleposev1' or tag=='t3vehicleshapev1' or tag=='t3vehiclespawnv1' or tag=='t3vehiclewreckv1'
                   or tag=='t3vehiclepadv1' or tag=='t3vehicleshotv1' or tag=='t3vehicleboardv1'
                   or tag=='t3lightningstrikev1' or tag=='t3forcefieldrulesv1' or tag=='t3inventoryvisitv1' or tag=='t3generatorpanelsv1' or tag=='t3turretaimv1'
      if row.visualsOnly and not visual then return end
      if visual or tag=='t3vehiclehullv1' or tag=='t3vehiclestationv1' or tag=='t3inheritancev1' then
       local receive=env.crewHealth
       -- FIX(inheritance-receipts) #551
       -- Depends on: the local controller, state and world checks surrounding this player-only dispatch.
       if tag=='t3inheritancev1' then receive=env.inheritanceReceipt end
       if tag=='t3vehiclestationv1' then receive=env.stationReply end
       if tag=='t3vehicleshapev1' then receive=env.vehicleShape end
       if tag=='t3vehiclespawnv1' or tag=='t3vehicleposev1' then receive=env.vehicleSpawn end
       if tag=='t3vehiclewreckv1' then receive=env.vehicleWreck end
       if tag=='t3vehiclepadv1' then receive=env.vehiclePad end
       if tag=='t3vehicleboardv1' then receive=env.vehicleBoard end
       if tag=='t3vehicleshotv1' then receive=env.vehicleShot end
       -- FIX(force-field-client-rules) T3BackEndServer#995: the lobby's force field rules, sent once by the host.
       -- Depends on: powered_shields.lua notify() sending 'players=..|shots=..' as T3ForceFieldRulesV1.
       if tag=='t3forcefieldrulesv1' then receive=env.forceFieldRules end
       -- FIX(t2-lightning-client) T3BackEndServer#1283: host lightning strike notice for players and spectators.
       -- Depends on: host/lua/lightning.lua sending T3LightningStrikeV1 and lua/client.lua passing lightningStrike.
       if tag=='t3lightningstrikev1' then receive=env.lightningStrike end
       -- FIX(inventory-visit-playback) #642. Only this world's local controller can receive a station visit.
       -- Depends on: the host sending T3InventoryVisitV1 only for accepted visits.
       if tag=='t3inventoryvisitv1' then receive=env.inventoryVisit end
       -- FIX(generator-panel-events) #641
       -- Depends on: the optional, server-only visual notice reaching players and spectators.
       if tag=='t3generatorpanelsv1' then receive=env.generatorPanels end
       -- FIX(base-turret-idle-pose) #1012
       -- Depends on: the Starter's checked pack viewer accepting this visual-only message.
       if tag=='t3turretaimv1' then receive=env.turretTarget end
       if receive and same(row.ps:GetWorld(),row.world) then
        local text=message:get()
        if type(text)~='string' then text=text:ToString() end
        receive(pc,text,tag)
       end
       return
      end
      -- FIX(station-class-off-notice) #1116, T3BackEndServer#1230: display a fixed local message even
      -- when the failed swap left this player dead. Never reuse the boundary or team switch label.
      -- Depends on: the host sending the off token once and the existing local world and controller checks.
      if tag=='t3stationclassoffv1' then
       if row.stationTold or not same(row.ps:GetWorld(),row.world) then return end
       local token=message:get()
       if type(token)~='string' then token=token:ToString() end
       if token=='off' then
        row.stationTold=true
        row.station={world=row.world,owner=pc,anchor=0.62,expires=now()+6,
                     line='Station class change is off for the rest of this match.'}
        schedule(row)
       end
       return
      end
      if tag=='t3inventorylockv1' then station_wait(row,message);return end
      if tag=='t3teamswitch' then
       if same(row.ps:GetWorld(),row.world) then team_switch(row,message) end
       return
      end
      if tag=='t3boundaryplayer' then
       if not row.zone then return end
       local text=message:get()
       if type(text)~='string' then text=text:ToString() end
       if text=='Back in the play area.' then
        row.player_grace=nil
       else
        -- The host sends rounded seconds in its legacy ClientMessage text.
        local seconds=tonumber(text:match('^OUT OF BOUNDS  ·  RETURN WITHIN (%d%d?) s$'))
        if seconds and seconds>=1 and seconds<=60 and valid(pc.Pawn) and row.ps.r_bDead~=true then
         row.player_grace={pawn=pc.Pawn,expires=now()+seconds}
        end
       end
       return
      end
      if not row.flag_notices then return end
      local text=flag_messages[tag]
      if text then
       row.grace=nil
       row.notice={text=text,expires=now()+4}
       report('MISSION_FLAG_LIMIT_NOTICE_RECEIVED')
      elseif tag=='t3flagboundarygrace' then
       row.grace=true
       row.notice=nil
       report('MISSION_FLAG_LIMIT_GRACE_NOTICE_RECEIVED')
      elseif tag=='t3flagboundarygracecleared' then
       row.grace=nil
       report('MISSION_FLAG_LIMIT_GRACE_NOTICE_CLEARED')
      end
     end)
     if not ok then report('MISSION_FLAG_LIMIT_HUD_UNAVAILABLE|'..tostring(problem):sub(1,260)) end
    end)
    assert(type(pre)=='number' and type(post)=='number','boundary_flag_notice_hook_required')
   end)
   if not installed then report('MISSION_FLAG_LIMIT_HUD_UNAVAILABLE|'..tostring(why):sub(1,260)) end
  end
 end
 schedule=function(row)
  if row.scheduled then return end
  local handle=ExecuteInGameThreadWithDelay(100,function()
   if state~=row then return end
   row.scheduled=false
   local ok,why=pcall(function()
    scope()
    if tick(row)then schedule(row)end
   end)
   if not ok then clear_all_news(row);detach(row);report('MISSION_BOUNDARY_WARNING_UNAVAILABLE|'..tostring(why):sub(1,300))end
  end)
  assert(type(handle)=='number','boundary_warning_timer_required')
  row.scheduled=true
 end
 return function(pc,ps,visualsOnly)
  if not valid(pc) or not valid(ps) or not pc:IsLocalPlayerController() or not same(pc.PlayerState,ps)then return end
  local world=pc:GetWorld()
  if not valid(world)then return end
  if state and state.visualsOnly==visualsOnly and same(state.pc,pc) and same(state.ps,ps) and same(state.world,world)then return end
  local sequence=state and same(state.world,world) and state.sequence or 0
  clear_all_news(state)
  detach(state)
  state={pc=pc,ps=ps,world=world,sequence=sequence,visualsOnly=visualsOnly}
  local ok,why=pcall(function()
   scope()
   hook_notices()
   if visualsOnly or env.boundary_warnings==false then return end
   local read,zone=pcall(read_zone,world)
   if read then state.zone=zone
   else report('MISSION_BOUNDARY_WARNING_UNAVAILABLE|'..tostring(zone):sub(1,300))end
   state.flag_notices=has_flag_limits(world)
   if state.zone or state.flag_notices then schedule(state)end
   if state.zone then report('MISSION_BOUNDARY_WARNING_READY')end
  end)
  if not ok then report('MISSION_BOUNDARY_WARNING_UNAVAILABLE|'..tostring(why):sub(1,300))end
 end
end
-- END SHARED mission_boundary_warning.lua
end)()({valid=valid,scope=scope,report=report,boundary_warnings=missionBoundaryWarnings,
 inheritanceReceipt=function(pc,text) receiveInheritance(pc,text) end,
 forceFieldRules=receive_force_field_rules,
 inventoryClock=assetPacks.inventoryClock,
 lightningStrike=lightning_client.receive,inventoryVisit=assetPacks.inventoryVisit,generatorPanels=assetPacks.generatorPanels,turretTarget=assetPacks.turretTarget,
 crewHull=assetPacks.crewHull,crewHealth=assetPacks.crewHealth,vehicleShape=assetPacks.vehicleShape,
 vehicleShot=assetPacks.vehicleShot,vehicleSpawn=assetPacks.vehicleSpawn,vehicleWreck=assetPacks.vehicleWreck,vehiclePad=assetPacks.vehiclePad,vehicleBoard=assetPacks.vehicleBoard,
 stationReply=assetPacks.stationReply})
local function community_radar_group(descriptor)
 local package=descriptor and descriptor.package
 return type(package)=='string' and package:match('^/Game/Maps/Community/([^/]+)/') or nil
end
-- Production network-client radar binding.
local releaseRadarGuardFactory=(function()
-- One owner for the network-client/explicit standalone diagnostic distinction.
return function(env)
 local valid,scope,signature=assert(env.valid),assert(env.scope),assert(env.signature)
 return function(pc,gs)
  scope()
  assert(valid(pc) and valid(gs) and pc:IsLocalPlayerController(),'radar_local_player_required')
  assert(valid(pc:GetWorld()) and valid(gs:GetWorld()) and pc:GetWorld():GetAddress()==gs:GetWorld():GetAddress(),'radar_same_world_required')
  if not pc:HasAuthority() then return 'network_client' end
  assert(env.allow_standalone==true,'radar_authoritative_client_requires_explicit_standalone_scope')
  signature('/Script/Engine.KismetSystemLibrary:IsStandalone',{{'WorldContextObject','ObjectProperty',0},{'ReturnValue','BoolProperty',8}})
  local system=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
  assert(valid(system) and system:GetFullName()=='KismetSystemLibrary /Script/Engine.Default__KismetSystemLibrary','radar_native_system_library_required')
  assert(system:IsStandalone(pc)==true,'radar_listen_or_dedicated_host_is_not_standalone')
  return 'standalone_diagnostic'
 end
end

end)()
local releaseRadarPowerFactory=(function()
return function(env)
 local valid,scope,signature=env.valid,env.scope,env.signature
 local expected=env.descriptor.radars_per_team or 1
 local statusPath='/Script/Topaz.TopRadarSensor:SetRadarStatus'
 local sensorClass='BlueprintGeneratedClass /Game/Topaz/Game/Objectives/BP_Objective_RadarSensor.BP_Objective_RadarSensor_C'
 local pre,post,world
 local owners={}
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function sync(group)
  local team=group.team
  if not valid(team) or team:HasAuthority() or not same(team:GetWorld(),world) then return end
  local online=false
  for _,sensor in ipairs(group.sensors) do
   if not valid(sensor) or not same(sensor:GetWorld(),world) or sensor.r_TeamId~=group.id then return end
   local comp=sensor.PoweredComp
   if not valid(comp) or not same(comp:GetOwner(),sensor) or type(comp.r_bGeneratorPowered)~='boolean'
      or type(comp.r_bOwnerDowned)~='boolean' then return end
   online=online or (comp.r_bGeneratorPowered and not comp.r_bOwnerDowned)
  end
  if team:IsRadarOnline()==online then return end
  team.r_bIsRadarOnline=online
  team:OnRep_IsRadarOnline()
 end
 local function tick(gs)
  if expected<=1 or env.descriptor.hide_minimap or env.descriptor.match_hide_minimap or gs:HasAuthority() then return end
  world=gs:GetWorld()
  local groups={{id=1,sensors={}},{id=2,sensors={}}}
  owners={}
  for _,team in ipairs(FindAllOf('TeamState') or {}) do
   if valid(team) and same(team:GetWorld(),world) and not team:HasAuthority() then
    local group=groups[team:GetTeamId()]
    if group then
     if group.team or type(team.r_bIsRadarOnline)~='boolean' then return end
     group.team=team
    end
   end
  end
  for _,sensor in ipairs(FindAllOf('BP_Objective_RadarSensor_C') or {}) do
   -- FIX(client-station-radar) T3BackEndServer#947: a vehicle station's health radar is no sensor.
   -- Depends on: env.station_radar (assetPacks.station_radar) and env.descriptor being the map's row.
   if valid(sensor) and same(sensor:GetWorld(),world) and not (env.station_radar and env.station_radar(env.descriptor,sensor)) then
    local group=groups[sensor.r_TeamId]
    if not group or sensor:HasAuthority() or sensor:GetClass():GetFullName()~=sensorClass then return end
    group.sensors[#group.sensors+1]=sensor
   end
  end
  for _,group in ipairs(groups) do
   if not group.team or #group.sensors~=expected then return end
  end
  for _,group in ipairs(groups) do
   for _,sensor in ipairs(group.sensors) do owners[sensor:GetAddress()]={sensor=sensor,group=group} end
  end
  if not pre then
   signature(statusPath,{{'bSetStatus','BoolProperty',0}})
   local teamPath='/Script/Valhalla.ValTeamState:'
   signature(teamPath..'IsRadarOnline',{{'ReturnValue','BoolProperty',0}})
   signature(teamPath..'OnRep_IsRadarOnline',{})
   -- An individual replicated sensor also updates the client's native team
   -- flag. The host's aggregate can stay unchanged during that event.
   pre,post=RegisterHook(statusPath,function()end,function(context)
    local sensor=context:get()
    local owned=valid(sensor) and owners[sensor:GetAddress()]
    if owned and not sensor:HasAuthority() and same(sensor,owned.sensor) then
     scope()
     sync(owned.group)
    end
   end)
   assert(type(pre)=='number' and type(post)=='number','radar_client_native_status_hook_required')
  end
  for _,group in ipairs(groups) do sync(group) end
 end
 local function retire()
  owners={}
  if pre then UnregisterHook(statusPath,pre,post);pre,post=nil,nil end
 end
 return {tick=tick,retire=retire}
end
end)()
local releaseRadarHelperFactory=(function()
-- Local minimap capture and display. Native radars, teams, power and authored
-- authored ValWorldSettings remain owners. The native zoom stays intact.
return function(env)
 local valid,report,scope,signature=assert(env.valid),assert(env.report),assert(env.scope),assert(env.signature)
 local contracts=assert(env.blueprint_contracts);local prefix=assert(env.world_prefix)
 local keep=keep or function(o) return o end  -- kept-object-identity: client.lua's keep (plain where a test cuts this out)
 if env.allow_standalone then assert(type(env.client_context_guard)=='function','radar_standalone_requires_native_context_guard') end
 local state=nil;local retired=false;local checkedBlueprints=false;local fallbackReported=false
 local minimap=env.descriptor.minimap
 if minimap and not next(minimap) then minimap=nil end
 local capturePath='/Game/Common/Blueprints/Cameras/BP_MinimapCapture.BP_MinimapCapture_C'
 local detectionRadiusPath='/Script/Topaz.TopRadarSensor:GetDetectionRadius'
 local minimapManagerPath='/Script/Valhalla.ValGameState:GetMinimapManager'
 local minimapManagerClass='Class /Script/Valhalla.ValMinimapManager'
 local targetName='TextureRenderTarget2D /Game/Maps/Game/CrossFire/Crossfire_RenderTarget2D.Crossfire_RenderTarget2D'
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function finite(n) return type(n)=='number' and n==n and n>-math.huge and n<math.huge end
 local function loaded(path,name)
  local o=StaticFindObject(path);assert(valid(o) and o:GetFullName()==name,'radar_client_loaded_identity='..path);return o
 end
 local function verify_blueprints()
  if checkedBlueprints then return end
  for name,contract in pairs(contracts) do
   assert((name=='UpdateTexture' or name=='UpdateSublevel' or name=='BindRadarSensors') and contract.parameters==0,'radar_client_unknown_blueprint_contract')
   local fn=loaded(contract.path,'Function '..contract.path);local found={};local count,want=0,0
   for _ in pairs(contract.fields) do want=want+1 end
   fn:ForEachProperty(function(p)
    local field=p:GetFName():ToString();local kind=p:GetFullName():match('^(%S+)')
    assert(not found[field] and contract.fields[field]==kind,'radar_client_blueprint_field_changed='..name..':'..field)
    found[field]=true;count=count+1
   end)
   assert(count==want,'radar_client_blueprint_schema_incomplete='..name)
  end
  assert(contracts.UpdateTexture and contracts.UpdateSublevel and contracts.BindRadarSensors);checkedBlueprints=true
 end
 local function original_settings(pc) return assert(env.world_settings_guard)(pc,env.descriptor) end
 local function own_world(pc,gs)
  scope();assert(not retired,'radar_client_retired')
  if env.client_context_guard then env.client_context_guard(pc,gs)
  else assert(valid(pc) and valid(gs) and pc:IsLocalPlayerController() and not pc:HasAuthority(),'radar_client_local_network_player_required') end
  assert(same(pc:GetWorld(),gs:GetWorld()) and gs:GetFullName():find(prefix,1,true),'radar_client_selected_world_required')
  if state then assert(same(pc,state.pc) and same(gs,state.gs) and same(pc:GetWorld(),state.world),'radar_client_world_changed') end
 end
 local function texture_from_png(pc)
  if not minimap or not minimap.image_file then return nil end
  local ok,texture=pcall(function()
   signature('/Script/Engine.KismetRenderingLibrary:ImportFileAsTexture2D',
    {{'WorldContextObject','ObjectProperty',0},{'Filename','StrProperty',8},{'ReturnValue','ObjectProperty',24}})
   local path='/Script/Engine.Default__KismetRenderingLibrary'
   return loaded(path,'KismetRenderingLibrary '..path):ImportFileAsTexture2D(pc,minimap.image_file)
  end)
  if ok and valid(texture) then return texture end
  report('MINIMAP_PNG_FALLBACK|map='..env.descriptor.name)
 end
 local function near(a,b)
  return finite(a) and finite(b) and math.abs(a-b)<=math.max(.01,math.abs(b)*1e-6)
 end
 local function same_point(a,b)
  return a and b and near(a.X,b.X) and near(a.Y,b.Y)
 end
 -- The HUD minimap is the map widget inside UI_Game_MiniMap_C; the full-screen map is not.
 local function is_hud_minimap(widget)
  local tree=widget:GetOuter()
  local frame=valid(tree) and tree:GetOuter() or nil
  return valid(frame) and frame:GetClass():GetFullName()==
   'WidgetBlueprintGeneratedClass /Game/UI/Components/Game/UI_Game_MiniMap.UI_Game_MiniMap_C'
 end
 -- #569: the game places radar sensor and turret icons once, when it binds them. Retail
 -- never moved the HUD minimap after that; the #556 follow moves it every frame, and
 -- the icons stayed put in the frame while the map slid under them. Measure once,
 -- from the widget tree, whether each layer moves with the map. If it stays, shift
 -- each icon by the translation applied since it was placed. If the layer already
 -- moves, or the game re-places the icons itself, leave it alone.
 -- FIX(minimap-sensor-icons-follow) #569: sensor and turret icons move with the following HUD minimap.
 -- Depends on: the #556 follow moving the map with UpdateTranslation; the game binding each icon once;
 -- the RadarSensors and Turrets layer names in UI_Game_MiniMap_C.
 local staticLayers={'RadarSensors','Turrets'}
 local function chain_offset(w)
  local x,y,depth=0,0,0
  while valid(w) and depth<32 do
   local transform=w.RenderTransform
   local t=transform and transform.Translation
   if t and finite(t.X) and finite(t.Y) then x,y=x+t.X,y+t.Y end
   local slot=w.Slot
   if valid(slot) and slot:GetClass():GetFName():ToString()=='CanvasPanelSlot' then
    local p=slot:GetPosition();x,y=x+p.X,y+p.Y
   end
   w=w:GetParent();depth=depth+1
  end
  return {X=x,Y=y}
 end
 local function layer_icons(canvas)
  local icons={}
  for index=0,canvas:GetChildrenCount()-1 do
   local child=canvas:GetChildAt(index)
   local slot=valid(child) and child.Slot or nil
   if not (valid(slot) and slot.GetPosition) then return nil end
   icons[#icons+1]={key=child:GetAddress(),slot=slot}
  end
  return #icons>0 and icons or nil
 end
 local function same_icons(a,b)
  if #a~=#b then return false end
  for index=1,#a do if a[index].key~=b[index].key then return false end end
  return true
 end
 -- minimap-follow-garbage: the kept set still matches the canvas (same children in order, each kept slot valid),
 -- checked without building a new list.
 local function same_children(canvas,icons)
  local count=canvas:GetChildrenCount()
  if count~=#icons then return false end
  for index=0,count-1 do
   local child,icon=canvas:GetChildAt(index),icons[index+1]
   if not valid(child) or child:GetAddress()~=icon.key or not valid(icon.slot) then return false end
  end
  return true
 end
 local function measure_layer(widget,canvas,layer,now)
  local dx,dy=now.X-layer.at.X,now.Y-layer.at.Y
  if dx*dx+dy*dy<64 then return nil end
  for _,icon in ipairs(layer.icons) do
   if not same_point(icon.slot:GetPosition(),icon.base) then return 'native' end
  end
  local map,here=chain_offset(widget.MapTexture),chain_offset(canvas)
  local mx,my=map.X-layer.map.X,map.Y-layer.map.Y
  local lx,ly=here.X-layer.here.X,here.Y-layer.here.Y
  local moved=math.sqrt(mx*mx+my*my)
  if moved<4 then return 'unknown' end
  if math.sqrt(lx*lx+ly*ly)<=moved*.1 then return 'pin' end
  if math.sqrt((lx-mx)^2+(ly-my)^2)<=moved*.1 then return 'native' end
  return 'unknown'
 end
 local function pin_layers(widget,record)
  local now=widget.TargetTranslation
  if not (now and finite(now.X) and finite(now.Y)) then return end
  record.layers=record.layers or {}
  for _,name in ipairs(staticLayers) do
   local canvas=widget[name]
   local layer=record.layers[name]
   local icons=nil
   if valid(canvas) then
    if layer and same_children(canvas,layer.icons) then icons=layer.icons else icons=layer_icons(canvas) end
   end
   if icons and not (layer and same_icons(layer.icons,icons)) then
    -- A new or rebuilt set was placed at the current translation.
    for _,icon in ipairs(icons) do local p=icon.slot:GetPosition();icon.base={X=p.X,Y=p.Y} end
    layer={icons=icons,at={X=now.X,Y=now.Y},mode=layer and layer.mode}
    if not layer.mode then layer.map,layer.here=chain_offset(widget.MapTexture),chain_offset(canvas) end
    record.layers[name]=layer
   end
   if icons and layer then
    if not layer.mode then
     layer.mode=measure_layer(widget,canvas,layer,now)
     if layer.mode then report('MINIMAP_STATIC_LAYER|layer='..name..'|mode='..layer.mode..'|map='..env.descriptor.name) end
    end
    if layer.mode=='pin' then
     local dx,dy=now.X-layer.at.X,now.Y-layer.at.Y
     for _,icon in ipairs(layer.icons) do
      local x,y=icon.base.X+dx,icon.base.Y+dy
      local at=icon.slot:GetPosition()
      if not (at and near(at.X,x) and near(at.Y,y)) then icon.slot:SetPosition({X=x,Y=y}) end
     end
    end
   end
  end
 end
 local function pin_static_layers(widget,record)
  if record.layers_failed then return end
  local ok,why=pcall(pin_layers,widget,record)
  if not ok then
   record.layers_failed=true
   report('MINIMAP_STATIC_LAYER_ERROR|'..tostring(why):sub(1,200))
  end
 end
 -- FIX(radar-follow-footprint) #586: keep the whole visible rectangle over terrain.
 -- Measure in map canvas units to account for DPI, HUD scale, zoom and rotation.
 -- Depends on: radar-frame-coverage, the retainer and MapTexture's parent canvas.
 local function hud_half_size(widget)
  local box=widget:GetOuter():GetOuter().RetainerBox_0
  local canvas=widget.MapTexture:GetParent()
  local slate=StaticFindObject('/Script/UMG.Default__SlateBlueprintLibrary')
  if not (valid(box) and valid(canvas) and valid(slate)) then return end
  local frame,map=box:GetCachedGeometry(),canvas:GetCachedGeometry()
  local size=slate:GetLocalSize(frame)
  if not (finite(size.X) and finite(size.Y) and size.X>1 and size.Y>1) then return end
  local function point(x,y)
   local p=slate:AbsoluteToLocal(map,slate:LocalToAbsolute(frame,{X=x,Y=y}))
   return p.X,p.Y
  end
  -- Subtract the origin before taking magnitudes. Only the two basis
  -- vectors matter, even when the retainer has an offscreen render target.
  local x,y=point(0,0)
  local ax,ay=point(size.X,0)
  local bx,by=point(0,size.Y)
  local hx,hy=(math.abs(ax-x)+math.abs(bx-x))/2,(math.abs(ay-y)+math.abs(by-y))/2
  if finite(hx) and finite(hy) and hx>0 and hy>0 then return hx,hy end
 end
 local function measure_hud(widget,record)
  -- Keep the last good geometry across minimization or a transient layout reset.
  local ok,hx,hy=pcall(hud_half_size,widget)
  if ok and hx then record.half_x,record.half_y=hx,hy end
  record.zoom,record.angle=widget.CachedZoom,widget.CachedMapRotationAngle
 end
 -- A cropped PNG may be the only remaining layer if the optional terrain
 -- material failed. Use its actual centre, even for asymmetric crops.
 local function follow_axis(value,center,extent,margin,art,axis)
  local middle,half=center,state.capture_width/2
  if art then
   local low,high=art[1][axis],art[2][axis]
   middle,half=(low+high)/2,(high-low)/2
  end
  if margin then
   local travel=math.max(0,half-margin)
   value=math.max(middle-travel,math.min(middle+travel,value))
  end
  if extent then
   local limit=extent[axis]/2
   value=math.max(center-limit,math.min(center+limit,value))
  end
  return value
 end
 -- FIX(hud-minimap-center) #592
 -- Depends on: the Starter's atomic player preference, the capture origin, and
 -- minimap-sensor-icons-follow before and after a change in translation.
 local minimapCenterFile=nil
 local fixedCenter,nextCenterRead=false,0
 local function playfield_centered()
  if not minimapCenterFile then return false end
  local now=os.clock()
  if now>=nextCenterRead then
   -- #1072: one read a second; the service tick and a running follow loop both ask.
   nextCenterRead=now+1
   local file=io.open(minimapCenterFile,'rb')
   if file then
    fixedCenter=file:read(16)=='playfield'
    file:close()
   end
  end
  return fixedCenter
 end
 local function background_visible(widget)
  local visibility=widget.MapTexture:GetVisibility()
  local placeholder=valid(widget.EmptyTexture) and widget.EmptyTexture:GetVisibility() or 1
  return (visibility==0 or visibility==3 or visibility==4) and (placeholder==1 or placeholder==2)
 end
 local function bind_map_image(widget,record,image,background,frame)
  if valid(image) and not record.png_failed then
   local ok=pcall(function()
    if not same(background.Brush.ResourceObject,image) or not background_visible(widget) then
     background:SetBrushFromTexture(image,false)
     if not same(background.Brush.ResourceObject,image) then return end
     if valid(widget.EmptyTexture) then widget.EmptyTexture:SetVisibility(1) end
     background:SetVisibility(4)
    end
   end)
   -- A transient reset during paint can retry until the service tick decides fallback.
   if frame then return end
   if not ok or not same(background.Brush.ResourceObject,image) or not background_visible(widget) then
    record.png_failed=true
    report('MINIMAP_BRUSH_FALLBACK|map='..env.descriptor.name)
   end
  end
 end
 -- FIX(minimap-fixed-picture-check) T3FrontEndClient#1072: a view fixed on the playfield has nothing to follow, but the
 -- game can put its own texture and loading layer back at any moment (#1037). Where it does that is a Blueprint
 -- function (UI_Game_Map_C:UpdateTexture), and the runtime we ship never calls a hook on one. So a step 15 times a second
 -- only looks at what the map shows: the picture bound and the map image visible, the loading layer not. It binds the
 -- picture again only when that changed; nothing is written while it holds. No setting read, no translation read.
 -- Depends on: minimap-fixed-background (#1037) and bind_map_image; hud-minimap-center (#592) read by the service tick.
 local function fixed_picture(widget,record)
  if not record.background_image or record.png_failed then return false end
  local background=widget.MapTexture
  if same(background.Brush.ResourceObject,state.texture) and background_visible(widget) then return true end
  bind_map_image(widget,record,state.texture,background,true)
  return true
 end
 local function terrain_failure(record,why)
  record.terrain_failed=true
  if valid(record.terrain) then pcall(function() record.terrain:RemoveFromParent() end) end
  record.terrain=nil
  report('MINIMAP_TERRAIN_FALLBACK|'..tostring(why):sub(1,160))
 end
 -- #586: UpdateTranslation and UpdateMap move MapTexture itself. Its sibling
 -- already shares rotation and zoom through the canvas, but not this offset.
 local function align(widget,record)
  local offset=widget.MapTexture.RenderTransform.Translation
  if not same_point(record.terrain.RenderTransform.Translation,offset) then
   record.terrain:SetRenderTranslation({X=offset.X,Y=offset.Y})
  end
 end
 local function align_terrain(widget,record)
  if not valid(record.terrain) then return end
  local ok,why=pcall(align,widget,record)
  if not ok then terrain_failure(record,why) end
 end
 -- Both modes use the same projection. Only the moving mode needs edge clamping.
 -- FIX(minimap-follow-on-change) T3FrontEndClient#1072: the follow acts only when the view moved. It compares the
 -- translation it works out with the one it last wrote (numbers, no widget read); only then does it write it, shift
 -- the pinned icon layers and align the terrain, once each. Standing still it reads the player's position and nothing
 -- else. The once-a-second service tick passes verify: it also compares the widget's own translations, so a native
 -- reset is put right within a second, and picks up an icon set the game bound while the view stood still.
 -- Depends on: this runtime being the only writer of the HUD minimap's translation between native resets;
 -- minimap-sensor-icons-follow (#569) pinning from the translation the game placed a set at; radar-follow-footprint
 -- and radar-frame-coverage (#586) for the clamp and the terrain.
 local function follow_pawn(widget,record,initialize,verify)
  local scale,center=widget.MapScale,state.capture_center
  if not center or not finite(scale) or scale<=0 then return false end
  local x,y=center.X,center.Y
  local fixed=playfield_centered()
  if not fixed then
   local pawn=state.pc.Pawn
   local at=valid(pawn) and pawn:K2_GetActorLocation() or nil
   if not (at and finite(at.X) and finite(at.Y)) then return false end
   local art=record.terrain_failed and record.background_image and minimap and minimap.image_bounds
   local extent=minimap and minimap.extent
   x=follow_axis(at.X,x,extent,record.half_x and record.half_x/scale,art,1)
   y=follow_axis(at.Y,y,extent,record.half_y and record.half_y/scale,art,2)
  end
  -- FIX(minimap-follow-garbage) T3FrontEndClient#1059: it builds a table only to write one, and the kept icon set is
  -- reused while the canvas holds the same children.
  -- Depends on: the follow loop (#560), minimap-sensor-icons-follow (#569), radar-follow-footprint (#586).
  local tx,ty=-x*scale,-y*scale
  local written=record.written
  local moved=initialize or not (written and near(written.X,tx) and near(written.Y,ty))
  if not moved and verify then
   local target,default=widget.TargetTranslation,widget.DefaultMapTranslation
   moved=not (target and near(target.X,tx) and near(target.Y,ty))
      or not (default and near(default.X,tx) and near(default.Y,ty))
  end
  if moved or verify then
   -- A set the game bound since the last look was placed at the translation still on the widget.
   pin_static_layers(widget,record)
  end
  if moved then
   local translation={X=tx,Y=ty}
   widget.DefaultMapTranslation=translation
   widget.TargetTranslation=translation
   widget:UpdateTranslation(0,false)
   record.written=translation
  end
  -- FIX(minimap-fixed-background) #1037: the game can restore its loading layer or capture. A fixed view binds the
  -- map picture here (service tick, or the step that finds the switch); minimap-fixed-picture-check finds the game's
  -- own reset within a step. Keep the gap filler for moving views.
  -- Depends on: hud-minimap-center, radar-frame-coverage and a working map image.
  if fixed and record.background_image then bind_map_image(widget,record,state.texture,widget.MapTexture,true) end
  if valid(record.terrain) and record.terrain_fixed~=fixed then
   record.terrain:SetVisibility(fixed and 1 or 3)
   record.terrain_fixed=fixed
  end
  local applied=record.applied_center
  if not (applied and applied.X==tx and applied.Y==ty) then record.applied_center={X=tx,Y=ty} end
  if moved then
   pin_static_layers(widget,record)
   align_terrain(widget,record)
  end
  return true,fixed
 end
 -- #560: the client tick runs once a second, so a moving view jumped. Follow between
 -- ticks until the widget, world or pawn goes; an error is reported once and
 -- leaves the 1 s follow in place. #1072: 15 times a second at most (FOLLOW_MS), not
 -- every frame; minimap-follow-on-change does the work only when the view moved.
 local FOLLOW_MS=66
 local function start_follow(widget,record)
  if record.follow_loop or record.follow_failed then return end
  local owner,loop=state,{}
  record.follow_loop=loop
  local function step()
   if retired or state~=owner or not same(widget,record.widget) then return false end
   if widget.DefaultRadar then
    -- The full-screen map: the player's pan moves MapTexture, and the terrain goes with it.
    align_terrain(widget,record)
    return valid(record.terrain)
   end
   -- minimap-fixed-picture-check: a fixed view only checks its picture; the service tick places it and switches modes.
   -- Player and flag icons are the game's own and move without us.
   if fixedCenter then return fixed_picture(widget,record) end
   -- Zoom and rotation can change between service ticks. Cached geometry
   -- can be one paint behind, so sample again on the following step.
   local changed=record.zoom~=widget.CachedZoom or record.angle~=widget.CachedMapRotationAngle
   if changed or record.remeasure then measure_hud(widget,record) end
   record.remeasure=changed
   -- A view switched to the playfield keeps its steps only for a picture to check.
   return follow_pawn(widget,record,false) and (not fixedCenter or record.background_image)
  end
  local function frame()
   if record.follow_loop~=loop then return end
   local ok,keep=pcall(step)
   if ok and keep then
    ok,keep=pcall(ExecuteInGameThreadWithDelay,FOLLOW_MS,frame)
    if ok then return end
   end
   record.follow_loop=nil
   if not ok then
    record.follow_failed=true
    report('MINIMAP_FOLLOW_ERROR|'..tostring(keep):sub(1,200))
   end
  end
  local ok,why=pcall(ExecuteInGameThreadWithDelay,FOLLOW_MS,frame)
  if not ok then
   record.follow_loop=nil;record.follow_failed=true
   report('MINIMAP_FOLLOW_ERROR|'..tostring(why):sub(1,200))
  end
 end
 -- Retail and map-owned captures keep their native binding, size, zoom and rotation.
 local function native_hud(widget,record)
  if widget.DefaultRadar or not is_hud_minimap(widget) then return end
  if not state.created then
   local center={X=0,Y=0}
   local width=1024/widget.MapScale
   -- A native capture may still be binding. Never retire the radar for a missing origin.
   pcall(function()
    local capture=widget.MinimapCapture
    if not valid(capture) then capture=state.capture end
    if not valid(capture) then
     -- Before native binding, trust only a single capture in this world.
     capture=nil
     for _,candidate in ipairs(FindAllOf('BP_MinimapCapture_C') or {}) do
      if valid(candidate) and same(candidate:GetWorld(),state.world) then
       if capture then return end
       capture=candidate
      end
     end
    end
    if not valid(capture) or not same(capture:GetWorld(),state.world) then return end
    local component=capture.SceneCaptureComponent2D
    if not valid(component) then return end
    if finite(component.OrthoWidth) and component.OrthoWidth>0 then width=component.OrthoWidth end
    local origin=component:K2_GetComponentLocation()
    if origin and finite(origin.X) and finite(origin.Y) then center={X=origin.X,Y=origin.Y} end
   end)
   if minimap and minimap.center then center={X=minimap.center[1],Y=minimap.center[2]} end
   state.capture_center,state.capture_width=center,width
  end
  measure_hud(widget,record)
  local following,fixed=follow_pawn(widget,record,false,true)
  if following and (not fixed or record.background_image) then start_follow(widget,record) end
 end
 -- FIX(minimap-framing-recovery) #531, #532: a native minimap reset gets the authored center and frame back
 -- without undoing a player pan, and a placeholder left over a bound brush is cleared (background_visible).
 -- Depends on: the map descriptor's minimap center, frame and image; the native widget's
 -- DefaultMapTranslation, TargetTranslation, MapTexture and EmptyTexture fields.
 local function configure_framing(widget,record,initialize)
  local width=state.capture_width
  local scale=1024/width
  if initialize or math.abs(widget.CachedMapScale-scale)>math.max(1e-8,scale*1e-6) then
   widget.CachedMapScale=scale
   widget:UpdateScale(0)
  end
  if minimap.zoom then
   local zoom=minimap.zoom
   -- MapScale already includes DefaultZoom. A factor of one must show
   -- exactly the authored frame, including on widgets with non-unit zoom.
   local function to_native(factor) return factor/widget.DefaultZoom end
   local low=zoom.min and to_native(zoom.min) or widget.DefaultMinZoom
   local high=zoom.max and to_native(zoom.max) or widget.DefaultMaxZoom
   -- An omitted limit must not clamp an explicit map default.
   local initial=zoom.default and to_native(zoom.default)
   if not zoom.min then low=math.min(low,initial or high) end
   if not zoom.max then high=math.max(high,initial or low) end
   widget.DefaultMinZoom,widget.DefaultMaxZoom=low,high
   local wanted=initialize and initial or widget.TargetZoom
   local target=math.max(low,math.min(high,wanted))
   if initialize or target~=widget.TargetZoom then
    widget.CachedZoom,widget.TargetZoom=target,target
    widget:UpdateScale(0)
   end
  end
  if minimap.rotation_deg~=nil and (initialize or not finite(widget.CachedMapRotationAngle) or
     math.abs((widget.CachedMapRotationAngle-minimap.rotation_deg+180)%360-180)>.01) then
   local theta=math.rad(minimap.rotation_deg+90)
   widget:RotateMapToVector({X=math.cos(theta),Y=math.sin(theta)})
  end
  -- #556: the HUD follows the pawn by default. The full-screen map
  -- keeps its authored centre and the player's pan. #560: the 1 s tick only
  -- starts the follow loop; it also keeps following if that loop has failed.
  local hud=is_hud_minimap(widget)
  if hud and not widget.DefaultRadar then
   measure_hud(widget,record)
   record.remeasure=true
  end
  if widget.DefaultRadar then
   record.applied_center=nil
  elseif hud and follow_pawn(widget,record,initialize,true) then
   -- A fixed view without its own picture has nothing to check between ticks.
   if not fixedCenter or record.background_image then start_follow(widget,record) end
  elseif minimap.center then
   local translation={X=-minimap.center[1]*widget.MapScale,Y=-minimap.center[2]*widget.MapScale}
   local prior,target=widget.DefaultMapTranslation,widget.TargetTranslation
   -- Compare before changing the default. A distinct target is a player pan.
   local centered=not record.applied_center or same_point(target,prior) or same_point(target,record.applied_center)
   if not same_point(prior,translation) then widget.DefaultMapTranslation=translation end
   if centered and (initialize or not same_point(target,translation)) then
    widget.TargetTranslation=translation
    widget:UpdateTranslation(0,false)
   end
   -- FIX(minimap-fixed-background) #1037: native translation can restore the loading
  -- layer or capture between service ticks. Keep the gap filler for moving views.
  -- Depends on: hud-minimap-center, radar-frame-coverage and a working map image.
  if fixed and record.background_image then bind_map_image(widget,record,state.texture,widget.MapTexture,true) end
  if valid(record.terrain) and record.terrain_fixed~=fixed then
   record.terrain:SetVisibility(fixed and 1 or 3)
   record.terrain_fixed=fixed
  end
  record.applied_center=translation
   -- #569: icons placed while following go back with the view.
   if hud then pin_static_layers(widget,record) end
  end
  if minimap.frame and hud then
   local frame=widget:GetOuter():GetOuter()
   do
    local retainer=frame.RetainerBox_0
    local slot=valid(retainer) and retainer.Slot or nil
    if valid(slot) then
     local size=slot:GetSize()
     if slot:GetAutoSize() or not near(size.X,minimap.frame.width) or not near(size.Y,minimap.frame.height) then
      slot:SetAutoSize(false)
      slot:SetSize({X=minimap.frame.width,Y=minimap.frame.height})
     end
    end
   end
  end
 end
 -- Slate may restore a default slot during a same-resolution display change.
 local function slot_matches(slot,x,y,w,h)
  local size,at=slot:GetSize(),slot:GetPosition()
  return not slot:GetAutoSize() and near(size.X,w) and near(size.Y,h) and near(at.X,x) and near(at.Y,y)
 end
 -- FIX(radar-frame-coverage) #586: the PNG can cover less ground than the square
 -- HUD. Keep its real world bounds and draw the existing capture behind the gaps.
 -- Depends on: minimap-framing-recovery, the MapRotator canvas and native material.
 local function terrain_underlay(widget,record,bounds)
  if record.terrain_failed then return end
  local ok,why=pcall(function()
   local center,width=state.capture_center,state.capture_width
   local half=width/2
   local needed=bounds and is_hud_minimap(widget) and
    (bounds[1][1]>center.X-half+.01 or bounds[1][2]>center.Y-half+.01 or
     bounds[2][1]<center.X+half-.01 or bounds[2][2]<center.Y+half-.01)
   local terrain=record.terrain
   if not needed then
    if valid(terrain) then terrain:RemoveFromParent() end
    record.terrain=nil
    return
   end
   local background=widget.MapTexture
   local canvas=background:GetParent()
   if not valid(canvas) then return end
   if valid(terrain) and not same(terrain:GetParent(),canvas) then
    terrain:RemoveFromParent()
    terrain=nil
   end
   if not valid(terrain) then
    local class=StaticFindObject('/Script/UMG.Image')
    assert(valid(class),'missing_image_class')
    terrain=StaticConstructObject(class,canvas:GetOuter())
    assert(valid(terrain),'missing_terrain_image')
    record.terrain=keep(terrain)
    record.terrain_fixed=not widget.DefaultRadar and playfield_centered()
    terrain:SetVisibility(record.terrain_fixed and 1 or 3) -- Never intercept map input.
    local slot=canvas:AddChildToCanvas(terrain)
    assert(valid(slot),'missing_map_canvas')
    local pivot={X=.5,Y=.5}
    slot:SetAnchors({Minimum=pivot,Maximum=pivot})
    slot:SetAlignment(pivot)
    slot:SetAutoSize(false)
    -- EmptyTexture (offline/loading) is one layer below MapTexture.
    slot:SetZOrder(background.Slot:GetZOrder()-2)
    record.terrain_scale,record.terrain_material=nil,nil
   end
   if not same(record.terrain_material,widget.Material) then
    terrain:SetBrushFromMaterial(widget.Material)
    record.terrain_material=widget.Material
   end
   local scale=widget.MapScale
   if record.terrain_scale~=scale or not slot_matches(terrain.Slot,center.X*scale,center.Y*scale,width*scale,width*scale) then
    terrain.Slot:SetAutoSize(false)
    terrain.Slot:SetSize({X=width*scale,Y=width*scale})
    terrain.Slot:SetPosition({X=center.X*scale,Y=center.Y*scale})
    record.terrain_scale=scale
   end
  end)
  if not ok then terrain_failure(record,why);return end
  align_terrain(widget,record)
  if widget.DefaultRadar and valid(record.terrain) then start_follow(widget,record) end
 end
 local function configure_texture(widget,record)
  -- kept-object-identity: a map picture that is no longer the one imported is imported again, once.
  if state.texture and not valid(state.texture) then
   state.texture=nil
   local ok,image=pcall(texture_from_png,state.pc)
   if ok then state.texture=keep(image) end
  end
  local image=state.texture
  local background=widget.MapTexture
  local material=widget.Material
  bind_map_image(widget,record,image,background)
  if record.png_failed then image=nil end
  -- UpdateTexture may return before a valid brush is available.
  if not valid(image) and record.terrain then terrain_underlay(widget,record,nil) end
  if not valid(image) and (not same(background.Brush.ResourceObject,material) or not background_visible(widget)) then
   widget:UpdateTexture()
   if not same(background.Brush.ResourceObject,material) or not background_visible(widget) then return end
  end
  if not minimap or not (valid(image) or minimap.center or minimap.scale or minimap.extent) then return end
  local bounds=valid(image) and minimap.image_bounds or nil
  if bounds then terrain_underlay(widget,record,bounds) end
  local position=state.capture_center
  local spanX,spanY=state.capture_width,state.capture_width
  local x,y=position.X,position.Y
  if bounds then
   local lo,hi=bounds[1],bounds[2]
   spanX,spanY=hi[1]-lo[1],hi[2]-lo[2]
   x,y=(lo[1]+hi[1])/2,(lo[2]+hi[2])/2
  end
  local slot=background.Slot
  assert(valid(slot),'minimap_background_canvas_slot_required')
  local scale=widget.MapScale
  if record.background_scale~=scale or record.background_image~=valid(image) or
     not slot_matches(slot,x*scale,y*scale,spanX*scale,spanY*scale) then
   local pivot={X=.5,Y=.5}
   slot:SetAnchors({Minimum=pivot,Maximum=pivot})
   slot:SetAlignment(pivot)
   slot:SetAutoSize(false)
   slot:SetSize({X=spanX*widget.MapScale,Y=spanY*widget.MapScale})
   slot:SetPosition({X=x*widget.MapScale,Y=y*widget.MapScale})
   record.background_scale=widget.MapScale
   record.background_image=valid(image)
  end
 end
 -- Levels cooked without ValWorldSettings (Map Tool drafts) are framed from
 -- the map.json minimap block alone. Native settings stay the owner when present.
 local function authored_size()
  local extent=minimap and minimap.extent
  if type(extent)~='table' then return nil end
  local x,y=extent[1],extent[2]
  local scale=minimap.scale==nil and 1 or minimap.scale
  if not (finite(x) and finite(y) and finite(scale) and scale>0 and math.max(x,y)>0) then return nil end
  local cx,cy=0,0
  if minimap.center then
   cx,cy=minimap.center[1],minimap.center[2]
   if not (finite(cx) and finite(cy)) then return nil end
  end
  -- Bounds filter meshes around the world origin, so cover the offset centre.
  return math.max(x,y)/scale+2*math.max(math.abs(cx),math.abs(cy))
 end
 local function setup(pc,gs)
  own_world(pc,gs)
  local settings=original_settings(pc)
  local size
  if settings then size=settings.MapSize
  else
   size=authored_size()
   if not size then return end
   if not fallbackReported then
    fallbackReported=true
    report('BASE_WORLD_SETTINGS_FALLBACK|map='..env.descriptor.name..'|source=map.json|size='..size)
   end
  end
  local world=pc:GetWorld()

  local width=size
  local center={X=0,Y=0}
  if minimap then
   if minimap.extent then width=math.max(minimap.extent[1],minimap.extent[2]) end
   width=width/(minimap.scale or 1)
   if minimap.center then center={X=minimap.center[1],Y=minimap.center[2]} end
  end
  for _,actor in ipairs(FindAllOf('BP_MinimapCapture_C') or {}) do
   if valid(actor) and same(actor:GetWorld(),world) then
    if not minimap then
     state={pc=pc,gs=gs,world=world,map_owned_capture=true,capture=actor,widgets={}}
    else
     local component=actor.SceneCaptureComponent2D
     if not valid(component) or component.ProjectionType~=1 then return end
     local origin=component:K2_GetComponentLocation()
     if minimap.center then
      signature('/Script/Engine.Actor:K2_SetActorLocation',{{'NewLocation','StructProperty',0},{'bSweep','BoolProperty',24},
       {'SweepHitResult','StructProperty',32},{'bTeleport','BoolProperty',264},{'ReturnValue','BoolProperty',265}})
      local base=actor:K2_GetActorLocation()
      assert(actor:K2_SetActorLocation({X=base.X+center.X-origin.X,Y=base.Y+center.Y-origin.Y,Z=base.Z},
                                      false,{},true),'minimap_authored_capture_center_failed')
     else center={X=origin.X,Y=origin.Y} end
     if not minimap.extent and not minimap.scale then width=component.OrthoWidth end
     if width<=0 then return end
     component.OrthoWidth=width
     state={pc=keep(pc),gs=keep(gs),world=keep(world),settings=settings,map_size=size,capture_width=width,capture_center=center,
            capture=actor,capture_name=actor:GetFullName(),widgets={},component=keep(component),texture=keep(texture_from_png(pc))}
    end
    report('BASE_RADAR_CLIENT_MAP_CAPTURE_PRESENT|map='..env.descriptor.name)
    return
   end
  end
  verify_blueprints()
  signature('/Script/UMG.Widget:GetOwningPlayer',{{'ReturnValue','ObjectProperty',0}})
  signature('/Script/UMG.PanelWidget:GetChildrenCount',{{'ReturnValue','IntProperty',0}})
  local bottom,top,meshes=env.capture_bounds(gs,env.descriptor,size)
  local class=StaticFindObject(capturePath);if not valid(class) then class=LoadAsset(capturePath) end
  assert(valid(class) and class:GetFullName()=='BlueprintGeneratedClass '..capturePath,'radar_client_original_capture_class_required')
  local height=math.max(100000,top+11000)
  -- Exact original Pitch=-90,Yaw=0,Roll=-90 converted by UE5.3's FRotator
  -- quaternion formula (UnrealMath.cpp530), avoiding opaque transform locals.
  local transform={Rotation={X=.5,Y=.5,Z=-.5,W=.5},Translation={X=center.X,Y=center.Y,Z=height},Scale3D={X=1,Y=1,Z=1}}
  local api=loaded('/Script/Engine.Default__GameplayStatics','GameplayStatics /Script/Engine.Default__GameplayStatics')
  local actor=api:BeginDeferredActorSpawnFromClass(pc,class,transform,1,nil,0)
  assert(valid(actor),'radar_client_capture_begin_failed')
  state={pc=keep(pc),gs=keep(gs),world=keep(world),settings=settings,map_size=size,capture_width=width,capture_center=center,capture=actor,capture_name=actor:GetFullName(),widgets={},created=true,manual_capture=false}
  local finished=api:FinishSpawningActor(actor,transform,0);assert(same(actor,finished),'radar_client_capture_finish_identity')
  local component=actor.SceneCaptureComponent2D
  assert(valid(component) and same(component:GetOwner(),actor),'radar_client_original_capture_component_required')
  local target=component.TextureTarget
  assert(valid(target) and target:GetFullName()==targetName,'radar_client_original_material_target_required')
  assert(type(target.SizeX)=='number' and target.SizeX>0 and target.SizeX==target.SizeY,'radar_client_square_render_target_required')
  assert(component.ProjectionType==1,'radar_client_orthographic_projection_required')
  component.OrthoWidth=width
  component.MaxViewDistanceOverride=math.max(200000,math.sqrt(width*width/2+(height-bottom)^2)+1000)
  state.component=keep(component);state.target=keep(target);state.texture=keep(texture_from_png(pc))
  report('BASE_RADAR_CLIENT_CAPTURE_CREATED|mapSize='..size..'|width='..component.OrthoWidth..'|projectionSource='..(minimap and 'map.json' or 'ValWorldSettings.MapSize')..'|height='..height..'|mapMeshes='..meshes..'|target='..target:GetFullName()..'|pixels='..target.SizeX..'x'..target.SizeY)
 end
 local function sync_detection_range(widget,record,sensor)
  if valid(sensor) and not sensor:HasAuthority() then
   if state.detection_radius_available==nil then
    local ok,why=pcall(signature,detectionRadiusPath,{{'ReturnValue','FloatProperty',0}})
    state.detection_radius_available=ok
    if not ok then report('BASE_RADAR_CLIENT_RANGE_UNAVAILABLE|'..tostring(why):sub(1,400)) end
   end
   if state.detection_radius_available then
    local radius=sensor:GetDetectionRadius()
    if finite(radius) and radius>0 and finite(widget.DetectionRange) then
     if not record.last_detection_range or widget.DetectionRange~=record.last_detection_range then
      record.original_detection_range=widget.DetectionRange
     end
     if widget.DetectionRange~=radius then widget.DetectionRange=radius end
     record.last_detection_range=radius
     return
    end
   end
  end
  if record.last_detection_range and widget.DetectionRange==record.last_detection_range then
   widget.DetectionRange=record.original_detection_range
  end
  record.last_detection_range=nil
 end
 local function adopted_manager(gs)
  if not state.manager_signature_checked then
   signature(minimapManagerPath,{{'ReturnValue','ObjectProperty',0}})
   state.manager_signature_checked=true
  end
  local manager=gs:GetMinimapManager()
  if valid(manager) then
   if same(manager,state.adopted_manager) then return manager end
   return
  end
  local candidate
  for _,actor in ipairs(FindAllOf('ValMinimapManager') or {}) do
   if valid(actor) and same(actor:GetWorld(),state.world) then
    if candidate or actor:HasAuthority() or actor:GetClass():GetFullName()~=minimapManagerClass then return end
    candidate=actor
   end
  end
  if not candidate or candidate.r_MinimapPlayers:GetArrayNum()==0 then return end
  -- The replicated actor can exist without a game-state reference. Recover
  -- that reference locally so the stock widget can bind the feed.
  gs.r_MinimapManager=candidate
  if not same(gs:GetMinimapManager(),candidate) then
   gs.r_MinimapManager=nil
   error('radar_client_minimap_manager_readback_failed')
  end
  state.adopted_manager=candidate
  return candidate
 end
 local function recover_minimap_data(gs,widget,record)
  if state.minimap_data_failed then return end
  local ok,why=pcall(function()
   local manager=adopted_manager(gs)
   if valid(manager) and not same(record.data_manager,manager) then
    widget:BindMinimap()
    widget:OnMinimapData()
    record.data_manager=manager
    report('BASE_RADAR_CLIENT_MINIMAP_DATA_BOUND|map='..env.descriptor.name)
   end
  end)
  if not ok then
   state.minimap_data_failed=true
   report('BASE_RADAR_CLIENT_MINIMAP_DATA_ERROR|'..tostring(why):sub(1,400))
  end
 end
 -- FIX(client-station-radar) T3BackEndServer#947: the original BindRadarSensors draws a marker for every radar
 -- actor of the class (GetAllActorsOfClass), so a vehicle station's hidden health radar would get one. Its marker is
 -- removed from the canvas: the widget whose own object variable holds that radar. Depends on: UI_Game_Minimap_Radar_C
 -- keeping its radar in a Blueprint object variable (found by value, any name); an unfound one stays and is logged.
 local function drop_station_markers(canvas,stations)
  if #stations==0 then return 0 end
  local removed=0
  for index=canvas:GetChildrenCount()-1,0,-1 do
   local child=canvas:GetChildAt(index)
   local hit=false
   if valid(child) then
    pcall(function()
     child:GetClass():ForEachProperty(function(property)
      if not hit and property:GetFullName():find('^ObjectProperty ') then
       local value=child[property:GetFName():ToString()]
       for _,radar in ipairs(stations) do
        if valid(value) and same(value,radar) then hit=true end
       end
      end
     end)
    end)
   end
   if hit then child:RemoveFromParent();removed=removed+1 end
  end
  if removed<#stations and not state.station_marker_reported then
   state.station_marker_reported=true
   report('BASE_RADAR_CLIENT_STATION_MARKER|stations='..#stations..'|removed='..removed)
  end
  return removed
 end
 local function bind_native_radars(widget,record)
  local canvas=widget.RadarSensors
  if not valid(canvas) then return false end
  local before=canvas:GetChildrenCount();assert(type(before)=='number' and before>=0 and before<=64,'radar_client_native_radar_canvas_capacity')
  if env.retail and before~=0 then return true end
  local perTeam=env.descriptor.radars_per_team or 1
  local expected=2*perTeam
  local teams={0,0}
  local friendly
  local stations={}
  local ps=state.pc.PlayerState
  local localTeam=valid(ps) and ps.r_TeamId
  if env.retail and localTeam~=1 and localTeam~=2 then return false end
  for _,actor in ipairs(FindAllOf('BP_Objective_RadarSensor_C') or {}) do
   if valid(actor) and same(actor:GetWorld(),state.world) then
    assert(actor:GetClass():GetFullName()=='BlueprintGeneratedClass /Game/Topaz/Game/Objectives/BP_Objective_RadarSensor.BP_Objective_RadarSensor_C','radar_client_original_radar_class_required')
    local team=actor.r_TeamId
    if team~=1 and team~=2 then return false end
    if env.station_radar and env.station_radar(env.descriptor,actor) then
     stations[#stations+1]=actor
    else
     teams[team]=teams[team]+1
     if team==localTeam then friendly=actor end
    end
   end
  end
  -- Station markers the native init already drew leave the count; one that can't be found is counted as extra.
  local extra=0
  if before>0 then
   extra=#stations-drop_station_markers(canvas,stations)
   before=canvas:GetChildrenCount()
  end
  local complete=teams[1]==perTeam and teams[2]==perTeam
  -- The original widget has one detection center. Match its range to the
  -- friendly sensor only where there is exactly one center for that team.
  if not env.retail and perTeam==1 then sync_detection_range(widget,record,complete and friendly or nil) end
  if not complete then return false end
  -- Native initialization can run while only some replicated sensors exist.
  -- Rebuild that partial sensor layer once, after every team ID has arrived.
  if perTeam>1 and before>0 and before<expected+extra and not record.rebuilt_partial_radars then
   local radarClass=StaticFindObject('/Game/UI/Components/Game/UI_Game_Minimap_Radar.UI_Game_Minimap_Radar_C')
   if not valid(radarClass) then return false end
   for index=0,before-1 do
    local child=canvas:GetChildAt(index)
    if not valid(child) or not same(child:GetClass(),radarClass) then return false end
   end
   record.rebuilt_partial_radars=true
   canvas:ClearChildren()
   before=canvas:GetChildrenCount()
  end
  if before==0 then
   -- Invoke the exact original zero-parameter Blueprint only on its empty
   -- native canvas; it owns creation, binding, friendliness and positions.
   if env.retail then verify_blueprints() end
   widget:BindRadarSensors()
   extra=#stations-drop_station_markers(canvas,stations)
   local after=canvas:GetChildrenCount()
   if after~=expected+extra then return false end
   record.radar_canvas_ready=true
   report('BASE_RADAR_CLIENT_RADAR_CANVAS_BOUND|widget='..widget:GetFullName()..'|before=0|after='..after..'|radarActors='..expected..'|owner=OriginalBindRadarSensors|onlineFlagWrites=0')
   return true
  end
  -- Native initialization may already have populated the full canvas.
  if before~=expected+extra then return false end
  if not record.radar_canvas_ready then report('BASE_RADAR_CLIENT_RADAR_CANVAS_READY|widget='..widget:GetFullName()..'|before='..before..'|nativeBindCalls=0|radarActors='..expected);record.radar_canvas_ready=true end
  return true
 end
 local service={}
 function service.tick(pc,gs)
  own_world(pc,gs)
  local hide_minimap=env.descriptor.hide_minimap==true or env.descriptor.match_hide_minimap==true
  if not hide_minimap and not state and not env.retail then setup(pc,gs) end
  if not hide_minimap and (env.retail or (state and state.map_owned_capture)) then
   if not state then
    signature('/Script/UMG.Widget:GetOwningPlayer',{{'ReturnValue','ObjectProperty',0}})
    state={pc=pc,gs=gs,world=pc:GetWorld(),widgets={}}
   end
   for _,widget in ipairs(FindAllOf('UI_Game_Map_C') or {}) do
    if valid(widget) and same(widget:GetWorld(),state.world) and same(widget:GetOwningPlayer(),pc)
     and finite(widget.MapScale) and widget.MapScale>0
     and widget:GetVisibility()~=1 and widget:GetVisibility()~=2 then
     local key,name=widget:GetAddress(),widget:GetFullName()
     local record=state.widgets[key]
     if not record or not same(widget,record.widget) or record.name~=name then
      record={widget=widget,name=name};state.widgets[key]=record
     end
     if env.retail and env.descriptor.radars_per_team~=0 and not record.radar_canvas_ready then
      record.radar_canvas_ready=bind_native_radars(widget,record)
     end
     native_hud(widget,record)
    end
   end
   return true
  end
  if hide_minimap then
   if not state then
    signature('/Script/UMG.Widget:GetOwningPlayer',{{'ReturnValue','ObjectProperty',0}})
    state={pc=pc,gs=gs,world=pc:GetWorld()}
   end
   local hidden=false
   for _,widget in ipairs(FindAllOf('UI_Game_Map_C') or {}) do
    if valid(widget) and same(widget:GetWorld(),state.world) and same(widget:GetOwningPlayer(),pc) then
     if widget:GetVisibility()~=1 then widget:SetVisibility(1) end -- ESlateVisibility::Collapsed
     hidden=true
    end
   end
   if hidden and not state.reported then
    state.reported=true;report('BASE_RADAR_CLIENT_MINIMAP_HIDDEN|map='..env.descriptor.name)
   end
   return hidden
  end
  if not state then return false end
  assert(valid(state.capture) and state.capture:GetFullName()==state.capture_name and same(state.capture:GetWorld(),state.world),'radar_client_capture_identity_changed')
  -- A map.json fallback frame does not depend on native settings.
  if state.settings then
   assert(same(original_settings(pc),state.settings) and state.settings.MapSize==state.map_size,'radar_client_authored_map_contract_changed')
  end
  local count,projected,bound=0,0,0
  for _,widget in ipairs(FindAllOf('UI_Game_Map_C') or {}) do
   if valid(widget) and same(widget:GetWorld(),state.world) and same(widget:GetOwningPlayer(),pc) then
    count=count+1;local key=widget:GetAddress()
    local previous=state.widgets[key]
    if previous and (not valid(previous.widget) or previous.name~=widget:GetFullName()) then state.widgets[key]=nil end
    if not state.widgets[key] and valid(widget.MapTexture) and valid(widget.Material) then
     local prior=widget.MinimapCapture
     assert(not valid(prior) or same(prior,state.capture),'radar_client_foreign_widget_capture')
     state.widgets[key]={widget=widget,name=widget:GetFullName(),prior=prior}
     widget.MinimapCapture=state.capture
     widget:UpdateSublevel()
     if minimap then configure_framing(widget,state.widgets[key],true) end
     local baseScale=1024/state.capture_width
     assert(finite(widget.CachedMapScale) and math.abs(widget.CachedMapScale-baseScale)<=math.max(1e-8,baseScale*1e-6),
            'radar_client_native_widget_scale_mismatch')
     local expectedScale=widget.CachedMapScale*(minimap and widget.DefaultZoom or 1)
     assert(finite(widget.MapScale) and math.abs(widget.MapScale-expectedScale)<=math.max(1e-8,expectedScale*1e-6),
            'radar_client_marker_scale_mismatch')
     report('BASE_RADAR_CLIENT_WIDGET_BOUND|widget='..widget:GetFullName()..'|cachedScale='..widget.CachedMapScale..'|mapScale='..widget.MapScale..'|projectionWidthCm='..state.capture_width..'|zoom='..tostring(widget.CachedZoom))
    end
    if state.widgets[key] then
     assert(same(widget.MinimapCapture,state.capture),'radar_client_widget_binding_changed')
     if minimap then configure_framing(widget,state.widgets[key],false)
     else native_hud(widget,state.widgets[key]) end
     configure_texture(widget,state.widgets[key])
     projected=projected+1
     recover_minimap_data(gs,widget,state.widgets[key])
     if not state.manual_capture then
      signature('/Script/Engine.SceneCaptureComponent2D:CaptureScene',{})
      state.component:CaptureScene()
      state.manual_capture=true
      report('BASE_RADAR_CLIENT_CAPTURE_REQUESTED|source=bound_community_map')
     end
     if env.descriptor.radars_per_team~=0 and bind_native_radars(widget,state.widgets[key]) then bound=bound+1 end
     -- #569: register icons bound this tick at the translation they were placed with.
     if minimap and not widget.DefaultRadar and is_hud_minimap(widget) then pin_static_layers(widget,state.widgets[key]) end
    end
   end
  end
  state.widgets_seen=count;state.widgets_bound=bound
  return projected>0
 end
 function service.owned() return state end
 function service.retire(reason)
  if retired then return false end
  retired=true
  -- The exact owned client world/process remains the capture's native lifetime
  -- owner. Keep the resource record until that owner confirms teardown; do not
  -- destroy a still-bound capture or clear a native widget during map travel.
  if state then state.retired_reason=tostring(reason or 'caller');state.engine_records_retained=true end
  report('BASE_RADAR_CLIENT_RETIRED|reason='..tostring(reason or 'caller')..'|engineRecordsRetained=true')
  return true
 end
 return service
end

end)()
local releaseRadarBlueprintContracts=(function()
-- Original complete schemas; CPF_Parm-derived zero-argument calls.
return {["UpdateTexture"]={["path"]="/Game/UI/Components/Game/UI_Game_Map.UI_Game_Map_C:UpdateTexture",["parameters"]=0,["fields"]={["CallFunc_GetLevelTexture_Texture"]="ObjectProperty",["CallFunc_IsValid_ReturnValue"]="BoolProperty",["CallFunc_IsValid_ReturnValue_1"]="BoolProperty"}},["UpdateSublevel"]={["path"]="/Game/UI/Components/Game/UI_Game_Map.UI_Game_Map_C:UpdateSublevel",["parameters"]=0,["fields"]={["CallFunc_GetWorldSettings_ReturnValue"]="ObjectProperty",["CallFunc_Divide_DoubleDouble_ReturnValue"]="DoubleProperty",["CallFunc_Multiply_DoubleDouble_ReturnValue"]="DoubleProperty",["CallFunc_GetGameState_ReturnValue"]="ObjectProperty",["CallFunc_SelectFloat_ReturnValue"]="DoubleProperty",["CallFunc_Multiply_VectorFloat_ReturnValue"]="StructProperty",["CallFunc_Conv_VectorToVector2D_ReturnValue"]="StructProperty",["CallFunc_Add_Vector2DVector2D_ReturnValue"]="StructProperty",["CallFunc_Divide_DoubleDouble_B_ImplicitCast"]="DoubleProperty",["K2Node_VariableSet_DefaultMaxZoom_ImplicitCast"]="DoubleProperty",["CallFunc_SelectFloat_B_ImplicitCast"]="DoubleProperty",["CallFunc_SelectFloat_A_ImplicitCast"]="DoubleProperty",["CallFunc_Multiply_VectorFloat_B_ImplicitCast"]="DoubleProperty"}},["BindRadarSensors"]={["path"]="/Game/UI/Components/Game/UI_Game_Map.UI_Game_Map_C:BindRadarSensors",["parameters"]=0,["fields"]={["Temp_int_Array_Index_Variable"]="IntProperty",["CallFunc_Create_ReturnValue"]="ObjectProperty",["Temp_int_Loop_Counter_Variable"]="IntProperty",["CallFunc_AddChildToCanvas_ReturnValue"]="ObjectProperty",["CallFunc_Add_IntInt_ReturnValue"]="IntProperty",["CallFunc_GetObjectClass_ReturnValue"]="ClassProperty",["CallFunc_Map_Find_Value"]="DoubleProperty",["CallFunc_Map_Find_ReturnValue"]="BoolProperty",["Temp_real_Variable"]="DoubleProperty",["CallFunc_Conv_DoubleToVector_ReturnValue"]="StructProperty",["Temp_bool_Variable"]="BoolProperty",["CallFunc_GetAllActorsOfClass_OutActors"]="ArrayProperty",["CallFunc_Array_Get_Item"]="ObjectProperty",["K2Node_Select_Default"]="DoubleProperty",["CallFunc_MakeVector2D_ReturnValue"]="StructProperty",["CallFunc_K2_GetActorLocation_ReturnValue"]="StructProperty",["CallFunc_IsValid_ReturnValue"]="BoolProperty",["CallFunc_Multiply_VectorVector_ReturnValue"]="StructProperty",["CallFunc_Conv_VectorToVector2D_ReturnValue"]="StructProperty",["CallFunc_Array_Length_ReturnValue"]="IntProperty",["CallFunc_Add_Vector2DVector2D_ReturnValue"]="StructProperty",["CallFunc_Less_IntInt_ReturnValue"]="BoolProperty",["CallFunc_Conv_DoubleToVector_InDouble_ImplicitCast"]="DoubleProperty"}}}

end)()
local releaseRadarBoundsFactory=(function()
-- The cooked world supplies its own structures and terrain, including maps
-- with multiple meshes. Bounds choose camera height and clipping only.
return function(env)
 local valid,signature,scope=assert(env.valid),assert(env.signature),assert(env.scope)
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function finite(n) return type(n)=='number' and n==n and n>-math.huge and n<math.huge end
 return function(context,descriptor,size)
  scope();assert(valid(context) and context:GetFullName():find(descriptor.world,1,true),'radar_bounds_selected_world_required')
  local group=assert(community_radar_group(descriptor),'radar_bounds_community_package_required')
  local assetPrefix='StaticMesh /Game/Community/'..group..'/'
  local levelPrefix='StaticMesh /Game/Maps/Community/'..group..'/'
  signature('/Script/Engine.Actor:GetActorBounds',{{'bOnlyCollidingComponents','BoolProperty',0},{'Origin','StructProperty',8},{'BoxExtent','StructProperty',32},{'bIncludeFromChildActors','BoolProperty',56}})
  signature('/Script/Engine.PrimitiveComponent:GetCollisionEnabled',{{'ReturnValue','ByteProperty',0}})
  signature('/Script/Engine.PrimitiveComponent:GetCollisionObjectType',{{'ReturnValue','ByteProperty',0}})
  local world=context:GetWorld();local half=size/2
  local owned={bottom=math.huge,top=-math.huge,count=0}
  local shared={bottom=math.huge,top=-math.huge,count=0}
  for _,actor in ipairs(FindAllOf('StaticMeshActor') or {}) do
   if valid(actor) and same(actor:GetWorld(),world) and not actor.bHidden then
    local c=actor.StaticMeshComponent;local mesh=valid(c) and c.StaticMesh or nil
    if valid(mesh) and same(c:GetOwner(),actor) and same(c:GetWorld(),world)
     and not c.bHiddenInGame and c:GetCollisionEnabled()~=0 and c:GetCollisionObjectType()==0 then
     local origin,extent={},{};actor:GetActorBounds(true,origin,extent,false)
     if finite(origin.X) and finite(extent.X) and extent.X>=0 and math.abs(origin.X)<=half+extent.X
      and finite(origin.Y) and finite(extent.Y) and extent.Y>=0 and math.abs(origin.Y)<=half+extent.Y
      and finite(origin.Z) and finite(extent.Z) and extent.Z>=0 then
      local name=mesh:GetFullName()
      local bounds=(name:sub(1,#assetPrefix)==assetPrefix or name:sub(1,#levelPrefix)==levelPrefix) and owned or shared
      bounds.bottom=math.min(bounds.bottom,origin.Z-extent.Z)
      bounds.top=math.max(bounds.top,origin.Z+extent.Z)
      bounds.count=bounds.count+1
     end
    end
   end
  end
  local bounds=owned.count>0 and owned or shared
  if bounds.count==0 then return 0,0,0 end
  return bounds.bottom,bounds.top,bounds.count
 end
end

end)()
local releaseNativeWorldSettingsFactory=(function()
-- The original UILibrary selects UWorld's actual native settings object.
-- The client reads the capture width from the loaded level.
return function(env)
 local valid,signature,scope,report=assert(env.valid),assert(env.signature),assert(env.scope),assert(env.report)
 local library=nil;local emitted={}
 return function(context,descriptor)
  scope();assert(valid(context) and type(descriptor)=='table' and context:GetFullName():find(descriptor.world,1,true),'native_settings_selected_context_required')
  signature('/Script/ValhallaUI.UILibrary:GetWorldSettings',{{'WorldContextObject','ObjectProperty',0},{'ReturnValue','ObjectProperty',8}})
  if not valid(library) then library=StaticFindObject('/Script/ValhallaUI.Default__UILibrary') end
  assert(valid(library) and library:GetFullName()=='UILibrary /Script/ValhallaUI.Default__UILibrary','native_settings_original_library_required')
  local settings=library:GetWorldSettings(context);local world=context:GetWorld()
  local settingsClass='/Script/Valhalla.ValWorldSettings'
  if not valid(settings) or settings:GetClass():GetFullName()~='Class '..settingsClass then return nil end
  assert(valid(world) and valid(settings:GetWorld()) and settings:GetWorld():GetAddress()==world:GetAddress(),'native_settings_actual_same_world_owner_required')
  local size=settings.MapSize
  if not (type(size)=='number' and size>0 and size<math.huge) then return nil end
  local read,name=pcall(function() return settings.MapName:ToString() end)
  if not read or type(name)~='string' or not name:match('%S') then name=descriptor.name end
  local key=world:GetAddress()..'|'..settings:GetAddress()..'|'..settings:GetFullName()
  if not emitted[key] then
   emitted[key]=true
   report('BASE_WORLD_SETTINGS_NATIVE|map='..descriptor.name..'|size='..size..'|class='..settingsClass..'|mapName='..name:gsub('[\r\n|]',' '))
  end
  return settings
 end
end

end)()
local releaseRadarRuntimeFactory=(function()
-- Normal network clients only. Actual remote world owns map selection.
return function(env)
 local valid,report,scope=assert(env.valid),assert(env.report),assert(env.scope)
 local descriptors=assert(env.map_descriptors);local service,power,turrets,identity;local retired={}
 local captureBounds=assert(env.capture_bounds_factory)(env)
 local guard=assert(env.guard_factory)(env)
 local nativeSettings=assert(env.world_settings_guard_factory)(env)
 -- FIX(t2-minimap-turrets) #327, Tribes3MapTool#57: base turrets are bound to the minimap from map data.
 -- Depends on: descriptor.turrets_per_team, a community radar group, UI_Game_Map:BindTurrets.
 local function draft_turret_recovery(descriptor,pc,world)
  local expected=descriptor.turrets_per_team
  if not expected or descriptor.hide_minimap or not community_radar_group(descriptor) then return end
  local bindPath='/Game/UI/Components/Game/UI_Game_Map.UI_Game_Map_C:BindTurrets'
  local turretClass='BlueprintGeneratedClass /Game/Topaz/Game/AI/BotPawns/BP_Topaz_BaseTurret.BP_Topaz_BaseTurret_C'
  local attempted={}
  local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
  return function()
   local ps=pc.PlayerState
   if not valid(ps) or (ps.r_TeamId~=1 and ps.r_TeamId~=2) then return end
   local pending={}
   for _,widget in ipairs(FindAllOf('UI_Game_Map_C') or {}) do
    if valid(widget) and same(widget:GetWorld(),world) and same(widget:GetOwningPlayer(),pc)
       and type(widget.MapScale)=='number' and widget.MapScale>0 and widget.MapScale<math.huge then
     local key=widget:GetAddress()
     local canvas=widget.Turrets
     if not attempted[key] and valid(canvas) and canvas:GetChildrenCount()==0 then
      pending[#pending+1]={widget=widget,canvas=canvas,key=key}
     end
    end
   end
   if #pending==0 then return end
   local teams,seen={0,0},{}
   for _,actor in ipairs(FindAllOf('BP_Topaz_BaseTurret_C') or {}) do
    if valid(actor) and same(actor:GetWorld(),world) then
     local key=actor:GetAddress()
     if not seen[key] then
      seen[key]=true
      if actor:GetClass():GetFullName()~=turretClass then return end
      local team=actor:GetTeamId()
      if team~=1 and team~=2 then return end
      teams[team]=teams[team]+1
     end
    end
   end
   if teams[1]~=expected or teams[2]~=expected then return end
   local binder=StaticFindObject(bindPath)
   if not valid(binder) or binder:GetFullName()~='Function '..bindPath then return end
   for _,entry in ipairs(pending) do
    -- The stock Blueprint owns widget creation, position and team colour.
    -- Calling it on an already populated canvas can add duplicate icons.
    attempted[entry.key]=true
    entry.widget:BindTurrets()
    local actual=entry.canvas:GetChildrenCount()
    local event=actual==2*expected and 'DRAFT_MINIMAP_TURRETS_BOUND' or 'DRAFT_MINIMAP_TURRETS_INCOMPLETE'
    report(event..'|map='..descriptor.name..'|expected='..(2*expected)..'|actual='..tostring(actual))
   end
  end
 end
 local runtime={}
 function runtime.tick(pc,gs)
  scope();guard(pc,gs)
  assert(not pc:HasAuthority() and not gs:HasAuthority(),'radar_runtime_network_client_required')
  local world=pc:GetWorld();local name=gs:GetFullName();local key=name..'|'..gs:GetAddress()..'|'..world:GetAddress()
  if identity~=key then
   if power then power.retire();power=nil end
   if service then service.retire('remote_world_changed');retired[#retired+1]=service end
   service=nil;turrets=nil;identity=key
   local selected,retail
   for _,descriptor in pairs(descriptors) do
    local stock=descriptor.native==true and type(descriptor.package)=='string'
     and descriptor.package:find('/Game/Maps/Active/',1,true)==1
    if (stock or community_radar_group(descriptor)) and name:find(descriptor.world,1,true) then
     assert(not selected,'radar_runtime_ambiguous_actual_remote_map')
     selected,retail=descriptor,stock
    end
   end
   if not selected then return true end
   local e={};for k,v in pairs(env) do e[k]=v end
   e.world_prefix=selected.world;e.client_context_guard=guard;e.descriptor=selected;e.world_settings_guard=nativeSettings
   e.capture_bounds=captureBounds;e.retail=retail
   if not retail then power=releaseRadarPowerFactory(e) end
   service=assert(env.helper_factory)(e)
   turrets=draft_turret_recovery(selected,pc,world)
  end
  if power then
   local ok,why=pcall(power.tick,gs)
   if not ok then
    report('BASE_RADAR_CLIENT_POWER_ERROR|'..tostring(why):sub(1,500))
    power.retire();power=nil
   end
  end
  if not service then return true end
  local ok,result=pcall(service.tick,pc,gs)
  if ok then
   if result and turrets then
    local bound,why=pcall(turrets)
    if not bound then
     report('DRAFT_MINIMAP_TURRETS_ERROR|'..tostring(why):sub(1,400))
     turrets=nil
    end
   end
   return result
  end
  report('BASE_RADAR_CLIENT_ERROR|'..tostring(result):sub(1,500))
  service.retire('capture_failed');retired[#retired+1]=service;service=nil
  return false
 end
 function runtime.owned() return {current=service,identity=identity,retired=retired} end
 return runtime
end

end)()
local releaseRadarRuntime=releaseRadarRuntimeFactory({valid=valid,report=report,scope=scope,signature=signature,
 -- FIX(client-station-radar) T3BackEndServer#947: the radar client leaves a station's health radar out.
 -- Depends on: assetPacks.station_radar(row,actor) answering the pack actor of a station radar, else nil.
 station_radar=assetPacks.station_radar,
 map_descriptors=mapDefinitions,guard_factory=releaseRadarGuardFactory,helper_factory=releaseRadarHelperFactory,
 capture_bounds_factory=releaseRadarBoundsFactory,world_settings_guard_factory=releaseNativeWorldSettingsFactory,blueprint_contracts=releaseRadarBlueprintContracts})

local refresh_radar_border=(function()
    local keep=keep or function(o) return o end  -- kept-object-identity: client.lua's keep (plain where a test cuts this out)
    local filename, matches=tostring(@@FLAG_MARKERS@@):gsub('flag_markers%.lua$', 'radar_border.png')
    local file=matches==1 and io.open(filename,'rb')
    if not file then return function() end end
    file:close()

    local retainer,artwork,artworkSlot,texture,layoutKey,disabled
    local function detach()
        if valid(artwork) then artwork:RemoveFromParent() end
        retainer,artwork,artworkSlot,layoutKey=nil,nil,nil,nil
    end
    local function visible(widget)
        if not valid(widget) then return false end
        local visibility=widget:GetVisibility()
        return visibility~=1 and visibility~=2
    end
    local function refresh(pc,world)
        local current, nativeSlot, canvas
        local canvasClass=StaticFindObject('/Script/UMG.CanvasPanel')
        if not valid(canvasClass) then return end
        for _,frame in ipairs(FindAllOf('UI_Game_MiniMap_C') or {}) do
            if valid(frame) and same_object(frame:GetWorld(),world)
               and same_object(frame:GetOwningPlayer(),pc)
               and (valid(frame:GetParent()) or frame:IsInViewport())
               and visible(frame) and visible(frame.Map) and visible(frame.RetainerBox_0) then
                local box=frame.RetainerBox_0
                local parent=box:GetParent()
                if valid(parent) and parent:IsA(canvasClass) and valid(box.Slot) then
                    current,nativeSlot,canvas=box,box.Slot,parent
                    break
                end
            end
        end
        if not same_object(current,retainer) or (valid(artwork) and not same_object(artwork:GetParent(),canvas)) then
            detach()
        end
        if not current then return end

        local offsets=nativeSlot:GetOffsets()
        local width,height=offsets.Right,offsets.Bottom
        local anchors,alignment=nativeSlot:GetAnchors(),nativeSlot:GetAlignment()
        if nativeSlot:GetAutoSize() then
            -- #586: desired size can differ from the actual allocation. Both
            -- siblings use canvas-local units, so do not apply viewport DPI again.
            local ok,x,y=pcall(function()
                local slate=StaticFindObject('/Script/UMG.Default__SlateBlueprintLibrary')
                if not valid(slate) then return end
                local size=slate:GetLocalSize(current:GetCachedGeometry())
                if size.X>0 and size.Y>0 and size.X<math.huge and size.Y<math.huge then return size.X,size.Y end
            end)
            if not ok or not x then
                local desired=current:GetDesiredSize()
                x,y=desired.X,desired.Y
            end
            -- Stretched axes use trailing margins rather than fixed sizes.
            if anchors.Minimum.X==anchors.Maximum.X and x>0 then width=x end
            if anchors.Minimum.Y==anchors.Maximum.Y and y>0 then height=y end
        end
        local z=nativeSlot:GetZOrder()+1
        local key=table.concat({offsets.Left,offsets.Top,width,height,
            anchors.Minimum.X,anchors.Minimum.Y,anchors.Maximum.X,anchors.Maximum.Y,
            alignment.X,alignment.Y,z},',')

        if not valid(artwork) then
            if not valid(texture) then
                signature('/Script/Engine.KismetRenderingLibrary:ImportFileAsTexture2D',
                    {{'WorldContextObject','ObjectProperty',0},{'Filename','StrProperty',8},{'ReturnValue','ObjectProperty',24}})
                local path='/Script/Engine.Default__KismetRenderingLibrary'
                texture=keep(loaded(path,'KismetRenderingLibrary '..path):ImportFileAsTexture2D(pc,filename))
                assert(valid(texture),'radar_border_texture_unavailable')
            end
            local imageClass=StaticFindObject('/Script/UMG.Image')
            assert(valid(imageClass),'radar_border_image_class_unavailable')
            artwork=keep(StaticConstructObject(imageClass,canvas:GetOuter()))
            assert(valid(artwork),'radar_border_image_unavailable')
            artwork:SetBrushFromTexture(texture,false)
            artwork:SetVisibility(3) -- Hit-test invisible.
            artworkSlot=canvas:AddChildToCanvas(artwork)
            assert(valid(artworkSlot),'radar_border_slot_unavailable')
            artworkSlot:SetAutoSize(false)
            retainer=current
            layoutKey=nil
        end
        if key~=layoutKey then
            artworkSlot:SetAnchors({Minimum={X=anchors.Minimum.X,Y=anchors.Minimum.Y},
                                    Maximum={X=anchors.Maximum.X,Y=anchors.Maximum.Y}})
            artworkSlot:SetAlignment({X=alignment.X,Y=alignment.Y})
            artworkSlot:SetOffsets({Left=offsets.Left,Top=offsets.Top,Right=width,Bottom=height})
            artworkSlot:SetZOrder(z)
            layoutKey=key
        end
    end
    return function(pc,world)
        if disabled then return end
        local ok,why=pcall(refresh,pc,world)
        if not ok then
            disabled=true
            pcall(detach)
            report('RADAR_BORDER_UNAVAILABLE|'..tostring(why):sub(1,240))
        end
    end
end)()

local postMatchEscapeBound=false
local observe_post_match_result,postMatchEscapeActive
-- FIX(game-thread-only-callbacks) T3FrontEndClient#1130 [MUST STAY ACTIVE]: Escape on the results screen is read on the
-- game thread (WatchKey), only from the results phase on; a UE4SS key bind would run this Lua on another thread.
-- Depends on: the menu's WatchKey; the watch ending when the results phase, the controller or the match ends.
local watch_post_match_escape=function() end
local escapeWatch
local function bind_post_match_escape(gs,pc)
 -- Escape belongs to the retail pause menu until results. On a later match
 -- the callbacks may still be registered, but must not enqueue or inspect UI.
 postMatchEscapeActive=false
 if stopped or not valid(gs) or gs:HasAuthority() then return end
 local info=gs.r_GameplayPhaseInfo
 if not info or info.Phase.TagName:ToString()~='GamePhase.GameplayEndedPhase' then return end
 postMatchEscapeActive=true
 if postMatchEscapeBound then watch_post_match_escape(pc) return end
 local path='/Game/UI/RallyHereUpdates/UI_Scene_Result_Frontier_RH_v2.UI_Scene_Result_Frontier_RH_v2_C'
 local menuClass='WidgetBlueprintGeneratedClass /Game/UI/RallyHereUpdates/Shared/Scenes/UI_Scene_Menu_RH_v2.UI_Scene_Menu_RH_v2_C'
 local menuHide='/Script/RallyHereStart.RHWidget:OnHide'
 if not valid(StaticFindObject(menuHide)) then return end
 postMatchEscapeBound=true
 local pending,checked,failed,reported=false,false,false,false
 local closing
 local function same(a,b)
  return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() and a:GetFullName()==b:GetFullName()
 end
 local function results_world()
  scope()
  if not postMatchEscapeActive or stopped or failed then return end
  local gs=state()
  if not valid(gs) or gs:HasAuthority()
   or gs.r_GameplayPhaseInfo.Phase.TagName:ToString()~='GamePhase.GameplayEndedPhase' then return end
  return gs:GetWorld()
 end
 local function owns_widget(widget,world)
  if not valid(widget) or not same(widget:GetWorld(),world) then return false end
  local pc=widget:GetOwningPlayer()
  return valid(pc) and pc:IsLocalPlayerController() and not pc:HasAuthority() and same(pc:GetWorld(),world)
 end
 local function active_result()
  if closing then return end
  local world=results_world()
  if not valid(world) then return end
  local result=nil
  for _,widget in ipairs(FindAllOf('UI_Scene_Result_Frontier_RH_v2_C') or {}) do
   if owns_widget(widget,world) and widget:GetClass():GetFullName()=='WidgetBlueprintGeneratedClass '..path
    and widget:IsVisible() and widget:IsTopViewRoute() then
    if result then return end
    result=widget
   end
  end
  return result
 end
 local function fail(reason)
  pending=false
  if failed then return end
  failed=true
  report('POST_MATCH_ESCAPE_ERROR|'..tostring(reason))
 end
 local returning=false
 -- FIX(game-drawn-board) T3BackEndServer#1391: only the in-game menu's match has PostMatchBoard. It reads the Starter's
 -- board while this results widget lives and the results phase lasts, never before.
 -- Depends on: active_result() for the widget; the address and the full name checked again before every use.
 local boardFor
 local function open_board(result)
  if not PostMatchBoard or boardFor then return end
  local address,name=result:GetAddress(),result:GetFullName()
  boardFor=name
  PostMatchBoard(result,function()
   local world=results_world()
   if valid(world) and valid(result) and result:GetAddress()==address and result:GetFullName()==name
    and owns_widget(result,world) then return true end
   boardFor=nil
   return false
  end)
 end
 observe_post_match_result=function()
  if returning and (boardFor or not PostMatchBoard) then return end
  local result=active_result()
  if not result then return end
  local drawn,err=pcall(open_board,result)
  if not drawn then boardFor=true;report('POST_MATCH_BOARD_ERROR|'..tostring(err):sub(1,200)) end
  if returning then return end
  returning=true
  report('POST_MATCH_SCOREBOARD_VISIBLE')
  ExecuteInGameThreadWithDelay(8000,function()
   scope()
   report('POST_MATCH_RETURN_READY')
  end)
 end
 local function on_escape()
  if not postMatchEscapeActive or closing or pending or failed or stopped then return end
  pending=true
  local queued,reason=pcall(ExecuteInGameThread,function()
   local ok,why=pcall(function()
    local result=active_result()
    if not result then pending=false;return end
    -- Retain identity only. A native menu transition can destroy the result widget.
    local address,name=result:GetAddress(),result:GetFullName()
    -- Let the normal press/release handler take the menu route first.
    ExecuteInGameThreadWithDelay(175,function()
     pending=false
     local handled,err=pcall(function()
      local result=active_result()
      if not valid(result) or result:GetAddress()~=address or result:GetFullName()~=name then return end
      if not checked then signature(path..':OnNavigateMenu',{});checked=true end
      result:OnNavigateMenu()
      if not reported and result:GetViewManager():GetTopViewRoute():ToString()=='StartMenu' then
       reported=true;report('POST_MATCH_ESCAPE_MENU|route=StartMenu|nativeHandler=true')
      end
     end)
     if not handled then fail(err) end
    end)
   end)
   if not ok then fail(why) end
  end)
  if not queued then fail(reason) end
 end
 local ok,why=pcall(function()
  signature(menuHide,{})
  RegisterHook(menuHide,function(context)
   if not postMatchEscapeActive or stopped or failed then return end
   local observed,err=pcall(function()
    local world=results_world()
    local widget=context:get()
    if not valid(world) or not valid(widget) or widget:GetClass():GetFullName()~=menuClass
     or not owns_widget(widget,world) then return end
    -- A native Back can close StartMenu before the queued Escape callback.
    local token={}
    closing=token
    ExecuteInGameThreadWithDelay(250,function() if closing==token then closing=nil end end)
   end)
   if not observed then fail(err) end
  end)
  watch_post_match_escape=function(controller)
   if not valid(controller) or same_object(escapeWatch,controller) then return end
   local watched=controller
   escapeWatch=watched
   -- One line when the watch starts and one when it first sees Escape, each once per results phase, so a log tells
   -- a missed key from the game handling Escape itself. UE has no getter for the input mode; the cursor is the nearest.
   local seen=false
   report('POST_MATCH_ESCAPE_WATCH|started|cursor='..tostring(watched.bShowMouseCursor))
   WatchKey(watched,Key.ESCAPE,function()
    if not seen then seen=true;report('POST_MATCH_ESCAPE_WATCH|escape_seen') end
    on_escape()
   end,function()
    if postMatchEscapeActive and not stopped and escapeWatch==watched then return true end
    if escapeWatch==watched then escapeWatch=nil end
    return false
   end)
  end
  watch_post_match_escape(pc)
  report('POST_MATCH_ESCAPE_READY')
 end)
 if not ok then fail(why) end
end

local arcTraceFactory=(function()
-- Sweep a thrown object's ballistic arc with a few line traces and return the
-- first surface it would cross. Shared by pictures drawn ahead of a server
-- object (the thrower's flag today); never moves anything and sends nothing.
-- FIX(flag-throw-lead) T3BackEndServer#1171: the thrower's flag picture never passes the first surface on its arc.
-- Depends on: KismetSystemLibrary.LineTraceSingleForObjects filling the OutHit table (ImpactPoint, else Location,
-- either on the table or under its OutHit key); no readable hit, no answer and the reason why.
return function(env)
 local valid=env.valid
 local NO_COLOUR={R=0,G=0,B=0,A=0}
 local SEGMENTS=3
 local system
 local function finite(v)
  return v~=nil and type(v.X)=='number' and math.abs(v.X)<1e8 and type(v.Y)=='number'
   and math.abs(v.Y)<1e8 and type(v.Z)=='number' and math.abs(v.Z)<1e8
 end
 -- The arc point after t seconds: from + velocity x t + gravity x t^2 / 2 (Z only).
 local function at(from,velocity,gravityZ,t)
  return {X=from.X+velocity.X*t,Y=from.Y+velocity.Y*t,Z=from.Z+velocity.Z*t+0.5*gravityZ*t*t}
 end
 -- Sweep WorldStatic and WorldDynamic along the arc in a few segments. Returns
 -- the clear time (duration when nothing blocks) and the hit point, or nil and
 -- 'unreadable' (a hit came back with no finite point) or 'refused' (the call
 -- failed or did not return a bool) and the error.
 local function sweep(context,from,velocity,gravityZ,duration,ignore,segments)
  local ok,clear,point=pcall(function()
   if not valid(system) then system=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary') end
   assert(valid(system),'arc_trace_unavailable')
   assert(finite(from) and finite(velocity) and type(gravityZ)=='number' and duration>=0,'arc_trace_input')
   local n=segments or SEGMENTS
   local a=from
   for i=1,n do
    local t0,t1=duration*(i-1)/n,duration*i/n
    local b=at(from,velocity,gravityZ,t1)
    local hit={}
    local blocked=system:LineTraceSingleForObjects(context,a,b,{0,1},true,ignore,0,hit,true,
                                                   NO_COLOUR,NO_COLOUR,0)
    if blocked==true then
     -- UE4SS may fill the table itself or put the struct under the parameter's name.
     local r=hit.OutHit or hit
     local p=r.ImpactPoint
     if not finite(p) then p=r.Location end
     if not finite(p) then return nil,'unreadable' end
     local dx,dy,dz=b.X-a.X,b.Y-a.Y,b.Z-a.Z
     local length2=dx*dx+dy*dy+dz*dz
     local f=length2>0 and ((p.X-a.X)*dx+(p.Y-a.Y)*dy+(p.Z-a.Z)*dz)/length2 or 0
     return t0+(t1-t0)*math.max(0,math.min(1,f)),{X=p.X,Y=p.Y,Z=p.Z}
    end
    assert(blocked==false,'arc_trace_unconfirmed')
    a=b
   end
   return duration
  end)
  if not ok then return nil,'refused',tostring(clear) end
  if clear then return clear,point end
  return nil,point
 end
 return {sweep=sweep,at=at}
end
end)()
local arcTrace=arcTraceFactory({valid=valid})
local flagReleaseFactory=(function()
-- Initialize a detached flag proxy from its first authoritative movement update.
return function(env)
 local valid,scope,signature,report=env.valid,env.scope,env.signature,env.report
 -- FIX(kept-object-identity) T3BackEndServer#1252: a release's flag and root and a blend row's mesh are kept through
 -- env.keep, so a later frame's valid() fails once a slot is another object. Depends on: client.lua's keep/valid pair.
 local keep=env.keep or function(o) return o end
 local attach='/Script/Engine.Actor:OnRep_AttachmentReplication'
 local move='/Script/Engine.Actor:OnRep_ReplicatedMovement'
 -- FIX(flag-stand-lift-on-state) T3FrontEndClient#1072: a stand flag's replication, passed on by address (stand
 -- flag address -> handler), sets its stand icon in that frame. One table lookup a call; called under pcall, so a
 -- failing handler never stops this service.
 -- Depends on: the flag marker service filling env.flag_events (client.lua flagStandEvents) once a second.
 local standEvents=env.flag_events or {}
 local flagClass='BlueprintGeneratedClass /Game/Topaz/Pickups/BP_TopazPickup_Flag.BP_TopazPickup_Flag_C'
 local world=env.world
 local active,logged=true,0
 local pending={}
 -- FIX(flag-placement-catch) #1173. A new notification can arrive during a native read.
 -- Depends on: each movement or attachment ending the previous placement for that flag alone.
 local placing={}
 -- The release offset is the carrier's speed times the network delay, in any
 -- throw direction. Limits follow both; fixed bounds only stop teleports.
 local MARGIN_CM,SANITY_CM,BASE_AGE,MAX_AGE,MAX_LOGS=400,4000,0.20,1.0,200
 local EASE_MIN,EASE_MAX,EASE_RATE=0.12,0.6,2500
 -- The thrower's flag art leads the trailing server flag by its own velocity
 -- times the full round trip. The flag state on screen is half a round trip
 -- old, and the thrower's pawn reaches the server half a round trip later, so
 -- the pawn and the server flag meet at the shown position + v x round trip.
 local LEAD_SHARE,LEAD_MAX_CM,LEAD_MAX_TIME,RETURN_JUMP_CM=1.0,4000,10,1000
 -- Surface margin, turn fade (over 60 degrees), expiry fade, grounded speed.
 local TRACE_MARGIN_CM,TURN_FADE,TURN_COS,EXPIRE_FADE,GROUND_VZ=30,0.15,0.5,0.2,50
 local leadOK=true
 local arc=env.arcTrace
 -- Per match: the first TRACE_TRIES sweeps that hit or fail decide whether the
 -- hit can be read here at all; if none could, stop sweeping and say so once.
 local TRACE_TRIES=3
 local traceTries,traceGood,traceOff=0,0,false
 local worldGravity
 local function arc_at(from,v,g,t)
  return {X=from.X+v.X*t,Y=from.Y+v.Y*t,Z=from.Z+v.Z*t+0.5*g*t*t}
 end
 local function same(a,b)return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()end
 local function bounded_vector(v)
  return type(v.X)=='number' and math.abs(v.X)<1e8
   and type(v.Y)=='number' and math.abs(v.Y)<1e8
   and type(v.Z)=='number' and math.abs(v.Z)<1e8
 end
 signature(attach,{})
 signature(move,{})
 signature('/Script/Engine.Actor:K2_SetActorLocation',{{'NewLocation','StructProperty',0},{'bSweep','BoolProperty',24},
  {'SweepHitResult','StructProperty',32},{'bTeleport','BoolProperty',264},{'ReturnValue','BoolProperty',265}})
 signature('/Script/Engine.GameplayStatics:RebaseZeroOriginOntoLocal',{{'WorldContextObject','ObjectProperty',0},
  {'WorldLocation','StructProperty',8},{'ReturnValue','StructProperty',32}})
 signature('/Script/Engine.GameplayStatics:GetTimeSeconds',{{'WorldContextObject','ObjectProperty',0},{'ReturnValue','DoubleProperty',8}})
 local statics=StaticFindObject('/Script/Engine.Default__GameplayStatics')
 assert(valid(statics),'flag_release_native_world_rebase_required')
 -- Keep native flight and pickup collision at the server position. Only the
 -- non-colliding flag art bridges the one-off position correction.
 -- FIX(flag-release-handoff) #533, #536, #563: ease only the thrower's non-colliding flag art.
 -- Allowed distance = carrier speed x (age + round trip) + 4 m, at most 40 m;
 -- allowed age = 0.2 s + round trip, at most 1 s; ease time grows with distance.
 -- Depends on: per-world replication hooks, the local controller and the host's first detached position.
 local blends={}
 local function vector(v)return {X=v.X,Y=v.Y,Z=v.Z}end
 local function owned(row)
  local mesh=row.mesh
  if not valid(mesh) or not same(mesh:GetOwner(),row.flag) or not same(row.flag:GetWorld(),world)
     or not same(mesh:GetAttachParent(),row.root) or mesh:GetCollisionEnabled()~=0 then return false end
  -- A native pose change supersedes the offset we own.
  local v,last
  if row.interrupted then
   -- No trustworthy relative readback. Only the exact world target is ours.
   v,last=mesh:K2_GetComponentLocation(),row.interrupted
  else
   v,last=mesh.RelativeLocation,row.last
  end
  return math.abs(v.X-last.X)<.001 and math.abs(v.Y-last.Y)<.001 and math.abs(v.Z-last.Z)<.001
 end
 local function note(line)
  if logged>=MAX_LOGS then return end
  logged=logged+1
  report(line)
 end
 local function fields(release,distance,age,allowed)
  return string.format('distanceCm=%.1f|ageMs=%.0f|pingMs=%s|speed=%.0f|allowedCm=%.0f',
   distance,age*1000,release.ping and string.format('%.0f',release.ping*1000) or 'none',release.speed,allowed)
 end
 local function skipped(reason,release,distance,age,allowed,seeded)
  note('FLAG_RELEASE_HANDOFF_SKIPPED|reason='..reason..'|'..fields(release,distance or 0,age or 0,allowed or 0)
   ..'|seeded='..(seeded and 1 or 0))
 end
 -- Round trip in seconds from the local player's replicated ping, or nil.
 local function round_trip()
  local ok,ping=pcall(function()
   local ps=env.controller.PlayerState
   local exact=ps.ExactPing
   if type(exact)=='number' and exact>0 and exact<2000 then return exact/1000 end
   local compressed=ps.CompressedPing
   if type(compressed)=='number' and compressed>0 then return compressed*4/1000 end
  end)
  return ok and ping or nil
 end
 -- The carrier's speed at release (cm/s); 0 when unreadable.
 local function carrier_speed(carrier)
  local ok,v=pcall(function()return carrier:GetVelocity()end)
  if not ok or type(v)~='table' and type(v)~='userdata' then return 0 end
  local okv,speed,velocity=pcall(function()
   if not bounded_vector(v) then return 0 end
   return math.sqrt(v.X^2+v.Y^2+v.Z^2),vector(v)
  end)
  return okv and speed or 0,velocity
 end
 local function limits(release,age)
  local allowed=release.speed*(age+(release.ping or 0))+MARGIN_CM
  return math.min(allowed,SANITY_CM),math.min(BASE_AGE+(release.ping or 0),MAX_AGE)
 end
 local function ease_time(distance)
  return math.max(EASE_MIN,math.min(EASE_MAX,distance/EASE_RATE))
 end
 local function length(v)return math.sqrt(v.X^2+v.Y^2+v.Z^2)end
 -- FIX(flag-release-restore) #1149: retry a failed cleanup once, before the next drop can inherit the offset.
 -- Depends on: owned checking the kept mesh, its attachment, collision and last relative location.
 local function restore_picture(id,row)
  local running,hadOwner,owner=active
  local function restore()
   if not valid(row.flag) then return end
   if row.interrupted then
    hadOwner=false -- A loose flag had no owner when its picture started moving.
   elseif hadOwner==nil then
    local initial=row.flag:GetOwner()
    hadOwner=valid(initial)
    if hadOwner then owner=keep(initial) end
   end
   if not owned(row) or not same(row.root:GetOwner(),row.flag) then return end
   local current=row.flag:GetOwner()
   if (hadOwner and not same(owner,current)) or (not hadOwner and valid(current)) then return end
   if not same(row.flag.RootComponent,row.root) then return end
   if active~=running or pending[id] or blends[id] then return end
   row.mesh:K2_SetRelativeLocation(row.home,false,{},true)
  end
  -- A changed pose belongs to the game. Only an exception gets a second check, never a scheduled callback.
  if not pcall(restore) then restore() end
 end
 local function finish(id,reason)
  local blend=blends[id]
  if not blend then return end
  blends[id]=nil
  local lead=blend.lead
  if lead and lead.startCm then
   note(string.format('FLAG_RELEASE_LEAD|startCm=%.0f|endCm=%.0f|maxCm=%.0f|leadMs=%.0f|ms=%.0f|traceCapped=%d|traceFailed=%d|traceUnreadable=%d|traceRefused=%d|traceOff=%d|reason=%s',
    lead.startCm,lead.endCm,lead.maxCm,lead.time*1000,(lead.when-lead.began)*1000,lead.capped,lead.failed,
    lead.unreadable,lead.refused,traceOff and 1 or 0,reason or 'ended'))
  end
  for _,row in ipairs(blend) do
   if not row.writing then pcall(restore_picture,id,row) end
  end
 end
 -- FIX(flag-release-write) #1149: a catch or attachment can end the blend inside a world position write.
 -- Depends on: restore_picture checking the kept mesh, root, owner and pose again after the setter returns.
 local function write_picture(mesh,target)
  mesh:K2_SetWorldLocation(target,false,{},true)
  return vector(mesh.RelativeLocation)
 end
 local function place_picture(id,blend,row,target)
  row.writing=true
  local ok,last=pcall(write_picture,row.mesh,target)
  row.writing=nil
  if ok and bounded_vector(last) and blends[id]==blend then row.last=last;return true end
  -- A failed setter can already have moved the picture. Never finish a newer release.
  row.interrupted=target
  if blends[id]==blend then finish(id,'error') else pcall(restore_picture,id,row) end
  return false
 end
 local function prepare_visuals()
  signature('/Script/Engine.Actor:K2_GetComponentsByClass',{{'ComponentClass','ClassProperty',0},{'ReturnValue','ArrayProperty',8}})
  signature('/Script/Engine.PrimitiveComponent:GetCollisionEnabled',{{'ReturnValue','ByteProperty',0}})
  signature('/Script/Engine.SceneComponent:K2_GetComponentLocation',{{'ReturnValue','StructProperty',0}})
  for _,method in ipairs({'K2_SetWorldLocation','K2_SetRelativeLocation'}) do
   signature('/Script/Engine.SceneComponent:'..method,{{'NewLocation','StructProperty',0},
    {'bSweep','BoolProperty',24},{'SweepHitResult','StructProperty',32},{'bTeleport','BoolProperty',264}})
  end
  return StaticFindObject('/Script/Engine.MeshComponent')
 end
 local visualOK,meshClass=pcall(prepare_visuals)
 -- FIX(flag-throw-lead) T3BackEndServer#1171, T3BackEndServer#1174: the thrower's flag art flies ahead of
 -- the trailing server flag along its arc by velocity x round trip, never past where a slowing flag stops
 -- or the first surface on the arc, and with no visible jump at a bounce or expiry; picture only.
 -- Depends on: the release ease above, the local round trip, the flag's replicated LinearVelocity and
 -- arc_trace.lua's LineTraceSingleForObjects sweep (no readable sweep: the last cap read on this throw,
 -- else the last clear reach on a confirmed block or limited descent when tracing is disabled).
 local function flight_velocity(flag)
  local v=flag.ReplicatedMovement.LinearVelocity
  if v==nil or not bounded_vector(v) then return {X=0,Y=0,Z=0} end
  return vector(v)
 end
 -- Each replicated update measures the server flag's horizontal slowing, its
 -- gravity while airborne and whether it rests on the ground.
 local function sample_lead(state,flag)
  local now,v=statics:GetTimeSeconds(world),flight_velocity(flag)
  local horizontal=math.sqrt(v.X^2+v.Y^2)
  local ok,z=pcall(function() return flag.ReplicatedMovement.Location.Z end)
  if not ok or type(z)~='number' or not (math.abs(z)<1e8) then z=nil end
  if state.sampleTime and now>state.sampleTime then
   local dt=now-state.sampleTime
   local decel=(state.sampleH-horizontal)/dt
   state.decel=decel>0 and decel or nil
   local az=(v.Z-state.sampleVZ)/dt
   -- FIX(flag-landing-fallback) #1094: packet arrival time includes jitter.
   -- Depends on: paired replicated height and velocity on the same arc.
   -- Avoid dividing by a tiny height change near the apex, crossing a
   -- reversal, or carrying a bounced packet into the gravity estimate.
   if az<-50 then
    if z and state.sampleZ then
     local dz=z-state.sampleZ
     if math.abs(dz)>=5 and v.Z*state.sampleVZ>=0 then
      local g=(v.Z^2-state.sampleVZ^2)/(2*dz)
      if g<-50 and g>-5000 then state.gravity=g end
     end
    elseif az>-5000 then
     state.gravity=az
    end
   end
   local grounded=math.abs(v.Z)<GROUND_VZ and az>-50
   -- A cap read on one arc never outlives it: landing or lifting off clears it.
   if (state.grounded~=nil and grounded~=state.grounded) or (v.Z>0 and state.sampleVZ<0) then
    state.cap,state.reach,state.blocked,state.readHit=nil,nil,nil,nil
   end
   state.touchdown=grounded and (state.touchdown or (not state.grounded and state.sampleVZ<0))
   state.grounded=grounded
  end
  state.sampleZ=z
  state.sampleH,state.sampleVZ,state.sampleTime=horizontal,v.Z,now
 end
 local ZERO={X=0,Y=0,Z=0}
 local function scaled(v,k)return {X=v.X*k,Y=v.Y*k,Z=v.Z*k}end
 -- The world's gravity, read once, until two replicated samples measure the
 -- flag's own; nil when it cannot be read (then the first frames trace straight).
 local function world_gravity()
  if worldGravity==nil then
   local ok,z=pcall(function()
    signature('/Script/ValhallaUI.UILibrary:GetWorldSettings',{{'WorldContextObject','ObjectProperty',0},
     {'ReturnValue','ObjectProperty',8}})
    local library=StaticFindObject('/Script/ValhallaUI.Default__UILibrary')
    local settings=valid(library) and library:GetWorldSettings(world)
    assert(valid(settings),'no_world_settings')
    if settings.bGlobalGravitySet==true then return settings.GlobalGravityZ end
    return StaticFindObject('/Script/Engine.Default__PhysicsSettings').DefaultGravityZ
   end)
   worldGravity=ok and type(z)=='number' and z<-50 and z>-5000 and z or false
  end
  return worldGravity or nil
 end
 -- The latest time up to T at which the arc is still the margin short of a
 -- surface read earlier on this throw (a plane across the travel at the hit);
 -- nil once the server flag itself has reached it.
 local function cap_time(cap,at,v,g,T)
  local function past(t,margin)
   local p=arc_at(at,v,g,t)
   return (p.X-cap.point.X)*cap.dir.X+(p.Y-cap.point.Y)*cap.dir.Y+(p.Z-cap.point.Z)*cap.dir.Z
    >-(margin or TRACE_MARGIN_CM)
  end
  if past(0,0) then return nil end
  if not past(T) then return T end
  if past(0) then return 0 end
  local lo,hi=0,T
  for _=1,12 do
   local m=(lo+hi)/2
   if past(m) then hi=m else lo=m end
  end
  return lo
 end
 local function trace_failed(state,kind,detail)
  state.failed=state.failed+1
  if kind=='unreadable' then state.unreadable=state.unreadable+1 else state.refused=state.refused+1 end
  if traceGood>0 or traceOff then return end
  traceTries=traceTries+1
  if traceTries>=TRACE_TRIES then
   traceOff=true
   note('FLAG_RELEASE_LEAD_TRACE|unreadable|reason='..(kind=='unreadable' and 'unreadable' or 'refused')
    ..(detail and '|detail='..tostring(detail):gsub('[\r\n|]',' '):sub(1,160) or ''))
  end
 end
 -- FIX(flag-landing-fallback) T3BackEndServer#1171: never extrapolate past
 -- the last clear sweep when a blocked trace has no readable hit point.
 -- Depends on: arc_trace distinguishes a confirmed block from a refused call,
 -- and sample_lead clears the saved reach at landing, lift-off and bounce.
 local function target_lead(state,flag,at,v,speed)
  if speed<=0 then return ZERO end
  local T=state.time
  -- A slowing flag: lead no further than its stopping distance.
  local decel=state.slideDecel or state.decel
  if decel then T=math.min(T,math.sqrt(v.X^2+v.Y^2)/(2*decel)) end
  if state.slideLimit then T=math.min(T,state.slideLimit/speed) end
  T=math.min(T,LEAD_MAX_CM/speed)
  if T*speed<1 then return ZERO end
  local g=state.grounded and 0 or (state.gravity or world_gravity() or 0)
  local pc=env.controller
  -- Trace the margin past the lead too, so the cap takes hold before the
  -- picture comes within the margin of a surface, not after (no step back).
  local reach=T+TRACE_MARGIN_CM/math.max(length({X=v.X,Y=v.Y,Z=v.Z+g*T}),1)
  local swept=false
  if arc and not traceOff and valid(pc) then
   local clear,point,detail=arc.sweep(pc,at,v,g,reach,{flag,pc.Pawn})
   if clear then
    swept=true
    state.cap,state.reach,state.blocked=nil,nil,nil
    local hitV={X=v.X,Y=v.Y,Z=v.Z+g*clear}
    local hitSpeed=math.max(length(hitV),1)
    if clear<reach then
     traceGood=traceGood+1
     state.readHit=true
     state.cap={point=point,dir=scaled(hitV,1/hitSpeed)}
     local stop=math.max(0,clear-TRACE_MARGIN_CM/hitSpeed)
     if stop<T then state.capped=state.capped+1;T=stop end
    else
     state.reach={point=arc_at(at,v,g,reach),dir=scaled(hitV,1/hitSpeed)}
    end
   else
    trace_failed(state,point,detail)
    if point=='unreadable' and not state.cap then state.blocked=true end
   end
  end
  if state.blocked then
   -- The previous sweep included the margin. Stay there until the server
   -- catches up, even after the third failure turns off further sweeps.
   local stop=state.reach and cap_time(state.reach,at,v,g,T) or 0
   if stop<T then state.capped=state.capped+1;T=stop end
  elseif state.cap and not swept then
   local stop=cap_time(state.cap,at,v,g,T)
   if not stop then state.cap=nil
   elseif stop<T then state.capped=state.capped+1;T=stop end
  end
  -- Before any hit on this arc, a refused sweep gives us no floor.
  -- Keep the rise, then limit the prediction to one margin of fall time.
  -- Count time to the apex too, so a rising throw slows smoothly there.
  local blind=not swept and not state.cap and not state.blocked and not state.grounded
   and not state.readHit
  if blind and (g<0 or v.Z<0) then
   local down=math.max(0,-v.Z)
   local apex=v.Z>0 and -v.Z/g or 0
   local fall=math.sqrt(down^2+2*math.abs(g)*TRACE_MARGIN_CM)
   local stop=apex+2*TRACE_MARGIN_CM/(fall+down)
   -- Losing the service mid-flight must not yank the art back.
   local previous=state.reach and cap_time(state.reach,at,v,g,T) or 0
   stop=math.max(stop,previous)
   if stop<T then state.capped=state.capped+1;T=stop end
  end
  local lead=arc_at(ZERO,v,g,T)
  if blind then lead.Z=math.max(0,lead.Z) end
  local size=length(lead)
  return size>LEAD_MAX_CM and scaled(lead,LEAD_MAX_CM/size) or lead
 end
 -- The lead for this frame, or nil and why it ended.
 local function update_lead(state,flag,now)
  local at,v=flag:K2_GetActorLocation(),flight_velocity(flag)
  if not bounded_vector(at) then return nil,'gone' end
  local speed=length(v)
  -- The position changes only when a server update lands, so judge a step by
  -- the time since the last change, not by the frame time.
  local moved=state.at and length({X=at.X-state.at.X,Y=at.Y-state.at.Y,Z=at.Z-state.at.Z}) or 0
  -- FIX(flag-landing-fallback) #1094, T3BackEndServer#1171: the first slide
  -- sample includes time in the air. Do not grow the lead from that estimate,
  -- even when several frames or duplicate updates show the same position.
  -- Depends on: sample_lead detecting touchdown and the previous drawn offset.
  if not state.grounded then
   state.slideLimit,state.slideDecel=nil,nil
  elseif state.touchdown then
   state.touchdown=false
   local old=state.shown or ZERO
   state.slideLimit=math.max(0,math.sqrt(old.X^2+old.Y^2)-moved)
  elseif moved>0 then
   state.slideLimit,state.slideDecel=nil,nil
   -- Two positions on the slide give v0^2 - v1^2 = 2*a*distance.
   -- A packet's arrival time includes jitter and can give the wrong stop.
   local d=math.sqrt((at.X-state.at.X)^2+(at.Y-state.at.Y)^2)
   local loss=state.horizontal2-v.X^2-v.Y^2
   if d>0 and loss>0 then state.slideDecel=loss/(2*d) end
  end
  if not state.at or moved>0 then
   state.horizontal2=v.X^2+v.Y^2
   if state.at and moved>math.max(speed,state.moveSpeed)*math.max(now-state.moved,0)+RETURN_JUMP_CM then
    return nil,'returned'
   end
   state.at,state.moved,state.moveSpeed=at,now,speed
  end
  local frameTime=math.max(now-state.when,0)
  state.when=now
  local target=target_lead(state,flag,at,v,speed)
  local out,current=target,state.shown or target
  -- A turn over 60 degrees (a bounce) fades the old lead out and the new one in.
  local a,b=length(current),length(target)
  if not state.turn and a>=1 and b>=1
     and (current.X*target.X+current.Y*target.Y+current.Z*target.Z)/(a*b)<TURN_COS then
   state.turn={from=current,began=now}
  end
  if state.turn then
   local u=(now-state.turn.began)/TURN_FADE
   if u<1 then out=scaled(state.turn.from,1-u)
   elseif u<2 then out=scaled(target,u-1)
   else state.turn=nil end
  end
  -- A lead may shrink at once (a surface) but grows no faster than the flag
  -- moves plus the whole lead over a turn fade, so a new lead (say, a landed
  -- flag starting to slide) never pops and is caught up within TURN_FADE.
  if state.shown then
   local grown=length(out)
   local limit=length(state.shown)+(math.max(speed,500)+grown/TURN_FADE)*frameTime
   if grown>limit then out=scaled(out,limit/grown) end
  end
  state.shown=out
  -- The lifetime cap fades out; only the server's word snaps.
  local late=now-state.began-LEAD_MAX_TIME
  if late>=EXPIRE_FADE then return nil,'expired' end
  if late>0 then out=scaled(out,1-late/EXPIRE_FADE) end
  return out,length(out),speed<1 and b<1 and not state.turn
 end
 -- FIX(flag-release-transfer) #1113, T3BackEndServer#1539 and T3BackEndServer#1569. A catch or return can reach the HUD
 -- before owner and attachment replication. The previous holder may linger until the first loose sample.
 -- Depends on: TopPickup_Flag:GetHeldBy() reporting bReturned and Holder, and the identities at detach.
 local function transfer(release)
  local info=release.flag.GetHeldBy and release.flag:GetHeldBy()
  if not info then return end
  if info.bReturned==true then return 'returned' end
  if info.bReturned~=false then return end
  local holder=info.Holder
  if not valid(holder) then release.loose=true
  elseif release.loose or (not same(holder,release.carrier) and holder:GetAddress()~=release.holder) then
   return 'picked_up'
  end
 end
 local function transferred(release)
  -- A missing holder read leaves the ordinary owner and attachment checks in charge.
  local ok,reason=pcall(transfer,release)
  if ok then return reason end
 end
 local function smooth(id,release,delta,duration,stillNative)
  local flag,root=release.flag,release.root
  local components=flag:K2_GetComponentsByClass(meshClass)
  if type(components)~='table' or #components>12 then return false end
  if stillNative and not stillNative() then return false end
  -- FIX(flag-release-overlap) #853: only another local throw supersedes our own.
  -- Watched flags ease independently, including while the thrower's lead is active.
  -- Depends on: localThrow captured at detach and the per-flag callback identity check below.
  if release.localThrow then
   for other,prior in pairs(blends) do
    if other~=id and prior.localThrow then finish(other,'superseded') end
   end
  end
  local blend={localThrow=release.localThrow,release=release}
  blends[id]=blend
  for _,component in ipairs(components) do
   local mesh=component:get()
   if valid(mesh) and not same(mesh,root) and same(mesh:GetOwner(),flag)
     and same(mesh:GetAttachParent(),root) and mesh:GetCollisionEnabled()==0 then
    local pos=mesh:K2_GetComponentLocation()
    local home=vector(mesh.RelativeLocation)
    if bounded_vector(pos) and bounded_vector(home) then
      -- FIX(flag-release-mesh-identity) #1112, #1113. Never move art we cannot restore on pickup.
      -- Depends on: keep rejecting unnamed wrappers and owned rechecking attachment after the name read.
      local row={flag=flag,root=root,mesh=keep(mesh),home=home,last=home}
      if owned(row) and blends[id]==blend then
       if stillNative and (not stillNative(row) or blends[id]~=blend) then
        if blends[id]==blend then finish(id,'changed') end
        return false
       end
       blend[#blend+1]=row
       local target={X=pos.X+delta.X,Y=pos.Y+delta.Y,Z=pos.Z+delta.Z}
       if not place_picture(id,blend,row,target) then return false end
      end
    end
   end
  end
  if blends[id]~=blend then return false end
  if #blend==0 then blends[id]=nil;return false end
  local started=statics:GetTimeSeconds(world)
  -- Only the thrower's own art leads; other players' art eases with no lead (flag-release-watch-ease).
  local leadTime=release.localThrow and leadOK and release.ping and release.ping*LEAD_SHARE or 0
  if leadTime>0 then blend.lead={time=leadTime,began=started,when=started,maxCm=0,endCm=0,capped=0,failed=0,unreadable=0,refused=0} end
  local function frame()
   if blends[id]~=blend then return end
   local ok,stop=pcall(function()
    if not active or not valid(flag) or flag:HasAuthority() or not same(flag:GetWorld(),world)
      or not same(flag.RootComponent,root) then return 'gone' end
    -- The server's word ends the lead at once, with no blend.
    if valid(root:GetAttachParent()) then return 'reattached' end
    if valid(flag:GetOwner()) then return 'picked_up' end
    local reason=transferred(release)
    if reason then return reason end
    local now=statics:GetTimeSeconds(world)
    local t=(now-started)/duration
    if t<0 then return 'clock' end
    local lead,size,resting={X=0,Y=0,Z=0},0,true
    if blend.lead then
     local state=blend.lead
     lead,size,resting=update_lead(state,flag,now)
     if not lead then return size end
     state.startCm=state.startCm or size
     state.maxCm,state.endCm=math.max(state.maxCm,size),size
    else
     -- With no lead, a return home ends the ease at once too (the lead's own rule).
     local at=flag:K2_GetActorLocation()
     if not bounded_vector(at) then return 'gone' end
     local moved=blend.at and length({X=at.X-blend.at.X,Y=at.Y-blend.at.Y,Z=at.Z-blend.at.Z}) or 0
     if not blend.at or moved>0 then
      local speed=length(flight_velocity(flag))
      if blend.at and moved>math.max(speed,blend.speed)*math.max(now-blend.moved,0)+RETURN_JUMP_CM then
       return 'returned'
      end
      blend.at,blend.moved,blend.speed=at,now,speed
     end
    end
    if t>=1 and size<1 and resting then return blend.lead and 'rest' or 'done' end
    -- A loose flag can turn after detach. Rotate the mesh's native home with it,
    -- but ease the release displacement along its original world direction.
    local weight=t>=1 and 0 or 1-t*t*(3-2*t)
    local k=1-weight
    for _,row in ipairs(blend) do
     if not owned(row) then return 'native_pose' end
     local nextPos=row.home
     row.mesh:K2_SetRelativeLocation(nextPos,false,{},true)
     row.last=nextPos
     if weight>0 or size*k>0.01 then
      local w=row.mesh:K2_GetComponentLocation()
      if not bounded_vector(w) or not owned(row) or blends[id]~=blend then return 'native_pose' end
      local target={X=w.X+delta.X*weight+lead.X*k,Y=w.Y+delta.Y*weight+lead.Y*k,Z=w.Z+delta.Z*weight+lead.Z*k}
      if not place_picture(id,blend,row,target) then return end
     end
    end
    ExecuteInGameThreadAfterFrames(1,frame)
   end)
   -- A pickup and a new throw can replace this blend during a mesh update.
   if blends[id]~=blend then return end
   if not ok then
    finish(id,'error')
    if leadOK and blend.lead then
     leadOK=false
     report('FLAG_RELEASE_LEAD_UNAVAILABLE|'..tostring(stop):sub(1,300))
    end
   elseif stop then finish(id,stop) end
  end
  ExecuteInGameThreadAfterFrames(1,frame)
  return true
 end
 -- The carrier can be standing still while the flag flies several metres before
 -- its first packet. Only accept extra travel along the reported flight segment.
 local function watchedFlight(flag,release,age,delta)
  local v=flight_velocity(flag)
  local speed=length(v)
  if speed<1 then return end
  local along=-(v.X*delta.X+v.Y*delta.Y+v.Z*delta.Z)/speed
  if along<=0 then return end
  local travel=speed*math.min(age+(release.ping or 0),MAX_AGE)
  local t=math.min(along,travel)/speed
  if (delta.X+t*v.X)^2+(delta.Y+t*v.Y)^2+(delta.Z+t*v.Z)^2<=MARGIN_CM^2 then
   return math.min(travel+MARGIN_CM,SANITY_CM)
  end
 end
 -- #1069, T3BackEndServer#1539: a death drop has no thrower's prediction to bridge.
 -- Vital reads can disappear during detach. Require positive evidence of death.
 local function carrier_dead(pawn)
  if not valid(pawn) then return false end
  local ok,dead=pcall(function() return pawn.bInitialized==true and pawn:IsAlive()==false end)
  if ok and dead then return true end
  ok,dead=pcall(function()
   local ps=pawn.PlayerState
   return valid(ps) and ps.r_bDead==true
  end)
  return ok and dead
 end
 local function before_attach(context)
  local flag=context:get()
  if not active or not valid(flag) or flag:GetClass():GetFullName()~=flagClass
     or flag:HasAuthority() or not same(flag:GetWorld(),world) then return end
  scope()
  local id=flag:GetAddress()
  pending[id],placing[id]=nil,nil
  local root,holder=flag.RootComponent,flag.r_HeldBy
  if not valid(root) or not same(root:GetOwner(),flag) or not valid(root:GetAttachParent())
     or not valid(holder) then return end
  finish(flag:GetAddress(),'new_release')
  -- The replicated holder and the carrier mesh's owner can be different
  -- objects on the detach frame. Resolve the thrower while still attached.
  local pc=env.controller
  local carrier=root:GetAttachParent():GetOwner()
  local localThrow=valid(pc) and (same(holder,pc.Pawn) or same(holder,pc.PlayerState)
   or same(carrier,pc.Pawn))
  -- FIX(flag-local-native-placement) #1113, T3BackEndServer#1174. Keep the attached picture for both viewers.
  -- Depends on: the pre-detach hook running before native movement can place the root at the replicated target.
  local ok,carried=pcall(function()
   local p=flag:K2_GetActorLocation()
   if p and bounded_vector(p) then return vector(p) end
  end)
  local speed,velocity=0
  if valid(carrier) then speed,velocity=carrier_speed(carrier) end
  pending[id]={flag=keep(flag),root=keep(root),holder=holder:GetAddress(),carried=ok and carried or nil,
   carrier=valid(carrier) and keep(carrier) or nil,dead=carrier_dead(carrier),
   localThrow=localThrow,at=statics:GetTimeSeconds(world),
   speed=speed,velocity=velocity,ping=valid(pc) and round_trip() or nil}
 end
 local function show(id,release,delta,distance,age,allowed,back,stillNative)
  -- FIX(flag-release-watch-ease) #853: another player's throw also eases only the flag art, from where it
  -- was drawn on the carrier onto the flag, so it leaves from the carrier instead of jumping ahead. The
  -- world offset shrinks to zero while the mesh follows the moving root. The root and collision
  -- stay at the server's position. Only the thrower's own picture gets a lead.
  -- Depends on: flag-release-handoff, the attached pose, the first movement packet's
  -- velocity for delayed throws and owned frame callbacks (#833).
  local duration=ease_time(distance)
  local ok,started=false,false
  if visualOK and valid(meshClass) then
   ok,started=pcall(smooth,id,release,delta,duration,stillNative)
   if not ok and blends[id] and blends[id].release==release then finish(id,'error') end
  end
  if ok and started then
   note('FLAG_RELEASE_HANDOFF|'..fields(release,distance,age,allowed)
    ..string.format('|easeMs=%.0f%s|mode=%s',duration*1000,
     back and string.format('|nativeBackCmPerS=%.1f',back) or '',release.localThrow and 'blend' or 'watch'))
  else
   skipped('no_visual',release,distance,age,allowed,not back)
  end
 end
 -- FIX(flag-backward-handoff) #1165: a lost 20 Hz sample adds relative travel when a fast carrier
 -- throws straight back. Only native placement can qualify. Never grant extra actor movement.
 -- Depends on: the retained carrier velocity and position, measured RTT and the same loose movement sample.
 local SAMPLE=0.05
 -- The two signs of sin(180 +/- 5 degrees) can round to different sides of the same slope.
 local MAX_SLOPE=math.tan(math.rad(5))+1e-12
 local function backward(release,age,delta)
  local c=release.velocity
  -- The evidence rounds to whole milliseconds. Never qualify a reported age of 50 ms.
  if not c or not release.carried or release.dead or not release.ping or age>=SAMPLE-.0005 then return end
  local speed=math.sqrt(c.X^2+c.Y^2)
  if speed<1 then return end
  local x,y=c.X/speed,c.Y/speed
  local v=flight_velocity(release.flag)
  local along=x*v.X+y*v.Y
  local back=speed-along
  -- The flag still travels forward, but loses speed along the carrier's horizontal axis.
  -- Require a reverse impulse within five degrees and the carried picture ahead on that axis.
  if along<=0 or back<=0 or math.abs(x*v.Y-y*v.X)>back*MAX_SLOPE
     or x*delta.X+y*delta.Y<=0 or (x*delta.Y-y*delta.X)^2+delta.Z^2>MARGIN_CM^2 then return end
  -- A late sample can also include carrier travel beyond the measured round trip.
  -- Count at most one interval of that travel, only on a level line with a clear
  -- speed loss larger than the five-degree lateral allowance. Never infer extra ping.
  local ahead=x*delta.X+y*delta.Y
  local level=release.ping>=SAMPLE and back>speed*MAX_SLOPE and math.abs(c.Z)<=speed*MAX_SLOPE
     and math.abs(v.Z-c.Z)<=back*MAX_SLOPE
     and (x*delta.Y-y*delta.X)^2+delta.Z^2<=(ahead*MAX_SLOPE)^2
  return back,v,level and speed or 0
 end
 local function unchanged(a,b)
  return a and a.X==b.X and a.Y==b.Y and a.Z==b.Z
 end
 local function native_only(id,release,delta,distance,age,allowed,to,placed)
  local ok,back,v,carry=pcall(backward,release,age,delta)
  if not ok or not back then return false end
  local function bound(rate)
   return math.min(SANITY_CM,allowed+math.min(MARGIN_CM,rate*(SAMPLE-age)))
  end
  local cap=bound(back)
  if distance>cap and carry>0 then cap=bound(back+carry) end
  if distance>cap then return false end
  local flag,root=release.flag,release.root
  local target,source=vector(to),vector(flag.ReplicatedMovement.Location)
  local function sameSample(row)
   if not active or not valid(flag) or flag:HasAuthority() or not same(flag:GetWorld(),world)
      or not same(flag.RootComponent,root) or not same(root:GetOwner(),flag)
      or not valid(release.carrier) or carrier_dead(release.carrier) or not valid(env.controller)
      or same(env.controller.Pawn,release.carrier)~=release.localThrow then return false end
   local ok,reason=pcall(transfer,release)
   if not ok or reason or valid(root:GetAttachParent()) or valid(flag:GetOwner()) then return false end
   -- Recheck the release after the native owner calls, before moving any picture.
   local now=statics:GetTimeSeconds(world)-release.at
   if now<age or now>=SAMPLE or not valid(release.carrier) or carrier_dead(release.carrier) then return false end
   if row and not owned(row) then return false end
   local holder=flag.r_HeldBy
   if valid(holder) and holder:GetAddress()~=release.holder and not same(holder,release.carrier) then return false end
   return same(flag.RootComponent,root) and same(env.controller.Pawn,release.carrier)==release.localThrow
      and unchanged(flag.ReplicatedMovement.Location,source) and unchanged(flag.ReplicatedMovement.LinearVelocity,v)
  end
  local function stillNative(row)
   if placing[id]~=release or not valid(flag) then return false end
   local p=flag:K2_GetActorLocation()
   return bounded_vector(p) and (p.X-target.X)^2+(p.Y-target.Y)^2+(p.Z-target.Z)^2<1
      and sameSample(row) and active and not pending[id] and placing[id]==release
  end
  local function tryNative()
   -- The logged age and allowance describe the original movement notification.
   if stillNative() then show(id,release,delta,distance,age,cap,back,stillNative)
   else skipped('too_far',release,distance,age,allowed) end
  end
  if placed then return pcall(tryNative) end
  -- Movement can notify before native placement. Wait one frame only if still at the hands.
  local p=release.carried
  if (p.X-to.X-delta.X)^2+(p.Y-to.Y-delta.Y)^2+(p.Z-to.Z-delta.Z)^2>=1 then return false end
  if placing[id]~=release or pending[id] then return true end
  release.waiting=sameSample
  pending[id]=release
  local ok=pcall(ExecuteInGameThreadAfterFrames,1,function()
   if pending[id]~=release then return end
   pending[id]=nil
   placing[id]=release
   pcall(tryNative)
   if placing[id]==release then placing[id]=nil end
  end)
  if not ok and pending[id]==release then pending[id]=nil end
  return ok
 end
 local function place(id,flag,release,age,maxAge)
  local location=flag.ReplicatedMovement.Location
  if not bounded_vector(location) then return end
  local source=vector(location)
  local to=statics:RebaseZeroOriginOntoLocal(flag,vector(source))
  if not bounded_vector(to) then return end
  local from=flag:K2_GetActorLocation()
  if placing[id]~=release or not active or not bounded_vector(from) then return end
  -- A movement notification may already have placed the root. In that case
  -- bridge from the last attached picture without touching the actor again.
  local placed=(to.X-from.X)^2+(to.Y-from.Y)^2+(to.Z-from.Z)^2<1
  if placed and release.carried then from=release.carried end
  local delta={X=from.X-to.X,Y=from.Y-to.Y,Z=from.Z-to.Z}
  local distance=length(delta)
  local allowed=limits(release,age)
  if distance>SANITY_CM then skipped('teleport',release,distance,age,allowed);return end
  if distance<1 then skipped('no_offset',release,distance,age,allowed);return end
  if age>maxAge or distance>allowed then
   local flight=not release.localThrow and watchedFlight(flag,release,age,delta)
   if not flight and native_only(id,release,delta,distance,age,allowed,to,placed) then return end
   if not flight then skipped(age>maxAge and 'too_old' or 'too_far',release,distance,age,allowed);return end
   allowed=flight
  end
  -- Recheck after native reads, before seeding even a death drop. A catch
  -- during component discovery must also stop the first picture write.
  local function loose(row)
   local root=release.root
   if placing[id]~=release or not active or not same(flag,release.flag) or flag:HasAuthority()
      or not same(flag:GetWorld(),world) or not same(flag.RootComponent,root) or not same(root:GetOwner(),flag)
      or valid(flag:GetOwner()) or valid(root:GetAttachParent()) or transferred(release) then return false end
   if row and not owned(row) then return false end
   local holder=flag.r_HeldBy
   if valid(holder) and holder:GetAddress()~=release.holder and not same(holder,release.carrier) then return false end
   return same(flag.RootComponent,root) and unchanged(flag.ReplicatedMovement.Location,source)
      and active and placing[id]==release
  end
  local ok,current=pcall(loose)
  if not ok or not current then return end
  if not placed and not flag:K2_SetActorLocation({X=to.X,Y=to.Y,Z=to.Z},false,{},true) then
   skipped('seed_refused',release,distance,age,allowed);return
  end
  if release.dead then skipped('carrier_dead',release,distance,age,allowed,not placed);return end
  show(id,release,delta,distance,age,allowed,nil,loose)
 end
 local function on_movement(context)
  local flag=context:get()
  if not active or not valid(flag) then return end
  local id=flag:GetAddress()
  if placing[id] then placing[id]=nil end
  local event=standEvents[id]
  if event then pcall(event,id) end
  local blend=blends[id]
  if blend and same(flag,blend.release.flag) then
   local reason=transferred(blend.release)
   if reason then finish(id,reason)
   elseif blend.lead then sample_lead(blend.lead,flag) end
  end
  local release=pending[id]
  if not release then return end
  if release.waiting then
   -- Repeated notification of this sample can carry native placement. A new sample cancels the retry.
   local ok,unchangedSample=pcall(release.waiting)
   if (not ok or not unchangedSample) and pending[id]==release then pending[id]=nil end
   return
  end
  local age=statics:GetTimeSeconds(world)-release.at
  local _,maxAge=limits(release,0)
  if age<0 or flag:HasAuthority() or not same(flag:GetWorld(),world)
     or not same(flag,release.flag) or not same(flag.RootComponent,release.root) then pending[id]=nil;return end
  if age>MAX_AGE or (release.localThrow and age>maxAge) then pending[id]=nil;skipped('too_old',release,nil,age);return end
  release.dead=release.dead or carrier_dead(release.carrier)
  if valid(release.root:GetAttachParent()) then pending[id]=nil;skipped('reattached',release,nil,age);return end
  local reason=transferred(release)
  if reason then pending[id]=nil;skipped(reason,release,nil,age);return end
  local owner=flag:GetOwner()
  if valid(owner) then
   -- Owner and attachment notifications can land in separate packets.
   if owner:GetAddress()~=release.holder then pending[id]=nil;skipped('picked_up',release,nil,age) end
   return
  end
  if pending[id]~=release then return end
  pending[id]=nil
  placing[id]=release
  local ok,why=pcall(place,id,flag,release,age,maxAge)
  -- A read from a replaced throw cannot turn off the new throw or the other flag.
  if placing[id]~=release then return end
  placing[id]=nil
  if not ok then error(why,0) end
 end
 local function guarded(fn)
  return function(...)
   local ok,why=pcall(fn,...)
   if not ok and active then
    active=false;pending,placing={},{}
    report('FLAG_RELEASE_HANDOFF_UNAVAILABLE|'..tostring(why))
   end
  end
 end
 local function after_attach(context)
  local flag=context:get()
  if not active or not valid(flag) then return end
  local id=flag:GetAddress()
  if placing[id] then placing[id]=nil end
  local event=standEvents[id]
  if event then pcall(event,id) end
  if blends[id] and valid(flag.RootComponent) and valid(flag.RootComponent:GetAttachParent()) then finish(id,'reattached') end
 end
 local pre,post=RegisterHook(attach,guarded(before_attach),guarded(after_attach))
 local ok,mp,mq=pcall(RegisterHook,move,function()end,guarded(on_movement))
 if not ok then UnregisterHook(attach,pre,post);error(mp) end
 return {retire=function()
  active=false;pending,placing={},{}
  for id in pairs(blends) do finish(id,'retired') end
  local detach=pcall(UnregisterHook,attach,pre,post)
  local movement=pcall(UnregisterHook,move,mp,mq)
  return detach and movement
 end}
end
end)()
local function player_key(pc) return pc:GetFullName()..'|'..string.format('%x',pc:GetAddress()) end
local function player_record(pc,ps,world)
    local key=player_key(pc)
    local r=records[key]
    local name,address=ps:GetFullName(),ps:GetAddress()
    if r and r.psName==name and r.psAddress==address then return r end
    -- FIX(inheritance-state-handoff) #551: a new PlayerState must not stop the match tick.
    -- Depends on: the local player tick and reciprocal possession in the current match world.
    if r then
        local pawn=pc.Pawn
        if not same_object(pc:GetWorld(),world) or not same_object(ps:GetWorld(),world)
            or not same_object(pc.PlayerState,ps) then return end
        if valid(pawn) then
            if not same_object(pawn:GetWorld(),world) or not same_object(pawn.Controller,pc)
                or not same_object(pawn.PlayerState,ps) or not same_object(ps.PawnPrivate,pawn) then return end
        elseif valid(ps.PawnPrivate) or not same_object(ps:GetOwner(),pc) then
            -- A loadout request may be needed to spawn. Wait for its owner, not an as-yet absent pawn.
            return
        end
    else
        assert(recordCount<64,"launcher_player_history_capacity_restart_client")
        recordCount=recordCount+1
    end
    -- A fresh record invalidates the saved-category cache, while the controller's
    -- one-shot loadout requests and ready notification stay consumed.
    records[key]={psName=name,psAddress=address,starterWeaponAttempted=r and r.starterWeaponAttempted,
                  selectionAttempted=r and r.selectionAttempted,ready=r and r.ready}
    return records[key]
end
-- BEGIN_INHERITANCE_SETTING_SYNC
-- #740: the game's own Settings page saves projectile inheritance per category in
-- GameUserSettings (SpinfusorForwardInheritance and so on). The client predicts its shots with
-- it, but the host only learns it through ServerSetProjectileInheritanceSetting, which nothing
-- sent in our matches: the host flew discs with the category default (100% forward) while the
-- client predicted 0% (kit probe, Dec 15). Send the saved values once per pawn, on a team change
-- and whenever they change. Repeating the same values is harmless if the game also sends them.
-- Sends are not logged here: the send/receive log is a TEST-ONLY probe kept off test (#740).
local inheritanceSetting=(function()
 local rpcPath='/Script/Valhalla.ValPlayerController:ServerSetProjectileInheritanceSetting'
 local enumPaths={'/Script/Valhalla.EProjectileVelocityInheritanceCategory','/Script/Topaz.EProjectileVelocityInheritanceCategory'}
 local categories={'Spinfusor','BoltLauncher','Chaingun','Thumper','PlasmaGun','Honorfusor'}
 local parameters={{'InheritanceCategory',{EnumProperty=true,ByteProperty=true}},
  {'ForwardInheritance',{FloatProperty=true,DoubleProperty=true}},
  {'LateralInheritance',{FloatProperty=true,DoubleProperty=true}}}
 local enumValues,failed,sentPawn,sentTeam,sentValues,sentRecord,readDeferred
 -- FIX(inheritance-receipts) #551. Reconcile a native settings change even when the pawn,
 -- team and saved profile have stayed the same. Never write the received values to the profile.
 -- Depends on: T3BackEndServer#740 sending T3InheritanceV1 to this controller after the native call.
 local function matches(value,units)
  -- Allow the native float round trip plus rounding to a millionth on the wire.
  return math.abs(value-units/1000000)<=math.max(.000001,value*.0000001)
 end
 receiveInheritance=function(pc,text)
  if failed or not sentRecord or not sentValues or type(text)~='string' or #text>40
     or not valid(pc) or pc:HasAuthority() or not pc:IsLocalPlayerController()
     or records[player_key(pc)]~=sentRecord then return end
  local ps=pc.PlayerState
  if not valid(ps) or ps:GetAddress()~=sentRecord.psAddress or ps:GetFullName()~=sentRecord.psName then return end
  local seq,id,f,l=text:match('^(%d+)|(%d+)|(%d+)|(%d+)$')
  if not seq then return end
  seq,id,f,l=tonumber(seq),tonumber(id),tonumber(f),tonumber(l)
  if seq<1 or seq>2147483647 or f>100000000 or l>100000000 then return end
  for _,category in ipairs(categories) do
   if enumValues[category]==id then
    local before=sentValues[category]
    if not before then return end
    local seen=sentRecord.inheritanceSeen or {}
    if seq<=(seen[category] or 0) then return end
    sentRecord.inheritanceSeen=seen
    seen[category]=seq
    -- A newer matching receipt cancels a pending repair. Re-read the player's
    -- saved choice on the regular tick rather than sending inside this callback.
    before.refresh=not (matches(before[1],f) and matches(before[2],l))
    return
   end
  end
 end
 local function text(parameter)
  local remote,value=pcall(function() return parameter:get() end)
  if not remote then value=parameter end
  return type(value)=='string' and value or value:ToString()
 end
 local function check()
  if enumValues then return end
  local fn=StaticFindObject(rpcPath)
  assert(valid(fn),'inheritance_setting_rpc_missing')
  local n=0
  fn:ForEachProperty(function(property)
   n=n+1
   local expected=assert(parameters[n],'inheritance_setting_extra_parameter')
   local full=property:GetFullName()
   local kind,name=full:match('^(%S+) '),full:match(':([%w_]+)$')
   assert(name==expected[1] and expected[2][kind],'inheritance_setting_parameter_changed='..tostring(full))
  end)
  assert(n==#parameters,'inheritance_setting_parameter_count='..n)
  local enum
  for _,path in ipairs(enumPaths) do
   enum=StaticFindObject(path)
   if valid(enum) then break end
  end
  assert(valid(enum),'inheritance_category_enum_missing')
  local values={}
  enum:ForEachName(function(name,value)
   local label=text(name)
   values[label:match('::(.+)$') or label]=value
  end)
  for _,category in ipairs(categories) do
   assert(type(values[category])=='number','inheritance_category_missing='..category)
  end
  enumValues=values
 end
 -- The saved percentages exactly as the game's menu stores them. A category the player never
 -- changed has no forward key: the game keeps its own default there, so it is not sent.
 -- The menu shows a missing lateral key as 0.
 local function saved()
  local defaults=StaticFindObject('/Script/Engine.Default__GameUserSettings')
  if not valid(defaults) then return end
  local settings=defaults:GetGameUserSettings()
  if not valid(settings) then return end
  local raw={}
  settings.SavedSettingsConfig:ForEach(function(key,value) raw[text(key)]=text(value) end)
  local values={}
  for _,category in ipairs(categories) do
   local forward=tonumber(raw[category..'ForwardInheritance'])
   local lateral=tonumber(raw[category..'LateralInheritance'] or '0')
   if forward and lateral and forward>=0 and forward<=100 and lateral>=0 and lateral<=100 then
    values[category]={forward,lateral}
   end
  end
  return values
 end
 -- FIX(inheritance-read-recovery) #551
 -- Depends on: identity() and saved() are read-only. Never retry an uncertain RPC.
 local function identity(pc)
  local pawn=pc.Pawn
  if not valid(pawn) then return end
  local ps=pc.PlayerState
  return pawn:GetAddress(),valid(ps) and ps.r_TeamId or nil
 end
 local function deferred(reason)
  if not readDeferred then report('PROJECTILE_INHERITANCE_SETTING_DEFERRED|'..reason) end
  readDeferred=true
 end
 return function(pc,record)
  if failed or not valid(pc) or not pc:IsLocalPlayerController() or pc:HasAuthority() then return end
  -- A possession gap can hide a team switch or a new pawn at a recycled address.
  local known,address,team=pcall(identity,pc)
  if not known or not address then
   sentValues=nil
   if not known then deferred('identity_read') end
   return
  end
  local ok,why=pcall(function()
   check()
   -- Invalidate before reading saved settings, even if the original team returns
   -- before the next good read.
   if sentPawn~=address or sentRecord~=record or sentTeam~=team then sentValues=nil end
   local readOk,values=pcall(saved)
   if not readOk then deferred('settings_read');return end
   if not values then return end
   readDeferred=false
   local changed={}
   for _,category in ipairs(categories) do
    local now,before=values[category],sentValues and sentValues[category]
    if now and (not before or before.refresh or before[1]~=now[1] or before[2]~=now[2]) then
     changed[#changed+1]=category
    end
   end
   for _,category in ipairs(changed) do
    local value=values[category]
    pc:ServerSetProjectileInheritanceSetting(enumValues[category],value[1],value[2])
   end
   sentPawn,sentTeam,sentValues,sentRecord=address,team,values,record
  end)
  if not ok then
   failed=true
   report('PROJECTILE_INHERITANCE_SETTING_UNAVAILABLE|'..tostring(why):sub(1,300))
  end
 end
end)()
-- END_INHERITANCE_SETTING_SYNC
local flagReleaseService,flagReleaseWorld
local function ensure_flag_release_handoff(gs,pc)
 local world=gs:GetWorld()
 if valid(flagReleaseWorld) and flagReleaseWorld:GetAddress()==world:GetAddress() then return end
 if flagReleaseService then
  if not flagReleaseService.retire() then
   report('FLAG_RELEASE_HANDOFF_UNAVAILABLE|prior_hook_cleanup')
   return
  end
  flagReleaseService=nil
 end
 flagReleaseWorld=world
 local ok,service=pcall(flagReleaseFactory,{controller=pc,valid=valid,keep=keep,scope=scope,signature=signature,report=report,world=world,
  arcTrace=arcTrace,flag_events=flagStandEvents})
 if ok then flagReleaseService=service
 else report('FLAG_RELEASE_HANDOFF_UNAVAILABLE|'..tostring(service)) end
end
-- FIX(saved-sound-on-join) #39, #141: saved volumes are applied before travel, on join and again when the
-- player is ready, because the native spawn resets the mix (lost in the Nov 25 rollback, archived 2e9b2a3).
-- Depends on: the local RHSettingsDataFactory being loaded; the match tick calling this before
-- PlayerState or the pawn exist and again with sessionReady.
local apply_saved_sound_settings=(function()
    local factoryPath='/Script/RallyHereStart.RHSettingsDataFactory'
    local volumeKeys={MasterSoundVolume=true,SFXSoundVolume=true,MusicSoundVolume=true,
        LobbyMusicSoundVolume=true,VGSSoundVolume=true,AnnouncerSoundVolume=true,
        AmbienceSoundVolume=true,VoiceSoundVolume=true}
    local worldSeen,hudSeen,ready,applied,attempts
    local maxAttempts=10

    local function native_string(parameter)
        local remote,value=pcall(function() return parameter:get() end)
        if not remote then value=parameter end
        return type(value)=='string' and value or value:ToString()
    end

    local function restore(factory)
        signature('/Script/Engine.GameUserSettings:GetGameUserSettings',{{'ReturnValue','ObjectProperty',0}})
        signature('/Script/Valhalla.ValGameUserSettings:ApplySoundSettings',{})
        signature(factoryPath..':ApplySettingAsFloat',{{'Name','NameProperty',0},{'Value','FloatProperty',8}})
        local defaults=loaded('/Script/Engine.Default__GameUserSettings',
                              'GameUserSettings /Script/Engine.Default__GameUserSettings')
        local settings=defaults:GetGameUserSettings()
        local class=loaded('/Script/Valhalla.ValGameUserSettings','Class /Script/Valhalla.ValGameUserSettings')
        assert(valid(settings) and settings:IsA(class),'native_sound_settings_required')
        local levels={}
        settings.SavedSettingsConfig:ForEach(function(key,value)
            local name=native_string(key)
            if volumeKeys[name] then
                local level=tonumber(native_string(value))
                if level and level>=0 and level<=1 then levels[name]=level end
            end
        end)
        settings:ApplySoundSettings()
        -- ApplySoundSettings alone leaves saved slider values out of the mixer.
        -- Use the same native entry point as the stock Settings sliders.
        for name,level in pairs(levels) do factory:ApplySettingAsFloat(FName(name),level) end
    end

    return function(world,pc,sessionReady)
        if not valid(world) or not valid(pc) then return end
        local hud=pc.MyHUD
        if not valid(hud) or not same_object(hud:GetWorld(),world) then return end
        if not same_object(worldSeen,world) or not same_object(hudSeen,hud) then
            worldSeen,hudSeen,ready,applied,attempts=world,hud,false,false,0
        end
        if sessionReady and not ready then ready,applied,attempts=true,false,0 end
        if applied or attempts>=maxAttempts then return end
        local factory
        for _,candidate in ipairs(FindAllOf('RHSettingsDataFactory') or {}) do
            if valid(candidate) and same_object(candidate:GetOuter(),hud)
                and candidate:GetClass():GetFullName()=='Class '..factoryPath then
                if factory then return end
                factory=candidate
            end
        end
        if not factory then return end
        attempts=attempts+1
        local ok,why=pcall(restore,factory)
        if ok then
            applied=true
            report(ready and 'SAVED_SOUND_SETTINGS_APPLIED_READY' or 'SAVED_SOUND_SETTINGS_APPLIED')
        elseif attempts==maxAttempts then
            report('SAVED_SOUND_SETTINGS_UNAVAILABLE|'..tostring(why):sub(1,300))
        end
        return ok
    end
end)()

local update_match_music=(function()
    local busPath='/Game/Audio/Submixes/MUS_Game_Submix.MUS_Game_Submix'
    local soundtrack=@@MAP_SOUNDTRACK@@
    local world, bus, muted, failures
    local request, requestTime
    local native, nativeGain, assetOptions, bound
    local matchEndSupported
    local paused = {}
    local searched, searchedAt  -- music-pause-scan: what played at the last search of every audio component, and when

    local function release_native()
        local playing=held_object(native)
        if playing then pcall(playing.Stop,playing) end
        native,nativeGain=nil,nil
        for _,kept in pairs(paused) do
            local component=held_object(kept)
            if component then pcall(component.SetPaused,component,false) end
        end
        paused={}
        searched,searchedAt=nil,nil
    end

    -- The game's own music on the same bus pauses while a map's own track plays.
    -- FIX(client-tick-spread) T3FrontEndClient#1059: IsPlaying is asked right after valid, so an idle component
    -- (most of them, and every sound holder of map-sound-assets-kept) costs one call. The same checks, all reads.
    -- Depends on: AudioComponent:IsPlaying() being a plain read.
    -- FIX(music-pause-scan) T3FrontEndClient#1188: that search of every audio component (the map's sound holders
    -- among them, up to 512) ran every round while a track or cue played. It now runs when what plays changes (our
    -- track or cue component, or the fading one), when a game component it paused is gone (the game replaced its
    -- music: music-objects-held's reused slot), and otherwise at most every 10 s, for a game music component that
    -- starts at a new address while ours plays on.
    -- Depends on: release_native clearing paused and the last search; os.time() as the match music's clock.
    local function pause_retail(keep, fading)
        local key=tostring(keep and keep:GetAddress())..'|'..tostring(fading and fading:GetAddress())
        local now=os.time()
        local due=key~=searched or not searchedAt or now-searchedAt>=10
        for address,kept in pairs(paused) do
            if not held_object(kept) then paused[address]=nil;due=true end
        end
        if not due then return end
        searched,searchedAt=key,now
        for _,component in ipairs(FindAllOf('AudioComponent') or {}) do
            if valid(component) and component:IsPlaying()
                and not same_object(component,keep) and not same_object(component,fading)
                and same_object(component:GetWorld(),held_object(world))
                and not held_object(paused[component:GetAddress()]) then
                local sound=component.Sound
                if valid(sound) and valid(sound.SoundSubmixObject)
                    and sound.SoundSubmixObject:GetFullName()=='SoundSubmix '..busPath then
                    component:SetPaused(true)
                    paused[component:GetAddress()]=keep_object(component)
                end
            end
        end
    end

    local function native_candidate(spec)
        local asset=load_community_asset(spec.asset)
        assert(valid(asset),'soundtrack_asset_unavailable')
        local kind,path=asset:GetFullName():match('^(%S+) (.+)$')
        assert((kind=='SoundWave' or kind=='SoundCue') and path==spec.asset,'soundtrack_asset_identity')
        assert(asset.bEnableBaseSubmix==true and valid(asset.SoundSubmixObject)
               and asset.SoundSubmixObject:GetFullName()=='SoundSubmix '..busPath,'soundtrack_music_submix_required')
        return asset
    end

    -- As ta-music-cues-play: the map track and the music states share one binding, made by whichever plays first.
    local function bind_native()
        if not bound then
            local ok=pcall(function()
                signature('/Script/Engine.GameplayStatics:SpawnSound2D',
                    {{'WorldContextObject','ObjectProperty',0},{'Sound','ObjectProperty',8},
                     {'VolumeMultiplier','FloatProperty',16},{'PitchMultiplier','FloatProperty',20},
                     {'StartTime','FloatProperty',24},{'ConcurrencySettings','ObjectProperty',32},
                     {'bPersistAcrossLevelTransition','BoolProperty',40},{'bAutoDestroy','BoolProperty',41},
                     {'ReturnValue','ObjectProperty',48}})
                signature('/Script/Engine.AudioComponent:Stop',{})
                signature('/Script/Engine.AudioComponent:IsPlaying',{{'ReturnValue','BoolProperty',0}})
                signature('/Script/Engine.AudioComponent:SetPaused',{{'bPause','BoolProperty',0}})
                signature('/Script/Engine.AudioComponent:SetVolumeMultiplier',{{'NewVolumeMultiplier','FloatProperty',0}})
            end)
            bound=ok and 'ready' or 'unavailable'
            if not ok then report('MATCH_MUSIC_NATIVE_UNAVAILABLE|schema') end
        end
        return bound=='ready'
    end

    local function sync_native(pc, selected, music)
        if selected~=assetOptions then release_native();assetOptions=selected end
        if not selected then return false end
        if not bind_native() then return false end
        local playing=held_object(native)
        if not playing or not playing:IsPlaying() then
            for _,spec in ipairs(selected) do
                if spec.available~=false then
                    local ok, component=pcall(function()
                        local asset=native_candidate(spec)
                        local defaults=loaded('/Script/Engine.Default__GameplayStatics',
                                              'GameplayStatics /Script/Engine.Default__GameplayStatics')
                        local result=defaults:SpawnSound2D(pc,asset,music*spec.volume,spec.pitch,0,nil,false,true)
                        assert(valid(result),'soundtrack_component_unavailable')
                        return result
                    end)
                    if ok then
                        native,nativeGain=keep_object(component),spec.volume
                        report('MATCH_MUSIC_NATIVE|'..spec.asset)
                        break
                    end
                    spec.available=false
                    report('MATCH_MUSIC_NATIVE_UNAVAILABLE|'..spec.asset..'|'..tostring(component):sub(1,300))
                end
            end
        end
        playing=held_object(native)
        if not playing then release_native();return false end
        if not playing:IsPlaying() then return false end
        playing:SetVolumeMultiplier(music*nativeGain)
        pause_retail(playing)
        return true
    end

    -- FIX(ta-music-cues-play) T3BackEndServer#657: a map with music_cues (TA's TrMapMusicInfo) plays its own
    -- states as TA's TrMusicManager does: Low, Medium or High by the fraction of the goal score (the map's own
    -- thresholds), flag music while this player carries a flag, the dirge while dead, won or lost when the match
    -- ends. A change fades the old track out and the new one in over the map's fade_s; flag music uses its own.
    -- Loops restart when they end; the dirge, won and lost play once. Volume is the player's music setting times
    -- the cue's own gain. A rounds goal (Arena) has no score fraction here and stays on Low (TA's Arena branch is
    -- not decoded, docs/GAME_PRESETS.md "Map music").
    -- Depends on: apply_pack's music_cue_sounds; gs.r_ScoreToWin and r_CurrentTeamScores; read_rounds_goal;
    -- TopPickup_Flag:GetHeldBy() naming the carrier; ps.r_bDead.
    local cue={}
    local fades
    local ONCE={death=true,won=true,lost=true}

    local function release_cue()
        local component,fading=held_object(cue.component),held_object(cue.fading)
        if component then pcall(component.Stop,component) end
        if fading then pcall(fading.Stop,fading) end
        cue={}
    end

    local function bind_fades()
        if fades==nil then
            fades=pcall(function()
                signature('/Script/Engine.AudioComponent:FadeIn',
                    {{'FadeInDuration','FloatProperty',0},{'FadeVolumeLevel','FloatProperty',4},
                     {'StartTime','FloatProperty',8},{'FadeCurve','ByteProperty',12}})
                signature('/Script/Engine.AudioComponent:FadeOut',
                    {{'FadeOutDuration','FloatProperty',0},{'FadeVolumeLevel','FloatProperty',4},
                     {'FadeCurve','ByteProperty',8}})
            end)
            if not fades then report('MATCH_MUSIC_CUES_FADES_UNAVAILABLE') end
        end
        return fades
    end

    local function carries_flag(pc)
        local pawn=pc.Pawn
        if not valid(pawn) then return false end
        for _,flag in ipairs(FindAllOf('TopPickup_Flag') or {}) do
            if valid(flag) and same_object(flag:GetWorld(),held_object(world)) then
                local ok,held=pcall(function() return flag:GetHeldBy() end)
                if ok and held and held.bReturned==false and valid(held.Holder) and same_object(held.Holder,pawn) then
                    return true
                end
            end
        end
        return false
    end

    local function team_scores(gs)
        local scores={}
        pcall(function()
            gs.r_CurrentTeamScores:ForEach(function(_,element)
                local row=element:get()
                if type(row.Score)=='number' then scores[row.TeamNum]=row.Score end
            end)
        end)
        return scores
    end

    -- FIX(ta-music-cues-overtime) T3FrontEndClient#952: TA's TrMusicManager.SetStateBasedOnGameState has no overtime
    -- branch (it reads scores, the goal, Arena's warmup and the game class), so battle music plays on through overtime
    -- and sudden death. Moving between these phases keeps the same role, so the track is not restarted; the match end
    -- still takes over. Only cue maps read this: a map without cues keeps its own phase rule.
    -- Depends on: the native phase tags GamePhase.GameplayStartPhase, OvertimePhase and SuddenDeath; sync_cues keeping
    -- a track whose role is unchanged.
    local CUE_PLAY_PHASES={['GamePhase.GameplayStartPhase']=true,['GamePhase.OvertimePhase']=true,
                           ['GamePhase.SuddenDeath']=true}

    local function cue_role(pc,gs,row,phase,ended,now)
        local sounds,cues=row.music_cue_sounds,row.music_cues
        local ps=pc.PlayerState
        local team=valid(ps) and ps.r_TeamId or nil
        if ended then
            -- A rounds goal (Arena) ends on rounds won; its team scores are respawns left.
            local rounds,one,two=read_rounds_goal(gs.r_ScoreToWin)
            local scores=rounds and one+two>0 and {one,two} or team_scores(gs)
            local own,other=scores[team],team and scores[3-team]
            if type(own)~='number' or type(other)~='number' or own==other then return nil end
            local role=own>other and 'won' or 'lost'
            return sounds[role] and role or nil
        end
        if sounds.death and valid(ps) and ps.r_bDead==true then return 'death' end
        if sounds.flag and carries_flag(pc) then return 'flag' end
        if not CUE_PLAY_PHASES[phase] then return sounds.ambient and 'ambient' or nil end
        local level='low'
        local rule=cues.intensity
        local goal=gs.r_ScoreToWin
        if rule and rule.by=='goal_fraction' and type(goal)=='number' and goal>0 and not read_rounds_goal(goal) then
            local scores=team_scores(gs)
            local score=scores[team]
            if rule.score=='leading' then score=math.max(scores[1] or 0,scores[2] or 0) end
            if type(score)=='number' then
                local fraction=score/goal
                level=fraction>=rule.high and 'high' or fraction>=rule.medium and 'medium' or 'low'
            end
        end
        local order=level=='high' and {'high','medium','low'} or level=='medium' and {'medium','low'} or {'low'}
        for _,try in ipairs(order) do
            if sounds['battle.'..try] then return 'battle.'..try end
        end
        return nil
    end

    local function sync_cues(pc,gs,row,music,phase,ended,now)
        local role=cue_role(pc,gs,row,phase,ended,now)
        local fade=row.music_cues.fade_s or {}
        if not bind_native() then return false end
        if role~=cue.role then
            local fading
            local old_fading,old=held_object(cue.fading),held_object(cue.component)
            if old_fading then pcall(old_fading.Stop,old_fading) end
            if old then
                local out=fade.out or 0
                if out>0 and bind_fades() and pcall(old.FadeOut,old,out,0,0) then
                    fading=cue.component  -- kept out of pause_retail so its fade is heard
                else
                    pcall(old.Stop,old)
                end
            end
            cue={role=role,fading=fading}
            report('MATCH_MUSIC_CUE|'..tostring(role))
        end
        if not role then return false end
        local current=held_object(cue.component)
        if current and current:IsPlaying() then
            current:SetVolumeMultiplier(music*cue.volume)
            pause_retail(current,held_object(cue.fading))
            return true
        end
        if (ONCE[role] and cue.spawns) or (cue.retry and now<cue.retry) then return false end
        local options=row.music_cue_sounds[role]
        local total=0
        for _,option in ipairs(options) do total=total+option.weight end
        local pick,first=math.random()*total,options[1]
        for _,option in ipairs(options) do
            pick=pick-option.weight
            if pick<=0 then first=option;break end
        end
        local order={first}
        for _,option in ipairs(options) do if option~=first then order[#order+1]=option end end
        for _,spec in ipairs(order) do
            if spec.available~=false then
                -- Only an asset that fails the check is dropped for good; a failed spawn is retried.
                local found,asset=pcall(native_candidate,spec)
                local ok,component=found,asset
                if found then
                    ok,component=pcall(function()
                        local defaults=loaded('/Script/Engine.Default__GameplayStatics',
                                              'GameplayStatics /Script/Engine.Default__GameplayStatics')
                        local result=defaults:SpawnSound2D(pc,asset,music*spec.volume,1,0,nil,false,true)
                        assert(valid(result),'soundtrack_component_unavailable')
                        return result
                    end)
                end
                if ok then
                    local fadeIn=role=='flag' and fade.flag or fade['in'] or 0
                    if not cue.spawns and fadeIn>0 and bind_fades() then
                        pcall(component.FadeIn,component,fadeIn,1,0,0)
                    end
                    cue.component,cue.volume,cue.spawns=keep_object(component),spec.volume,(cue.spawns or 0)+1
                    if cue.spawns==1 then report('MATCH_MUSIC_CUE_PLAYING|'..role..'|'..spec.asset) end
                    pause_retail(component,held_object(cue.fading))
                    return true
                end
                if not found then spec.available=false end
                if not found or not spec.spawnFailed then
                    report('MATCH_MUSIC_CUE_UNAVAILABLE|'..role..'|'..spec.asset..'|'..tostring(component):sub(1,300))
                end
                if found then spec.spawnFailed=true end
            end
        end
        cue.retry=now+5
        return false
    end

    local function set_request(value, now)
        if not soundtrack or not soundtrack.directory or (value==request and (not value or now==requestTime)) then return end
        local file=io.open(soundtrack.directory..'/map-soundtrack-request','wb')
        if not file then return end
        file:write(value or '')
        file:close()
        if not value and request then report("MATCH_MUSIC_REQUEST_CLEARED") end
        request,requestTime=value,now
    end

    local function track_ready(map, now)
        local file=io.open(soundtrack.directory..'/map-soundtrack-ready','rb')
        if not file then return false end
        local raw=file:read(96) or ''
        file:close()
        local name, stamp=raw:match('^(%w[%w_]*) (%d+)$')
        stamp=tonumber(stamp)
        return name==map and stamp and stamp<=now and now-stamp<2
    end

    local function saved_sound_levels()
        local config=io.open(@@MUSIC_SETTINGS@@,'rb')
        if not config then return end
        local raw=config:read(1048577)
        config:close()
        if not raw or #raw>1048576 then return end
        if raw:sub(1,2)=='\255\254' or raw:sub(1,2)=='\254\255' then raw=raw:sub(3):gsub('%z','') end
        raw=raw:gsub('^\239\187\191','')
        local row
        for entry in ('\n'..raw):gmatch('[\r\n]SavedSettingsConfig%s*=%s*([^\r\n]*)') do row=entry end
        if not row then return end
        local music=tonumber(row:match('"MusicSoundVolume"%s*,%s*"([^"]+)"'))
        local master=tonumber(row:match('"MasterSoundVolume"%s*,%s*"([^"]+)"'))
        return music,master
    end

    -- FIX(ta-music-stingers) T3FrontEndClient#952: TA plays a short stinger on top of the music for each flag event
    -- (TrFlagCTF's Broadcast*Message -> TrCTFMessage -> TrPlayerController.TrClientMusicEvent -> MusicEvent):
    -- taken from base, taken while dropped, captured, returned and dropped, with Friendly or Enemy naming whose flag
    -- it is (TrCTFMessage compares the flag's team with the local player's; for a capture it reads the scoring team
    -- and swaps it to the flag's). The Starter sees the same events as changes of each flag's state (home, held,
    -- dropped), read once a second; a held flag that goes home is a capture once the other team's score rises,
    -- else a return. Each stinger is its own sound: it never ducks or cuts the music or another stinger. A fresh
    -- baseline (a new world, a join mid-match, a team change, outside play) plays nothing; one change plays once.
    -- Depends on: apply_pack's music_stinger_sounds; TopPickup_Flag r_TeamId and GetHeldBy() (bReturned, Holder);
    -- team_scores; bind_native binding SpawnSound2D.
    local STINGER_EVENTS={['home>held']='FlagPickedUpFromBase',['dropped>held']='FlagPickedUpFromDropped',
                          ['held>dropped']='FlagDropped',['dropped>home']='FlagReturned'}
    local STINGER_CAPTURE_WAIT_S=3  -- a capture's score may arrive a tick after the flag goes home
    local stingerSeen  -- {team, flags={[team]=state}, scores, pending={[flagTeam]={score, at}}}; nil: baseline next

    local function flag_states(current)
        local states,count={},{}
        for _,flag in ipairs(FindAllOf('TopPickup_Flag') or {}) do
            if valid(flag) and same_object(flag:GetWorld(),current) then
                local team=flag.r_TeamId
                local ok,info=pcall(function() return flag:GetHeldBy() end)
                if (team==1 or team==2) and ok and info and type(info.bReturned)=='boolean' then
                    count[team]=(count[team] or 0)+1
                    states[team]=info.bReturned and 'home' or (valid(info.Holder) and 'held' or 'dropped')
                end
            end
        end
        for team,flags in pairs(count) do if flags>1 then states[team]=nil end end  -- a flag being replaced
        return states
    end

    local function play_stinger(pc,row,role,gain)
        local options=row.music_stinger_sounds[role]
        if not options or gain<=0 then return end  -- the pack names no cue for it, or the player's music is off
        local total=0
        for _,option in ipairs(options) do total=total+option.weight end
        local pick,spec=math.random()*total,options[1]
        for _,option in ipairs(options) do
            pick=pick-option.weight
            if pick<=0 then spec=option;break end
        end
        if not bind_native() then return end
        local ok,why=pcall(function()
            local asset=native_candidate(spec)
            local defaults=loaded('/Script/Engine.Default__GameplayStatics',
                                  'GameplayStatics /Script/Engine.Default__GameplayStatics')
            assert(valid(defaults:SpawnSound2D(pc,asset,gain*spec.volume,1,0,nil,false,true)),'stinger_unavailable')
        end)
        report((ok and 'MATCH_MUSIC_STINGER|' or 'MATCH_MUSIC_STINGER_UNAVAILABLE|')..role..'|'..spec.asset
               ..(ok and '' or '|'..tostring(why):sub(1,200)))
    end

    -- FIX(music-held-before-play) T3FrontEndClient#1188: a map's music states and stingers were loaded when they first
    -- played: at a flag grab, capture or return, or the player's death, a load on the game thread at that moment.
    -- Every cue and stinger file the map names is now loaded once, one file a round from the first round that sees
    -- the match (before the player spawns; battle states and flag music first, then the stingers, then the rest),
    -- and held for the match by the Sound of one idle AudioComponent on the match's game state, as
    -- map-sound-assets-kept holds map sounds. Another world lets them go. A file that fails, or
    -- holders that cannot be made, leave that music to load when it plays, as before. MATCH_MUSIC_HELD names the
    -- count once the map's files are done.
    -- Depends on: native_candidate checking each file as play does; UAudioComponent.Sound being a strong reference;
    -- the holders never activating (bAutoActivate false, never played); held_object refusing a holder that is gone;
    -- every world change and stop calling release_held_music.
    local MAX_HELD_MUSIC=64
    local HELD_FIRST={'battle.low','battle.medium','battle.high','flag'}
    local heldMusic={holders={},count=0}
    local function release_held_music()
        for _,kept in ipairs(heldMusic.holders) do
            local holder=held_object(kept)
            if holder then
                pcall(holder.SetSound,holder,nil)
                pcall(holder.K2_DestroyComponent,holder,holder)
            end
        end
        heldMusic={holders={},count=0}
    end
    local function music_files(cueRow,stingerRow)
        local list,seen={},{}
        local function add(options)
            for _,spec in ipairs(options or {}) do
                if type(spec.asset)=='string' and not seen[spec.asset] then seen[spec.asset]=true;list[#list+1]=spec end
            end
        end
        local function sorted(roles)
            local names={}
            for role in pairs(roles) do names[#names+1]=role end
            table.sort(names)
            return names
        end
        local cues=cueRow and cueRow.music_cue_sounds or {}
        local stingers=stingerRow and stingerRow.music_stinger_sounds or {}
        for _,role in ipairs(HELD_FIRST) do add(cues[role]) end
        for _,role in ipairs(sorted(stingers)) do add(stingers[role]) end
        for _,role in ipairs(sorted(cues)) do add(cues[role]) end
        return list
    end
    local function hold_music_step(gs,cueRow,stingerRow,off)
        if not cueRow and not stingerRow then return end
        -- music-held-before-play: the player's music (or all sound) is off, so none of it plays: hold nothing, let go of
        -- what was held, and say so once a world. Turned on again, the map's files are queued again.
        if off then
            if heldMusic.queue or heldMusic.count>0 then release_held_music() end
            if not heldMusic.off then heldMusic.off=true;report('MATCH_MUSIC_HELD|files=0|music_off') end
            return
        end
        if heldMusic.off then heldMusic.off=nil end
        if not heldMusic.queue then  -- once per world: a new world releases them first (no name read each round)
            heldMusic.queue=music_files(cueRow,stingerRow)
            heldMusic.total=#heldMusic.queue
        end
        local spec=heldMusic.queue and table.remove(heldMusic.queue,1)
        if not spec then return end
        if not heldMusic.failed and heldMusic.count<MAX_HELD_MUSIC then
            lateLoadPreload=true -- pack-asset-in-memory marks a late load of ours as |preload
            local found,asset=pcall(native_candidate,spec)
            lateLoadPreload=nil
            if found then
                local made,holder=pcall(function()
                    local c=gs:AddComponentByClass(StaticFindObject('/Script/Engine.AudioComponent'),true,
                        {Rotation={X=0,Y=0,Z=0,W=1},Translation={X=0,Y=0,Z=0},Scale3D={X=1,Y=1,Z=1}},false)
                    assert(valid(c) and same_object(c:GetOwner(),gs),'music_holder_unavailable')
                    c.bAutoActivate=false
                    c:SetSound(asset)
                    assert(same_object(c.Sound,asset) and not c:IsPlaying(),'music_holder_not_set')
                    return c
                end)
                if made then
                    heldMusic.holders[#heldMusic.holders+1]=keep_object(holder)
                    heldMusic.count=heldMusic.count+1
                else
                    heldMusic.failed=true
                    report('MATCH_MUSIC_HOLD_UNAVAILABLE|'..tostring(holder):sub(1,200))
                end
            end
        end
        if #heldMusic.queue==0 then report('MATCH_MUSIC_HELD|files='..heldMusic.count..'|of='..heldMusic.total) end
    end

    local function sync_stingers(pc,gs,row,gain,playing,now)
        local ps=pc.PlayerState
        local team=valid(ps) and ps.r_TeamId or nil
        if not playing or (team~=1 and team~=2) then stingerSeen=nil;return end
        local states,scores=flag_states(held_object(world)),team_scores(gs)
        local seen=stingerSeen
        if not seen or seen.team~=team then
            stingerSeen={team=team,flags=states,scores=scores,pending={}}
            return
        end
        local function side(flagTeam) return flagTeam==team and 'Friendly' or 'Enemy' end
        for flagTeam,wait in pairs(seen.pending) do
            local other=3-flagTeam
            if (scores[other] or 0)>wait.score then
                seen.pending[flagTeam]=nil
                play_stinger(pc,row,side(flagTeam)..'FlagCaptured',gain)
            elseif now-wait.at>=STINGER_CAPTURE_WAIT_S or (states[flagTeam] and states[flagTeam]~='home') then
                seen.pending[flagTeam]=nil
                play_stinger(pc,row,side(flagTeam)..'FlagReturned',gain)
            end
        end
        for flagTeam,state in pairs(states) do
            local before=seen.flags[flagTeam]
            if before=='held' and state=='home' then
                local other=3-flagTeam
                if (scores[other] or 0)>(seen.scores[other] or 0) then
                    play_stinger(pc,row,side(flagTeam)..'FlagCaptured',gain)
                else
                    seen.pending[flagTeam]={score=seen.scores[other] or 0,at=now}
                end
            elseif before and before~=state and STINGER_EVENTS[before..'>'..state] then
                play_stinger(pc,row,side(flagTeam)..STINGER_EVENTS[before..'>'..state],gain)
            end
            seen.flags[flagTeam]=state  -- a flag not read this second keeps its last state
        end
        seen.scores=scores
    end

    return function(pc,gs)
        if not pc or not gs then
            release_native();release_cue();release_held_music();assetOptions=nil;set_request(nil,os.time());return
        end
        local current=pc:GetWorld()
        if not valid(current) then
            release_native();release_cue();release_held_music();assetOptions=nil;set_request(nil,os.time());return
        end
        local worldChanged=not same_object(current,held_object(world))
        if worldChanged then
            release_native()
            release_cue()
            release_held_music()
            assetOptions=nil
            stingerSeen=nil
            local previousRequest=request
            set_request(nil,os.time())
            if request then return end
            world,failures=keep_object(current),0
            if previousRequest then return end
        end
        if failures>=3 then return end
        local ok,why=pcall(function()
            local music,master=saved_sound_levels()
            local now=os.time()
            local selected
            local phase=gs.r_GameplayPhaseInfo.Phase.TagName:ToString()
            if matchEndSupported==nil then
                matchEndSupported=pcall(signature,'/Script/Engine.GameStateBase:HasMatchEnded',
                                         {{'ReturnValue','BoolProperty',0}})
            end
            local ended=matchEndSupported and gs:HasMatchEnded()
            -- client-tick-lookups: routes, cues and stingers inspect the same state in this update.
            local fullname
            if soundtrack and not ended and phase=='GamePhase.GameplayStartPhase' then
                fullname=gs:GetFullName()
                for _,row in pairs(mapDefinitions) do
                    if (row.music_route or row.music_candidates) and fullname:find(row.world,1,true) then
                        selected=row
                        break
                    end
                end
            end
            local gain=math.max(0,math.min(1,music or 1))
            -- A map with its own music states (music_cues) plays only those, in every phase of its match.
            local function matches(row)
                fullname=fullname or gs:GetFullName()
                return fullname:find(row.world,1,true)
            end
            local cueRow
            for _,row in pairs(mapDefinitions) do
                if row.music_cue_sounds and row.music_cues and matches(row) then
                    cueRow=row
                    break
                end
            end
            local cuePlaying=false
            if cueRow then
                cuePlaying=sync_cues(pc,gs,cueRow,gain,phase,ended,now)
                selected=nil
            elseif cue.role~=nil or cue.component~=nil then
                release_cue()
            end
            local stingerRow
            for _,row in pairs(mapDefinitions) do
                if row.music_stinger_sounds and matches(row) then
                    stingerRow=row
                    break
                end
            end
            if stingerRow then
                -- TA's flag messages play in any phase of play, so overtime and sudden death count; moving between
                -- these phases keeps the baseline and plays nothing by itself.
                sync_stingers(pc,gs,stingerRow,gain,not ended and CUE_PLAY_PHASES[phase]==true,now)
            else
                stingerSeen=nil
            end
            local nativePlaying=cuePlaying or sync_native(pc,selected and selected.music_candidates,gain)
            hold_music_step(gs,cueRow,stingerRow,gain<=0 or (master~=nil and master<=0))  -- music-held-before-play
            local route=not nativePlaying and selected and selected.music_route
            if route and not soundtrack.routes[route] then route=nil end
            local ready=route and track_ready(route,now)
            local wantMute=music==0 or ready==true or (cueRow~=nil and not cuePlaying)
            -- As ta-music-cues-play: a bus this script muted is always unmuted when no mute is wanted, also on a
            -- later map with no soundtrack or saved music level (after a cue map's silent stretch).
            if wantMute or muted then
                local submix=held_object(bus)
                if not submix then
                    signature('/Script/Engine.SoundSubmix:SetSubmixOutputVolume',
                              {{'WorldContextObject','ObjectProperty',0},{'InOutputVolume','FloatProperty',8}})
                    submix=LoadAsset(busPath)
                    assert(valid(submix) and submix:GetFullName()=='SoundSubmix '..busPath,'match_music_submix_required')
                    bus=keep_object(submix)
                end
                -- Native sound settings can refresh the mixer during a phase.
                submix:SetSubmixOutputVolume(pc,wantMute and 0.0 or 1.0)
                if worldChanged or muted~=wantMute then report('MATCH_MUSIC_MUTE|'..tostring(wantMute)) end
                muted=wantMute
            end
            gain=gain*math.max(0,math.min(1,master or 1))
            set_request(route and string.format('%s %d %d',route,math.floor(gain*1000+0.5),ready and 1 or 0),now)
        end)
        if ok then failures=0
        else
            release_native()
            release_cue()
            set_request(nil,os.time())
            failures=failures+1
            if failures==3 then report('MATCH_MUSIC_MUTE_UNAVAILABLE|'..tostring(why):sub(1,300)) end
        end
    end
end)()

local shieldWallPreviewChecked=false
local function configure_shield_wall_preview()
 if shieldWallPreviewChecked then return end
 shieldWallPreviewChecked=true
 local ok,why=pcall(function()
  local asset='/Game/Topaz/Abilities/Packs/ForceField/GA_Pack_ForceField'
  local class=LoadAsset(asset..'.GA_Pack_ForceField_C')
  local defaults=StaticFindObject(asset..'.Default__GA_Pack_ForceField_C')
  assert(valid(class) and class:GetFullName()=='BlueprintGeneratedClass '..asset..'.GA_Pack_ForceField_C'
   and valid(defaults) and defaults:IsA(class) and type(defaults.AlwaysUsePreview)=='boolean','shield_wall_preview_defaults_required')
  defaults.AlwaysUsePreview=true
  assert(type(defaults.BlockPreviewPlacementNearFlagstand)=='boolean','shield_wall_flagstand_property_required')
  defaults.BlockPreviewPlacementNearFlagstand=true
  assert(defaults.AlwaysUsePreview==true and defaults.BlockPreviewPlacementNearFlagstand==true,
   'shield_wall_preview_defaults_readback_failed')
 end)
 if not ok then report('SHIELD_WALL_PREVIEW_ERROR|'..tostring(why)) end
end
-- FIX(post-materials-stay-on) T3BackEndServer#1220 [MUST STAY ACTIVE]: fog and liquid screens stay on.
-- FIX(fog-and-sky-stay-on) T3BackEndServer#1220 [MUST STAY ACTIVE]: fog and sky stay on.
-- A short list of view settings is kept at the engine's own default: r.PostProcessing.DisableMaterials 0, r.Fog 1
-- and r.SkyAtmosphere 1 (UE 5.3 defaults; the engine's quality presets never set them). In each new world every
-- setting is written through the console even when it reads right, so it holds console priority and lower-priority
-- sources (ini, scalability) are refused from then on; once a second each is read and any other value is set back and
-- logged. Each setting has its own state and its own pcall, so a failure on one never blocks the others; a failed call
-- is logged and the setting is written again the next second. Log lines are bounded per setting. It never stops the
-- client script. The engine Fog show flag needs nothing here: our shipping build refuses it.
-- Depends on: KismetSystemLibrary ExecuteConsoleCommand and GetConsoleVariableIntValue working in the shipping client
-- (b570975 set and read back render settings the same way); client_tick running for players and spectators.
local keep_view_settings=(function()
    local LIMIT=20 -- log lines per setting per client run
    local kept={
        {name='r.PostProcessing.DisableMaterials',value=0,tag='POST_MATERIALS'},
        {name='r.Fog',value=1,tag='FOG'},
        {name='r.SkyAtmosphere',value=1,tag='SKY_ATMOSPHERE'},
    }
    for _,setting in ipairs(kept) do setting.lines=0;setting.failing=false end
    local function note(setting,text)
        if setting.lines<LIMIT then setting.lines=setting.lines+1;report(setting.tag..text) end
    end
    local function keep(sys,gs,setting)
        local value=sys:GetConsoleVariableIntValue(setting.name)
        local current=gs:GetWorld()
        local fresh=not same_object(current,setting.world)
        if fresh then setting.world=current end
        if value~=setting.value or fresh then
            sys:ExecuteConsoleCommand(gs,setting.name..' '..setting.value,nil)
            local after=sys:GetConsoleVariableIntValue(setting.name)
            if value~=setting.value then note(setting,'_RESET|was='..tostring(value)..'|now='..tostring(after))
            else note(setting,'_ON|now='..tostring(after)) end
        end
    end
    return function(sys,gs)
        for _,setting in ipairs(kept) do
            local ok,why=pcall(keep,sys,gs,setting)
            if ok then setting.failing=false
            else
                setting.world=nil -- the next second writes again, as in a new world
                if not setting.failing then setting.failing=true;note(setting,'_ERROR|'..tostring(why):sub(1,200)) end
            end
        end
    end
end)()
local configure_community_lighting=(function()
    -- FIX(map-cooked-visuals) #738: only an explicit descriptor can tune a world's ambient light.
    -- Depends on: client_entry writing verified map descriptors. Never take native method names from map data.
    local profiles={}
    local function intensity(n)
        return type(n)=='number' and n>=0 and n<=100
    end
    local function profile(row)
        local data=row.ambient_fill
        if type(data)~='table' or not intensity(data.sky) or not intensity(data.targetSky) then return end
        local result={map=row.name,sky=data.sky,targetSky=data.targetSky}
        if data.fog~=nil then
            if type(data.fog)~='table' then return end
            result.fog={}
            for _,field in ipairs({'FogDensity','StartDistance','FogMaxOpacity'}) do
                local pair=data.fog[field]
                if pair~=nil then
                    local limit=field=='StartDistance' and 1000000 or 1
                    if type(pair)~='table' then return end
                    for i=1,2 do
                        local n=pair[i]
                        if type(n)~='number' or not (n>=0 and n<=limit) then return end
                    end
                    table.insert(result.fog,{field=field,setter='Set'..field,authored=pair[1],target=pair[2]})
                end
            end
            if #result.fog==0 then return end
        end
        return result
    end
    for _,row in pairs(mapDefinitions) do
        if row.ambient_fill then profiles[row.world]=profile(row) end
    end
    local attemptedWorld
    local function near(value,expected)
        return type(value)=='number' and math.abs(value-expected)<0.0001
    end
    local function component(world,prefix,kind,property)
        local path=prefix..'PersistentLevel.'..kind..'_0'
        local actor=StaticFindObject(path)
        if valid(actor) and actor:GetFullName()==kind..' '..path and same_object(actor:GetWorld(),world) then
            local owned=actor[property]
            if valid(owned) then return owned end
        end
    end
    return function(gs)
        local prefix=gs:GetFullName():match(' (/Game/[^ ]+:)PersistentLevel%.')
        local profile=profiles[prefix]
        if not profile then return end
        local world=gs:GetWorld()
        if not valid(world) or same_object(world,attemptedWorld) then return end
        local ok,why=pcall(function()
            local sky=component(world,prefix,'SkyLight','LightComponent')
            if not sky then return end
            local fog
            if profile.fog then
                fog=component(world,prefix,'ExponentialHeightFog','Component')
                if not fog then return end
            end
            attemptedWorld=world
            local matchesCook=near(sky.Intensity,profile.sky)
            for _,setting in ipairs(profile.fog or {}) do
                matchesCook=matchesCook and near(fog[setting.field],setting.authored)
            end
            if not matchesCook then
                report('COMMUNITY_MAP_LIGHTING_SKIPPED|map='..profile.map..'|authored_values_changed')
                return
            end
            signature('/Script/Engine.SkyLightComponent:SetIntensity',{{'NewIntensity','FloatProperty',0}})
            for _,setting in ipairs(profile.fog or {}) do
                signature('/Script/Engine.ExponentialHeightFogComponent:'..setting.setter,{{'Value','FloatProperty',0}})
            end
            sky:SetIntensity(profile.targetSky)
            assert(near(sky.Intensity,profile.targetSky),'skylight_intensity_readback_failed')
            for _,setting in ipairs(profile.fog or {}) do
                fog[setting.setter](fog,setting.target)
                assert(near(fog[setting.field],setting.target),setting.field..'_readback_failed')
            end
            report('COMMUNITY_MAP_LIGHTING_APPLIED|map='..profile.map)
        end)
        if not ok then
            attemptedWorld=world
            report('COMMUNITY_MAP_LIGHTING_UNAVAILABLE|map='..profile.map..'|'..tostring(why):sub(1,300))
        end
    end
end)()

local starterWeaponLoadout = (function()
    local choice = nil -- Starter weapon loadout
    if not choice then return nil end

    return function(plc, loadouts)
        local present = false
        loadouts:ForEach(function(_, row)
            if row:get().LoadoutId == choice.loadout then present = true end
        end)
        if not present then
            report('STARTER_WEAPON_UNAVAILABLE|loadout='..choice.loadout)
            return false
        end
        signature('/Script/Valhalla.PlayerLoadoutComponent:RequestLoadoutItem',
            {{'LoadoutId','IntProperty',0},{'EquipSlot','StructProperty',4},{'InventoryItem','StructProperty',16}})
        signature('/Script/Valhalla.PlayerLoadoutComponent:RequestLoadout',{{'LoadoutId','IntProperty',0}})
        local selections = {}
        for index=1,3 do
            local itemId = choice.slots[tostring(index)]
            if itemId then
                local slot = {TagName=FName('EquipSlot.WeaponSlot.'..index)}
                local options = {}
                plc:GetLoadoutEquipSlotItems(choice.loadout,slot,options)
                if #options > 64 then return false end
                for _, option in ipairs(options) do
                    local item = option:get()
                    if item.ItemId == itemId then
                        selections[#selections+1] = {slot=slot,item=item,index=index}
                        break
                    end
                end
                if #selections == 0 or selections[#selections].index ~= index then
                    report('STARTER_WEAPON_UNAVAILABLE|loadout='..choice.loadout..'|slot='..index)
                end
            end
        end
        if #selections == 0 then return false end
        for _,selection in ipairs(selections) do
            plc:RequestLoadoutItem(choice.loadout,selection.slot,selection.item)
            report('STARTER_WEAPON_REQUESTED|loadout='..choice.loadout..'|slot='..selection.index..
                '|item='..selection.item.ItemId)
        end
        plc:RequestLoadout(choice.loadout)
        return true
    end
end)()


-- FIX(world-weapon-skin-alignment) #588
-- Depends on: Verified world materials must stay separate from projected first-person finishes.
local worldSkinsAvailable = false -- Starter world materials
local starterWeaponSkin=(function()
    local keep=keep or function(o) return o end  -- kept-object-identity: client.lua's keep (plain where a test cuts this out)
    -- The retail 3P component uses the same 1p-named mesh, but its materials
    -- must never apply first-person camera projection or depth scaling.
    local worldPath='/Game/Community/WeaponSkinsWorld/WeaponSkinsLocal/'
    local skinPath='/Game/Community/WeaponSkinsLocal/'
    local appearancePath='/Game/Topaz/Abilities/Weapons/LightSpinfusor/AV_Topaz_LightSpinfusor.AV_Topaz_LightSpinfusor'
    local light='SkeletalMesh /Game/Weapons/LightSpinfusor/1p/SK_LightSpinfusor_1p.SK_LightSpinfusor_1p'
    local partNames={[0]='MI_Body',[2]='MI_Chamber'}
    local slots={0,2}
    local appearance, materials, activeWatch, failed

    local function fail(why)
        failed=true
        report('WEAPON_SKIN_UNAVAILABLE|'..tostring(why):sub(1,200))
    end

    local function configure(skin)
        local lib=loaded('/Script/Engine.Default__KismetSystemLibrary',
                         'KismetSystemLibrary /Script/Engine.Default__KismetSystemLibrary')
        local function soft(path)
            return lib:Conv_SoftObjPathToSoftObjRef(lib:MakeSoftObjectPath(path))
        end
        local av=StaticFindObject(appearancePath)
        if not valid(av) then av=lib:LoadAsset_Blocking(soft(appearancePath)) end
        assert(valid(av) and av:GetFullName()=='ValDeviceAudioVisual '..appearancePath,
               'weapon_skin_appearance_unavailable')
        signature('/Script/Valhalla.ValAbilityAudioVisual:GetMaterialOverride1P',
                  {{'Index','IntProperty',0},{'ReturnValue','ObjectProperty',8}})
        local overrides=av.MaterialOverrides1P
        assert(overrides:GetArrayNum()==3,'weapon_skin_slot_layout_changed')
        local loadedMaterials, references, originals = {}, {}, {}
        for _,index in ipairs(slots) do
            local part=partNames[index]
            local path=skinPath..skin..'/'..part..'.'..part
            local reference=soft(path)
            local material=lib:LoadAsset_Blocking(reference)
            assert(valid(material) and material:GetFullName()=='MaterialInstanceConstant '..path,
                   'weapon_skin_material_unavailable')
            loadedMaterials[index],references[index],originals[index]=keep(material),reference,overrides[index+1]
        end

        -- Equip uses these overrides when it rebuilds the first-person materials.
        local ok,why=pcall(function()
            for _,index in ipairs(slots) do overrides[index+1]=references[index] end
            for _,index in ipairs(slots) do
                assert(same_object(av:GetMaterialOverride1P(index),loadedMaterials[index]),
                       'weapon_skin_readback_failed')
            end
        end)
        if not ok then
            for _,index in ipairs(slots) do
                pcall(function() overrides[index+1]=originals[index] end)
            end
            error(why)
        end
        appearance,materials=keep(av),loadedMaterials
        report('WEAPON_SKIN_BOUND|skin='..skin..'|appearance=LightSpinfusor')
    end

    local function prepare(skin)
        if failed or (valid(appearance) and valid(materials[0]) and valid(materials[2])) then return end
        local ok,why=pcall(configure,skin)
        if not ok then fail(why) end
    end

    -- FIX(weapon-skin-respawn-view) #595
    -- Depends on: Only the live local player looking through their own camera can use a projected gun.
    -- nil is a transition or death camera. It must never be treated as first person.
    local checkedView,reportedView=false,false
    local currentEye,previousEye
    local function nearEye(camera,origin)
        local dx,dy,dz=camera.X-origin.X,camera.Y-origin.Y,camera.Z-origin.Z
        return dx*dx+dy*dy+dz*dz<=64*64
    end
    local function weaponView(pc,world)
        if not checkedView then
            signature('/Script/Topaz.TopPlayerController:IsThirdPerson',{{'ReturnValue','BoolProperty',0}})
            signature('/Script/Engine.Controller:GetViewTarget',{{'ReturnValue','ObjectProperty',0}})
            signature('/Script/Engine.PlayerCameraManager:GetCameraLocation',{{'ReturnValue','StructProperty',0}})
            signature('/Script/Engine.SceneComponent:K2_GetComponentLocation',{{'ReturnValue','StructProperty',0}})
            checkedView=true
        end
        local pawn,ps=pc.Pawn,pc.PlayerState
        if not valid(ps) or not valid(pawn) or pawn.bInitialized~=true or not same_object(pawn:GetWorld(),world)
            or not same_object(pawn.Controller,pc) or not same_object(pawn.PlayerState,ps)
            or ps.r_bDead~=false or not pawn:IsAlive() then return end
        local target=pc:GetViewTarget()
        if not same_object(target,pawn) and not (same_object(target,ps) and same_object(ps.PawnPrivate,pawn)) then return end
        local third=pc:IsThirdPerson()
        if third==true then return 'third' end
        -- The controller setting can change before the camera catches up after possession.
        -- Use the spectator rig's eye tolerance. Reading camera alpha also triggers the Blink hook.
        local eye,manager=pawn.FirstPersonCameraComponent,pc.PlayerCameraManager
        if third~=false or not valid(eye) or not same_object(eye:GetOwner(),pawn) or not valid(manager) then return end
        local camera,origin=manager:GetCameraLocation(),eye:K2_GetComponentLocation()
        -- Fast skiing can move the eye more than 64 cm before the camera manager updates.
        -- Accept one previous sample from this same uninterrupted first-person view.
        local now=os.clock()
        if not currentEye or currentEye.X~=origin.X or currentEye.Y~=origin.Y or currentEye.Z~=origin.Z
            or not same_object(currentEye.eye,eye) or not same_object(currentEye.pawn,pawn) then
            previousEye=currentEye
            currentEye={X=origin.X,Y=origin.Y,Z=origin.Z,eye=eye,pawn=pawn}
        end
        currentEye.time=now
        if nearEye(camera,origin) or (previousEye and now-previousEye.time<0.1
            and same_object(previousEye.eye,eye) and same_object(previousEye.pawn,pawn)
            and nearEye(camera,previousEye)) then return 'first' end
    end

    local function view(pc,world)
        -- A camera can be replaced while native properties are being read. Treat that
        -- frame like a transition and let the next frame retry with the new target.
        local ok,mode=pcall(weaponView,pc,world)
        if not ok or mode~='first' then currentEye,previousEye=nil,nil end
        if ok then return mode end
        if not reportedView then
            reportedView=true
            report('WEAPON_VIEW_UNAVAILABLE|'..tostring(mode):sub(1,140))
        end
    end

    local function uses_finish(current, finish)
        return same_object(current,finish) or (valid(current) and same_object(current.Parent,finish))
    end

    local function watch(pc, skin)
        prepare(skin)
        if failed or (activeWatch and same_object(activeWatch.controller,pc)) then return end
        local watchState={controller=keep(pc),world=keep(pc:GetWorld())}
        if not valid(watchState.world) then return end
        local original,suspended={},{}
        local function clearProjected()
            local gun=watchState.gun
            if not valid(gun) or not same_object(gun:GetOwner(),watchState.pawn) then return end
            local sameMesh=same_object(gun.SkeletalMesh,watchState.mesh)
            local count=gun:GetNumMaterials()
            for _,index in ipairs(slots) do
                local current=index<count and gun:GetMaterial(index) or nil
                if same_object(current,materials[index]) or (sameMesh and uses_finish(current,materials[index])) then
                    suspended[index]=keep(current)
                    gun:SetMaterial(index,sameMesh and valid(original[index]) and original[index] or nil)
                end
            end
        end
        local function refresh()
            assert(IsInGameThread()==true,'game_thread_required')
            if not valid(pc) or not same_object(pc:GetWorld(),watchState.world) then return false end
            if not valid(materials[0]) or not valid(materials[2]) then return false end
            local pawn=pc.Pawn
            local gun=valid(pawn) and pawn.bInitialized==true and same_object(pawn.Controller,pc)
                and same_object(pawn:GetWorld(),watchState.world) and pawn.FP_Gun or nil
            if valid(gun) and not same_object(gun:GetOwner(),pawn) then gun=nil end
            if not gun and not watchState.gun then return true end
            local mesh=valid(gun) and gun.SkeletalMesh or nil
            if not same_object(watchState.gun,gun) or not same_object(watchState.mesh,mesh) then
                if watchState.isLight then clearProjected() end
                watchState.pawn,watchState.gun,watchState.mesh=keep(pawn),keep(gun),keep(mesh)
                watchState.isLight=valid(mesh) and mesh:GetFullName()==light
                original,suspended={},{}
            end
            if not watchState.isLight then return true end
            -- Native equip can pre-fill both slots, even when spawning directly into 3P.
            if view(pc,watchState.world)~='first' then clearProjected(); return true end
            assert(gun:GetNumMaterials()==3,'weapon_skin_slot_layout_changed')
            local changed=false
            for _,index in ipairs(slots) do
                local current=gun:GetMaterial(index)
                if not uses_finish(current,materials[index]) then
                    original[index]=keep(current)
                    local finish=valid(suspended[index]) and suspended[index] or materials[index]
                    gun:SetMaterial(index,finish)
                    assert(same_object(gun:GetMaterial(index),finish),'weapon_skin_readback_failed')
                    changed=true
                end
            end
            if changed then report('WEAPON_SKIN_APPLIED|skin='..skin..'|mesh=FP_Gun') end
            return true
        end

        local function nextFrame()
            if failed or activeWatch~=watchState then return end
            local ok,keepWatching=pcall(refresh)
            if ok and keepWatching then
                ok,keepWatching=pcall(ExecuteInGameThreadAfterFrames,1,nextFrame)
                if ok then return end
            end
            activeWatch=nil
            if watchState.isLight then pcall(clearProjected) end
            if not ok then fail(keepWatching) end
        end
        local ok,why=pcall(signature,'/Script/Engine.PrimitiveComponent:SetMaterial',
                          {{'ElementIndex','IntProperty',0},{'Material','ObjectProperty',8}})
        if not ok then fail(why);return end
        activeWatch=watchState
        nextFrame()
    end

    local sharedFinishes = nil -- Starter shared weapon finishes
    local sharedWorld, sharedSignature, sharedFailed
    local sharedMaterials, sharedPaint = {}, {}

    local function requested_finishes()
        local stream = io.open(sharedFinishes.path,'rb')
        if not stream then return {} end
        local raw=stream:read(4097)
        stream:close()
        if not raw or #raw>4096 or raw:sub(-4)~='end\n' then return {} end
        local stamp=tonumber(raw:match('^(%d+)\n'))
        if not stamp then return {} end
        local age=os.time()-stamp
        if age<0 or age>5 then return {} end
        local wanted,seen={},{}
        local lines=0
        for line in raw:gmatch('([^\n]*)\n') do
            lines=lines+1
            if lines>66 then return {} end
            if lines>1 and line~='end' then
                local ident, skin=line:match('^(%d+) ([%w_]+)$')
                ident=tonumber(ident)
                if not ident or not skin or seen[ident] then return {} end
                seen[ident]=true
                if sharedFinishes.allowed[skin] then wanted[ident]=skin end
            end
        end
        return wanted
    end

    local function shared_materials(skin)
        local cached=sharedMaterials[skin]
        if cached==nil or (cached and (not valid(cached[0]) or not valid(cached[2]))) then
            local ok,result=pcall(function()
                local lib=loaded('/Script/Engine.Default__KismetSystemLibrary',
                                 'KismetSystemLibrary /Script/Engine.Default__KismetSystemLibrary')
                local entries={}
                for _,index in ipairs(slots) do
                    local part=partNames[index]
                    local path=worldPath..skin..'/'..part..'.'..part
                    local reference=lib:Conv_SoftObjPathToSoftObjRef(lib:MakeSoftObjectPath(path))
                    local value=lib:LoadAsset_Blocking(reference)
                    assert(valid(value) and value:GetFullName()=='MaterialInstanceConstant '..path)
                    entries[index]=keep(value)
                end
                return entries
            end)
            sharedMaterials[skin]=ok and result or false
        end
        return sharedMaterials[skin]
    end

    local function restore_shared(entry)
        local gun=entry.gun
        if not valid(gun) or not same_object(gun:GetOwner(),entry.pawn) then return end
        local sameMesh=same_object(gun:GetSkeletalMeshAsset(),entry.mesh)
        for _,index in ipairs(slots) do
            if entry.changed[index] and index<gun:GetNumMaterials()
             and uses_finish(gun:GetMaterial(index),entry.finish[index]) then
                local original=entry.original[index]
                gun:SetMaterial(index,sameMesh and valid(original) and original or nil)
            end
        end
    end

    local function paint_shared(world,owner,personal)
        if not sharedSignature then
            signature('/Script/Engine.PlayerState:GetPlayerId',{{'ReturnValue','IntProperty',0}})
            signature('/Script/Engine.PlayerState:IsABot',{{'ReturnValue','BoolProperty',0}})
            signature('/Script/Valhalla.ValCharacter:GetGunMesh3P',{{'ReturnValue','ObjectProperty',0}})
            signature('/Script/Engine.PrimitiveComponent:SetMaterial',
                      {{'ElementIndex','IntProperty',0},{'Material','ObjectProperty',8}})
            sharedSignature=true
        end
        local wanted,candidates=sharedFinishes and requested_finishes() or {},{}
        if next(wanted)~=nil then
            for _,pawn in ipairs(FindAllOf('ValCharacter') or {}) do
                if valid(pawn) and same_object(pawn:GetWorld(),world) and pawn.bInitialized==true then
                    local player=pawn.PlayerState
                    if valid(player) and same_object(player:GetWorld(),world)
                     and player:IsABot()==false and player.r_bDead==false then
                        local ident=player:GetPlayerId()
                        if wanted[ident] and not same_object(pawn,owner) then
                            if candidates[ident]~=nil then candidates[ident]=false
                            else candidates[ident]=pawn end
                        end
                    end
                end
            end
        end
        -- Apply a private selection to the owner's own component independently
        -- of the server snapshot. Never key that choice by a network player ID.
        if personal and valid(owner) and owner.bInitialized==true and same_object(owner:GetWorld(),world) then
            local ps=owner.PlayerState
            if valid(ps) and same_object(ps:GetWorld(),world) and ps.r_bDead==false and ps:IsABot()==false then
                candidates.owner,wanted.owner=owner,personal
            end
        end
        for ident,entry in pairs(sharedPaint) do
            local pawn=candidates[ident] or nil
            local gun=valid(pawn) and pawn:GetGunMesh3P() or nil
            if not same_object(entry.pawn,pawn) or not same_object(entry.gun,gun)
             or wanted[ident]~=entry.skin or not same_object(gun:GetSkeletalMeshAsset(),entry.mesh) then
                restore_shared(entry)
                sharedPaint[ident]=nil
            end
        end
        for ident,pawn in pairs(candidates) do
            local gun=pawn and valid(pawn) and pawn:GetGunMesh3P() or nil
            local mesh=valid(gun) and gun:GetSkeletalMeshAsset() or nil
            if valid(mesh) and mesh:GetFullName()==light and gun:GetNumMaterials()==3
             and same_object(gun:GetOwner(),pawn) then
                local skin=wanted[ident]
                local finish=shared_materials(skin)
                if finish then
                    local entry=sharedPaint[ident]
                    if not entry then
                        entry={pawn=keep(pawn),gun=keep(gun),mesh=keep(mesh),skin=skin,finish=finish,original={},changed={}}
                        sharedPaint[ident]=entry
                    end
                    for _,index in ipairs(slots) do
                        local current=gun:GetMaterial(index)
                        if not uses_finish(current,finish[index]) then
                            entry.original[index],entry.changed[index]=keep(current),true
                            gun:SetMaterial(index,finish[index])
                        end
                    end
                end
            end
        end
    end

    local function observe_remote(world,owner,personal)
        if not worldSkinsAvailable or sharedFailed then return end
        if not sharedFinishes and not personal and not next(sharedPaint) then return end
        local ok,why=pcall(function()
            if not same_object(world,sharedWorld) then
                for _,entry in pairs(sharedPaint) do restore_shared(entry) end
                sharedWorld,sharedPaint=keep(world),{}
            end
            paint_shared(world,owner,personal)
        end)
        if not ok then
            sharedFailed=true
            for _,entry in pairs(sharedPaint) do pcall(restore_shared,entry) end
            sharedPaint={}
            report('SHARED_WEAPON_FINISH_UNAVAILABLE|'..tostring(why):sub(1,150))
        end
    end

    return {prepare=prepare,watch=watch,observe_remote=observe_remote,view=view}
end)()


local championWeaponSkin = (function()
    local keep=keep or function(o) return o end  -- kept-object-identity: client.lua's keep (plain where a test cuts this out)
    local weapons = {
        EmeraldDisc='LightSpinfusor',
        SlalomGold='Thumper',
        ['custom:donald_thumper']='Thumper',
        ['custom:afterburn']='Thumper',
        OrbitalStrike='MortarLauncher',
    }
    local bodyMaterials = {
        'Championship_enamel_and_engraved_gold',
        'Champions_engraving',
        'Polished_trophy_brass',
    }
    local transform = {
        Rotation={X=0,Y=0,Z=0,W=1}, Translation={X=0,Y=0,Z=0}, Scale3D={X=1,Y=1,Z=1},
    }
    local watchState

    local function restore(state,activeGun)
        if valid(state.overlay) then
            state.overlay:SetVisibility(false,false)
            state.overlay:K2_DestroyComponent(state.overlay)
        end
        if state.hidden and valid(state.gun) and same_object(state.gun:GetOwner(),state.pawn) then
            state.gun.VisibilityBasedAnimTickOption=state.originalTick
            -- Never wake a detached first-person gun in the death or chase camera.
            if state.third or same_object(state.gun,activeGun) then
                state.gun:SetVisibility(state.originalVisibility,false)
            else
                state.parkedGun,state.parkedPawn=state.gun,state.pawn
            end
        end
        state.overlay, state.gun, state.hidden, state.skin = nil, nil, nil, nil
        state.pawn, state.mesh, state.third = nil, nil, nil
    end

    local function apply(state, pawn, gun, skin, third)
        local library=loaded('/Script/Engine.Default__KismetSystemLibrary',
                             'KismetSystemLibrary /Script/Engine.Default__KismetSystemLibrary')
        local thumper=skin=='custom:donald_thumper' or skin=='custom:afterburn'
        local namespace=thumper and 'CustomWeaponSkins/'..skin:sub(8)..'/'
            or 'ChampionWeaponSkins/'..skin..'/'
        local function loadAsset(name, class)
            -- Both views use the same rig. Only the view model gets camera projection.
            local world=third and class=='Material' and 'WeaponSkinsWorld/' or ''
            local path='/Game/Community/'..world..namespace..name..'.'..name
            local asset=library:LoadAsset_Blocking(library:Conv_SoftObjPathToSoftObjRef(library:MakeSoftObjectPath(path)))
            assert(valid(asset) and asset:GetFullName()==class..' '..path,'champion_weapon_asset_unavailable='..name)
            return asset
        end
        local mesh=loadAsset(thumper and 'SK_Custom' or 'SK_Champion','SkeletalMesh')
        state.gun,state.pawn,state.third=keep(gun),keep(pawn),third
        local overlay=pawn:AddComponentByClass(StaticFindObject('/Script/Engine.SkeletalMeshComponent'),true,transform,false)
        state.overlay=keep(overlay)
        assert(valid(overlay) and same_object(overlay:GetOwner(),pawn),'champion_weapon_owner_required')
        overlay:SetVisibility(false,false)
        overlay:SetCollisionEnabled(0)
        overlay:SetCastShadow(false)
        overlay:SetBoundsScale(6)
        assert(overlay:K2_AttachToComponent(gun,FName('None'),2,2,2,false),'champion_weapon_attach_failed')
        overlay:SetSkeletalMeshAsset(mesh)
        local bones=overlay:GetNumBones()
        assert(bones>0 and bones<=256,'champion_weapon_skeleton_unavailable')
        for index=0,bones-1 do
            assert(gun:GetBoneIndex(overlay:GetBoneName(index))>=0,'champion_weapon_skeleton_mismatch')
        end
        overlay:SetLeaderPoseComponent(gun,true,false)
        assert(same_object(overlay.SkeletalMesh,mesh),'champion_weapon_mesh_readback_failed')
        local function applyMaterial(name)
            local slot=overlay:GetMaterialIndex(FName(name))
            assert(slot>=0,'champion_weapon_slot_missing='..name)
            local material=loadAsset('M_'..name,'Material')
            overlay:SetMaterial(slot,material)
            assert(same_object(overlay:GetMaterial(slot),material),'champion_weapon_material_readback_failed='..name)
        end
        if thumper then
            applyMaterial('Body')
            if not third then applyMaterial('Telemetry_glass') end
        else
            for _,name in ipairs(bodyMaterials) do applyMaterial(name) end
            if skin=='EmeraldDisc' then applyMaterial('Emerald_disc_chamber') end
        end
        local display=overlay:GetMaterialIndex(FName('Telemetry_glass'))
        local telemetry=gun:GetMaterial(1)
        assert(display>=0 and valid(telemetry),'champion_weapon_display_missing')
        state.display=display
        overlay:SetMaterial(display,telemetry)
        assert(same_object(overlay:GetMaterial(display),telemetry),'champion_weapon_display_readback_failed')

        -- The retail component still owns sockets, animation, readout and weapon mechanics.
        state.originalVisibility=gun:IsVisible()
        state.originalTick=gun.VisibilityBasedAnimTickOption
        assert(state.originalVisibility==true and state.originalTick~=nil,'champion_weapon_render_state_unavailable')
        state.hidden=true
        gun.VisibilityBasedAnimTickOption=0
        gun:SetVisibility(false,false)
        overlay:SetVisibility(true,false)
        report((thumper and 'CUSTOM_WEAPON_APPLIED' or 'CHAMPION_WEAPON_APPLIED')..
               '|skin='..skin..'|weapon='..weapons[skin]..(third and '|view=3p' or ''))
    end

    local function watch(pc, choices)
        local world=pc:GetWorld()
        if not valid(world) then return end
        local resume=watchState and same_object(watchState.controller,pc) and same_object(watchState.world,world)
        if resume and not watchState.stopped then return end
        if watchState then restore(watchState) end
        local state={controller=pc,world=world}
        if resume then state.parkedGun,state.parkedPawn=watchState.parkedGun,watchState.parkedPawn end
        watchState=state
        local byMesh={}
        for _,skin in ipairs(choices) do
            local weapon=weapons[skin]
            if weapon then
                local prefix='/Game/Weapons/'..weapon..'/1p/SK_'..weapon..'_1p'
                byMesh['SkeletalMesh '..prefix..'.SK_'..weapon..'_1p']=skin
            end
        end
        -- A shared FP/3P component must be released to stock even without the world pack.
        local canReadWorld,why=pcall(signature,'/Script/Valhalla.ValCharacter:GetGunMesh3P',{{'ReturnValue','ObjectProperty',0}})
        if not canReadWorld then report('CHAMPION_WEAPON_UNAVAILABLE|view=3p|'..tostring(why):sub(1,200)) end
        local rejected={[true]={},[false]={}}
        local function refresh()
            assert(IsInGameThread()==true,'game_thread_required')
            if not valid(pc) or not same_object(pc:GetWorld(),state.world) then
                restore(state)
                return false
            end
            local pawn,view=pc.Pawn,starterWeaponSkin.view(pc,state.world)
            local third=view=='third'
            local gun,mesh
            if view=='first' then gun=pawn.FP_Gun
            elseif third and canReadWorld then
                local ok,worldGun=pcall(function() return pawn:GetGunMesh3P() end)
                if ok then gun=worldGun end
            end
            if valid(gun) and same_object(gun:GetOwner(),pawn) then
                if same_object(gun,state.parkedGun) and same_object(pawn,state.parkedPawn) then
                    gun:SetVisibility(true,false)
                    state.parkedGun,state.parkedPawn=nil,nil
                end
                if not third then mesh=gun.SkeletalMesh
                elseif worldSkinsAvailable then mesh=gun:GetSkeletalMeshAsset() end
            else
                gun=nil
            end
            local skin=valid(mesh) and byMesh[mesh:GetFullName()] or nil
            if not skin or rejected[third][skin] or gun.bHiddenInGame==true then
                restore(state,gun)
            else
                if state.skin~=skin or state.third~=third or not same_object(pawn,state.pawn)
                    or not same_object(gun,state.gun) or not same_object(mesh,state.mesh) or not valid(state.overlay) then
                    restore(state,gun)
                    if not gun:IsVisible() then return true end
                    local ok,why=pcall(apply,state,pawn,gun,skin,third)
                    if not ok then
                        restore(state,gun)
                        rejected[third][skin]=true
                        report('CHAMPION_WEAPON_UNAVAILABLE|'..tostring(why):sub(1,200))
                        return true
                    end
                    state.skin,state.mesh=skin,mesh
                end
                local display=gun:GetMaterial(1)
                if not valid(display) then restore(state,gun); return true end
                if not same_object(state.overlay:GetMaterial(state.display),display) then
                    state.overlay:SetMaterial(state.display,display)
                    assert(same_object(state.overlay:GetMaterial(state.display),display),'champion_weapon_display_readback_failed')
                end
                if gun:IsVisible() then gun:SetVisibility(false,false) end
            end
            return true
        end

        local function nextFrame()
            if watchState~=state then return end
            local ok,keepWatching=pcall(refresh)
            if ok and keepWatching then
                ok,keepWatching=pcall(ExecuteInGameThreadAfterFrames,1,nextFrame)
                if ok then return end
            end
            state.stopped=true
            if not ok then
                pcall(restore,state)
                report('CHAMPION_WEAPON_UNAVAILABLE|'..tostring(keepWatching):sub(1,200))
            end
        end

        local ok,why=pcall(function()
            signature('/Script/Engine.Actor:AddComponentByClass',{{'Class','ClassProperty',0},{'bManualAttachment','BoolProperty',8},{'RelativeTransform','StructProperty',16},{'bDeferredFinish','BoolProperty',112},{'ReturnValue','ObjectProperty',120}})
            signature('/Script/Engine.SceneComponent:K2_AttachToComponent',{{'Parent','ObjectProperty',0},{'SocketName','NameProperty',8},{'LocationRule','EnumProperty',16},{'RotationRule','EnumProperty',17},{'ScaleRule','EnumProperty',18},{'bWeldSimulatedBodies','BoolProperty',19},{'ReturnValue','BoolProperty',20}})
            signature('/Script/Engine.SkeletalMeshComponent:SetSkeletalMeshAsset',{{'NewMesh','ObjectProperty',0}})
            signature('/Script/Engine.SkinnedMeshComponent:SetLeaderPoseComponent',{{'NewLeaderBoneComponent','ObjectProperty',0},{'bForceUpdate','BoolProperty',8},{'bInFollowerShouldTickPose','BoolProperty',9}})
            signature('/Script/Engine.SceneComponent:SetVisibility',{{'bNewVisibility','BoolProperty',0},{'bPropagateToChildren','BoolProperty',1}})
            signature('/Script/Engine.SceneComponent:IsVisible',{{'ReturnValue','BoolProperty',0}})
            signature('/Script/Engine.PrimitiveComponent:SetCollisionEnabled',{{'NewType','ByteProperty',0}})
            signature('/Script/Engine.PrimitiveComponent:SetCastShadow',{{'NewCastShadow','BoolProperty',0}})
            signature('/Script/Engine.PrimitiveComponent:SetBoundsScale',{{'NewBoundsScale','FloatProperty',0}})
            signature('/Script/Engine.PrimitiveComponent:SetMaterial',{{'ElementIndex','IntProperty',0},{'Material','ObjectProperty',8}})
            signature('/Script/Engine.ActorComponent:K2_DestroyComponent',{{'Object','ObjectProperty',0}})
        end)
        if not ok then
            report('CHAMPION_WEAPON_UNAVAILABLE|'..tostring(why):sub(1,200))
            return
        end
        nextFrame()
    end
    return {watch=watch}
end)()

local studioConfig = nil -- Starter Skin Studio
local studioPaint
if studioConfig then
    local ok, paint = pcall(function()
        return assert(loadfile(studioConfig.runtime))()(studioConfig.directory,valid,same_object,report,starterWeaponSkin.view,keep)
    end)
    if ok then studioPaint=paint else report('STUDIO_UNAVAILABLE') end
end
local starterWeaponSkinChoice = nil -- Starter weapon skin
local starterChampionSkinChoices = nil -- Starter champion weapon skins

-- FIX(player-movement-limits) T3BackEndServer#1494: the lobby's jet and fall limits on this player's own pawn, from the
-- same 'player' rules as the host, so the pawn is predicted with the host's values and never corrected back.
-- Depends on: client_entry writing the module path and clientRules; runtime-fixes/movement_limits.lua.
-- The match's 'player' rules (clientRules.player); nil: the game's own values. client_entry writes this line.
local playerRules=nil
-- FIX(speed-caps-lift) T3BackEndServer#1494: the match's speed caps per armor; an armor with a cap has T3's own limits
-- lifted on this player's own pawn, as on the host. nil: no armor has a cap. client_entry writes this line.
-- Depends on: client_entry writing the verified speedCaps here; movement_limits.lua reading env.caps.
local playerSpeedCaps=nil
local observe_movement_limits=(function()
    local path,service,failed,owner=@@MOVEMENT_LIMITS@@,nil,false,nil
    local function own()
        local pc=owner
        if not pc or not valid(pc) or not pc:IsLocalPlayerController() or pc:HasAuthority() then return {} end
        local pawn=pc.Pawn
        if valid(pawn) and same_object(pawn.Controller,pc) and not pawn:HasAuthority() then return {pawn} end
        return {}
    end
    return function(pc,gs)
        owner=valid(pc) and valid(gs) and not gs:HasAuthority() and pc or nil
        local rules,caps=playerRules,playerSpeedCaps
        if type(rules)~='table' and type(caps)=='table' then rules={} end
        if failed or service or not owner or not path or type(rules)~='table' then return end
        local ok,why=pcall(function()
            service=assert(loadfile(path))()({valid=valid,scope=scope,report=report,rules=rules,caps=caps})
            service.start(own,function() return not stopped end)
        end)
        if not ok then failed=true;report('MOVEMENT_LIMITS_UNAVAILABLE|'..tostring(why):sub(1,300)) end
    end
end)()

-- FIX(lobby-speed-caps) #599 Mirror host km/h limits locally to reduce movement corrections.
-- Depends on: verified per-match speedCaps, active gameplay phase and the owning pawn's movement.
local predictSpeedCap=(function()
    local speedCaps=nil
    if not speedCaps or SPECTATOR_ROLE~='player' then return nil end
    local limits={}
    for armor,speed in pairs(speedCaps) do
        -- speed-caps-lift: 1000 is no limit, so nothing clamps.
        if speed>0 and speed<1000 then limits[armor]=speed/0.036 end
    end
    if not next(limits) then return nil end

    local function update(pc,world,gs)
        if stopped or not valid(pc) or pc:HasAuthority() or not pc:IsLocalPlayerController()
            or not same_object(pc:GetWorld(),world) or not valid(gs)
            or not same_object(gs:GetWorld(),world) or gs:HasMatchEnded() then return false end
        local phase=gs.r_GameplayPhaseInfo.Phase.TagName:ToString()
        if phase~='GamePhase.GameplayStartPhase' and phase~='GamePhase.OvertimePhase'
            and phase~='GamePhase.SuddenDeath' then return true end
        -- Fetch fresh references on every pass. Never retain a pawn across death or suit changes.
        local pawn,ps=pc.Pawn,pc.PlayerState
        if not valid(pawn) or not same_object(pawn.Controller,pc) or not same_object(pawn:GetWorld(),world)
            or not same_object(pawn.PlayerState,ps) or not same_object(ps:GetWorld(),world)
            or ps.r_bDead~=false then return true end
        local class=pawn:GetClass():GetFullName():match('%.BP_TopazCharacter_(%a+)_C$')
        local limit=class and limits[class:lower()]
        if not limit or pawn.bInitialized~=true or not pawn:IsAlive()
            or valid(pawn:GetAttachParentActor()) then return true end
        local movement=pawn.CharacterMovement
        if not valid(movement) or not same_object(movement:GetOwner(),pawn) then return true end
        local v=movement.Velocity
        local x,y,z=v.X,v.Y,v.Z
        local squared=x*x+y*y+z*z
        if squared>limit*limit and squared<math.huge then
            local scale=limit/math.sqrt(squared)
            movement.Velocity={X=x*scale,Y=y*scale,Z=z*scale}
        end
        return true
    end

    local running,disabled=false,false
    return function(pc,world,gs)
        if running or disabled then return end
        local function poll()
            local ok,again=pcall(function()
                scope()
                if not running then
                    signature('/Script/Engine.GameStateBase:HasMatchEnded',{{'ReturnValue','BoolProperty',0}})
                    signature('/Script/Engine.Actor:GetAttachParentActor',{{'ReturnValue','ObjectProperty',0}})
                end
                if not update(pc,world,gs) then return false end
                local handle=ExecuteInGameThreadWithDelay(25,poll)
                assert(type(handle)=='number','speed_cap_timer_unavailable')
                return true
            end)
            running=ok and again
            if not ok then
                disabled=true
                report('SPEED_CAP_PREDICTION_ERROR|'..tostring(again):sub(1,250))
            end
        end
        poll()
    end
end)()

local function configure_enemy_ping(pc,pawn,world)
    if not valid(pawn) or pawn.bInitialized~=true or not same_object(pc.Pawn,pawn)
        or not same_object(pawn.Controller,pc) or not same_object(pawn:GetWorld(),world) then return end
    local player=pawn.PlayerState
    if not valid(player) or player.r_bDead~=false then return end
    local component=pawn.PingComponent
    if not valid(component) or not same_object(component:GetOuter(),pawn)
        or component:GetClass():GetFullName()~='Class /Script/Valhalla.ValPingComponent' then return end
    -- Widen the stock enemy search only. Native selection, visibility, range and ping admission still apply.
    if component.EnemyCheckRadius==150 then component.EnemyCheckRadius=260 end
end

-- FIX(player-camera-roll) #45: rotate the rendered scene only, never the gameplay viewpoint.
-- Depends on: a verified optional Phoenix material, an empty lens blend list and the local living pawn.
local playerRoll=(function()
 local rollContent=false
 if not rollContent or SPECTATOR_ROLE~='player' then return end
 local current,disabled,keys
 local function finish(r)
  if current~=r then return end
  current=nil
  local mid=held_object(r.mid)
  if not mid then return end
  pcall(function() mid:SetScalarParameterValue(r.parameter,0) end)
  -- Never discard another effect, even if it joined our initially empty list.
  pcall(function()
   local lens=held_object(r.eye)
   if not lens then return end
   local items=lens.PostProcessSettings.WeightedBlendables.Array
   if items:GetArrayNum()==1 and same_object(items[1].Object,mid) then items:Empty() end
  end)
 end
 local function owned(r)
  local pc,pawn,ps,world=held_object(r.pc),held_object(r.pawn),held_object(r.ps),held_object(r.world)
  if not pc or not pawn or not ps or not world or not pc:IsLocalPlayerController() or pc:HasAuthority()
   or not same_object(pc:GetWorld(),world) or not same_object(pawn:GetWorld(),world)
   or not pawn:IsAlive() or valid(pawn:GetAttachParentActor()) then return end
  local third=pc:IsThirdPerson()
  if type(third)~='boolean' then return end
  local eye=pawn.FirstPersonCameraComponent
  if third then eye=pawn.ThirdPersonCameraComponent end
  if not valid(eye) or not same_object(eye:GetOwner(),pawn) or eye.PostProcessBlendWeight~=1
   or not same_object(pc:GetViewTarget(),pawn) or not same_object(pc.PlayerState,ps)
   or not same_object(pawn.PlayerState,ps) or not same_object(pawn.Controller,pc)
   or not same_object(pc.Pawn,pawn) or pawn.bInitialized~=true or ps.r_bDead~=false
   or current~=r or stopped or not joined then return end
  if not r.eye or same_object(eye,held_object(r.eye)) then return eye end
 end
 local function update(r)
  local pc=held_object(r.pc)
  if stopped or not joined or not pc or not same_object(pc.Pawn,held_object(r.pawn)) then return end
  local chord=pc.bShowMouseCursor==false and pc:IsInputKeyDown(keys.LeftControl)
    and pc:IsInputKeyDown(keys.LeftShift)
  local dir=0
  if chord then
   if pc:IsInputKeyDown(keys.Down) then return end
   dir=(pc:IsInputKeyDown(keys.Right) and 1 or 0)-(pc:IsInputKeyDown(keys.Left) and 1 or 0)
  end
  if dir==0 and not r.mid then return true end
  local eye=owned(r)
  if not eye then return end
  if not r.mid then
   if eye.PostProcessSettings.WeightedBlendables.Array:GetArrayNum()~=0 then return end
   local path='/Game/Community/PhoenixMenu/M_PhoenixRoll.M_PhoenixRoll'
   local parent=load_community_asset(path)
   assert(valid(parent) and parent:GetFullName()=='Material '..path,'roll_material_unavailable')
   local library=StaticFindObject('/Script/Engine.Default__KismetMaterialLibrary')
   local mid=library:CreateDynamicMaterialInstance(eye,parent,FName('None'),0)
   r.eye,r.mid,r.parameter=assert(keep_object(eye)),assert(keep_object(mid)),FName('PhoenixRollDegrees')
   r.clock=assert(keep_object(StaticFindObject('/Script/Engine.Default__GameplayStatics')))
   if not owned(r) then return end
   local list=eye.PostProcessSettings.WeightedBlendables
   if list.Array:GetArrayNum()~=0 then return end
   list.Array={{Weight=1.0,Object=mid}}
  end
  local now=held_object(r.clock):GetTimeSeconds(held_object(r.world))
  local dt=math.max(0,math.min(.1,now-(r.time or now)))
  r.time=now
  local mid=held_object(r.mid)
  if not mid or not owned(r) then return end
  local items=eye.PostProcessSettings.WeightedBlendables.Array
  if items:GetArrayNum()~=1 or not same_object(items[1].Object,mid) then return end
  if dir~=0 and dt>0 then
   r.degrees=(r.degrees+dir*90*dt+180)%360-180
   mid:SetScalarParameterValue(r.parameter,r.degrees)
   assert(math.abs(mid:K2_GetScalarParameterValue(r.parameter)-r.degrees)<.001,'roll_parameter_unavailable')
  end
  return true
 end
 local function poll(r)
  if current~=r then return end
  local ok,again=pcall(function()
   if not update(r) then return end
   local delay=r.mid and 16 or 75
   assert(type(ExecuteInGameThreadWithDelay(delay,function() poll(r) end))=='number')
   return true
  end)
  if not ok or not again then finish(r) end
  if not ok then disabled=true;report('PLAYER_ROLL_UNAVAILABLE|'..tostring(again):sub(1,120)) end
 end
 return function(pc,world)
  if disabled then return end
  if current then
   if pc and same_object(pc,held_object(current.pc)) and same_object(world,held_object(current.world))
    and same_object(pc.Pawn,held_object(current.pawn)) and same_object(pc.PlayerState,held_object(current.ps)) then return end
   finish(current)
  end
  if not pc then return end
  keys=keys or {}
  for _,name in ipairs({'LeftControl','LeftShift','Left','Right','Down'}) do
   keys[name]=keys[name] or {KeyName=FName(name)}
  end
  current={pc=keep_object(pc),world=keep_object(world),pawn=keep_object(pc.Pawn),ps=keep_object(pc.PlayerState),degrees=0}
  poll(current)
 end
end)()

if playerRoll then PhoenixStopPlayerRoll=function() playerRoll(nil) end end

-- Restore the ski pose on the owning player's third-person mesh (Starter r45).
local thirdPersonSki=(function()
    local animationClass='AnimBlueprintGeneratedClass /Game/Animations/ABP_CharPlayer.ABP_CharPlayer_C'
    local controlled
    local running,disabled=false,false

    local function release()
        local state=controlled
        controlled=nil
        if not state or not valid(state.animation) then return end
        if state.wroteSki then state.animation.CharProxy.bIsSkiing=false end
        if state.restoreParallel then state.animation.bUseMultiThreadedAnimationUpdate=true end
    end

    local function update(pc,world)
        if not valid(pc) or not same_object(pc:GetWorld(),world)
            or pc:HasAuthority() or not pc:IsLocalPlayerController() or not pc:IsThirdPerson() then
            release()
            return false
        end
        local pawn=pc.Pawn
        -- FIX(third-person-ski-vehicle-pawn) T3BackEndServer#1377: a ride's pawn is a plain Engine.Character with
        -- neither field: UE4SS reads its missing bInitialized as a TrivialObject, which is truthy, and calling its
        -- missing IsAlive threw (GS01 test-v2026.12.30.003, boarding in third person), switching the ski pose off for
        -- the rest of the match. Only true counts; anything else stops this poll cleanly and on foot it starts again.
        -- Depends on: client_tick() calling thirdPersonSki() only while pawnReady (not driving, bInitialized==true).
        if not valid(pawn) or not same_object(pawn.Controller,pc)
            or not same_object(pawn:GetWorld(),world) or pawn.bInitialized~=true or not pawn:IsAlive() then
            release()
            return false
        end
        local movement=pawn.CharacterMovement
        if not valid(movement) or movement:IsSkiing()~=true then
            release()
            return true
        end
        local mesh=pawn.Mesh
        local animation=valid(mesh) and mesh:GetAnimInstance() or nil
        if controlled and not same_object(controlled.animation,animation) then release() end
        if not valid(animation) or animation:GetClass():GetFullName()~=animationClass then
            release()
            return true
        end

        local proxy=animation.CharProxy
        if not controlled then
            local parallel=animation.bUseMultiThreadedAnimationUpdate
            if type(parallel)~='boolean' or proxy.bIsSkiing~=false then return true end
            controlled={animation=animation,restoreParallel=parallel}
            if parallel then
                -- Give an in-flight native animation update time to finish before writing the proxy.
                animation.bUseMultiThreadedAnimationUpdate=false
                return true
            end
        end
        if proxy.bIsSkiing==false then
            proxy.bIsSkiing=true
            controlled.wroteSki=true
        end
        return true
    end

    local function poll(pc,world)
        local ok,keepRunning=pcall(function()
            scope()
            if not update(pc,world) then return false end
            local handle=ExecuteInGameThreadWithDelay(25,function() poll(pc,world) end)
            assert(type(handle)=='number','third_person_ski_timer_unavailable')
            return true
        end)
        if ok and keepRunning then return end
        running=false
        if not ok then
            disabled=true
            pcall(release)
            report('THIRD_PERSON_SKI_ERROR|'..tostring(keepRunning):sub(1,300))
        end
    end

    return function(pc,world)
        if disabled or running or not pc:IsThirdPerson() then return end
        running=true
        poll(pc,world)
    end
end)()

-- FIX(client-tick-spread) T3FrontEndClient#1059: the once-a-second round ran every step in one frame (about 9 ms
-- in that frame). It now runs in eight stages, in the same order, each STAGE_GAP_MS after the one before (a few
-- normal frames between them): (1) join, game state and view settings, controller, asset packs, sound settings and
-- movement; (2) server label, perimeter, weather, base and interior lighting; (3) force fields, water and map sounds,
-- lightning, skins and the whole spectator branch; (4) speed cap, ski, enemy ping and notices; (5) the native
-- spectator view, music and shield preview; (6) score bar and rounds goal; (7) flag HUD and generator icons; (8)
-- shock lance to the loadout request. A later stage runs only for the newest round and while the game state,
-- controller, world and player state are still the kept objects; otherwise the rest waits for the next second.
-- Pawn-ready, driving and session-ready are read again at each stage, so a changing pawn never holds the later
-- stages back. A round that starts while stages of the one before are still waiting runs all of its stages at once,
-- so a slow game never starves them (named once, CLIENT_TICK_CATCH_UP); a stage still counted 2 s after the last was
-- queued counts as lost (named once, CLIENT_TICK_STAGES_LOST), so one dropped callback never keeps rounds whole.
-- tickFrames, set by schedule(), puts a stage on a later frame; without it (tests and any direct call) the whole
-- round runs at once, as before.
-- Depends on: keep_view_settings staying right after the game state check in stage 1, every second, also when the
-- rest of a round is skipped (post-materials-stay-on, fog-and-sky-stay-on); kept-object identity (keep, valid);
-- schedule() setting tickFrames and stopping on a stage error as on a tick error.
local tickFrames,tickRound,stagesWaiting,stageQueuedAt=nil,0,0,0
local stagesLostReported,catchUpReported=false,false
local STAGE_GAP_MS=15
local function client_tick(sys)
    local next_frame=tickFrames or function(stage) return stage() end
    tickRound=(tickRound or 0)+1 -- first, so any newer round, even one that stops early, ends a waiting one
    local round=tickRound
    if vehicleExit then vehicleExit.arrival() end
    local function suspend_match_services(keepFleet)
        if playerRoll then pcall(playerRoll) end
        if not keepFleet then assetPacks.reset() end
        observe_lift_zones(nil,nil)
        observe_launchers(nil,nil)
        observe_movement_limits(nil,nil)
        lightning_client.observe(nil,nil)
        configure_water(nil,nil)
        update_match_music(nil,nil)
        refresh_match_server_label(nil,nil)
        lateLoadMatch=nil -- pack-asset-in-memory: no match in play, so no load is a late one
    end
    local armed=postMatchEscapeActive
    postMatchEscapeActive=false -- disarm callbacks during travel and early returns
    -- FIX(client-tick-spread): only a standalone map has a game mode on this side. A client's game state (one without
    -- authority) means a network match, where the search finds nothing, so it runs only without one.
    -- Depends on: state() finding the client's own game state; only a standalone world having a game mode here.
    if not externalTravel and joined and os.time()-lastJoin>=30 then
        local clientState=state()
        local modes=(not clientState or clientState:HasAuthority()) and FindAllOf('TopGameMode_Topaz') or {}
        if #modes==1 and valid(modes[1]) and modes[1]:GetFullName():find('/Game/Maps/Active/Drydock/Arena_Drydock_P.Arena_Drydock_P:',1,true) and sys:IsStandalone(modes[1]) then
            joined=false;report('RECONNECTING_TO_FIXED_SERVER')
        end
    end
    if not joined then
        if playerRoll then pcall(playerRoll) end
        observe_lift_zones(nil,nil)
        observe_launchers(nil,nil)
        observe_movement_limits(nil,nil)
        lightning_client.observe(nil,nil)
        update_match_music(nil,nil)
        local modes=FindAllOf("TopGameMode_Topaz") or {};if #modes~=1 or not valid(modes[1]) then return end
        local gm=modes[1]
        assert(gm:GetClass():GetFullName()==MODE and gm:GetFullName():find("/Game/Maps/Active/Drydock/Arena_Drydock_P.Arena_Drydock_P:",1,true) and gm:HasAuthority() and sys:IsStandalone(gm)==true,"initial_standalone_drydock_required")
        local world=gm:GetWorld()
        local pcs=FindAllOf('ValPlayerController') or {}
        if #pcs==1 and valid(pcs[1]) and pcs[1]:IsLocalPlayerController()
            and same_object(pcs[1]:GetWorld(),world) then apply_saved_sound_settings(world,pcs[1]) end
        signature("/Script/Engine.GameplayStatics:OpenLevel",{{"WorldContextObject","ObjectProperty",0},{"LevelName","NameProperty",8},{"bAbsolute","BoolProperty",16},{"Options","StrProperty",24}})
        if SPECTATOR_ROLE=="player" and starterWeaponSkinChoice then
            starterWeaponSkin.prepare(starterWeaponSkinChoice)
        end
        local name=FName(DESTINATION);assert(name:ToString()==DESTINATION)
        joined=true;lastJoin=os.time();report("JOIN_REQUESTED")
        if vehicleExit and #pcs==1 then vehicleExit.prepare(pcs[1]) end
        loaded("/Script/Engine.Default__GameplayStatics","GameplayStatics /Script/Engine.Default__GameplayStatics"):OpenLevel(gm,name,true,SPECTATOR_ROLE=="spectator" and "SpectatorOnly=1" or "")
        return
    end
    local gs=state();if not gs or gs:HasAuthority() then return suspend_match_services() end
    keep_view_settings(sys,gs) -- fog, sky and liquid screens stay on (#1220); first, for players and spectators
    -- pack-asset-in-memory: another game state is another match (the next map's loading included): not late until its
    -- session is ready.
    if lateLoadMatch and not same_object(lateLoadMatch,gs) then lateLoadMatch=nil end
    configure_geometry(gs)
    configure_community_lighting(gs)
    if clientWorld~=gs:GetFullName() then clientWorld=gs:GetFullName();report("CLIENT_WORLD|"..clientWorld) end
    local pcs=FindAllOf("ValPlayerController") or {};if #pcs~=1 or not valid(pcs[1]) then return suspend_match_services() end
    local pc=pcs[1];if not pc:IsLocalPlayerController() or pc:HasAuthority() then return suspend_match_services() end
    local world=pc:GetWorld()
    local vehicleMap=same_object(world,gs:GetWorld()) and assetPacks.vehicles(gs)
    if vehicleMap then
        if valid(pc.PlayerState) and not same_object(pc.PlayerState:GetWorld(),world) then return suspend_match_services() end
        assetPacks.tick(gs,pc)
    end
    -- Engine.Character has no ValCharacter initialization or loadout fields.
    -- Possession can arrive before its visual, so do not depend on a bound mesh.
    local driving=vehicleMap and valid(pc.Pawn) and pc.Pawn:GetClass():GetFullName()=='Class /Script/Engine.Character'
    local pawnReady=SPECTATOR_ROLE=="player" and not driving and valid(pc.Pawn) and pc.Pawn.bInitialized==true
    local sessionReady=pawnReady or (SPECTATOR_ROLE=="spectator" and valid(pc.PlayerState))
    -- pack-asset-in-memory: from here on, a load of ours in this match is a late one.
    if sessionReady and testLogging then lateLoadMatch=gs end
    -- test-event-lines, test-hit-counts: every round in a match, alive, dead or driving, so each line keeps its time
    if testEvents then testEvents.round(gs,pc) end
    if same_object(world,gs:GetWorld()) then apply_saved_sound_settings(world,pc,sessionReady) end
    -- A short PlayerState gap disarms both seats in vehicle_client. Keep
    -- the verified peer meshes while the same local controller is present.
    if not valid(pc.PlayerState) then return suspend_match_services(vehicleMap) end
    if playerRoll then pcall(playerRoll,pawnReady and pc or nil,world) end
    if pawnReady then
        observe_lift_zones(pc,gs)
        observe_launchers(pc,gs)
        observe_movement_limits(pc,gs)
    else
        observe_lift_zones(nil,nil)
        observe_launchers(nil,nil)
        observe_movement_limits(nil,nil)
    end
    postMatchEscapeActive=armed -- as it was until the last stage decides again
    local keptState,keptController,keptWorld,keptPlayer
    local deferred=tickFrames~=nil
    if deferred then
        keptState,keptController,keptWorld,keptPlayer=keep(gs),keep(pc),keep(world),keep(pc.PlayerState)
    end
    local function same_round()
        if not deferred then return true end -- one call, nothing changed in between
        if not (round==tickRound and valid(keptState) and valid(keptController) and valid(keptWorld) and valid(keptPlayer)
            and same_object(pc:GetWorld(),world) and same_object(pc.PlayerState,keptPlayer)) then
            postMatchEscapeActive=false
            return false
        end
        driving=vehicleMap and valid(pc.Pawn) and pc.Pawn:GetClass():GetFullName()=='Class /Script/Engine.Character'
        pawnReady=SPECTATOR_ROLE=="player" and not driving and valid(pc.Pawn) and pc.Pawn.bInitialized==true
        sessionReady=pawnReady or (SPECTATOR_ROLE=="spectator" and valid(pc.PlayerState))
        return true
    end
    -- Stage 2 (client-tick-spread).
    return next_frame(function() if not same_round() then return end
    reconcile_score_bar('server_label',function()
        if same_object(world,gs:GetWorld()) then refresh_match_server_label(pc,world)
        else refresh_match_server_label(nil,nil) end
    end)
    if sessionReady and same_object(world,gs:GetWorld()) then configurePerimeter(world) end
    configure_weather(gs,pc)
    configure_base_lighting(gs)
    configure_draft_interior_lighting(gs)
    -- Stage 3 (client-tick-spread).
    return next_frame(function() if not same_round() then return end
    -- force-field-one-search: without a ready pawn (a spectator, the respawn screen, a driver) observe_markers doesn't
    -- run, so the colours run here with their own search.
    if not pawnReady then configure_force_field_colors(gs) end
    configure_water(gs,pc)
    local lightningMap=same_object(world,gs:GetWorld()) and lightning_client.observe(pc,gs)
    if starterWeaponSkin and same_object(world,gs:GetWorld()) then
        local owner=SPECTATOR_ROLE=="player" and pc.Pawn or nil
        starterWeaponSkin.observe_remote(world,owner,starterWeaponSkinChoice)
    end
    if studioPaint and sessionReady and same_object(world,gs:GetWorld()) then
        local ok = pcall(studioPaint,pc,world,SPECTATOR_ROLE=="player")
        if not ok then studioPaint=nil; report('STUDIO_PAINT_UNAVAILABLE') end
    end
    local ps=pc.PlayerState
    if SPECTATOR_ROLE=="spectator" then
        local inventoryMap=same_object(world,gs:GetWorld()) and assetPacks.inventoryMap(gs)
        if inventoryMap and not vehicleMap then assetPacks.tick(gs,pc) end
        if vehicleMap or lightningMap or inventoryMap then reconcile_score_bar('notices',function() refresh_match_notices(pc,ps,true) end) end
        if not spectatorRuntime then spectatorRuntime=assert(loadfile(@@SPECTATOR_RUNTIME@@))()({valid=valid,scope=scope,signature=signature,report=report,lease_id=SPECTATOR_LEASE,watch_id=SPECTATOR_WATCH,material_factory=assert(loadfile(@@SPECTATOR_MATERIAL_RUNTIME@@))()})end
        spectatorRuntime.tick(pc,ps,gs);return
    end
    -- Stage 4 (client-tick-spread).
    return next_frame(function() if not same_round() then return end
    assert(SPECTATOR_ROLE=="player","unknown_client_role")
    if same_object(world,gs:GetWorld()) then
        if predictSpeedCap then predictSpeedCap(pc,world,gs) end
        if pawnReady then
            thirdPersonSki(pc,world)
            configure_enemy_ping(pc,pc.Pawn,world)
        end
        if starterChampionSkinChoices then championWeaponSkin.watch(pc,starterChampionSkinChoices) end
        if starterWeaponSkinChoice then starterWeaponSkin.watch(pc,starterWeaponSkinChoice) end
    end
    reconcile_score_bar('notices',function()
        if same_object(world,gs:GetWorld()) then refresh_match_notices(pc,ps) end
    end)
    -- Stage 5 (client-tick-spread).
    return next_frame(function() if not same_round() then return end
    if nativeSpectatorPresentation~=false and (nativeSpectatorPresentation or ps.r_bDead==true) then
        local ok,why=pcall(function()
            if not nativeSpectatorPresentation then
                nativeSpectatorPresentation=assert(loadfile(@@SPECTATOR_RUNTIME@@))()({
                    valid=valid,scope=scope,signature=signature,report=report,passive=true,
                    material_factory=assert(loadfile(@@SPECTATOR_MATERIAL_RUNTIME@@))()
                })
            end
            nativeSpectatorPresentation.observe_native(pc,ps,gs)
        end)
        if not ok then
            nativeSpectatorPresentation=false
            report('NATIVE_SPECTATOR_PRESENTATION_ERROR|'..tostring(why))
        end
    end
    update_match_music(pc,gs)
    configure_shield_wall_preview()
    -- Stage 6 (client-tick-spread).
    return next_frame(function() if not same_round() then return end
    reconcile_score_bar('refresh',function() refresh_ctf_score_bar(pc,ps,gs) end)
    reconcile_score_bar('rounds_goal',function() refresh_rounds_goal(pc,gs) end)
    -- Stage 7 (client-tick-spread).
    return next_frame(function() if not same_round() then return end
    local team=ps.r_TeamId
    local world=pc:GetWorld()
    if (team==1 or team==2) and same_object(world,gs:GetWorld()) then
        local now=gs:GetServerWorldTimeSeconds()
        local flags,markers
        reconcile_score_bar('flags',function() flags,markers=ctfFlagHud.prepare(pc,world) end)
        if markers then
            reconcile_score_bar('minimap_flags',function() ctfFlagHud.minimap(pc,world,markers,now,flags~=nil) end)
        end
        reconcile_score_bar('players',function() ctfFlagHud.players(pc,world,gs,team) end)
        for _,widget in ipairs(scoreBars) do
            if valid(widget) then
                reconcile_score_bar('generator_rebind',function() refresh_generator_icons(widget,gs,world,team) end)
                if flags then reconcile_score_bar('score_flags',function() ctfFlagHud.score(widget,flags,team,now) end) end
            end
        end
    else
        generatorIconRepairs={}
    end
    -- Stage 8 (client-tick-spread).
    return next_frame(function() if not same_round() then return end
    postMatchEscapeActive=false
    if not shockLanceVisualFailed then
        local ok,why=pcall(configure_shock_lance)
        if not ok then shockLanceVisualFailed=true;report('SHOCK_LANCE_CAMERA_EFFECTS_ERROR|'..tostring(why):sub(1,300)) end
    end
    local r=player_record(pc,ps,gs:GetWorld())
    if not driving then
        ensure_flag_release_handoff(gs,pc)
        if r then inheritanceSetting(pc,r) end
    end
    ensure_projectile_launch_visual(gs,pc)
    if same_object(world,gs:GetWorld()) then bind_post_match_escape(gs,pc) end
    if postMatchEscapeActive and observe_post_match_result then observe_post_match_result() end
    local plc=pc.PlayerLoadoutComponent;if not r or not valid(plc) then return end
    if starterWeaponLoadout and not r.starterWeaponAttempted and (team==1 or team==2) then
        local ok,applied=pcall(function()
            if not plc:IsComponentReady() then return false end
            local options=plc.r_PlayerLoadouts
            local count=options:GetArrayNum()
            if count==0 then return false end
            r.starterWeaponAttempted=true
            return count<=64 and starterWeaponLoadout(plc,options)
        end)
        if ok and applied then
            r.selectionAttempted=true
        elseif not ok then
            r.starterWeaponAttempted=true
            report('STARTER_WEAPON_ERROR|'..tostring(applied):sub(1,240))
        end
    end
    if pawnReady then
        observe_markers(pc,ps,gs)
        releaseRadarRuntime.tick(pc,gs)
        if not r.ready then r.ready=true;report("REMOTE_PAWN_READY|role=client") end
    end
    refresh_radar_border(pc,world)
    if pawnReady then return end
    if r.selectionAttempted or valid(pc.Pawn) or (ps.r_TeamId~=1 and ps.r_TeamId~=2) or not plc:IsComponentReady() then return end
    local choices=plc.r_PlayerLoadouts;if choices:GetArrayNum()==0 then return end;assert(choices:GetArrayNum()<=64)
    local chosen=nil
    choices:ForEach(function(i,element)
        assert(i<64);local item=element:get();assert(item:GetFullName()=="ScriptStruct /Script/Valhalla.PlayerLoadout")
        local id=item.LoadoutId;assert(type(id)=="number" and id%1==0 and id>0);if chosen==nil then chosen=id end
    end)
    assert(chosen~=nil)
    signature("/Script/Valhalla.PlayerLoadoutComponent:RequestLoadout",{{"LoadoutId","IntProperty",0}})
    r.selectionAttempted=true;plc:RequestLoadout(chosen);report("LOADOUT_REQUESTED|"..chosen)
    end) end) end) end) end) end) end) -- stages 8 to 2
end
local schedule
schedule=function()
    if stopped then return end
    assert(nextHandle==nil)
    local owned
    local function fail(why)
        if vehicleExit then vehicleExit.stop() end
        stopped=true;update_match_music(nil,nil);report("RUNTIME_ERROR|"..tostring(why))
    end
    -- client-tick-spread: a later stage runs STAGE_GAP_MS later with the round's searches shared, and stops the
    -- runtime on an error as the round itself does. Without the delay call the stage runs at once. While stages of
    -- an earlier round still wait, a new round runs all of its stages at once.
    local function next_stage(stage)
        local queued=pcall(ExecuteInGameThreadWithDelay,STAGE_GAP_MS,function()
            stagesWaiting=math.max(0,stagesWaiting-1) -- a late stage after a reset leaves the count exact
            if stopped then return end
            local ok,why=pcall(function() scope();shared_searches(stage) end)
            if not ok then fail(why) end
        end)
        if not queued then return stage() end
        stagesWaiting,stageQueuedAt=stagesWaiting+1,os.time()
    end
    local function callback()
        if stopped then return end
        local ok,why=pcall(function()
            assert(owned~=nil and owned==nextHandle);nextHandle=nil
            -- A stage still counted 2 s after the last was queued never fired (dropped at a travel, say): count it
            -- gone, named once, so rounds do not run at once for good.
            if stagesWaiting>0 and os.time()-stageQueuedAt>2 then
                if not stagesLostReported then stagesLostReported=true;report('CLIENT_TICK_STAGES_LOST|count='..stagesWaiting) end
                stagesWaiting=0
            end
            if stagesWaiting>0 and not catchUpReported then catchUpReported=true;report('CLIENT_TICK_CATCH_UP') end
            tickFrames=stagesWaiting==0 and next_stage or nil
            shared_searches(function() client_tick(scope()) end,true)
            schedule()
        end)
        if not ok then fail(why) end
    end
    local ok,handle=pcall(ExecuteInGameThreadWithDelay,1000,callback)
    if not ok or type(handle)~="number" or handle%1~=0 then
        if vehicleExit then vehicleExit.stop() end
        stopped=true;report("RUNTIME_ERROR|timer_registration_unknown_no_retry");return
    end
    owned=handle;nextHandle=handle
end
report("RUNTIME_LOADED|client");schedule()
