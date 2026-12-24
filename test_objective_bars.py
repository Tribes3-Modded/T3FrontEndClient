"""TA's objective health bars (#692): the real runtime-fixes/objective_bars.lua and its wiring in lua/client.lua.

TA values are Parting Gifts TribesGame.u defaults (TrGameObjective, TrPowerGenerator, TrDeployable_BaseTurret,
TrDeployable_RadarSensor, TrHUD); DeadManWalking: two bars, shield on top, health under it, only while aiming.
"""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

ROOT = Path(__file__).resolve().parent
MODULE = ROOT / 'runtime-fixes/objective_bars.lua'

NATIVE = r"""
log={}
function report(line) log[#log+1]=line end
function valid(o) return o~=nil and not o.invalid end
local function object(id) return {GetAddress=function() return id end} end
world=object(1)
function FText(s) return s end
-- Widgets: each records its visibility, colour, text, and its slot's position and size.
local function widget(kind)
 local w=object(math.random(1000,999999))
 w.kind,w.visibility,w.Font={},nil,{Size=0}
 w.kind=kind
 function w:SetVisibility(v) self.visibility=v end
 function w:SetColorAndOpacity(c) self.colour=c end
 function w:SetText(t) self.text=t;self.texts=(self.texts or 0)+1 end
 function w:SetJustification() end
 function w:SetFont(f) self.Font=f end
 function w:SetShadowColorAndOpacity() end
 function w:SetShadowOffset() end
 function w:GetParent() return self.parent end
 function w:RemoveFromParent() self.parent=nil;self.removed=true end
 return w
end
canvas=object(2)
canvas.children={}
function canvas:IsA(cls) return cls.name=='CanvasPanel' end
function canvas:AddChildToCanvas(w)
 w.parent=canvas
 canvas.children[#canvas.children+1]=w
 local slot=object(math.random(1000,999999))
 w.slot=slot
 function slot:SetAnchors() end
 function slot:SetZOrder() end
 function slot:SetAutoSize() end
 function slot:SetAlignment() end
 function slot:SetPosition(p) self.position=p end
 function slot:SetSize(s) self.size=s end
 return slot
end
local flags=object(3)
function flags:GetParent() return canvas end
overlay=object(4)
overlay.Flags=flags
function overlay:GetFullName() return 'UI_Game_Overlays_C /Engine/Transient.GameEngine.UI_Game_Overlays_C_1' end
function overlay:GetWorld() return world end
function overlay:GetOwningPlayer() return pc end
function FindAllOf(name) assert(name=='UI_Game_Overlays_C');return {overlay} end
function StaticConstructObject(cls,outer) return widget(cls.name) end
-- The aim: the camera at the origin looking along +X; a component answers a hit when it lies on that line.
blocked=false
local sys={LineTraceSingleForObjects=function(self,ctx,from,to,objects,complex,ignore,draw,out,selfIgnore,a,b,t)
 assert(ctx==pc and #objects==2 and ignore[1]==pc.Pawn and ignore[2]~=nil)
 return blocked
end}
local layout={GetViewportScale=function() return 2 end}
function StaticFindObject(path)
 if path=='/Script/UMG.CanvasPanel' then return {name='CanvasPanel'} end
 if path=='/Script/UMG.Image' then return {name='Image'} end
 if path=='/Script/UMG.TextBlock' then return {name='TextBlock'} end
 if path=='/Script/Engine.Default__KismetSystemLibrary' then return sys end
 if path=='/Script/UMG.Default__WidgetLayoutLibrary' then return layout end
end
function component(x,y,z)
 local c=object(math.random(1000,999999))
 c.at={X=x,Y=y,Z=z}
 function c:K2_LineTraceComponent(...)
  -- UE4SS refuses any other count (FIX(trace-component-arity)).
  if select('#',...)~=9 then error('UFunction expected 9 parameters, received '..select('#',...)) end
  local from,to,complex,show,persist,out=...
  if math.abs(self.at.Y)<1 and math.abs(self.at.Z)<1 and self.at.X>0 and self.at.X<=to.X then
   out.HitLocation={X=self.at.X,Y=0,Z=0}
   return true
  end
  return false
 end
 function c:K2_GetComponentLocation() return self.at end
 return c
end
function objective(team,health,max,shield,shieldMax)
 local a=object(math.random(1000,999999))
 a.health,a.max,a.shield,a.shieldMax=health,max,shield,shieldMax
 function a:GetTeamId() return team end
 function a:GetHealth() return self.health end
 function a:GetHealthMax() return self.max end
 if shield then
  function a:GetShields() return self.shield end
  function a:GetShieldsMax() return self.shieldMax end
 end
 return a
end
pc=object(5)
pc.Pawn=object(6)
pc.PlayerState={r_TeamId=1}
pc.PlayerCameraManager={GetCameraLocation=function() return {X=0,Y=0,Z=0} end,
                        GetCameraRotation=function() return {Pitch=0,Yaw=0,Roll=0} end}
function pc:GetWorld() return world end
function pc:ProjectWorldLocationToScreen(point,out,relative)
 out.ScreenLocation={X=1000,Y=600}
 return true
end
function frame(x) return {position={x,0,0},rotation={X=0,Y=0,Z=0,W=1},scale=1} end
function shown()
 local result={}
 for _,w in ipairs(canvas.children) do
  if w.parent==canvas and w.visibility==3 then result[#result+1]=w end
 end
 return result
end
"""


