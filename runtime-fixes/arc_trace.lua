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
