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


# The drawing path is the vehicle station's (objective-bars-game-overlay-roles); these tests drive it with TA's turret,
# generator and sensor layouts, so the roles the game draws its own bar for are let through here only.
DRAWN_ROLES = 'bars.GAME_OVERLAY={}'


def runtime():
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.execute(NATIVE)
    lua.execute('bars=assert(loadfile(...))()({valid=valid,report=report})', str(MODULE))
    lua.execute(DRAWN_ROLES)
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
        # T3BackEndServer#947: TrVehicleStation (no shield health), TrStation MarkerOffset 48, compact HUD width.
        parts = self.parts('vehicle_station', False, 1000, 4000, 1000, 1000)
        self.assertIsNone(parts.name)
        self.assertEqual((parts.health.width, parts.health.fill), (64, 64 / 4))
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
    lua.execute(DRAWN_ROLES)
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
        self.assertIn('pcall(start,{valid=valid,keep=keep,report=report,schedule=schedule,score_bars=env.score_bars})', source)



class GameOverlayRolesTest(unittest.TestCase):
    """FIX(objective-bars-game-overlay-roles) guard (#780): ours is never drawn for a role whose retail objective has
    the game's own overlay (generator, base turret, sensor); the vehicle station keeps ours. The role decides."""

    def loop(self, role, source=None, riding=False):
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(NATIVE)
        lua.execute(PERSPECTIVE)
        lua.execute(LOOPED)
        if riding:  # the seated character as the pawn, the vehicle's chase camera behind it (GS01, test .003)
            lua.execute('pc.Pawn={GetAddress=function() return 7 end}'
                        ';pc.PlayerCameraManager.GetCameraLocation=function() return {X=-800,Y=0,Z=0} end')
        lua.execute('bars=assert(load(...))()({valid=valid,report=report,clock=function() return now end,'
                    'score_bars=function() return scoreBars or {} end,'
                    'schedule=function(ms,fn) queue[#queue+1]={ms=ms,fn=fn};return #queue end})',
                    source or MODULE.read_text(encoding='utf-8'))
        lua.execute("target=objective(2,1000,4000,500,1000)")
        lua.execute("bars.bind('t',...,target,{component(5000,0,0)},frame(5000),2.5)", role)
        lua.execute('bars.tick(pc,2.5);for i=1,30 do pump() end')
        return lua

    def test_roles_with_the_games_overlay_never_draw_ours(self):
        # On foot and riding; nothing of the game's overlay is read, so its state can't bring ours back.
        for role in ('generator', 'base_turret', 'sensor'):
            for riding in (False, True):
                lua = self.loop(role, riding=riding)
                self.assertEqual(len(lua.eval('shown()')), 0, (role, riding))
                lines = [l for l in lua.eval('log').values() if l.startswith('OBJECTIVE_BAR_GAME_ROLE')]
                self.assertEqual(lines, ['OBJECTIVE_BAR_GAME_ROLE|role=' + role])

    def test_the_vehicle_station_still_draws_ours(self):
        for riding in (False, True):
            lua = self.loop('vehicle_station', riding=riding)
            self.assertGreater(len(lua.eval('shown()')), 0, riding)
        flags = lua.eval('bars.GAME_OVERLAY')
        self.assertEqual(sorted(flags.keys()), ['base_turret', 'generator', 'sensor'])

    def check_station_health(self, riding):
        lua = self.loop('vehicle_station', riding=riding)
        for hp in (1000, 3000):
            lua.execute('target.health=...;for i=1,12 do pump() end', hp)
            visible = list(lua.eval('shown()').values())
            self.assertEqual([w.kind for w in visible], ['Image', 'Image'])
            self.assertEqual(sorted(w.slot.size.X for w in visible), [64 * hp / 4000, 64])
            self.assertEqual([w.slot.size.Y for w in visible], [4, 4])
            self.assertIn('OBJECTIVE_BAR_SHOWN|role=vehicle_station|shield=0', list(lua.eval('log').values()))

    def test_station_shows_only_radar_health_on_foot(self):
        self.check_station_health(False)

    def test_station_shows_only_radar_health_while_riding(self):
        self.check_station_health(True)

    def test_station_follows_the_shown_model_top_after_the_pose_check(self):
        # Use a taller model than the station collision. The renderer publishes it only once its pose is ready.
        for riding in (False, True):
            for dpi in (1, 1.5):
                with self.subTest(riding=riding, dpi=dpi):
                    lua = self.loop('vehicle_station', riding=riding)
                    lua.execute('''
                        local layout=StaticFindObject('/Script/UMG.Default__WidgetLayoutLibrary')
                        local sys=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
                        local scale=...
                        function layout:GetViewportScale() return scale end
                        local bounds=sys.GetComponentBounds
                        function sys:GetComponentBounds(c,o,e,r)
                         if not c.visual then return bounds(self,c,o,e,r) end
                         if c.fault then error('gone') end
                         o.Origin={X=5000,Y=0,Z=200}
                         e.BoxExtent={X=50,Y=50,Z=300}
                        end
                        function pc:ProjectWorldLocationToScreen(point,out,relative)
                         local s=view(point)
                         out.ScreenLocation={X=s.X*scale,Y=s.Y*scale}
                         return true
                        end
                        meshes={}
                        bars.bind('t','vehicle_station',target,{component(5000,0,0)},frame(5000),2.5,meshes,50)
                        function sample()
                         for i=1,10 do pump() end
                         local slot=shown()[1].slot
                         return slot.position.X+slot.size.X/2,slot.position.Y+slot.size.Y
                        end
                    ''', dpi)
                    collision = lua.eval('sample()')
                    lua.execute('meshes.t={visual=true,IsVisible=function()return true end}')
                    x, bottom = lua.eval('sample()')
                    self.assertAlmostEqual(x, 960)
                    self.assertAlmostEqual(bottom, lua.eval('view({X=5000,Y=0,Z=550}).Y'))
                    self.assertLess(bottom, collision[1])
                    lua.execute('meshes.t={visual=true,fault=true,IsVisible=function()return true end}')
                    self.assertEqual(lua.eval('sample()'), collision)
                    lua.execute('meshes.t={visual=true,IsVisible=function()return false end}')
                    self.assertEqual(lua.eval('sample()'), collision)
                    lua.execute('meshes.t=nil')
                    self.assertEqual(lua.eval('sample()'), collision)

    def test_reused_station_id_cannot_draw_a_second_bar(self):
        for role in ('generator', 'sensor', 'base_turret'):
            lua = self.loop('vehicle_station')
            lua.execute("bars.bind('t',...,target,{component(5000,0,0)},frame(5000),2.5);pump()", role)
            self.assertEqual(len(lua.eval('shown()')), 0, role)

    def test_station_layout_keeps_radar_fraction_and_team(self):
        for riding in (False, True):
            lua = self.loop('vehicle_station', riding=riding)
            for team, tint in ((1, (0.73791, 0, 0.013702)), (2, (0, 0.174647, 0.846873))):
                for hp in (0, 2000, 4000):
                    lua.execute('pc.PlayerState.r_TeamId,target.health=...;for i=1,9 do pump() end', team, hp)
                    visible = list(lua.eval('shown()').values())
                    self.assertEqual([w.kind for w in visible], ['Image'] * (2 if hp else 1))
                    self.assertEqual(visible[0].slot.size.X, 64)
                    self.assertEqual(visible[0].colour.A, 0.25)
                    if hp:
                        self.assertEqual(visible[1].slot.size.X, 64 * hp / 4000)
                        fill = visible[1].colour
                        self.assertEqual((fill.R, fill.G, fill.B, fill.A), (*tint, 1))

    def test_station_reuses_the_existing_score_bar_scan(self):
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        # Run the client's actual factory call and refresh block together. The scan replaces its list.
        setup = source[source.index('local scoreBars={}'):source.index('assetPacks.check()')]
        refresh = source.split('-- BEGIN_DIRECT_PLAYTEST_PRESENTATION', 1)[1].split(
            '-- END_DIRECT_PLAYTEST_PRESENTATION', 1)[0]
        from test_direct_playtest_presentation import FIXTURE
        lua = LuaRuntime()
        lua.execute(FIXTURE + '''
            local function asset_pack_runtime(env) return env end
        ''' + setup.replace('@@ASSET_PACK_SHAPES@@', 'nil') + refresh + '''
            local first=f.addWidget(f.world,f.pc)
            refresh_ctf_score_bar(f.pc,f.ps,f.gs)
            assert(assetPacks.score_bars()[1]==first)
            local second=f.addWidget(f.world,f.pc)
            for i=1,3 do refresh_ctf_score_bar(f.pc,f.ps,f.gs) end
            assert(assetPacks.score_bars()[2]==second)
        ''')

    def test_station_uses_current_hud_colours_without_moving_the_health_track(self):
        # FIX(station-hud-strip) #876. Only the local score bar owns the player's chosen team colours.
        for riding in (False, True):
            lua = self.loop('vehicle_station', riding=riding)
            lua.execute('''
                function board(owner,level)
                 return {GetOwningPlayer=function()return owner end,GetWorld=function()return level end,
                         FriendlyScoreFill={ColorAndOpacity={R=.8,G=.7,B=.3,A=1}},
                         EnemyScoreFill={ColorAndOpacity={R=.5,G=.3,B=.9,A=1}}}
                end
                function sample()
                 for i=1,9 do pump() end
                 local back,fill=table.unpack(shown())
                 local p,c=back.slot.position,fill.colour
                 local x,y=top_centre()
                 assert(back.slot.size.X==64 and fill.slot.size.X==16)
                 assert(back.slot.size.Y==4 and fill.slot.size.Y==4)
                 assert(math.abs(p.X+32-x)<.001 and math.abs(p.Y+4-(y-bars.GAP))<.001)
                 assert(fill.slot.position.X==p.X and fill.slot.position.Y==p.Y)
                 return c.R,c.G,c.B,c.A
                end
                hud=board(pc,world)
                scoreBars={hud}
            ''')
            self.assertEqual(lua.eval('sample()'), (.5, .3, .9, 1))
            lua.execute('pc.PlayerState.r_TeamId=2')
            self.assertEqual(lua.eval('sample()'), (.8, .7, .3, 1))
            lua.execute('hud.FriendlyScoreFill.ColorAndOpacity.G=.45')
            self.assertEqual(lua.eval('sample()'), (.8, .45, .3, 1))
            lua.execute('scoreBars={board(pc,world)}')
            self.assertEqual(lua.eval('sample()'), (.8, .7, .3, 1))

    def test_station_falls_back_to_hud_accents_during_widget_changes(self):
        lua = self.loop('vehicle_station')
        lua.execute('''
            other={GetAddress=function()return -1 end}
            function reset()
             hud={GetOwningPlayer=function()return pc end,GetWorld=function()return world end,
                  FriendlyScoreFill={ColorAndOpacity={R=.1,G=.6,B=.1,A=1}},
                  EnemyScoreFill={ColorAndOpacity={R=.5,G=.1,B=.1,A=1}}}
             scoreBars={hud}
            end
        ''')
        for state in ('scoreBars={}', 'hud.invalid=true', 'hud.GetWorld=function()return other end',
                      'hud.GetOwningPlayer=function()return other end', 'hud.EnemyScoreFill.invalid=true',
                      "hud.GetWorld=function()error('transition')end", 'hud.EnemyScoreFill.ColorAndOpacity=nil',
                      'hud.EnemyScoreFill.ColorAndOpacity.G=0/0', 'hud.EnemyScoreFill.ColorAndOpacity.A=0',
                      'hud.EnemyScoreFill.ColorAndOpacity=hud.FriendlyScoreFill.ColorAndOpacity'):
            with self.subTest(state=state):
                lua.execute('reset();' + state + ';for i=1,9 do pump() end')
                visible = list(lua.eval('shown()').values())
                self.assertEqual([w.slot.size.X for w in visible], [64, 16])
                c = visible[1].colour
                self.assertEqual((c.R, c.G, c.B, c.A), (.73791, 0, .013702, 1))
        lua.execute('reset();for i=1,9 do pump() end')
        self.assertEqual(lua.eval('shown()[2].colour.R'), .5)

    def station_at(self, rows, distance):
        # Run the actual station bind and poll. Without bounds the marker is projected directly.
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        start = text.index('   tick_turrets()\n') + len('   tick_turrets()\n')
        poll = text[start:text.index('   if objectives then', start)]
        call = text.index("       objective_bars().bind(station.id,'vehicle_station'")
        bind = text[call:text.index('\n      end', call)]
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(NATIVE)
        return lua.execute('''
            local file,gameplay,distance=...
            local bars=assert(loadfile(file))()({valid=valid,report=report})
            local function objective_bars()return bars end
            local function module()return {source_transform=function(f)return f end} end
            local row={asset_pack_gameplay=assert(load('return '..gameplay))()}
            local station={id='s',source_transform=frame(distance)}
            station.source_transform.position[3]=12
            local radar=objective(2,1000,4000)
            local shape=component(distance,0,0)
            local stationShapes={s={shape}}
            local trace,reach,z=shape.K2_LineTraceComponent
            function shape:K2_LineTraceComponent(from,to,...)
             reach=to.X
             return trace(self,from,to,...)
            end
            function pc:ProjectWorldLocationToScreen(point,out)
             z=point.Z
             out.ScreenLocation={X=1000,Y=600}
             return true
            end
            for i=1,2 do
        ''' + poll + bind + '''
            end
            return reach,z,#shown()
        ''', str(MODULE), rows, distance)

    def test_station_marker_and_aim_use_rule_units_on_metre_geometry(self):
        rows = '{cm_per_unit=100,vehicles={rule_cm=1.92}}'
        reach, z, parts = self.station_at(rows, 38400)
        self.assertEqual((reach, parts), (38400, 2))
        self.assertAlmostEqual(z, 12 + 92.16)
        self.assertEqual(self.station_at(rows, 38401), (38400, None, 0))

    def test_station_without_a_rule_scale_keeps_the_pack_unit(self):
        for rows in ('{cm_per_unit=2.5}', '{cm_per_unit=2.5,vehicles={}}'):
            self.assertEqual(self.station_at(rows, 50000), (50000, 12 + 120, 2))
            self.assertEqual(self.station_at(rows, 50001), (50000, None, 0))

    def test_station_uses_the_same_lift_as_the_other_pack_models(self):
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertIn('local OVERLAY_LIFT_CM=50', text)
        self.assertIn('Z=o.Z+e.Z+OVERLAY_LIFT_CM', text)
        self.assertIn('objectiveUnit,sceneryMeshes,OVERLAY_LIFT_CM)', text)

    def test_no_read_of_the_games_widget_is_left(self):
        source = MODULE.read_text(encoding='utf-8')
        code = '\n'.join(line for line in source.splitlines() if not line.lstrip().startswith('--'))
        for gone in ('GetWidgetFromName', 'OverlayWidget', 'TopOverlayComponent', 'GetUserWidgetObject'):
            self.assertNotIn(gone, code)
        self.assertNotIn('map', code.split('function M.bind', 1)[1].split('\n', 1)[0])  # the role decides

    def test_undo_proof_without_the_role_rule_both_bars_show(self):
        source = MODULE.read_text(encoding='utf-8')
        rule = "  if M.GAME_OVERLAY[role] then note('game_role_'..role,'OBJECTIVE_BAR_GAME_ROLE|role='..role);return end\n"
        self.assertEqual(source.count(rule), 1)
        lua = self.loop('base_turret', source.replace(rule, ''))
        self.assertGreater(len(lua.eval('shown()')), 0)  # ours over the game's own bar


class WiringTest(unittest.TestCase):
    """FIX(objective-health-bars) guard: client.lua binds every pack objective, ticks the bars and ships the file."""

    def test_client_binds_each_role_and_ticks(self):
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        for role, actor in (('generator', 'generator'), ('base_turret', 'turret'), ('sensor', 'radar')):
            self.assertIn(f"objective_bars().bind(entry.id,'{role}',{actor},components,"
                          "module().source_transform(entry.source_transform),", text)
        self.assertIn("if bars and valid(pc) then bars.tick(pc,objectiveUnit) end", text)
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