def runtime():
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.execute(NATIVE)
    lua.execute('bars=assert(loadfile(...))()({valid=valid,report=report})', str(MODULE))
    return lua


class LayoutTest(unittest.TestCase):
    """FIX(objective-health-bars) guard: TA's sizes, placements, names and colours."""

    def setUp(self):
        self.lua = runtime()

    def parts(self, *args):
        return self.lua.eval('function(...) return bars.layout(...) end')(*args)

    def test_turret_and_radar_draw_shield_on_top_of_health(self):
        for role, name in (('base_turret', 'Base Turret'), ('sensor', 'Radar Sensor')):
            parts = self.parts(role, True, 3000, 4000, 250, 1000)
            health, shield = parts.health, parts.shield
            self.assertEqual(parts.name.text, name)
            self.assertEqual(parts.name.y, -40)
            self.assertEqual((health.x, health.y, health.width, health.height), (-37.5, 30, 75, 10))
            self.assertEqual(health.fill, 75 * 0.75)
            self.assertEqual(shield.y + shield.height, health.y)  # shield directly above health
            self.assertEqual((shield.width, shield.height, shield.fill), (75, 6, 75 * 0.25))

    def test_the_generator_bar_is_150_wide_and_has_no_shield(self):
        parts = self.parts('generator', False, 6000, 12000, 1, 1)
        self.assertEqual(parts.name.text, 'Generator')
        self.assertEqual((parts.health.x, parts.health.width, parts.health.fill), (-75, 150, 75))
        self.assertIsNone(parts.shield)

    def test_ta_friend_enemy_and_shield_colours(self):
        friend, enemy = self.parts('base_turret', True, 1, 1, 1, 1), self.parts('base_turret', False, 1, 1, 1, 1)
        rgb = lambda c: (round(c.R * 255), round(c.G * 255), round(c.B * 255))  # noqa: E731
        self.assertEqual(rgb(friend.health.colour), (119, 186, 255))  # TrHUD.ColorFriend
        self.assertEqual(rgb(enemy.health.colour), (248, 83, 83))  # TrHUD.ColorEnemy
        self.assertEqual(rgb(enemy.name.colour), (248, 83, 83))
        self.assertEqual(rgb(enemy.shield.colour), (83, 83, 255))  # TrHUD.m_OverheadNumberColorShieldMax

    def test_fill_is_clamped_and_unknown_roles_draw_nothing(self):
        self.assertEqual(self.parts('sensor', True, 5000, 4000, -3, 1000).health.fill, 75)
        self.assertEqual(self.parts('sensor', True, 5000, 4000, -3, 1000).shield.fill, 0)
        self.assertEqual(self.parts('sensor', True, 1, 0, 1, 0).health.fill, 0)
        self.assertIsNone(self.parts('vehicle_pad', True, 1, 1, 1, 1))

    def test_the_vehicle_station_draws_health_only(self):
        # T3BackEndServer#947: TrVehicleStation (no shield health), TrStation MarkerOffset 48, default width 75.
        parts = self.parts('vehicle_station', False, 1000, 4000, 1000, 1000)
        self.assertEqual(parts.name.text, 'Vehicle Station')
        self.assertEqual((parts.health.width, parts.health.fill), (75, 75 / 4))
        self.assertIsNone(parts.shield)
        marker = self.lua.eval('function() return bars.marker("vehicle_station",frame(0),2) end')()
        self.assertEqual(marker.Z, 96)

    def test_marker_rises_by_ta_marker_offset(self):
        marker = self.lua.eval('function(r,s) return bars.marker(r,frame(100),s) end')
        self.assertEqual(marker('base_turret', 2).Z, 260)
        self.assertEqual(marker('generator', 2).Z, 192)
        self.assertEqual(marker('sensor', 2).X, 100)


