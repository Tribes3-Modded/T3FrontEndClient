"""Fixtures for the shot launch visual (Tribes3-Modded/T3BackEndServer#740, #1174)."""
import json
from pathlib import Path
import re
import unittest

from lupa.lua54 import LuaRuntime

ROOT = Path(__file__).resolve().parent
LIMITS = {}
MODULE = ROOT / 'runtime-fixes/projectile_launch_visual.lua'
CLIENT = ROOT / 'lua/client.lua'
NAMES = json.loads((ROOT / 'retail_native_names.json').read_text(encoding='utf-8'))


def retail_signature(path, fields):
    """The fixture's signature(): like the game's, it refuses a path the retail build does not have (#740)."""
    if path not in NAMES['paths'] or path in NAMES['refused']:
        raise ValueError('loaded_identity_required=' + path)

# A small world: one shooter, shots, a projectile root that flies its real path,
# a non-colliding mesh and a trail below the root, and a colliding root sphere.
FIXTURE = r"""
local factory = ...
local made = 0
local function object(t)
  t=t or {}; made=made+1
  t.fullName=t.fullName or ('Object /Fixture.Object_'..made)
  t.GetAddress=function(self) return self end
  t.GetFullName=t.GetFullName or function(self) return self.fullName end
  return t
end
local function add(a,b,k) k=k or 1; return {X=a.X+b.X*k,Y=a.Y+b.Y*k,Z=a.Z+b.Z*k} end
local function sub(a,b) return {X=a.X-b.X,Y=a.Y-b.Y,Z=a.Z-b.Z} end
local function len(a) return math.sqrt(a.X*a.X+a.Y*a.Y+a.Z*a.Z) end
local classes = {}
local function class(name) classes[name]=classes[name] or object({name=name}); return classes[name] end
local time, queued, reports = 0, nil, {}
function FName(name) return 'FName:'..name end
function ExecuteInGameThreadAfterFrames(n, fn) assert(n==1 and not queued, 'one pump per frame'); queued=fn end
function StaticFindObject(path)
  if path:find('GameplayStatics') then return object({GetTimeSeconds=function() return time end}) end
  if path:find('KismetSystemLibrary') then return SYS end
  return class(path)
end
local S = {}
function S.new(opts)
  local world = object()
  local env = {world=world, valid=function(o) return o~=nil and not o.dead end, scope=function() end,
    signature=opts.signature or RETAIL_SIGNATURE, report=function(line) reports[#reports+1]=line end,
    test_logging=opts.testLogging~=false}
  local pawn = object({world=world, loc=opts.shooter, vel=opts.shooterVel, aim=opts.aimRot})
  pawn.GetWorld=function(self) return self.world end
  pawn.IsA=function(_,c) return c==class('/Script/Engine.Character') end
  pawn.K2_GetActorLocation=function(self) return self.loc end
  pawn.GetVelocity=function(self) return self.vel end
  -- No GetPawnViewLocation: the retail build has none (#740). The eye is the body's place plus 60 cm.
  pawn.BaseEyeHeight=opts.eyeHeight or 60
  pawn.GetActorEyesViewPoint=function(self,l,r)
    if opts.eyesFail then error('eyes_view_point_failed') end
    if opts.eyesEmpty then return end
    local e=add(self.loc,{X=0,Y=0,Z=60}); l.X,l.Y,l.Z=e.X,e.Y,e.Z; r.Pitch,r.Yaw,r.Roll=0,0,0
  end
  pawn.GetBaseAimRotation=function(self) return self.aim end
  if opts.muzzle then
    -- The third-person gun: its muzzle socket follows the shooter as shown here.
    local gun = object({owner=opts.gunOwner and object() or pawn, socketCalls=0})
    gun.GetOwner=function(self) return self.owner end
    gun.DoesSocketExist=function(self,name)
      self.socketCalls=self.socketCalls+1
      return name==FName('MuzzleSocket') and not opts.noSocket
    end
    gun.GetSocketLocation=function(_,name)
      assert(name==FName('MuzzleSocket'))
      if opts.unposed then return {X=-90000,Y=0,Z=0} end -- a mesh never posed: the world origin
      return add(pawn.loc, opts.muzzle)
    end
    pawn.GetGunMesh3P=function() return gun end
    pawn.gun=gun
  end
  local pc = object({PlayerState={CompressedPing=math.floor(opts.ping*1000/4)}})
  pc.GetControlRotation=function() return opts.aimRot end
  if opts.own then pc.Pawn=pawn else pc.Pawn=object() end
  env.controller=function() return pc end
  local service = factory(env)
  return {env=env, world=world, pawn=pawn, pc=pc, service=service}
end
-- Spawn a shot whose root starts at `start` and flies `velocity` (cm/s) under `gravity`.
function S.shot(s, start, velocity, opts)
  opts = opts or {}
  local p = object({world=s.world, Instigator=s.pawn, bHidden=opts.hidden or false,
    ProjectileMovement={InitialSpeed=opts.launch}, start=start, v=velocity, t0=time, writes=0})
  local root = object({owner=p, collision=1, loc=start, writes=0})
  p.RootComponent = root
  local function component(collision, parent)
    local c = object({owner=p, parent=parent or root, collision=collision,
      RelativeLocation={X=0,Y=0,Z=0}, writes=0})
    c.GetOwner=function(self) return self.owner end
    c.GetAttachParent=function(self) return self.parent end
    c.GetCollisionEnabled=function(self) return self.collision end
    c.K2_GetComponentLocation=function(self) return add(self.parent.K2_GetComponentLocation(self.parent), self.RelativeLocation) end
    c.K2_SetRelativeLocation=function(self,v,sweep,hit,teleport) assert(not sweep and teleport); self.writes=self.writes+1; self.RelativeLocation={X=v.X,Y=v.Y,Z=v.Z} end
    c.K2_SetWorldLocation=function(self,v,sweep,hit,teleport) assert(not sweep and teleport); self.writes=self.writes+1; self.RelativeLocation=sub(v,self.parent.K2_GetComponentLocation(self.parent)) end
    return c
  end
  root.GetOwner=function(self) return self.owner end
  root.GetAttachParent=function() return nil end
  root.GetCollisionEnabled=function(self) return self.collision end
  root.K2_GetComponentLocation=function(self) return self.loc end
  root.K2_SetRelativeLocation=function() error('root moved') end
  root.K2_SetWorldLocation=function() error('root moved') end
  p.mesh = component(0)
  p.trail = component(0)       -- attached once the game creates it (the next frame)
  p.sphere = component(1)      -- a colliding part is never moved
  p.deep = component(0, p.mesh) -- below the mesh: moves with it, never on its own
  p.list = {root, p.mesh, p.sphere, p.deep}
  if opts.noParts then p.list = {root, p.sphere}; p.trailAdded = true end  -- nothing the visual may move
  p.GetWorld=function(self) return self.world end
  p.IsA=function(_,c) return c==class('/Script/Valhalla.ValProjectile') end
  p.HasAuthority=function() return opts.authority end
  p.GetVelocity=function(self) return self.v end
  p.GetClass=function() return object({GetFullName=function() return 'BlueprintGeneratedClass /Game/X.BP_Projectile_Test_C' end}) end
  p.lookups=0
  p.K2_GetComponentsByClass=function(self,c) assert(c==class('/Script/Engine.PrimitiveComponent')); self.lookups=self.lookups+1; return self.list end
  p.K2_SetActorLocation=function() error('actor moved') end
  s.service.launch(p)
  return p
end
function S.frame(s, p, dt, gravity)
  time = time + dt
  local t = time - p.t0
  p.real = add(add(p.start, p.v, t), {X=0,Y=0,Z=-(gravity or 0)*t*t/2})
  p.RootComponent.loc = p.real
  s.pawn.loc = add(s.pawn.loc, s.pawn.vel, dt)
  if not p.trailAdded then p.trailAdded=true; p.list[#p.list+1]=p.trail end
  local fn = queued; queued = nil
  if fn then fn() end
end
function S.visual(p) return p.mesh:K2_GetComponentLocation() end
function S.trail(p) return p.trail:K2_GetComponentLocation() end
function S.time() return time end
function S.reports() return reports end
function S.pending() return queued ~= nil end
S.add, S.sub, S.len = add, sub, len
return S
"""

