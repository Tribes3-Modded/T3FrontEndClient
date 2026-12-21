-- TA-VEH hover (#879 backend, #258 Starter). Only for opted-in paired matches.
-- Clearances and speeds use physical units. Scale only the model-relative support points.
-- Support probes are paired at the front, middle and rear of each visual hull.
-- Their points are the measured lower envelope in pilot-forward coordinates.
local profiles={
 assault_tank={clearance=130,speed=2415,boost=3450,turn=58,accel=1955,
               rails={{-363,345,2},{-21,303,1},{349,150,18}}},
 grav_cycle={clearance=95,speed=3910,boost=5865,turn=106,accel=3795,
             rails={{-109,18,23},{15,24,25},{96,6,7}}}
}
local function clamp(v,n) return math.max(-n,math.min(n,v)) end

local function support(p,floor,pawn,x,y,z,yaw)
 local a=math.rad(yaw)
 local c,s=math.cos(a),math.sin(a)
 local hits,heights,slopes={}, {}, {}
 for i,r in ipairs(p.rails) do
  local f,b=r[1],r[2]
  local sum,count,prev=0,0,nil
  for _,side in ipairs({-b,b}) do
   local h=floor(pawn,x+c*f-s*side,y+s*f+c*side,z+160,z-900)
   if h then
    sum,count=sum+h,count+1
    hits[#hits+1]={f,side,h-r[3]}
    if prev then slopes[#slopes+1]=(h-prev)/(2*b) end
    prev=h
   end
  end
  if count>0 then heights[#heights+1]={f,sum/count} end
 end
 if #heights==0 then return end
 local first,last=heights[1],heights[#heights]
 local uphill=first~=last and clamp((last[2]-first[2])/(last[1]-first[1]),.60) or 0
 local right=0
 if #slopes>0 then for _,v in ipairs(slopes) do right=right+v/#slopes end end
 right=clamp(right,.55)
 local top=-math.huge
 for _,hit in ipairs(hits) do top=math.max(top,hit[3]-uphill*hit[1]-right*hit[2]) end
 return {z=top+p.clearance,slope=uphill,cross=right,hits=#hits}
end

return function(role,floor,cmPerUnit)
 local profile=assert(profiles[role],'unknown hover role')
 local scale=cmPerUnit==nil and 1 or cmPerUnit/1.92
 assert(scale>0 and scale<math.huge,'invalid hover scale')
 local p=setmetatable({rails={}},{__index=profile})
 for i,r in ipairs(profile.rails) do
  p.rails[i]={r[1]*scale,r[2]*scale,r[3]*scale}
 end
 local pitch,roll,nextScan,ground=0,0,-1,nil
 local function update(pawn,at,v,heading,command,time,dt)
  if time>=nextScan then
   ground=support(p,floor,pawn,at.X,at.Y,at.Z,heading)
   nextScan=time+1/40
  end
  local a=math.rad(heading)
  local c,s=math.cos(a),math.sin(a)
  local forward,side=v.X*c+v.Y*s,v.Y*c-v.X*s
  local target=(command.boost and p.boost or p.speed)*command.thrust
  local fx=clamp((target-forward)*(command.thrust==0 and 2.6 or 2),p.accel)
  local fy=clamp(-side*3,p.accel)
  local up,tilt,bank=-980,0,0
  local gap=ground and at.Z-ground.z+p.clearance or nil
  if gap and gap<p.clearance+240 then
   tilt=math.deg(math.atan(ground.slope))
   bank=-math.deg(math.atan(ground.cross))
   local vz=clamp(ground.slope*forward+ground.cross*side,2400)
   up=clamp((ground.z-at.Z)*(role=="grav_cycle" and 145 or 90)+(vz-v.Z)*16,5600)
  end
  local alpha=1-math.exp(-math.max(0,math.min(dt,.1))*10)
  pitch=pitch+(tilt-pitch)*alpha
  roll=roll+(bank-roll)*alpha
  -- Mesh +Y faces forward. Positive roll in mesh space raises the nose when negated.
  return {X=fx*c-fy*s,Y=fx*s+fy*c,Z=up},
         {Pitch=roll,Yaw=-90,Roll=-pitch},gap,ground and ground.hits or 0
 end
 return {update=update,turn=p.turn,maxSpeed=p.boost+1800,clearance=p.clearance}
end