class AimTest(unittest.TestCase):
    """FIX(objective-health-bars) guard: bars only while aiming at the objective, nearest first, never through walls."""

    def setUp(self):
        self.lua = runtime()

    def test_bars_show_only_while_aiming(self):
        lua = self.lua
        lua.execute("""
ahead=objective(2,1000,4000,500,1000)
beside=objective(2,4000,4000,1000,1000)
bars.bind('t1','base_turret',ahead,{component(500,0,0)},frame(500),2.5)
bars.bind('t2','base_turret',beside,{component(500,300,0)},frame(500),2.5)
bars.tick(pc,2.5)
""")
        shown = list(lua.eval('shown()').values())
        kinds = sorted(w.kind for w in shown)
        self.assertEqual(kinds, ['Image', 'Image', 'Image', 'Image', 'TextBlock'])
        name = [w for w in shown if w.kind == 'TextBlock'][0]
        self.assertEqual(name.text, 'Base Turret')
        # Screen / DPI; without bounds the marker is the top: health bar bottom 6 above it, name 40 above the origin.
        self.assertEqual((name.slot.position.X, name.slot.position.Y), (500, 300 - 6 - 40 - 40))
        fills = sorted(w.slot.size.X for w in shown if w.kind == 'Image')
        self.assertEqual(fills, [75 * 0.25, 75 * 0.5, 75, 75])  # health quarter, shield half, two backgrounds
        lua.execute("pc.PlayerCameraManager.GetCameraRotation=function() return {Pitch=0,Yaw=90,Roll=0} end;bars.tick(pc,2.5)")
        self.assertEqual(len(lua.eval('shown()')), 0)
        self.assertIn('OBJECTIVE_BAR_SHOWN|role=base_turret|shield=1', list(lua.eval('log').values()))

    def test_the_nearest_objective_wins_and_a_wall_hides_it(self):
        lua = self.lua
        lua.execute("""
far=objective(1,100,12000)
near=objective(2,2000,4000,0,1000)
bars.bind('g','generator',far,{component(900,0,0)},frame(900),2.5)
bars.bind('r','sensor',near,{component(400,0,0)},frame(400),2.5)
bars.tick(pc,2.5)
""")
        names = [w.text for w in lua.eval('shown()').values() if w.kind == 'TextBlock']
        self.assertEqual(names, ['Radar Sensor'])
        lua.execute('blocked=true;bars.tick(pc,2.5)')
        self.assertEqual(len(lua.eval('shown()')), 0)

    def test_out_of_reach_draws_nothing(self):
        # ObjectiveInfoMaxDist 20000 TA units: 20000 * 0.01 cm per unit = 200 cm, the turret is 500 cm away.
        self.lua.execute("bars.bind('t','base_turret',objective(2,1,1,1,1),{component(500,0,0)},frame(500),0.01)"
                         ";bars.tick(pc,0.01)")
        self.assertEqual(len(self.lua.eval('shown()')), 0)

    def test_no_bars_without_a_pawn_or_team(self):
        lua = self.lua
        lua.execute("bars.bind('t','base_turret',objective(2,1,1,1,1),{component(500,0,0)},frame(500),2.5)")
        lua.execute('pc.PlayerState.r_TeamId=0;bars.tick(pc,2.5)')
        self.assertEqual(len(lua.eval('shown()')), 0)
        lua.execute('pc.PlayerState.r_TeamId=1;pc.Pawn=nil;bars.tick(pc,2.5)')
        self.assertEqual(len(lua.eval('shown()')), 0)

    def test_an_unreadable_shield_keeps_the_health_bar_and_logs_once(self):
        lua = self.lua
        lua.execute("""
bars.bind('t','base_turret',objective(2,2000,4000),{component(500,0,0)},frame(500),2.5)
bars.tick(pc,2.5);bars.tick(pc,2.5)
""")
        images = [w for w in lua.eval('shown()').values() if w.kind == 'Image']
        self.assertEqual(sorted(w.slot.size.X for w in images), [37.5, 75])
        lines = [line for line in lua.eval('log').values() if 'reason=shield' in line]
        self.assertEqual(lines, ['OBJECTIVE_BAR_UNAVAILABLE|role=base_turret|reason=shield'])

    def test_a_failing_hud_hides_and_never_raises(self):
        lua = self.lua
        lua.execute("""
bars.bind('t','base_turret',objective(2,1,1,1,1),{component(500,0,0)},frame(500),2.5)
FindAllOf=function() return {} end
bars.tick(pc,2.5)
""")
        self.assertEqual(len(lua.eval('shown()')), 0)
        self.assertTrue(any(line.startswith('OBJECTIVE_BAR_UNAVAILABLE|reason=') and 'overlay_canvas' in line
                            for line in lua.eval('log').values()))
        lua.execute('bars.stop();bars.tick(pc,2.5)')