DIRECTIONS = {
    'forward': (1, 0, 0), 'left': (0, 1, 0), 'right': (0, -1, 0),
    'back': (-1, 0, 0), 'up': (0, 0, 1), 'down': (0, 0, -1),
}
SPEEDS = (0, 1500, 3000, 5000)       # cm/s: 0, 15, 30 and 50 m/s
PINGS = (0.05, 0.14, 0.30)           # seconds
LAUNCH = 13500                       # Light Spinfusor launch speed (Dec 15 measurement)
OTHER_GAP, OTHER_BLEND = 800, 0.25  # other players' shots: native over 8 m, on the real path by 0.25 s
MUZZLE = (40, -25, 45)               # a third-person muzzle ahead, right of and below the eye (60 cm up)


def lua_world(module_text=None):
    lua = LuaRuntime()
    sys_table = lua.execute('return {}')
    lua.globals().SYS = sys_table
    lua.globals().RETAIL_SIGNATURE = retail_signature
    factory = lua.execute(module_text if module_text is not None else MODULE.read_text(encoding='utf-8'))
    return lua, lua.execute(FIXTURE, factory)


def vec(lua, x, y, z):
    return lua.table_from({'X': x, 'Y': y, 'Z': z})


def norm(v):
    return (v['X'] ** 2 + v['Y'] ** 2 + v['Z'] ** 2) ** 0.5


def run_shot(module_text=None, *, own, direction, speed, ping, forward_pct=1.0, lateral_pct=0.0,
             wall=None, dt=1 / 60, frames=40, teleport_at=None, gravity=0, muzzle=None, gun=None):
    """Fire straight ahead (+X) while the shooter moves along `direction`.

    Returns per-frame samples: time since the shot, the visual and trail positions,
    the real root, and where a gun that kept up with the shooter would have put it.
    """
    lua, S = lua_world(module_text)
    d = DIRECTIONS[direction]
    vs = [c * speed for c in d]
    along = vs[0]
    inherited = [forward_pct * max(along, 0), lateral_pct * vs[1], lateral_pct * vs[2]]
    v = [LAUNCH + inherited[0], inherited[1], inherited[2]]
    shooter = vec(lua, 0, 0, 0)
    sys = lua.globals().SYS
    traces = []

    def trace(_self, ctx, start, end, types, complex_, ignore, draw, hit, ignore_self, a, b, t):
        traces.append(1)
        if wall is None:
            return False
        sx, ex = start['X'], end['X']
        if ex <= wall or sx >= wall:
            return False
        hit['Time'] = (wall - sx) / (ex - sx)
        return True
    sys.LineTraceSingleForObjects = trace
    options = {'own': own, 'shooter': shooter, 'shooterVel': vec(lua, *vs),
               'aimRot': lua.table_from({'Pitch': 0, 'Yaw': 0, 'Roll': 0}), 'ping': ping}
    if muzzle is not None:
        options['muzzle'] = vec(lua, *muzzle)
        options.update(gun or {})
    s = S.new(lua.table_from(options))
    if own:
        start = vec(lua, 0, 0, 60)  # the predicted shot starts at our own camera
    else:
        # The server's shot is ahead along its path (one 30 Hz server tick) and the
        # shooter we see trails the server's copy by about the one-way delay.
        lag = ping / 2
        start = vec(lua, v[0] / 30 + vs[0] * lag, v[1] / 30 + vs[1] * lag, 60 + v[2] / 30 + vs[2] * lag)
    p = S.shot(s, start, vec(lua, *v), lua.table_from({'authority': own, 'launch': LAUNCH}))
    eye0 = (0, 0, 60) if muzzle is None or own or gun else muzzle
    samples = []
    first = S.visual(p)
    samples.append({'t': 0.0, 'visual': dict(first), 'real': dict(start), 'gun': eye0, 'trail': None,
                    'root_writes': 0})
    for i in range(frames):
        if teleport_at is not None and i == teleport_at:
            s.pawn.loc = vec(lua, 50000, 0, 0)
        S.frame(s, p, dt, gravity)
        t = (i + 1) * dt
        pl = s.pawn.loc
        # A gun that kept up: the shooter's eye at fire time plus launch along the aim, plus
        # the shooter's whole motion since then.
        gun = (eye0[0] + LAUNCH * t + pl['X'], eye0[1] + pl['Y'], eye0[2] + pl['Z'])
        samples.append({'t': t, 'visual': dict(S.visual(p)), 'real': dict(p.real), 'gun': gun,
                        'trail': dict(S.trail(p)), 'mesh_rel': dict(p.mesh.RelativeLocation),
                        'trail_rel': dict(p.trail.RelativeLocation), 'sphere_writes': p.sphere.writes,
                        'deep_writes': p.deep.writes})
    run_shot.last = p
    return samples, list(S.reports().values()), traces


