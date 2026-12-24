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