# A level camera at the origin looking along +X, 1920x1080 pixels at DPI 1, with a given horizontal FOV.
PERSPECTIVE = r"""
function perspective(fov)
 local f=960/math.tan(math.rad(fov)/2)
 return function(p)
  if p.X<=1 then return nil end
  return {X=960+p.Y/p.X*f,Y=540-p.Z/p.X*f}
 end
end
function box_at(x,y,z,ex,ey,ez) return {min={X=x-ex,Y=y-ey,Z=z-ez},max={X=x+ex,Y=y+ey,Z=z+ez}} end
function corners_top(box,project)
 local top
 for _,x in ipairs({box.min.X,box.max.X}) do for _,y in ipairs({box.min.Y,box.max.Y}) do
  for _,z in ipairs({box.min.Z,box.max.Z}) do
   local s=project({X=x,Y=y,Z=z})
   if s then top=math.min(top or s.Y,s.Y) end
  end
 end end
 return top
end
"""


class PlacementTest(unittest.TestCase):
    """FIX(objective-bar-placement) guard (#713): name and bars sit above the target's on-screen top at any distance
    and field of view, scoped included, and never leave the screen."""

    def setUp(self):
        self.lua = runtime()
        self.lua.execute(PERSPECTIVE)

    def block(self, role='base_turret'):
        parts = self.lua.eval('function(r) return bars.layout(r,true,1,1,1,1) end')(role)
        top = min(parts.name.y - 8, parts.health.y, parts.shield.y if parts.shield else parts.health.y)
        return top, parts.health.y + parts.health.height

    def test_the_block_stays_above_the_projected_top_at_any_distance_and_fov(self):
        anchor = self.lua.eval('function(fov,x,z) local b=box_at(x,0,z,150,150,200) local p=perspective(fov) '
                               'local a=bars.anchor(b,{X=x,Y=0,Z=z+260},p) return a.X,a.Y,corners_top(b,p) end')
        block_top, block_bottom = self.block()
        cases = 0
        for fov in (110, 90, 40, 20, 10, 5):           # 10 and 5: scoped zoom
            for x in (800, 1500, 3000, 8000, 20000, 50000):
                for z in (-1500, -300, 0, 300):          # target below, at and above eye height
                    ax, ay, top = anchor(fov, x, z)
                    if top - 6 - block_bottom < self.lua.eval('bars.TOP_MARGIN'):
                        continue                         # the top is off screen: the clamp case below
                    cases += 1
                    with self.subTest(fov=fov, x=x, z=z):
                        self.assertAlmostEqual(ay + block_bottom, top - 6)  # health bar bottom GAP above the top
                        self.assertLess(ay + block_bottom, top)
                        self.assertAlmostEqual(ax, 960)
        self.assertGreater(cases, 80)

    def test_zooming_in_never_brings_the_block_onto_the_target(self):
        anchor = self.lua.eval('function(fov) local b=box_at(3000,0,-200,150,150,200) local p=perspective(fov) '
                               'local a=bars.anchor(b,nil,p) return a.Y,corners_top(b,p) end')
        _, block_bottom = self.block()
        for fov in (90, 30, 10, 6):
            y, top = anchor(fov)
            with self.subTest(fov=fov):
                self.assertLessEqual(y + block_bottom, top - 6 + 1e-6)

    def test_a_target_filling_the_screen_keeps_the_block_on_screen(self):
        y = self.lua.eval('bars.anchor(box_at(500,0,0,150,150,400),nil,perspective(10)).Y')
        top, _ = self.block()
        self.assertEqual(y, self.lua.eval('bars.TOP_MARGIN'))
        self.assertGreaterEqual(y + top, 0)

    def test_without_bounds_the_marker_is_the_top_and_behind_draws_nothing(self):
        y = self.lua.eval('bars.anchor(nil,{X=1000,Y=0,Z=0},perspective(90)).Y')
        self.assertEqual(y, 540 - 6 - 40)
        self.assertIsNone(self.lua.eval('bars.anchor(box_at(-500,0,0,10,10,10),{X=-500,Y=0,Z=0},perspective(90))'))

    def test_the_client_reads_the_bound_components_box(self):
        lua = self.lua
        lua.execute("""
local sys=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
function sys:GetComponentBounds(component,origin,extent,radius)
 origin.Origin={X=component.at.X,Y=0,Z=100};extent.BoxExtent={X=150,Y=150,Z=200}
end
local project=perspective(40)
function pc:ProjectWorldLocationToScreen(point,out,relative)
 local s=project(point);if not s then return false end
 out.ScreenLocation={X=s.X*2,Y=s.Y*2};return true
end
bars.bind('t','base_turret',objective(2,1000,4000,500,1000),{component(5000,0,0)},frame(5000),2.5)
bars.tick(pc,2.5)
""")
        top = lua.eval('corners_top(box_at(5000,0,100,150,150,200),perspective(40))')
        health = [w for w in lua.eval('shown()').values() if w.kind == 'Image' and w.slot.size.X == 75]
        bottoms = sorted(w.slot.position.Y + w.slot.size.Y for w in health)
        self.assertAlmostEqual(bottoms[-1], top - 6)     # health bar bottom, GAP above the turret's top


