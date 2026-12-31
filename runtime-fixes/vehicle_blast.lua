-- FIX(vehicle-wreck-blast) #968: Longwater dry carrier strike at half linear scale, in centimetres.
-- Depends on: one fleet ID per hull, local observer or replica positions and full-kit texture sheets.
-- SillEffects.inl Detonate/Blast and SillPressure.inl Render. The 5.3
-- translucent pass uses the original collar instead of screen refraction.
-- Each wreck owns one local mesh. No actor, emitter, timer or collision.
return function(env)
 local valid,world=env.valid,env.world
 local meshClass='/Script/ProceduralMeshComponent.ProceduralMeshComponent'
 local material='/Engine/EngineMaterials/Widget3DPassThrough_Translucent.Widget3DPassThrough_Translucent'
 local size,reach,duration,life=1990*2.86*.5,4900,1.18,6.264
 local live,played,images,owners={},{},{},{}
 local last,warned=0,false
 for _,row in ipairs(env.actors) do
  if row.role=='vehicle_pad' and env.pads[row.id] then owners[tonumber(row.team)]=env.pads[row.id] end
 end
 local function same(a,b)return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function localPad(a)return valid(a) and a.bReplicates==false and same(a:GetWorld(),world) end
 local function owns(t)
  local c=t.mesh
  return valid(c) and c:GetFullName()==t.name and localPad(t.owner)
      and same(c:GetOwner(),t.owner) and c.bReplicates==false
 end
 local function retire(i)
  local t=table.remove(live,i)
  if owns(t) then
   pcall(function() t.mesh:SetVisibility(false,false) end)
   t.mesh:K2_DestroyComponent(t.owner)
  end
 end
 local function clear()
  for i=#live,1,-1 do pcall(retire,i) end
  images={}
 end
 local function texture(key)
  local entry=images[key]
  if entry and valid(entry.tex) and entry.tex:GetFullName()==entry.name then return entry.tex end
  local lib=StaticFindObject('/Script/Engine.Default__KismetRenderingLibrary')
  assert(valid(lib),'image_import')
  env.signature('/Script/Engine.KismetRenderingLibrary:ImportFileAsTexture2D',
   {{'WorldContextObject','ObjectProperty',0},{'Filename','StrProperty',8},{'ReturnValue','ObjectProperty',24}})
  local tex=lib:ImportFileAsTexture2D(env.pc,env.directory..'vehicle_'..key..'.png')
  assert(valid(tex) and tex:GetFullName():match('^Texture2D '),'atlas_'..key)
  images[key]={tex=tex,name=tex:GetFullName()}
  return tex
 end

 -- V1 has no coordinates. Use the existing replica sampler or the
 -- final observer pose. Never query the fleet again during teardown.
 local function locate(now,pose,sample)
  if sample then return sample.owner,sample.pos end
  if pose and now>=pose.seen and now-pose.seen<=1.5 then
   return owners[tonumber(pose.team)],{X=pose.at[1],Y=pose.at[2],Z=pose.at[3]}
  end
 end
 local function begin(id,now,pose,sample)
  -- The normal dispatch remembers 64 wrecks. Fleet IDs are unique in
  -- this world, so keep one bit per shown ID even after that window.
  local word,bit=id//32,1<<(id%32)
  if ((played[word] or 0)&bit)~=0 then return false end
  local owner,p=locate(now,pose,sample)
  if not p or not localPad(owner) then return end
  if not (math.abs(p.X)<=2000000 and math.abs(p.Y)<=2000000 and math.abs(p.Z)<=2000000) then return end
  played[word]=(played[word] or 0)|bit
  if #live>=8 then retire(1) end
  local pos={X=p.X,Y=p.Y,Z=p.Z}
  live[#live+1]={owner=owner,pos=pos,start=now,frame=now,seed=id*2.4}
  local role=sample and sample.role or pose and pose.role
  if role then return {owner=owner,pos=pos,role=role} end
 end

 local function unit(x)return math.min(1,math.max(0,x)) end
 local function ease(x)return 1-(1-unit(x))^2 end
 local function rgba(r,g,b,a)return {R=r,G=g,B=b,A=a} end
 -- Four vertices per card, with UVs inset two pixels from each cell.
 -- Reuse the buffers and index order for the whole life of the section.
 local function layer(n,atlas)
  local l={v={},uv={},tri={},atlas=atlas}
  for i=0,n-1 do
   for j=1,4 do l.v[i*4+j]={};l.uv[i*4+j]={} end
   for _,k in ipairs({0,1,2,0,2,3}) do l.tri[#l.tri+1]=4*i+k end
  end
  return l
 end
 local function vertex(l,i,x,y,z,u,v)
  local p,uv=l.v[i],l.uv[i]
  p.X,p.Y,p.Z=x,y,z
  uv.X,uv.Y=u,v
 end
 local function card(l,i,cell,eye,x,y,z,w,h,roll,half)
  local n,pad=2,2/512
  if l.atlas=='blast' then n,pad=8,2/1024 end
  local u,v=(cell%n)/n+pad,math.floor(cell/n)/n+pad
  local du=1/n-2*pad
  local dv=half and du*.5 or du
  local c,s=math.cos(roll),math.sin(roll)
  local rx,ry,ux,uy,uz=eye.rx,eye.ry,eye.ux,eye.uy,eye.uz
  local ax,ay,az=(rx*c+ux*s)*w*.5,(ry*c+uy*s)*w*.5,uz*s*w*.5
  local bx,by,bz=(ux*c-rx*s)*h*.5,(uy*c-ry*s)*h*.5,uz*c*h*.5
  if half then x,y,z=x+bx,y+by,z+bz end
  local k=4*i
  vertex(l,k+1,x-ax+bx,y-ay+by,z-az+bz,u,v)
  vertex(l,k+2,x-ax-bx,y-ay-by,z-az-bz,u,v+dv)
  vertex(l,k+3,x+ax-bx,y+ay-by,z+az-bz,u+du,v+dv)
  vertex(l,k+4,x+ax+bx,y+ay+by,z+az+bz,u+du,v)
 end
 -- Use a raised circular skirt in world space so the wave still reads
 -- from low angles. The bright edge of Impact cell 6 lies at 94/256.
 local slices=24
 local function wave(t,age,eye)
  local f=age/duration
  local r=reach*ease(f)
  local a=unit((1-f)*1.64)*unit(f*22)
  local skirt,arc=t.layers[2],t.layers[3]
  for i=0,slices-1 do
   local k=4*i
   for j=0,1 do
    local angle=-(i+j)*2*math.pi/slices
    local x,y=math.cos(angle),math.sin(angle)
    local h=11+r*(.092+.016*math.cos(7*angle-12*f))
    local u,v=.75,.25
    local q=94/512
    vertex(skirt,k+1+j,x*r*1.3,y*r*1.3,11,u+x*q*1.3,v-y*q*1.3)
    vertex(skirt,k+4-j,x*r*.4,y*r*.4,h,u+x*q*.4,v-y*q*.4)
   end
  end
  for i=0,11 do
   local angle=t.seed+i*math.pi/6
   local d=r*(.88+.065*math.cos(i*7))
   local w=r*(.25+.06*math.sin(i*3))
   card(skirt,slices+i,0,eye,math.cos(angle)*d,math.sin(angle)*d,r*.033,w,w*.39,math.sin(i)*.19)
  end
  skirt.color=rgba(1,.8,.56,a*.88)
  -- The projected upper rim disappears before crossing the viewer.
  local rad=r*126/94
  card(arc,0,1,eye,0,0,0,rad*2,rad,0,true)
  arc.color=rgba(1,.8,.56,.32*a*unit((eye.distance-r)/math.max(1,eye.distance*.33)))
 end

 local function draw(t,age,eye)
  local smoke,fire,glow=t.layers[1],t.layers[4],t.layers[5]
  if age<duration then wave(t,age,eye) end
  if age<.403 then
   local g=unit(age/.287)
   local d=size*(.46+.54*ease(g))
   card(glow,0,2,eye,0,0,size*.14,d*2.2*(1-g*g),d*.34*(1-g*g),0)
   card(glow,1,3,eye,0,0,size*.19,size*.56,size*.51,t.seed)
   glow.color=rgba(4,2.1,.78,(1-age/.403)^2)
  end
  if age<life then
   -- Staggered vents rise through the same ignition, then turn to soot.
   for i=0,6 do
    local core=i==0
    local delay=core and 0 or .16+.096*(i-1)
    local f=unit((age-delay)/(core and life or 3.1+.38*i))
    local frame=math.floor(63*f^.64+.5)
    local a=t.seed+i*2.391
    local d=core and 0 or size*(.15+.19*ease(f))
    local w=core and size or size*(.39+.12*math.sin(5*i))
    if age<delay then w=0 end
    local h=core and .187+.36*ease(f) or .1+(.38+.059*i)*ease(f)
    card(fire,i,frame,eye,d*math.cos(a)+age*f*51,d*math.sin(a),h*size,
         w*(.78+.31*ease(2*f)),w*(.83+.25*ease(2*f)),.38*math.sin(a))
   end
   local hot=unit(1.5-63*(age/life)^.64/24)
   fire.color=rgba(.92+1.75*hot,.92+.55*hot,.92-.28*hot,1)
  end
  for i=0,5 do
   local delay=.403+.31*i
   local f=unit((age-delay)/(6.1+.44*i))
   local a=t.seed+2.391*i
   local d=size*(.135+.21*ease(f))
   local w=size*(.51+.16*math.sin(3.4*i))*(.25+.97*ease(f))*unit((age-delay)*3)
   card(smoke,i,0,eye,d*math.cos(a)+age*f*110,d*math.sin(a),
        size*(.187+(.52+.12*i)*ease(f)),w,w*1.18,a+f*.61)
  end
  smoke.color=rgba(.72,.68,.66,.74*unit((10.26-age)*.28))
 end
 local function camera(p,e)
  local x,y,z=p.X-e.X,p.Y-e.Y,p.Z-e.Z
  local flat=math.sqrt(x*x+y*y)
  local distance=math.sqrt(flat*flat+z*z)
  if flat<.001 then x,y=1,0 else x,y=x/flat,y/flat end
  local pitch=math.atan(z,flat)
  local s=math.sin(pitch)
  return {rx=-y,ry=x,ux=-x*s,uy=-y*s,uz=math.cos(pitch),distance=distance}
 end
 local function create(t)
  local cls=StaticFindObject(meshClass)
  assert(valid(cls) and cls:GetFullName()=='Class '..meshClass,'blast_class')
  local parent=StaticFindObject(material)
  if not valid(parent) and env.load then parent=env.load(material) end
  assert(valid(parent) and parent:GetFullName()=='MaterialInstanceConstant '..material,'blast_material')
  local transform={Translation=t.pos,Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}}
  local c=t.owner:AddComponentByClass(cls,true,transform,false)
  assert(valid(c),'blast_component')
  t.mesh,t.name=c,c:GetFullName()
  assert(owns(t),'blast_owner')
  c:SetVisibility(false,false)
  c:SetCollisionEnabled(0)
  assert(c:GetCollisionEnabled()==0,'blast_collision')
  c:SetCastShadow(false)
  c:SetReceivesDecals(false)
  c:SetMobility(2)
  c:SetAbsolute(true,true,true)
  c:K2_SetWorldTransform(transform,false,{},true)
  for i,l in ipairs(t.layers) do
   local slot=i-1
   c:CreateMeshSection_LinearColor(slot,l.v,l.tri,{},l.uv,{},{},{},{},{},false,false)
   local section=c.ProcMeshSections[i]
   assert(section and section.bEnableCollision==false and section.ProcVertexBuffer:GetArrayNum()==#l.v
       and section.ProcIndexBuffer:GetArrayNum()==#l.tri,'blast_section')
   local uv=section.ProcVertexBuffer[1].UV0
   assert(math.abs(uv.X-l.uv[1].X)<.0001 and math.abs(uv.Y-l.uv[1].Y)<.0001,'blast_uv')
   local mid=c:CreateDynamicMaterialInstance(slot,parent,FName('None'))
   assert(valid(mid) and same(c:GetMaterial(slot),mid),'blast_instance')
   local tex=texture(l.atlas)
   mid:SetTextureParameterValue(FName('SlateUI'),tex)
   assert(same(tex,mid:K2_GetTextureParameterValue(FName('SlateUI'))),'blast_texture')
   mid:SetScalarParameterValue(FName('OpacityFromTexture'),1)
   mid:SetVectorParameterValue(FName('BackColor'),rgba(0,0,0,0))
   l.mid,l.name=mid,mid:GetFullName()
  end
 end
 local function render(t,age,location)
  local fresh=not t.mesh
  local eye=camera(t.pos,location)
  if fresh then
   -- Submit the far side of the pressure front behind the bright core.
   t.layers={layer(6,'plume'),layer(slices+12,'plume'),layer(1,'plume'),layer(7,'blast'),layer(2,'plume')}
   t.layers[1].untilAge,t.layers[4].untilAge=10.26,life
   t.layers[2].untilAge,t.layers[3].untilAge,t.layers[5].untilAge=duration,duration,.403
   t.start=t.start+age -- First draw still shows ignition after a slow frame.
   age=0
  else
   assert(owns(t) and t.mesh:GetCollisionEnabled()==0,'blast_changed')
  end
  draw(t,age,eye)
  if fresh then create(t) end
  -- Retain visibility for an ejected rider without filling their screen.
  local fade=.19+.81*unit(eye.distance/(size*.68))
  for i,l in ipairs(t.layers) do
   if age<l.untilAge then
    local mid=l.mid
    assert(valid(mid) and mid:GetFullName()==l.name and same(mid,t.mesh:GetMaterial(i-1)),'blast_slot')
    l.color.A=l.color.A*fade
    mid:SetVectorParameterValue(FName('TintColorAndOpacity'),l.color)
    if not fresh then t.mesh:UpdateMeshSection_LinearColor(i-1,l.v,{},l.uv,{},{},{},{},{},false) end
   elseif not l.done then
    t.mesh:SetMeshSectionVisible(i-1,false)
    l.done=true
   end
  end
  if fresh then t.mesh:SetVisibility(true,false) end
 end
 local function tick(now)
  if now<last then clear() end
  last=now
  if #live==0 then return end
  if not env.matchLive() then clear();return end
  local location
  for i=#live,1,-1 do
   local t=live[i]
   local age=now-t.start
   if age>=10.26 or age<0 or not localPad(t.owner) then
    retire(i)
   elseif now>=t.frame then
    if not location then
     local manager=env.pc.PlayerCameraManager
     if not valid(manager) then clear();return end
     local p=manager:GetCameraLocation()
     location={X=p.X,Y=p.Y,Z=p.Z}
    end
    t.frame=now+(age<duration and 1/36 or age<life and 1/24 or 1/15)
    local ok,why=pcall(render,t,age,location)
    if not ok then
     retire(i)
     if not warned then warned=true;env.report('VEHICLE_BLAST_SKIPPED|'..tostring(why):sub(1,96)) end
    end
   end
  end
 end
 return {begin=begin,tick=tick,close=clear}
end