def dist(a, b):
    if isinstance(a, dict):
        a = (a['X'], a['Y'], a['Z'])
    if isinstance(b, dict):
        b = (b['X'], b['Y'], b['Z'])
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


class ProjectileLaunchVisualTests(unittest.TestCase):
    def test_client_embeds_the_module_and_installs_it_once_per_world(self):
        module = MODULE.read_text(encoding='utf-8')
        client = CLIENT.read_text(encoding='utf-8')
        self.assertIn('local projectileLaunchVisualFactory=(function()\n' + module + 'end)()\n', client)
        self.assertNotIn('\r', module)
        start = client.index('local projectileLaunchService,projectileLaunchWorld')
        installer = client[start:client.index('\nend\n', start) + len('\nend\n')]
        self.assertIn('    ensure_projectile_launch_visual(gs,pc)\n', client)
        lua = LuaRuntime()
        lua.compile(re.sub(r'@@[A-Z0-9_]+@@', '"fixture"', client))
        lua.execute("""
            local installer = ...
            local pending
            function ExecuteInGameThreadAfterFrames(n,f) assert(n==1); pending=f end
            local hooks, made, retired = 0, 0, 0
            function NotifyOnNewObject(class,fn) assert(class=='/Script/Valhalla.ValProjectile') hooks = hooks + 1; HOOK = fn end
            local function valid(o) return o ~= nil end
            local function noop() end
            local signature, scope, report = noop, noop, function(l) assert(not l:find('UNAVAILABLE'), l) end
            local seen = {}
            local projectileLaunchVisualFactory = function(env)
                made = made + 1
                return {launch = function(ctx) seen[#seen+1] = {made, env.controller()} end,
                        retire = function() retired = retired + 1; return true end}
            end
            local ensure = load(installer .. ' return ensure_projectile_launch_visual', 'installer', 't',
                setmetatable({valid=valid, signature=signature, scope=scope, report=report,
                    projectileLaunchVisualFactory=projectileLaunchVisualFactory,
                    NotifyOnNewObject=NotifyOnNewObject, tostring=tostring, pcall=pcall},
                    {__index=_G}))()
            local function world(name) return {GetAddress=function(self) return self end, full=name,
                GetFullName=function(self) return self.full end} end
            local w1, w2 = world('World /Game/A.A'), world('World /Game/B.B')
            local gs = {GetWorld=function() return CURRENT end}
            CURRENT = w1
            ensure(gs, 'pc1'); ensure(gs, 'pc1'); ensure(gs, 'pc2')
            HOOK({}); assert(#seen==0); pending()
            assert(made == 1 and hooks == 1 and seen[1][2] == 'pc2')
            HOOK({})
            CURRENT = w2
            ensure(gs, 'pc3')
            pending(); assert(#seen==1); HOOK({}); pending()
            assert(made == 2 and retired == 1 and hooks == 1, 'one hook, one service per world')
            assert(seen[2][1] == 2 and seen[2][2] == 'pc3')
        """, installer)

    def test_own_trail_listed_before_attachment_joins_the_disc_on_the_next_lookup(self):
        for state in ('attached', 'renamed', 'foreign', 'colliding', 'nested'):
            with self.subTest(state=state):
                lua, S = lua_world()
                s = S.new(lua.table_from(dict(own=True, shooter=vec(lua, 0, 0, 0),
                                              shooterVel=vec(lua, 0, 3500, 0), ping=.1,
                                              aimRot=lua.table_from(dict(Pitch=0, Yaw=0, Roll=0)))))
                p = S.shot(s, vec(lua, 0, 0, 60), vec(lua, LAUNCH, 0, 0),
                           lua.table_from(dict(authority=True, launch=LAUNCH)))
                p.trail.parent = None
                S.frame(s, p, 1/60)
                self.assertEqual(p.trail.writes, 0)
                p.trail.parent = p.RootComponent
                if state == 'renamed':
                    p.trail.fullName = 'Object /Fixture.NewTrail'
                elif state == 'foreign':
                    p.trail.owner = s.pawn
                elif state == 'colliding':
                    p.trail.collision = 1
                elif state == 'nested':
                    p.trail.parent = p.mesh
                S.frame(s, p, 1/60)
                self.assertGreater(S.visual(p).Y, 90)
                if state == 'attached':
                    self.assertAlmostEqual(S.trail(p).Y, S.visual(p).Y)
                else:
                    self.assertEqual(p.trail.writes, 0)
                S.frame(s, p, .3)
                self.assertEqual(p.lookups, 3)
                self.assertEqual(p.trail.RelativeLocation.Y, 0)
                self.assertEqual((p.RootComponent.writes, p.sphere.writes), (0, 0))

    def test_own_shot_leaves_the_gun_in_every_direction_speed_and_ping(self):
        for direction in DIRECTIONS:
            for speed in SPEEDS:
                for ping in PINGS:
                    with self.subTest(direction=direction, speed=speed, ping=ping):
                        samples, _, _ = run_shot(own=True, direction=direction, speed=speed, ping=ping)
                        self.check_launch(samples, speed, own=True)

    def test_other_players_shot_leaves_the_shooter_they_see(self):
        for direction in DIRECTIONS:
            for speed in SPEEDS:
                for ping in PINGS:
                    with self.subTest(direction=direction, speed=speed, ping=ping):
                        samples, reports, _ = run_shot(own=False, direction=direction, speed=speed, ping=ping)
                        self.check_other(samples, reports, speed)

    def check_other(self, samples, reports, speed):
        """Another player's shot: blended within the limits, or left native. True when blended."""
        gap0 = dist(samples[0]['gun'], samples[0]['real'])
        if gap0 > OTHER_GAP:
            for row in samples:
                self.assertLess(dist(row['visual'], row['real']), 0.01, 'a shot over the limit must stay native')
            self.assertTrue(any('SKIPPED|reason=gap_over_limit' in line for line in reports))
            return False
        # The first frame shows the shot at the shooter as seen here.
        self.assertLess(dist(samples[0]['visual'], samples[0]['gun']), 1.0)
        self.check_launch(samples, speed, own=False, gap0=gap0)
        for row in samples:
            if row['t'] >= OTHER_BLEND - 1e-9:
                self.assertLess(dist(row['visual'], row['real']), 0.01, 'on the real path by 0.25 s')
        blend = [int(re.search(r'blendMs=(\d+)', l).group(1)) for l in reports if '|who=other|' in l and 'blendMs' in l]
        self.assertTrue(blend and max(blend) <= 250)
        self.assertLessEqual(run_shot.last.lookups, 3)
        return True

    def check_launch(self, samples, speed, *, own, gap0=0.0):
        missing = speed  # 0% lateral; forward is inherited only when moving forward
        prev = None
        for row in samples[1:]:
            t = row['t']
            visual, real = row['visual'], row['real']
            off = dist(visual, real)
            # Early on the shot keeps up with the gun: never the Dec 15 drift of speed x time.
            if t <= 0.05 and missing:
                gap = dist(visual, row['gun'])
                self.assertLess(gap, 0.25 * missing * t + 8 + 0.12 * gap0, f'drifted off the gun at {t:.3f}s: {gap:.1f} cm')
            # The trail stays on the visual throughout the blend.
            self.assertLess(dist(row['trail'], visual), 0.01)
            self.assertEqual(row['sphere_writes'], 0)
            self.assertEqual(row['deep_writes'], 0)
            if prev is not None:
                step = abs(off - prev)
                self.assertLess(step, (2 * missing + 6000) / 60 + 2, f'visible jump at {t:.3f}s: {step:.1f} cm')
            prev = off
        last = samples[-1]
        self.assertLess(dist(last['visual'], last['real']), 0.01, 'never joined the real path')
        self.assertEqual(last['mesh_rel'], {'X': 0, 'Y': 0, 'Z': 0})

    def test_blend_ends_before_the_first_surface(self):
        # A wall 10 m ahead: the shot arrives in 74 ms. The visual must be on the real path by then.
        for direction in ('left', 'right', 'back', 'up'):
            for own in (True, False):
                with self.subTest(direction=direction, own=own):
                    samples, reports, traces = run_shot(own=own, direction=direction, speed=5000, ping=0.05,
                                                        wall=1000)
                    self.assertTrue(traces)
                    arrive = 1000 / LAUNCH
                    for row in samples[1:]:
                        if row['t'] >= arrive - 1e-9:
                            self.assertLess(dist(row['visual'], row['real']), 0.01)
                    self.assertTrue(any('hitCapped=true' in line for line in reports))

    def test_inherited_motion_is_not_added_twice(self):
        # 100% both ways: the real shot already leaves with the shooter, so nothing to blend.
        for direction in DIRECTIONS:
            with self.subTest(direction=direction):
                samples, _, _ = run_shot(own=True, direction=direction, speed=3000, ping=0.05,
                                         forward_pct=1.0, lateral_pct=1.0)
                moved = DIRECTIONS[direction][0] >= 0
                for row in samples[1:]:
                    if moved:
                        self.assertLess(dist(row['visual'], row['real']), 1.0)

    def test_teleport_freezes_the_shooter_term(self):
        samples, _, _ = run_shot(own=True, direction='left', speed=3000, ping=0.14, teleport_at=3)
        for row in samples[1:]:
            self.assertLess(dist(row['visual'], row['real']), 3000 * 0.05 + 10)

    def test_gravity_shot_joins_its_falling_path(self):
        samples, _, _ = run_shot(own=False, direction='right', speed=3000, ping=0.14, gravity=980)
        self.assertLess(dist(samples[-1]['visual'], samples[-1]['real']), 0.01)

    def test_shots_left_alone(self):
        lua, S = lua_world()
        lua.globals().SYS.LineTraceSingleForObjects = lambda *a: False
        aim = lua.table_from({'Pitch': 0, 'Yaw': 0, 'Roll': 0})
        for own, authority, hidden, start, why in (
            (True, False, False, (0, 0, 60), 'own replicated copy'),
            (False, False, True, (0, 0, 60), 'hidden copy'),
            (False, False, False, (900000, 0, 60), 'came into view mid-flight far from its shooter'),
        ):
            with self.subTest(why=why):
                s = S.new(lua.table_from({'own': own, 'shooter': vec(lua, 0, 0, 0), 'shooterVel': vec(lua, 0, 3000, 0),
                                          'aimRot': aim, 'ping': 0.3}))
                p = S.shot(s, vec(lua, *start), vec(lua, LAUNCH, 0, 0),
                           lua.table_from({'authority': authority, 'hidden': hidden, 'launch': LAUNCH}))
                for _ in range(5):
                    S.frame(s, p, 1 / 60, 0)
                self.assertEqual(p.mesh.writes, 0, why)
                self.assertEqual(p.trail.writes, 0, why)

    def test_stopped_shot_returns_to_its_root_and_logs(self):
        lua, S = lua_world()
        lua.globals().SYS.LineTraceSingleForObjects = lambda *a: False
        s = S.new(lua.table_from({'own': True, 'shooter': vec(lua, 0, 0, 0), 'shooterVel': vec(lua, 0, 3000, 0),
                                  'aimRot': lua.table_from({'Pitch': 0, 'Yaw': 0, 'Roll': 0}), 'ping': 0.05}))
        p = S.shot(s, vec(lua, 0, 0, 60), vec(lua, LAUNCH, 0, 0), lua.table_from({'authority': True, 'launch': LAUNCH}))
        for _ in range(3):
            S.frame(s, p, 1 / 60, 0)
        self.assertGreater(S.len(p.mesh.RelativeLocation), 1)
        p.bStopped = True
        S.frame(s, p, 1 / 60, 0)
        self.assertEqual(S.len(p.mesh.RelativeLocation), 0)
        self.assertFalse(S.pending())
        lines = list(S.reports().values())
        self.assertTrue(lines[0].startswith('PROJECTILE_LAUNCH_VISUAL_READY|'))
        self.assertTrue(any(l.startswith('PROJECTILE_LAUNCH_VISUAL|who=own|') and 'missingCms=3000' in l for l in lines))
        self.assertTrue(any(l.startswith('PROJECTILE_LAUNCH_VISUAL_DONE|who=own|reason=stopped') for l in lines))

    def test_other_players_shot_starts_at_their_gun_muzzle(self):
        for direction in DIRECTIONS:
            for speed in SPEEDS:
                for ping in PINGS:
                    with self.subTest(direction=direction, speed=speed, ping=ping):
                        samples, reports, _ = run_shot(own=False, direction=direction, speed=speed, ping=ping,
                                                       muzzle=MUZZLE)
                        if self.check_other(samples, reports, speed):
                            self.assertTrue(any('|who=other|from=muzzle|' in line for line in reports))

    def test_other_players_shot_falls_back_to_the_eye(self):
        for why, gun in (('no socket', {'noSocket': True}), ('pose not on the shooter', {'unposed': True}),
                         ('gun of another actor', {'gunOwner': True})):
            with self.subTest(why=why):
                samples, reports, _ = run_shot(own=False, direction='left', speed=3000, ping=0.14,
                                               muzzle=MUZZLE, gun=gun)
                self.assertLess(dist(samples[0]['visual'], (0, 0, 60)), 1.0, why)
                self.assertTrue(any('|who=other|from=eye|' in line for line in reports), why)
        samples, reports, _ = run_shot(own=False, direction='left', speed=3000, ping=0.14)
        self.assertTrue(any('|who=other|from=eye|' in line for line in reports), 'no third-person gun')

    def test_others_shots_stay_near_their_real_path_and_join_it_by_a_quarter_second(self):
        # The largest distance a target sees between another player's shot and its real path.
        for speed in (1500, 3000, 5000):
            for ping in PINGS:
                worst, native = 0.0, 0
                for direction in DIRECTIONS:
                    samples, reports, _ = run_shot(own=False, direction=direction, speed=speed, ping=ping,
                                                   muzzle=MUZZLE)
                    if not self.check_other(samples, reports, speed):
                        native += 1
                    worst = max(worst, max(dist(r['visual'], r['real']) for r in samples))
                self.assertLessEqual(worst, OTHER_GAP + speed * OTHER_BLEND)
                LIMITS[(speed, ping)] = (round(worst), native)

    def test_guard_others_blend_is_capped_but_own_is_not(self):
        # CAUGHT: without the cap another player's shot blends for its full time.
        uncapped = MODULE.read_text(encoding='utf-8').replace(
            "if row.who=='other' and wanted>OTHER_BLEND then", 'if false then')
        self.assertNotEqual(uncapped, MODULE.read_text(encoding='utf-8'))
        samples, reports, _ = run_shot(uncapped, own=False, direction='left', speed=5000, ping=0.05, muzzle=MUZZLE)
        with self.assertRaises(AssertionError):
            self.check_other(samples, reports, 5000)
        # The shooter's own shot keeps its full blend.
        samples, reports, _ = run_shot(own=True, direction='left', speed=7000, ping=0.05)
        line = next(l for l in reports if '|who=own|' in l and 'blendMs' in l)
        self.assertIn('othersCapped=false', line)
        self.assertGreater(int(re.search(r'blendMs=(\d+)', line).group(1)), 250)

    def test_guard_a_33_m_gap_is_left_native(self):
        # A 60 m/s shot from a 20 m/s shooter at 100 ms can arrive about 33 m from the shooter shown here.
        lua, S = lua_world()
        lua.globals().SYS.LineTraceSingleForObjects = lambda *a: False
        s = S.new(lua.table_from({'own': False, 'shooter': vec(lua, 0, 0, 0), 'shooterVel': vec(lua, 0, 2000, 0),
                                  'aimRot': lua.table_from({'Pitch': 0, 'Yaw': 0, 'Roll': 0}), 'ping': 0.3}))
        p = S.shot(s, vec(lua, 3300, 0, 60), vec(lua, 6000, 0, 0), lua.table_from({'authority': False, 'launch': 6000}))
        for _ in range(20):
            S.frame(s, p, 1 / 60, 0)
        self.assertEqual(p.mesh.writes + p.trail.writes, 0)
        self.assertTrue(any('SKIPPED|reason=gap_over_limit|gapCm=3300|limitCm=800' in l for l in S.reports().values()))
        # CAUGHT: without the limit the same shot is moved.
        loose = MODULE.read_text(encoding='utf-8').replace('if len(gap)>OTHER_GAP then', 'if false then')
        lua, S = lua_world(loose)
        lua.globals().SYS.LineTraceSingleForObjects = lambda *a: False
        s = S.new(lua.table_from({'own': False, 'shooter': vec(lua, 0, 0, 0), 'shooterVel': vec(lua, 0, 2000, 0),
                                  'aimRot': lua.table_from({'Pitch': 0, 'Yaw': 0, 'Roll': 0}), 'ping': 0.3}))
        p = S.shot(s, vec(lua, 3300, 0, 60), vec(lua, 6000, 0, 0), lua.table_from({'authority': False, 'launch': 6000}))
        self.assertGreater(p.mesh.writes, 0)

    def test_guard_parts_are_looked_up_at_most_three_times(self):
        for own in (True, False):
            with self.subTest(own=own):
                samples, _, _ = run_shot(own=own, direction='left', speed=3000, ping=0.05, frames=40)
                self.assertLessEqual(run_shot.last.lookups, 3)
                # The trail, added a frame late, is still found and kept on the visual.
                self.assertLess(dist(samples[3]['trail'], samples[3]['visual']), 0.01)
        # CAUGHT: looking up on every frame.
        every = MODULE.read_text(encoding='utf-8').replace('  if row.lookups>=3 then return end\n', '')
        self.assertNotEqual(every, MODULE.read_text(encoding='utf-8'))
        run_shot(every, own=True, direction='left', speed=3000, ping=0.05, frames=40)
        self.assertGreater(run_shot.last.lookups, 3)

    def no_part_shot(self, module_text=None, frames=8):
        lua, S = lua_world(module_text)
        lua.globals().SYS.LineTraceSingleForObjects = lambda *a: False
        s = S.new(lua.table_from({'own': False, 'shooter': vec(lua, 0, 0, 0), 'shooterVel': vec(lua, 0, 3000, 0),
                                  'aimRot': lua.table_from({'Pitch': 0, 'Yaw': 0, 'Roll': 0}), 'ping': 0.14,
                                  'muzzle': vec(lua, *MUZZLE)}))
        p = S.shot(s, vec(lua, LAUNCH / 30, 0, 60), vec(lua, LAUNCH, 0, 0),
                   lua.table_from({'authority': False, 'launch': LAUNCH, 'noParts': True}))
        steps = 0
        while S.pending() and steps < frames:
            S.frame(s, p, 1 / 60, 0)
            steps += 1
        return steps, S.pending(), p

    def test_guard_a_shot_with_no_part_ends_after_its_last_lookup(self):
        # FIX(launch-visual-no-parts): about 16 engine reads a frame for 150 to 250 ms per shot seen, for nothing.
        steps, pending, p = self.no_part_shot()
        self.assertFalse(pending)
        self.assertEqual(p.lookups, 3)
        self.assertLessEqual(steps, 2)  # the launch lookup, then two frames
        self.assertEqual(p.sphere.writes, 0)

    def test_undo_proof_a_shot_with_no_part_blends_to_the_end_without_the_fix(self):
        fixed = "  if row.lookups>=3 and #row.parts==0 then return 'no_parts' end\n"
        text = MODULE.read_text(encoding='utf-8')
        self.assertEqual(text.count(fixed), 1)
        steps, pending, _ = self.no_part_shot(text.replace(fixed, ''))
        self.assertTrue(pending)  # still running after 8 frames
        with self.assertRaises(AssertionError):
            self.assertLessEqual(steps, 2)

    def test_guard_catches_a_module_that_starts_others_at_the_eye(self):
        # CAUGHT: the eye-only start (ce76f4d) puts another player's shot about half a metre off their gun.
        eye_only = MODULE.read_text(encoding='utf-8').replace(
            'point,from,reason=start_point(pawn)', "point,from,reason=eye_of(pawn),'eye','undeclared'")
        self.assertNotEqual(eye_only, MODULE.read_text(encoding='utf-8'))
        samples, _, _ = run_shot(eye_only, own=False, direction='right', speed=3000, ping=0.14, muzzle=MUZZLE)
        self.assertGreater(dist(samples[0]['visual'], MUZZLE), 40)

    def test_guard_catches_a_module_without_the_shooter_term(self):
        # CAUGHT: the module with the shooter's motion removed reproduces the Dec 15 drift
        # (the visual stays on the world-fixed path while the gun moves away).
        broken = MODULE.read_text(encoding='utf-8').replace(
            'row.drift=add(sub(s,row.s0),row.inherited,-t)', 'row.drift={X=0,Y=0,Z=0}')
        self.assertNotEqual(broken, MODULE.read_text(encoding='utf-8'))
        samples, _, _ = run_shot(broken, own=True, direction='left', speed=3500, ping=0.05)
        with self.assertRaises(AssertionError):
            self.check_launch(samples, 3500, own=True)
        row = next(r for r in samples if r['t'] >= 0.05 - 1e-9)
        # The Dec 15 measurement: about 175 cm at 50 ms for 35 m/s sideways.
        self.assertGreater(dist(row['visual'], row['gun']), 150)

    def other_world(self, module_text=None, signature=None, **gun):
        lua, S = lua_world(module_text)
        lua.globals().SYS.LineTraceSingleForObjects = lambda *args: False
        options = {'own': False, 'shooter': vec(lua, 0, 0, 0), 'shooterVel': vec(lua, 0, 3000, 0),
                   'aimRot': lua.table_from({'Pitch': 0, 'Yaw': 0, 'Roll': 0}), 'ping': 0.14,
                   'muzzle': vec(lua, *MUZZLE)}
        options.update(gun)
        if signature is not None:
            options['signature'] = signature
        s = S.new(lua.table_from(options))

        def fire():
            S.shot(s, vec(lua, LAUNCH / 30, 0, 60), vec(lua, LAUNCH, 0, 0),
                   lua.table_from({'authority': False, 'launch': LAUNCH}))
            return [line for line in S.reports().values() if 'MUZZLE|' in line]
        return lua, S, s, fire

    def test_muzzle_path_uses_declared_calls(self):
        declared = {}

        def record(path, fields):
            declared[path] = [tuple(fields[i + 1].values()) for i in range(len(fields))]
        lua, S, s, fire = self.other_world(signature=record)
        self.assertEqual(declared['/Script/Engine.SceneComponent:DoesSocketExist'],
                         [('InSocketName', 'NameProperty', 0), ('ReturnValue', 'BoolProperty', 8)])
        self.assertEqual(declared['/Script/Engine.SceneComponent:GetSocketLocation'],
                         [('InSocketName', 'NameProperty', 0), ('ReturnValue', 'StructProperty', 8)])
        fire()
        self.assertEqual(s.pawn.gun.socketCalls, 1)
        # A socket call whose native layout does not match is never made: the shot starts at the eye.
        for path in ('/Script/Engine.SceneComponent:DoesSocketExist', '/Script/Engine.SceneComponent:GetSocketLocation'):
            with self.subTest(path=path):
                def refuse(name, fields, path=path):
                    if name == path:
                        raise ValueError('function_parameter_changed=' + name)
                lua, S, s, fire = self.other_world(signature=refuse)
                fire()
                self.assertEqual(s.pawn.gun.socketCalls, 0)
                s.service.retire()
                self.assertTrue(any('MUZZLE|muzzle=0|eye=1|' in line and 'undeclared:1' in line
                                    for line in S.reports().values()))

    def test_guard_a_stable_starter_writes_no_muzzle_summary(self):
        # test-logging-channel (T3BackEndServer#1512): a Starter on the test channel only.
        lua, S, s, fire = self.other_world(testLogging=False)
        for _ in range(33):
            fire()
        s.service.retire()
        self.assertEqual([line for line in S.reports().values() if 'MUZZLE|' in line], [])

    def test_muzzle_summary_after_32_shots_and_at_map_end(self):
        lua, S, s, fire = self.other_world()
        for shot in range(1, 33):
            lines = fire()
            self.assertEqual(len(lines), 0 if shot < 32 else 1, shot)
        self.assertEqual(lines[0], 'PROJECTILE_LAUNCH_VISUAL_MUZZLE|muzzle=32|eye=0|'
                                   'reasons=no_mesh:0,no_socket:0,far:0,error:0,undeclared:0|eyeFrom=view:32,height:0')
        s.pawn.gun.owner = lua.execute('return {GetAddress=function(self) return self end}')
        fire()
        s.service.retire()
        lines = [line for line in S.reports().values() if 'MUZZLE|' in line]
        self.assertEqual(lines[-1], 'PROJECTILE_LAUNCH_VISUAL_MUZZLE|muzzle=32|eye=1|'
                                    'reasons=no_mesh:1,no_socket:0,far:0,error:0,undeclared:0|eyeFrom=view:33,height:0')
        for reason, gun in (('no_socket', {'noSocket': True}), ('far', {'unposed': True})):
            with self.subTest(reason=reason):
                lua, S, s, fire = self.other_world(**gun)
                fire()
                s.service.retire()
                self.assertTrue(any(f'{reason}:1' in line for line in S.reports().values()))


    # --- #740: the eye from retail names, kept objects by full name, one bad shot never switches it all off ---

    def eye_world(self, module_text=None, signature=None, **opts):
        lua, S = lua_world(module_text)
        lua.globals().SYS.LineTraceSingleForObjects = lambda *args: False
        options = {'own': False, 'shooter': vec(lua, 0, 0, 0), 'shooterVel': vec(lua, 0, 3000, 0),
                   'aimRot': lua.table_from({'Pitch': 0, 'Yaw': 0, 'Roll': 0}), 'ping': 0.14}
        options.update(opts)
        if signature is not None:
            options['signature'] = signature
        s = S.new(lua.table_from(options))

        def fire():
            return S.shot(s, vec(lua, LAUNCH / 30, 0, 60), vec(lua, LAUNCH, 0, 0),
                          lua.table_from({'authority': False, 'launch': LAUNCH}))
        return lua, S, s, fire

    def test_guard_the_module_asks_only_for_retail_names(self):
        # CAUGHT (#740): asking for Pawn:GetPawnViewLocation, which the retail build does not have, switched the
        # module off at load in every match while the old stub answered it. This fixture refuses such a path.
        lua, S, s, fire = self.eye_world()
        self.assertIn('PROJECTILE_LAUNCH_VISUAL_READY|parts=non_colliding|root=unchanged|eye=view',
                      list(S.reports().values()))
        old = MODULE.read_text(encoding='utf-8').replace(
            ' local NO_COLOUR=', " signature('/Script/Engine.Pawn:GetPawnViewLocation',{{'ReturnValue','StructProperty',0}})\n local NO_COLOUR=", 1)
        with self.assertRaisesRegex(Exception, 'loaded_identity_required=/Script/Engine.Pawn:GetPawnViewLocation'):
            self.eye_world(old)

    def test_others_eye_comes_from_the_view_point_else_the_eye_height(self):
        def no_view_point(path, fields):
            if path == '/Script/Engine.Actor:GetActorEyesViewPoint':
                raise ValueError('loaded_identity_required=' + path)
            retail_signature(path, fields)
        for why, opts, signature, source in (
                ('view point', {}, None, 'view:1,height:0'),
                ('view point throws', {'eyesFail': True}, None, 'view:0,height:1'),
                ('out tables left empty', {'eyesEmpty': True}, None, 'view:0,height:1'),
                ('view point not in this build', {}, no_view_point, 'view:0,height:1')):
            with self.subTest(why=why):
                lua, S, s, fire = self.eye_world(signature=signature, **opts)
                p = fire()
                self.assertLess(dist(dict(S.visual(p)), (0, 0, 60)), 1.0, why)
                s.service.retire()
                lines = list(S.reports().values())
                self.assertTrue(any(line.endswith('|eyeFrom=' + source) for line in lines), lines)
                self.assertFalse(any('UNAVAILABLE' in line for line in lines), lines)
        lua, S, s, fire = self.eye_world(signature=no_view_point)
        self.assertTrue(any(line.endswith('|eye=height') for line in S.reports().values()))

    def test_guard_one_failing_shot_leaves_the_rest_working(self):
        def run(module_text=None):
            lua, S, s, fire = self.eye_world(module_text)
            vel = s.pawn.vel
            s.pawn.vel = None  # the shooter's velocity can't be read for this one shot
            fire()
            s.pawn.vel = vel
            p = fire()
            S.frame(s, p, 1 / 60)
            return list(S.reports().values()), p
        lines, p = run()
        self.assertTrue(any(line.startswith('PROJECTILE_LAUNCH_VISUAL_SKIPPED|reason=begin|') for line in lines))
        self.assertFalse(any('UNAVAILABLE' in line for line in lines), lines)
        self.assertTrue(any(line.startswith('PROJECTILE_LAUNCH_VISUAL|who=other|') for line in lines), lines)
        self.assertGreater(p.mesh.writes, 0)
        # CAUGHT: the old rule switched the whole module off on the first failing shot.
        old = MODULE.read_text(encoding='utf-8').replace('   if failed<FAILS_OFF then', '   if false then')
        self.assertNotEqual(old, MODULE.read_text(encoding='utf-8'))
        lines, p = run(old)
        self.assertTrue(any('UNAVAILABLE' in line for line in lines))
        self.assertEqual(p.mesh.writes, 0)

    def test_many_failing_shots_switch_it_off_once(self):
        lua, S, s, fire = self.eye_world()
        s.pawn.vel = None
        for _ in range(20):
            fire()
        lines = list(S.reports().values())
        self.assertEqual(sum('UNAVAILABLE' in line for line in lines), 1, lines)
        self.assertIn('UNAVAILABLE|failures=16|', next(line for line in lines if 'UNAVAILABLE' in line))
        self.assertLessEqual(sum('SKIPPED' in line for line in lines), 8)

    def held_run(self, module_text=None, reuse='shot'):
        lua, S, s, fire = self.eye_world(module_text)
        p = fire()
        S.frame(s, p, 1 / 60)
        mesh, trail = p.mesh.writes, p.trail.writes
        # The slot comes back as another object that valid() still accepts.
        target = {'shot': p, 'part': p.mesh}[reuse]
        target.fullName = 'Object /Fixture.SomethingElse'
        S.frame(s, p, 1 / 60)
        S.frame(s, p, 1 / 60)
        return S, p, mesh, trail

    def test_guard_a_reused_shot_or_part_is_never_touched(self):
        S, p, mesh, trail = self.held_run()
        self.assertEqual(p.mesh.writes, mesh)
        self.assertTrue(any(line.startswith('PROJECTILE_LAUNCH_VISUAL_DONE|who=other|reason=gone|')
                            for line in S.reports().values()))
        S, p, mesh, trail = self.held_run(reuse='part')
        self.assertEqual(p.mesh.writes, mesh)
        self.assertGreater(p.trail.writes, trail)
        # CAUGHT: held() without the full-name check keeps writing to whatever now sits in the slot.
        old = MODULE.read_text(encoding='utf-8').replace('valid(k.o) and name_of(k.o)==k.name', 'valid(k.o)')
        self.assertNotEqual(old, MODULE.read_text(encoding='utf-8'))
        for reuse in ('shot', 'part'):
            S, p, mesh, trail = self.held_run(old, reuse)
            self.assertGreater(p.mesh.writes, mesh, reuse)


    # FIX(projectile-launch-visual) #957 guards: the world is kept by address and full name; the trace's ignore list
    # has no empty slot.
    def installer(self, client=None):
        client = client if client is not None else CLIENT.read_text(encoding='utf-8')
        start = client.index('local projectileLaunchService,projectileLaunchWorld')
        return client[start:client.index('\nend\n', start) + len('\nend\n')]

    def services_made(self, installer):
        """Services made and retired when a new world comes to the old world's address."""
        lua = LuaRuntime()
        return tuple(lua.execute("""
            local installer = ...
            local made, retired = 0, 0
            local function noop() end
            local factory = function(env)
                made = made + 1
                return {launch = noop, retire = function() retired = retired + 1; return true end}
            end
            local ensure = load(installer .. ' return ensure_projectile_launch_visual', 'installer', 't',
                setmetatable({valid=function(o) return o ~= nil end, signature=noop, scope=noop, report=noop,
                    projectileLaunchVisualFactory=factory, NotifyOnNewObject=noop, tostring=tostring,
                    pcall=pcall}, {__index=_G}))()
            local w = {full='World /Game/A.A', GetAddress=function() return 'slot' end,
                GetFullName=function(self) return self.full end}
            local gs = {GetWorld=function() return w end}
            ensure(gs, 'pc'); ensure(gs, 'pc')
            w.full = 'World /Game/B.B'   -- the next map's world, at the same address
            ensure(gs, 'pc')
            return made, retired
        """, installer))

    def test_guard_a_new_world_at_the_old_address_gets_a_new_service(self):
        self.assertEqual(self.services_made(self.installer()), (2, 1))

    def test_the_world_guard_fails_when_the_world_is_kept_by_address_only(self):
        # What the proof takes out: the full-name comparison.
        client = CLIENT.read_text(encoding='utf-8')
        old = client.replace('\n  and projectileLaunchWorldName==worldName then return end', ' then return end')
        self.assertNotEqual(old, client)
        self.assertEqual(self.services_made(self.installer(old)), (1, 0))

    def first_trace_ignore(self, module_text=None, shooter_gone=True):
        """The ignore list the first trace of another player's shot gets, slots 1 and 2."""
        lua, S = lua_world(module_text)
        seen = []
        lua.globals().SYS.LineTraceSingleForObjects = (
            lambda _self, ctx, start, end, types, complex_, ignore, *rest:
            seen.append(tuple(o and o.fullName for o in (ignore[1], ignore[2]))) or False)
        s = S.new(lua.table_from({'own': False, 'shooter': vec(lua, 0, 0, 0), 'shooterVel': vec(lua, 0, 0, 0),
                                  'aimRot': lua.table_from({'Pitch': 0, 'Yaw': 0, 'Roll': 0}), 'ping': 0.1}))
        p = S.shot(s, vec(lua, 450, 0, 60), vec(lua, LAUNCH, 0, 0), lua.table_from({'authority': False,
                                                                               'launch': LAUNCH}))
        if shooter_gone:
            s.pawn.dead = True
        S.frame(s, p, 1 / 60)
        self.assertTrue(seen, 'the shot was traced')
        return seen[0], p.fullName, s.pawn.fullName

    def test_guard_the_trace_ignore_list_has_no_empty_slot(self):
        (one, two), p, pawn = self.first_trace_ignore()
        self.assertEqual((one, two), (p, None))
        (one, two), p, pawn = self.first_trace_ignore(shooter_gone=False)
        self.assertEqual({one, two}, {p, pawn})

    def test_the_ignore_list_guard_fails_with_the_old_list(self):
        # What the proof takes out: the list built without empty slots.
        module = MODULE.read_text(encoding='utf-8')
        old = module.replace('    local ignore={row.p}\n    if valid(row.pawn) then ignore[2]=row.pawn end\n', '')
        old = old.replace('true,ignore,0,hit', 'true,{row.pawn,row.p},0,hit')
        self.assertNotEqual(old, module)
        (one, two), p, pawn = self.first_trace_ignore(old)
        self.assertIsNone(one)
        with self.assertRaises(AssertionError):
            self.assertEqual((one, two), (p, None))

if __name__ == '__main__':
    unittest.main()