# A frame-driven runtime: queued game-thread timers, a settable clock, and a camera that turns (yaw) at the origin.
LOOPED = r"""
queue={};now=0;yaw=0;fov=40
function pump()
 local due=queue;queue={}
 for _,job in ipairs(due) do job.fn() end
 now=now+0.016
end
pc.PlayerCameraManager.GetCameraRotation=function() return {Pitch=0,Yaw=yaw,Roll=0} end
function view(p)
 local r=math.rad(yaw)
 local x,y=p.X*math.cos(r)+p.Y*math.sin(r),-p.X*math.sin(r)+p.Y*math.cos(r)
 return perspective(fov)({X=x,Y=y,Z=p.Z})
end
function pc:ProjectWorldLocationToScreen(point,out,relative)
 local s=view(point);if not s then return false end
 out.ScreenLocation={X=s.X*2,Y=s.Y*2};return true
end
local sys=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
-- Every aim and view trace is counted.
traces=0
local clear=sys.LineTraceSingleForObjects
sys.LineTraceSingleForObjects=function(...) traces=traces+1;return clear(...) end
local plain=component
function component(...)
 local c=plain(...)
 local hit=c.K2_LineTraceComponent
 c.K2_LineTraceComponent=function(...) traces=traces+1;return hit(...) end
 return c
end
reads=0
function sys:GetComponentBounds(component,origin,extent,radius)
 reads=reads+1
 origin.Origin={X=component.at.X,Y=0,Z=100};extent.BoxExtent={X=150,Y=150,Z=200}
end
function health_bar()
 local best
 for _,w in ipairs(shown()) do
  if w.kind=='Image' and w.slot.size.X==75 and (not best or w.slot.position.Y>best.slot.position.Y) then best=w end
 end
 return best and best.slot.position.X,best and best.slot.position.Y
end
function top_centre()
 local b=box_at(5000,0,100,150,150,200)
 local top,left,right
 for _,x in ipairs({b.min.X,b.max.X}) do for _,y in ipairs({b.min.Y,b.max.Y}) do
  local s=view({X=x,Y=y,Z=b.max.Z})
  top=math.min(top or s.Y,s.Y);left=math.min(left or s.X,s.X);right=math.max(right or s.X,s.X)
 end end
 return (left+right)/2,top
end
"""


def looped():
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.execute(NATIVE)
    lua.execute(PERSPECTIVE)
    lua.execute(LOOPED)
    lua.execute('bars=assert(loadfile(...))()({valid=valid,report=report,clock=function() return now end,'
                'schedule=function(ms,fn) queue[#queue+1]={ms=ms,fn=fn};return #queue end})', str(MODULE))
    lua.execute("bars.bind('t','base_turret',objective(2,1000,4000,500,1000),{component(5000,0,0)},frame(5000),2.5)")
    return lua


class FrameLoopTest(unittest.TestCase):
    """FIX(objective-bar-frame-loop) guard (#715): the bars are placed every game-thread frame, not at the
    once-a-second client_tick, so they stay locked to the target: still for a still view, smooth as it turns."""

    def setUp(self):
        self.lua = looped()

    def test_the_loop_reschedules_every_frame_without_client_tick(self):
        lua = self.lua
        lua.execute('bars.tick(pc,2.5)')
        for _ in range(30):
            jobs = list(lua.eval('queue').values())
            self.assertEqual([job.ms for job in jobs], [1])
            lua.execute('pump()')
        lua.execute('yaw=1;pump()')
        x, _ = lua.eval('health_bar()')
        self.assertAlmostEqual(x + 75 / 2, lua.eval('top_centre()')[0])  # moved with no client_tick

    def test_a_still_camera_and_target_hold_the_block_still(self):
        lua = self.lua
        lua.execute('bars.tick(pc,2.5)')
        positions = set()
        for _ in range(60):
            lua.execute('pump()')
            positions.add(tuple(lua.eval('{health_bar()}').values()))
        self.assertEqual(len(positions), 1)
        self.assertEqual(lua.eval('reads'), 1)  # the box is read once: pack actors never move

    def test_a_turning_camera_moves_the_block_smoothly_and_locked_to_the_target(self):
        lua = self.lua
        lua.execute('bars.tick(pc,2.5)')
        last = None
        for step in range(40):
            lua.execute(f'yaw={step * 0.05};pump()')
            x, y = lua.eval('health_bar()')
            cx, top = lua.eval('top_centre()')
            with self.subTest(step=step):
                self.assertAlmostEqual(x + 75 / 2, cx)              # centred on the target this frame
                self.assertAlmostEqual(y + 10, top - 6)             # health bar bottom GAP above its top
                if last:
                    self.assertLess(abs(x - last), 6)              # 0.05 degrees a frame: a small step
                    self.assertLess(x, last)                       # a growing yaw moves the target left on screen
            last = x

    def test_the_frame_step_makes_no_traces_and_aims_every_100_ms(self):
        lua = self.lua
        lua.execute('bars.tick(pc,2.5)')
        self.assertGreater(lua.eval('traces'), 0)                 # the first step aims
        self.assertEqual(len(lua.eval('shown()')), 5)
        traced = []
        for step in range(60):                                     # 0.96 s at 16 ms a frame, turning
            before = lua.eval('traces')
            lua.execute(f'yaw={step * 0.05};pump()')
            traced.append(lua.eval('traces') - before)
        aims = sum(1 for n in traced if n)
        self.assertLessEqual(aims, 10)                            # about one aim poll per 100 ms
        self.assertGreaterEqual(traced.count(0), 50)              # every other frame step: zero traces
        before = lua.eval('traces')
        lua.execute('for _=1,30 do local due=queue;queue={};for _,job in ipairs(due) do job.fn() end end')
        self.assertEqual(lua.eval('traces'), before)              # same instant, 30 frames: no traces at all
        self.assertEqual([job.ms for job in lua.eval('queue').values()], [1])

    def test_the_loop_runs_at_frame_rate_only_while_a_bar_is_shown(self):
        lua = self.lua
        lua.execute('bars.tick(pc,2.5)')
        self.assertEqual([job.ms for job in lua.eval('queue').values()], [1])
        lua.execute('yaw=90;for _=1,8 do pump() end')             # looked away: the next aim poll hides it
        self.assertEqual(len(lua.eval('shown()')), 0)
        self.assertEqual([job.ms for job in lua.eval('queue').values()], [100])
        lua.execute('yaw=0;now=now+0.1;pump()')                   # back on target at the next poll
        self.assertEqual(len(lua.eval('shown()')), 5)
        self.assertEqual([job.ms for job in lua.eval('queue').values()], [1])

    def test_the_loop_stops_when_client_tick_stops_and_restarts_after_a_dropped_timer(self):
        lua = self.lua
        lua.execute('bars.tick(pc,2.5)')
        lua.execute('for _=1,250 do pump() end')               # 4 s with no client_tick
        self.assertEqual(len(lua.eval('queue')), 0)
        self.assertEqual(len(lua.eval('shown()')), 0)
        lua.execute('bars.tick(pc,2.5)')
        self.assertEqual(len(lua.eval('queue')), 1)
        lua.execute('queue={};now=now+0.5;bars.tick(pc,2.5)')  # a dropped timer: not yet stalled
        self.assertEqual(len(lua.eval('queue')), 0)
        lua.execute('now=now+1;bars.tick(pc,2.5)')            # stalled: started again
        self.assertEqual(len(lua.eval('queue')), 1)

    def test_without_a_timer_client_tick_still_places_the_bars(self):
        lua = runtime()
        lua.execute("bars.bind('t','base_turret',objective(2,1,4,1,1),{component(500,0,0)},frame(500),2.5)"
                    ";bars.tick(pc,2.5);bars.tick(pc,2.5)")
        self.assertEqual(len(lua.eval('shown()')), 5)
        lines = [line for line in lua.eval('log').values() if 'frame_timer' in line]
        self.assertEqual(lines, ['OBJECTIVE_BAR_UNAVAILABLE|reason=frame_timer'])

    def test_client_runs_each_step_in_the_owned_game_thread(self):
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertIn('ExecuteInGameThreadWithDelay(ms,function() if pcall(scope) then fn() end end)', source)
        self.assertIn('pcall(start,{valid=valid,report=report,schedule=schedule})', source)



# The game's own objective widget (#780, probe run 2): TopOverlayComponent -> BP_OverlayWidget_*_C, whose
# HealthWidget sits in HealthGroup < FocusedGroup < DisplayGroup < CachedContainer < CanvasPanel < the widget.
GAME = r"""
FName=function(s) return s end
local plainFind=StaticFindObject
actorComponent={name='ActorComponent'}
function StaticFindObject(p)
 if p=='/Script/Engine.ActorComponent' then return actorComponent end
 return plainFind(p)
end
local function node(name,parent)
 local n={name=name,parent=parent,vis=true}
 function n:IsVisible() if self.fail then error('read failed') end return self.vis end
 function n:GetParent() return self.parent end
 return n
end
function game_widget(withHealth)
 local root=node('BP_OverlayWidget_Turret_C',nil)
 local nodes={}
 local parent=root
 for _,name in ipairs({'CanvasPanel','CachedContainer','DisplayGroup','FocusedGroup','HealthGroup','HealthWidget'}) do
  if name~='HealthWidget' or withHealth~=false then parent=node(name,parent);nodes[name]=parent end
 end
 function root:GetWidgetFromName(n) return nodes[n] end
 root.nodes=nodes
 return root
end
function overlay_component(widget)
 local c={vis=true,bHiddenInGame=false,OverlayWidget=widget}
 function c:GetClass() return {GetFName=function() return {ToString=function() return 'TopOverlayComponent' end} end} end
 function c:IsVisible() return self.vis end
 function c:GetUserWidgetObject() return nil end
 return c
end
-- The turret the loop's tests aim at, with its game overlay; the game's bars start hidden (FocusedGroup off).
gw=game_widget()
gw.nodes.FocusedGroup.vis=false
gc=overlay_component(gw)
target=objective(2,1000,4000,500,1000)
target.K2_GetComponentsByClass=function(self,cls) assert(cls==actorComponent);return {gc} end
bars.bind('t','base_turret',target,{component(5000,0,0)},frame(5000),2.5)
both=0
function game_on() local n=gw.nodes.HealthWidget or gw.nodes.FocusedGroup
 while n do if not n.vis then return false end n=n.parent end
 return gw.vis and gc.vis and not gc.bHiddenInGame end
function step() pump();if game_on() and #shown()>0 then both=both+1 end end
"""


def game_loop():
    lua = looped()
    lua.execute(GAME)
    lua.execute('bars.tick(pc,2.5)')
    return lua


class YieldToGameTest(unittest.TestCase):
    """FIX(objective-bars-yield-to-game) guard (#780): ours never shows while the game's own bar for that objective
    is really on screen; anything missing or unreadable leaves ours drawing."""

    def test_the_game_bar_on_screen_hides_ours_on_the_next_frame_and_back(self):
        lua = game_loop()
        lua.execute('for i=1,5 do step() end')
        self.assertEqual(len(lua.eval('shown()')), 5)  # the game's bars are off: ours draws
        # The game's FocusedGroup turns on between two aim polls: ours is gone on the very next frame.
        lua.execute('gw.nodes.FocusedGroup.vis=true;step()')
        self.assertEqual(len(lua.eval('shown()')), 0)
        lua.execute('for i=1,40 do step() end')
        self.assertEqual(len(lua.eval('shown()')), 0)
        self.assertIn('OBJECTIVE_BAR_GAME_SHOWN|role=base_turret', list(lua.eval('log').values()))
        lua.execute('gw.nodes.FocusedGroup.vis=false;for i=1,10 do step() end')
        self.assertEqual(len(lua.eval('shown()')), 5)
        self.assertEqual(lua.eval('both'), 0)

    def test_never_both_over_a_scripted_run(self):
        lua = game_loop()
        lua.execute("""
for i=1,600 do
 if i%37==0 then gw.nodes.FocusedGroup.vis=not gw.nodes.FocusedGroup.vis end
 if i%53==0 then gw.nodes.DisplayGroup.vis=not gw.nodes.DisplayGroup.vis end
 if i%71==0 then gc.vis=not gc.vis end
 step()
end
""")
        self.assertEqual(lua.eval('both'), 0)

    def test_bars_flagged_visible_under_a_hidden_group_are_not_on_screen(self):
        # Run 2's mistake: HealthWidget and FocusedGroup visible, but DisplayGroup hidden. Nothing is on screen.
        lua = game_loop()
        lua.execute('gw.nodes.FocusedGroup.vis=true;gw.nodes.DisplayGroup.vis=false;for i=1,10 do step() end')
        self.assertEqual(len(lua.eval('shown()')), 5)

    def test_an_overlay_without_a_widget_or_node_leaves_ours_drawing(self):
        lua = game_loop()
        lua.execute('gc.OverlayWidget=nil;for i=1,10 do step() end')
        self.assertEqual(len(lua.eval('shown()')), 5)
        lua = game_loop()  # no HealthWidget: FocusedGroup decides
        lua.execute("""
gw=game_widget(false);gc.OverlayWidget=gw;gw.nodes.FocusedGroup.vis=false
for i=1,10 do step() end
""")
        self.assertEqual(len(lua.eval('shown()')), 5)
        lua.execute('gw.nodes.FocusedGroup.vis=true;step()')
        self.assertEqual(len(lua.eval('shown()')), 0)

    def test_a_hidden_component_or_no_overlay_leaves_ours_drawing(self):
        lua = game_loop()
        lua.execute('gw.nodes.FocusedGroup.vis=true;gc.bHiddenInGame=true;for i=1,10 do step() end')
        self.assertEqual(len(lua.eval('shown()')), 5)  # the vehicle station's radar overlay is off (#947)
        lua = game_loop()
        lua.execute("target.K2_GetComponentsByClass=function() return {} end;gw.nodes.FocusedGroup.vis=true")
        lua.execute("bars.bind('t','base_turret',target,{component(5000,0,0)},frame(5000),2.5);for i=1,10 do step() end")
        self.assertEqual(len(lua.eval('shown()')), 5)

    def test_a_read_error_leaves_ours_drawing_and_logs_once(self):
        lua = game_loop()
        lua.execute('gw.nodes.HealthGroup.fail=true;for i=1,30 do step() end')
        self.assertEqual(len(lua.eval('shown()')), 5)
        lines = [l for l in lua.eval('log').values() if l.startswith('OBJECTIVE_BAR_GAME_UNREADABLE')]
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith('OBJECTIVE_BAR_GAME_UNREADABLE|role=base_turret|reason='))

    def test_on_screen_needs_every_parent_visible(self):
        lua = runtime()
        chain = lua.eval("""function(hidden)
 local root={v=true};local a={v=true,p=root};local b={v=true,p=a}
 if hidden then ({root=root,a=a,b=b})[hidden].v=false end
 return bars.chain_visible(b,function(n) return n.p end,function(n) return n.v end)
end""")
        self.assertTrue(chain(None))
        for hidden in ('root', 'a', 'b'):
            self.assertFalse(chain(hidden))
        self.assertFalse(lua.eval('bars.chain_visible(nil,function() end,function() return true end)'))

class WiringTest(unittest.TestCase):
    """FIX(objective-health-bars) guard: client.lua binds every pack objective, ticks the bars and ships the file."""

    def test_client_binds_each_role_and_ticks(self):
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        for role, actor in (('generator', 'generator'), ('base_turret', 'turret'), ('sensor', 'radar')):
            self.assertIn(f"objective_bars().bind(entry.id,'{role}',{actor},components,"
                          "module().source_transform(entry.source_transform),", text)
        self.assertIn("if bars and valid(pc) then bars.tick(pc,row.asset_pack_gameplay.cm_per_unit) end", text)
        self.assertIn("if bars then bars.stop() end", text)
        self.assertIn("loadfile(directory()..'objective_bars.lua')", text)
        # Maps without vehicles tick the pack runtime from observe_markers; it needs the controller there too.
        self.assertIn("if not assetPacks.vehicles(gs) then\n  assetPacks.tick(gs,pc)\n end", text)

    def test_the_release_carries_it_without_the_update_index(self):
        from tools.match_runtime_files import RELEASE_ONLY, required
        self.assertIn('runtime-fixes/objective_bars.lua', required())
        self.assertIn('runtime-fixes/objective_bars.lua', RELEASE_ONLY)

    def test_a_missing_file_draws_no_bars_and_logs_once(self):
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        start = text.index(' local NO_BARS=')
        chunk = text[start:text.index(' local function team_powered', start)]
        lua = LuaRuntime(unpack_returned_tuples=True)
        log = lua.execute("""
local log={}
local function report(line) log[#log+1]=line end
local function valid(x) return x~=nil end
local bars
local function directory() return 'Z:/no/such/folder/' end
""" + chunk + """
local first=objective_bars()
first.bind('t','base_turret',{},{},{},1);first.tick({},1)
assert(objective_bars()==first)
return log
""")
        lines = list(log.values())
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith('ASSET_PACK_OBJECTIVE_BARS|ok=0|reason='), lines)


if __name__ == '__main__':
    unittest.main()
