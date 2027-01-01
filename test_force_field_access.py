"""Who may pass a map's powered field, and its slow, mirrored on the client (T3BackEndServer#338).

The host sets a field's blocking and slows pawns only on its own copy. Collision settings don't replicate, and a
server-only velocity cap fights the player's predicted movement. So on GameServer01 enemies ran through the
client's copy and were snapped back, and slowed players jittered (DeadManWalking, Dec 8). The client now applies
the host's rules to its copy of each host-spawned field and slows the local pawn the same way.
"""
from pathlib import Path
import re
import unittest

from lupa.lua54 import LuaRuntime

ROOT = Path(__file__).resolve().parent
WORLD = '/Game/Maps/Community/DraftT2005/Arena_DraftT2005_P.Arena_DraftT2005_P:'

FAKES = r'''
local log={}
local function object(fields)
 fields=fields or {}
 fields.IsValid=function() return true end
 return fields
end
local function field(x,y,team,opts)
 opts=opts or {}
 local name=opts.name or '?'
 local box=object({
  GetScaledBoxExtent=function()return {X=10,Y=300,Z=200}end,
  GetUnscaledBoxExtent=function()return {X=5,Y=200,Z=160}end,
  SetBoxExtent=function(_,v)log[#log+1]=('extent %s %.3f %d %d'):format(name,v.X,v.Y,v.Z)end,
  SetCollisionObjectType=function(self,v) log[#log+1]=('type %s %d'):format(name,v) end,
  SetCollisionResponseToAllChannels=function(self,v) log[#log+1]=('all %s %d'):format(name,v) end,
  SetCollisionResponseToChannel=function(self,c,v) log[#log+1]=('channel %s %d %d'):format(name,c,v) end,
  SetCollisionEnabled=function(self,v) log[#log+1]=('collision %s %d'):format(name,v) end})
 return object({Box=box,GetFullName=function() return 'BP_Deployed_ForceField_C /Game/'..name end,
  GetAddress=function() return name end,
  K2_GetActorLocation=function() return {X=x,Y=y,Z=0} end,GetTeamId=function() return team end,
  HasAuthority=function() return opts.authority==true end,
  GetOwner=function() return opts.owned and object({}) or nil end,GetInstigator=function() return nil end})
end
local actors={}
local pending={}
local where={X=0,Y=5000,Z=100}
local movement=object({MaxWalkSpeed=1000,Velocity={X=0,Y=0,Z=0}})
local pawn
local function respawn(team,name)
 local capsule=object({GetAddress=function() return name end,
  GetScaledCapsuleRadius=function() return 40 end,GetScaledCapsuleHalfHeight=function() return 90 end,
  IgnoreActorWhenMoving=function(self,actor,on)
   log[#log+1]=('ignore %s %s %s'):format(name,actor:GetAddress(),tostring(on)) end})
 pawn=object({CapsuleComponent=capsule,CharacterMovement=movement,GetAddress=function() return 'pawn-'..name end,
  GetTeamId=function() return team end,K2_GetActorLocation=function() return where end,
  IsA=function() return true end})
end
-- pawn_team (vehicle-pawn-team) asks whether the pawn is a ValCharacter; this one is.
StaticFindObject=StaticFindObject or function() return object({}) end
respawn(1,'c1')
local pc=object({})
setmetatable(pc,{__index=function(t,k) if k=='Pawn' then return pawn end end})
local function drain()
 local run=pending
 pending={}
 for _,fn in ipairs(run) do fn() end
 return #run
end
-- Flags this client sees: each a collision sphere (object type, whether it blocks WorldStatic) that is its root.
local flags={}
local function flag(channel,blocks)
 local root={GetAddress=function() return 'sphere'..#flags end,IsValid=function() return true end,
  GetCollisionObjectType=function() if channel=='error' then error('flag mid-reset') end return channel end,
  GetCollisionResponseToChannel=function(_,c) assert(c==0) return blocks and 2 or 0 end}
 flags[#flags+1]={IsValid=function() return true end,CollisionComp=root,RootComponent=root}
end
return {log=log,actors=actors,field=field,respawn=respawn,pc=pc,movement=movement,drain=drain,flag=flag,
 clear_flags=function() for i=#flags,1,-1 do flags[i]=nil end end,
 move=function(x,y,z) where.X,where.Y,where.Z=x,y,z end,
 env=function(descriptors) return {valid=function(o) return o~=nil and o:IsValid() end,
  report=function(text) log[#log+1]=text end,descriptors=descriptors,scope=function() end,
  find=function(name)
   if name=='TopPickup_Flag' then return flags end
   assert(name=='BP_Deployed_ForceField_C') return actors end,
  schedule=function(ms,fn) assert(ms==25) pending[#pending+1]=fn end} end,
 gs=object({GetFullName=function() return 'GameState @WORLD@PersistentLevel.GS' end})}
'''


def gate(ident, team, passable, x, slow=None, depth=None):
    access = f'passable="{passable}",' if passable else ''
    if slow is not None:
        access += f'slow={slow},'
    if depth is not None:
        access += f'half_depth_cm={depth},'
    return (f'{{id="{ident}",team={team},power_group="G{team}",{access}position_cm={{{x},0,100}},'
            f'yaw_degrees=0,half_size_cm={{300,200}}}}')


def module():
    source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
    # The module reads a pawn's team through the file's pawn_team (vehicle-pawn-team), defined near the top.
    # valid() and keep() are the shared kept-object check (kept-object-identity), from keptNames to keep's end.
    team = re.search(r'\nlocal keptNames=.*?\nlocal function keep\(o\)\n.*?\nend\n', source, re.S).group() + re.search(r'\nlocal pawn_team=\(function\(\)\n.*?\nend\)\(\)\(.*?\n', source, re.S).group()
    return team + re.search(r'-- FORCE_FIELD_ACCESS_BEGIN\n(.*?)-- FORCE_FIELD_ACCESS_END', source, re.S).group(1)


def blocker(name, enabled):
    return [f'type {name} 0', f'all {name} 0', f'channel {name} 2 2', f'collision {name} {enabled}']


class ForceFieldAccessTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime()
        self.fakes = self.lua.execute(FAKES.replace('@WORLD@', WORLD))
        self.access = self.lua.execute(module() + '\nreturn force_field_access')

    def field(self, x, y, team, opts):
        return self.fakes.field(x, y, team, self.lua.table(**opts))

    def lines(self):
        log = self.fakes.log
        return [log[index] for index in range(1, len(log) + 1)]

    def start(self, gates, actors):
        for index, actor in enumerate(actors, 1):
            self.fakes.actors[index] = actor
        rows = ','.join(gates)
        descriptors = self.lua.execute(f'return {{DraftT2005={{world="{WORLD}",shield_access={{{rows}}}}}}}')
        tick = self.access(self.fakes.env(descriptors))
        return lambda: tick(self.fakes.gs, self.fakes.pc)

    def speed(self):
        v = self.fakes.movement.Velocity
        return (v.X ** 2 + v.Y ** 2 + v.Z ** 2) ** 0.5

    def tilted(self, team=1, *, pitch=0, roll=-39.4, weak=False, shift=0, name='field', **opts):
        # The same panel sizes and angles as the style check. The host anchors a weakened panel at its bottom.
        from math import cos, radians, sin

        gate = (f'{{id="Panel",team={team},power_group="G{team}",passable="team",vehicles="players",shots="none",'
                f'position_cm={{100,200,300}},yaw_degrees=90,pitch_degrees={pitch},roll_degrees={roll},'
                'half_size_cm={3172.5,1131.5},on_power_loss="weaken"}')
        p, r = radians(pitch), radians(roll)
        up = (-sin(r), -sin(p) * cos(r), cos(p) * cos(r))
        height = 1131.5 / 2 if weak else 1131.5
        centre = [v + (height - 1131.5 + shift) * u for v, u in zip((100, 200, 300), up)]
        root = [v - 143 * height / 160 * u for v, u in zip(centre, up)]
        actor = self.field(*root[:2], team, dict(name=name, **opts))
        self.lua.execute("""
          local a,x,y,z,p,r,h=...
          a.Box.K2_GetComponentLocation=function()return {X=x,Y=y,Z=z} end
          a.Box.K2_GetComponentRotation=function()return {Pitch=p,Yaw=90,Roll=r} end
          a.Box.GetScaledBoxExtent=function()return {X=10,Y=3172.5,Z=h} end
        """, actor, *centre, pitch, roll, height)
        return gate, actor

    def test_tilted_team_access_follows_the_player_and_the_power_cycle(self):
        for team, pitch, roll in ((1, 0, -39.4), (2, 48, 0), (1, 33, -39.4)):
            with self.subTest(team=team, pitch=pitch, roll=roll):
                self.setUp()
                row, actor = self.tilted(team, pitch=pitch, roll=roll)
                self.fakes.movement.Velocity.X = 1000
                self.fakes.respawn(team, 'home')
                step = self.start([row], [actor])
                step()
                step()
                self.fakes.respawn(3 - team, 'away')
                step()
                self.fakes.actors[1] = None
                step()
                self.fakes.actors[1] = self.tilted(team, pitch=pitch, roll=roll, weak=True)[1]
                step()
                self.fakes.respawn(team, 'back')
                step()
                self.assertEqual([s for s in self.lines() if s.startswith('ignore ')],
                                 ['ignore home field true', 'ignore back field true'])
                self.assertEqual(self.lines().count('channel field 15 0'), 2)
                self.assertEqual(self.speed(), 1000)

    def test_tilted_access_waits_for_the_team_and_box_on_join(self):
        for method, value in (('GetTeamId', '0'), ('GetScaledBoxExtent', '{X=10,Y=100,Z=50}'),
                              ('K2_GetComponentLocation', 'nil'), ('K2_GetComponentRotation', 'error("later")')):
            with self.subTest(method=method):
                self.setUp()
                row, actor = self.tilted()
                target = actor if method == 'GetTeamId' else actor.Box
                original = target[method]
                target[method] = self.lua.eval(f'function()return {value} end')
                step = self.start([row], [actor])
                step()
                self.assertEqual(self.lines(), [])
                target[method] = original
                step()
                step()
                self.assertEqual(self.lines().count('ignore c1 field true'), 1)

    def test_tilted_access_uses_one_matching_box_and_team(self):
        row, actor = self.tilted()
        point = actor.K2_GetActorLocation()
        nearby = gate('Upright', 1, 'none', point.X).replace(',0,100}', ',200,100}')
        other = row.replace('Panel', 'Other').replace('team=1', 'team=2')
        above = row.replace('Panel', 'Above').replace('200,300', '200,900')
        turned = row.replace('Panel', 'Turned').replace('90,', '120,')
        step = self.start([nearby, other, above, turned, row], [actor])
        step()
        self.assertIn('ignore c1 field true', self.lines())
        self.assertTrue(any(s.startswith('FORCE_FIELD_ACCESS|gate=Panel|') for s in self.lines()))

    def test_tilted_access_keeps_only_confirmed_map_fields(self):
        row, _ = self.tilted()
        for gates, opts in (([row, row.replace('Panel', 'Other')], {}), ([row], {'owned': True}),
                            ([row], {'authority': True}), ([row.replace('weaken', 'drop')], {'weak': True}),
                            ([row], {'team': 2}), ([row], {'roll': 39.4}), ([row], {'shift': 100}),
                            ([row.replace('3172.5', '2172.5')], {}), ([row.replace('1131.5', '1000')], {})):
            with self.subTest(opts=opts):
                self.setUp()
                step = self.start(gates, [self.tilted(**opts)[1]])
                step()
                self.assertEqual(self.lines(), [])

    def test_tilted_box_arrival_rechecks_the_field_and_keeps_its_neighbour_active(self):
        row, actor = self.tilted()
        self.lua.execute("""
          local a=...
          local rotation=a.Box.K2_GetComponentRotation
          a.Box.K2_GetComponentRotation=function()
           a.GetOwner=function()return a end
           return rotation()
          end
        """, actor)
        upright, neighbour = self.tilted(2, roll=0, name='next')
        step = self.start([row, upright.replace('Panel', 'Next')], [actor, neighbour])
        self.fakes.respawn(2, 'teammate')
        step()
        self.assertEqual([s for s in self.lines() if s.startswith('type ')], ['type next 0'])
        self.assertIn('ignore teammate next true', self.lines())

    def test_upright_access_waits_for_the_team_on_join_and_repair(self):
        for team in (1, 2):
            with self.subTest(team=team):
                self.setUp()
                row, actor = self.tilted(team, roll=0)
                original = actor.GetTeamId
                actor.GetTeamId = self.lua.eval('function()return 0 end')
                self.fakes.respawn(team, 'home')
                step = self.start([row], [actor])
                for _ in range(8):
                    step()
                self.assertEqual(self.lines(), [])
                actor.GetTeamId = original
                step()
                self.fakes.respawn(3 - team, 'away')
                step()
                self.fakes.actors[1] = None
                step()
                repaired = self.tilted(team, roll=0)[1]
                restored = repaired.GetTeamId
                self.fakes.actors[1] = repaired
                repaired.GetTeamId = self.lua.eval('function()return 255 end')
                step()
                repaired.GetTeamId = restored
                step()
                self.fakes.respawn(team, 'back')
                step()
                step()
                self.assertEqual([s for s in self.lines() if s.startswith('ignore ')],
                                 ['ignore home field true', 'ignore back field true'])
                self.assertEqual(self.lines().count('collision field 3'), 2)

    def test_waiting_upright_field_rechecks_position_without_repeated_searches(self):
        pending = self.field(0, 0, 1, {'name': 'pending'})
        other = self.field(2000, 0, 0, {'name': 'other'})
        ready = self.field(1000, 0, 1, {'name': 'ready'})
        self.lua.execute("""
          local p,o=...
          p.GetTeamId=function()return p.team end
          p.x=0
          for _,actor in ipairs({p,o}) do
           local location=actor.K2_GetActorLocation
           actor.reads=0
           actor.K2_GetActorLocation=function()
            actor.reads=actor.reads+1
            return actor.x and {X=actor.x,Y=0,Z=0} or location()
           end
          end
        """, pending, other)
        step = self.start([gate('A', 1, 'team', 0), gate('B', 1, 'team', 1000)], [pending, other, ready])
        for _ in range(50):
            step()
        self.assertEqual((pending.reads, other.reads), (1, 1))
        pending.team, pending.x = 1, 3000
        for _ in range(50):
            step()
        self.assertEqual((pending.reads, other.reads), (2, 1))
        self.assertEqual([s for s in self.lines() if s.startswith('ignore ')], ['ignore c1 ready true'])

    def test_waiting_upright_field_forgets_a_removed_actor_and_rechecks_ownership(self):
        row = gate('A', 1, 'team', 0)
        step = self.start([row], [self.field(0, 0, 0, {'name': 'f'})])
        step()
        self.fakes.actors[1] = None
        step()
        # Same name and address. An incomplete new actor must be located independently.
        actor = self.field(0, 0, 0, {'name': 'f'})
        self.fakes.actors[1] = actor
        self.lua.execute("""
          local a=...
          local location=a.K2_GetActorLocation
          a.reads=0
          a.K2_GetActorLocation=function()
           a.reads=a.reads+1
           if a.reads==2 then a.GetOwner=function()return a end end
           return location()
          end
        """, actor)
        step()
        self.assertEqual(actor.reads, 1)
        actor.GetTeamId = self.lua.eval('function()return 1 end')
        step()
        self.assertEqual(actor.reads, 2)
        self.assertEqual(self.lines(), [])

    def test_an_unreadable_upright_team_does_not_stop_the_next_field(self):
        row, actor = self.tilted(roll=0)
        original = actor.GetTeamId
        actor.GetTeamId = self.lua.eval('function()error("team pending")end')
        step = self.start([row, gate('B', 1, 'team', 1000)],
                          [actor, self.field(1000, 0, 1, {'name': 'other'})])
        step()
        self.assertIn('ignore c1 other true', self.lines())
        actor.GetTeamId = original
        step()
        self.assertIn('ignore c1 field true', self.lines())

    def test_neutral_field_depth_applied_once(self):
        step = self.start([gate('Lava', 0, 'none', 0, depth=268.406), gate('Team', 1, 'team', 1000, depth=31)],
                          [self.field(0, 0, 0, {'name': 'lava'}), self.field(1000, 0, 1, {'name': 'team'})])
        step()
        step()
        self.assertEqual([v for v in self.lines() if v.startswith('extent ')], ['extent lava 134.203 200 160'])
        self.assertIn('channel lava 2 2', self.lines())

    def test_each_field_blocks_like_the_hosts_and_an_all_field_blocks_no_player(self):
        step = self.start([gate('T2Object77', 1, 'all', 0), gate('B', 1, 'team', 1000)],
                          [self.field(0, 0, 1, {'name': 'f77'}), self.field(1000, 0, 1, {'name': 'fb'})])
        step()
        step()  # Configured once per field.
        # T3BackEndServer#1001: a field everyone passes still stops flags, so its box stands but ignores pawns.
        self.assertEqual(self.lines(), ['type f77 0', 'all f77 0', 'channel f77 2 0', 'collision f77 3',
                                        'FORCE_FIELD_ACCESS|gate=T2Object77|passable=all|slow=none|flags=blocked']
                         + blocker('fb', 3) + ['FORCE_FIELD_ACCESS|gate=B|passable=team|slow=none|flags=blocked',
                                               'ignore c1 fb true'])

    def test_team_enemy_and_none_follow_the_hosts_rule_for_this_player(self):
        fields = [self.field(0, 0, 1, {'name': 'team'}), self.field(1000, 0, 1, {'name': 'enemy'}),
                  self.field(2000, 0, 1, {'name': 'none'}), self.field(3000, 0, 1, {'name': 'plain'})]
        step = self.start([gate('A', 1, 'team', 0), gate('B', 1, 'enemy', 1000), gate('C', 1, 'none', 2000),
                           gate('D', 1, None, 3000)], fields)
        step()
        self.assertEqual([line for line in self.lines() if line.startswith('ignore')],
                         ['ignore c1 team true', 'ignore c1 plain true'])
        # Respawned on the other team: the new capsule passes only the enemy-only field, and enemies are blocked.
        self.fakes.respawn(2, 'c2')
        start = len(self.lines())
        step()
        step()
        self.assertEqual(self.lines()[start:], ['ignore c2 enemy true'])

    def test_a_team_change_on_the_same_capsule_takes_the_pass_back(self):
        step = self.start([gate('A', 1, 'team', 0)], [self.field(0, 0, 1, {'name': 'f'})])
        step()
        self.fakes.respawn(2, 'c1')
        step()
        self.assertEqual(self.lines()[-1], 'ignore c1 f false')

    def test_fast_crossing_between_polls_slows_only_inside_the_width(self):
        # T3BackEndServer #1496. Two 25 ms samples on opposite sides, never sampled inside.
        for depth in (None, 31.0):
            for direction in (1, -1):
                for y, hit in ((0, True), (400, False)):
                    with self.subTest(depth=depth, direction=direction, y=y):
                        self.setUp()
                        step = self.start([gate('A', 1, 'team', 0, slow=0.1, depth=depth)],
                                          [self.field(0, 0, 1, {'name': 'f'})])
                        self.fakes.move(-direction * 250, y, 100)
                        self.fakes.movement.Velocity = self.lua.table(X=direction * 20000, Y=0, Z=0)
                        step()
                        self.assertEqual(self.fakes.drain(), 1)
                        self.assertEqual(self.speed(), 20000)
                        self.fakes.move(direction * 250, y, 100)
                        self.assertEqual(self.fakes.drain(), 1)
                        speed = direction * self.fakes.movement.Velocity.X
                        self.assertGreaterEqual(speed, 100)
                        distance = 240 if depth is None else 142
                        expected = 20000 * 0.1 ** (distance / 20 / 32) if hit else 20000
                        self.assertAlmostEqual(speed, expected)
                        self.assertEqual(self.fakes.drain(), 1)
                        self.assertAlmostEqual(self.speed(), speed)
                        self.assertFalse(any('UNAVAILABLE' in line for line in self.lines()))

    def test_fast_crossing_accounts_for_a_partial_entry_and_exit(self):
        # Same trajectory as the host guard. Subdivide into 25 ms polls, advancing at the reduced speed.
        step = self.start([gate('A', 1, 'team', 0, slow=0.1)], [self.field(0, 0, 1, {'name': 'f'})])
        x = -300
        self.fakes.move(x, 0, 100)
        self.fakes.movement.Velocity = self.lua.table(X=6200, Y=0, Z=0)
        step()
        self.fakes.drain()
        for _ in range(40):
            x += self.speed() * .025
            self.fakes.move(x, 0, 100)
            self.fakes.drain()
            if x > 120:
                break
        self.assertGreater(x, 120)
        self.assertAlmostEqual(self.speed(), 6200 * 0.1 ** (240 / 6.2 / 32))

    def test_fast_crossing_requires_continuous_motion_and_the_same_field(self):
        for reset in ('actor', 'movement', 'body', 'teleport', 'team'):
            with self.subTest(reset=reset):
                self.setUp()
                step = self.start([gate('A', 1, 'team', 0, slow=0.1)], [self.field(0, 0, 1, {'name': 'f'})])
                self.fakes.move(-250, 0, 100)
                speed = 1000 if reset == 'teleport' else 20000
                self.fakes.movement.Velocity = self.lua.table(X=speed, Y=0, Z=0)
                step()
                self.fakes.drain()
                if reset == 'actor':
                    self.fakes.actors[1] = self.field(0, 0, 1, {'name': 'replacement'})
                    step()
                elif reset == 'movement':
                    self.fakes.movement.GetAddress = self.lua.eval('function() return 7 end')
                elif reset == 'body':
                    self.fakes.respawn(1, 'new')
                    step()
                elif reset == 'team':
                    self.fakes.pc.Pawn.GetTeamId = self.lua.eval('function() return 2 end')
                self.fakes.move(250, 0, 100)
                self.fakes.drain()
                self.assertEqual(self.speed(), speed)
                self.assertFalse(any('UNAVAILABLE' in line for line in self.lines()))

    def test_inside_a_slow_field_the_pawn_is_capped_as_the_host_caps_it(self):
        # TWL Minotaur: All Slow, 0.1 of a 1000 cm/s walk, 31 cm half depth widened by the 40 cm capsule.
        step = self.start([gate('T2Object77', 1, 'all', 0, slow=0.1, depth=31.0)],
                          [self.field(0, 0, 1, {'name': 'f'})])
        step()
        self.fakes.movement.Velocity = self.lua.table(X=1500, Y=0, Z=0)
        self.fakes.drain()  # Outside the field: untouched.
        self.assertEqual(self.speed(), 1500)
        self.fakes.move(65, 0, 100)  # 65 cm across: the capsule overlaps the box.
        self.assertEqual(self.fakes.drain(), 1)
        # Tribes 2 multiplied velocity by 0.1 every 32 ms; one 25 ms step multiplies it by 0.1 ** (25 / 32).
        self.assertAlmostEqual(self.speed(), 1500 * 0.1 ** (25 / 32))
        self.fakes.drain()
        self.assertAlmostEqual(self.speed(), 100)  # Never below 100 cm/s, so the field can be crossed.
        self.fakes.movement.Velocity = self.lua.table(X=50, Y=0, Z=0)
        self.fakes.drain()  # Under the floor: untouched.
        self.assertEqual(self.speed(), 50)
        self.assertEqual([line for line in self.lines() if 'SLOW' in line],
                         ['FORCE_FIELD_SLOW|gate=T2Object77|velocity_mod=0.1'])

    def test_a_team_slow_field_does_not_slow_the_enemy_and_the_loop_stops_without_one(self):
        step = self.start([gate('A', 1, 'team', 0, slow=0.1, depth=31.0)], [self.field(0, 0, 1, {'name': 'f'})])
        self.fakes.respawn(2, 'c2')
        step()
        self.assertEqual(self.fakes.drain(), 0)  # No loop for a field that doesn't let this player through.
        self.fakes.respawn(1, 'c1')
        step()
        self.assertEqual(self.fakes.drain(), 1)
        self.fakes.respawn(2, 'c3')
        step()
        self.assertEqual(self.fakes.drain(), 1)  # The old pawn's loop ends at its next step.
        self.assertEqual(self.fakes.drain(), 0)

    def test_fields_the_rows_do_not_describe_are_left_alone(self):
        fields = [self.field(0, 0, 2, {'name': 'other_team'}), self.field(500, 0, 1, {'name': 'far'}),
                  self.field(0, 0, 1, {'name': 'deployed', 'owned': True}),
                  self.field(0, 0, 1, {'name': 'host', 'authority': True})]
        step = self.start([gate('A', 1, 'all', 0)], fields)
        step()
        self.assertEqual(self.lines(), [])

    def test_a_map_without_host_rows_does_nothing(self):
        self.fakes.actors[1] = self.field(0, 0, 1, {'name': 'f'})
        descriptors = self.lua.execute(f'return {{DraftT2005={{world="{WORLD}"}}}}')
        tick = self.access(self.fakes.env(descriptors))
        tick(self.fakes.gs, self.fakes.pc)
        self.assertEqual(self.lines(), [])


    # T3BackEndServer#995: TA's rows stop shots, and the lobby's rules (sent by the host) override every row.
    def test_a_field_that_stops_shots_gets_the_hosts_box_calls(self):
        step = self.start(['{id="TA",team=1,power_group="G1",passable="team",shots="none",position_cm={0,0,100},'
                           'yaw_degrees=0,half_size_cm={300,200}}'], [self.field(0, 0, 1, {'name': 'ta'})])
        step()
        self.assertEqual(self.lines(), ['type ta 0', 'all ta 2', 'channel ta 15 0', 'channel ta 2 2', 'collision ta 3',
                                        'FORCE_FIELD_ACCESS|gate=TA|passable=team|slow=none|shots=none|flags=blocked',
                                        'ignore c1 ta true'])

    def test_the_lobby_rules_override_the_row_when_they_arrive(self):
        for index, actor in enumerate([self.field(0, 0, 1, {'name': 'f'})], 1):
            self.fakes.actors[index] = actor
        descriptors = self.lua.execute(f'return {{DraftT2005={{world="{WORLD}",shield_access={{{gate("A", 1, "team", 0)}}}}}}}')
        env = self.fakes.env(descriptors)
        rules = self.lua.table()
        env.rules = rules
        tick = self.access(env)
        tick(self.fakes.gs, self.fakes.pc)
        self.assertEqual(self.lines()[-1], 'ignore c1 f true')
        start = len(self.lines())
        rules.players, rules.shots = 'enemy', 'none'  # The host's notice arrives.
        tick(self.fakes.gs, self.fakes.pc)
        tick(self.fakes.gs, self.fakes.pc)  # Applied once.
        self.assertEqual(self.lines()[start:], ['type f 0', 'all f 2', 'channel f 15 0', 'channel f 2 2', 'collision f 3',
                                                'FORCE_FIELD_ACCESS|gate=A|passable=enemy|slow=none|shots=none|flags=blocked',
                                                'ignore c1 f false'])

    # force-field-flag-block (T3BackEndServer#1001): the client's field stops the flag's own object type.
    TA_ROW = ('{id="TA",team=1,power_group="G1",passable="team",shots="none",position_cm={0,0,100},'
              'yaw_degrees=0,half_size_cm={300,200}}')

    def test_a_field_blocks_this_clients_flag_object_type(self):
        self.fakes.flag(7, True)
        self.fakes.flag(7, True)
        step = self.start([self.TA_ROW], [self.field(0, 0, 1, {'name': 'ta'})])
        step()
        self.assertIn('channel ta 7 2', self.lines())
        self.assertIn('collision ta 3', self.lines())

    def test_a_flag_that_arrives_after_the_field_is_blocked_on_the_next_tick(self):
        step = self.start([self.TA_ROW], [self.field(0, 0, 1, {'name': 'ta'})])
        step()
        self.assertNotIn('channel ta 7 2', self.lines())
        self.fakes.flag(7, True)
        step()
        self.assertEqual(self.lines().count('channel ta 7 2'), 1)
        step()
        self.assertEqual(self.lines().count('channel ta 7 2'), 1)  # Once.

    def test_a_flag_read_that_fails_never_stops_the_mirror_and_is_tried_again(self):
        self.fakes.flag('error', True)
        step = self.start([self.TA_ROW], [self.field(0, 0, 1, {'name': 'ta'})])
        for _ in range(3):
            step()
        lines = self.lines()
        self.assertEqual([line for line in lines if line.startswith('FORCE_FIELD_FLAG_UNBLOCKED|')],
                         ['FORCE_FIELD_FLAG_UNBLOCKED|gate=TA|read_failed|' + next(
                             line for line in lines if 'read_failed' in line).split('|read_failed|')[1]])
        self.assertFalse(any(line.startswith('FORCE_FIELD_ACCESS_UNAVAILABLE') for line in lines))
        self.assertIn('ignore c1 ta true', lines)  # The rest of the mirror still runs.
        self.fakes.clear_flags()
        self.fakes.flag(7, True)
        step()
        self.assertEqual(self.lines().count('channel ta 7 2'), 1)

    def test_flags_pass_where_told_and_a_channel_the_field_must_not_block_is_left_alone(self):
        for row, flag, channel in ((self.TA_ROW.replace('shots="none",', 'shots="none",flags="pass",'), (7, True), 7),
                                   (self.TA_ROW, (15, True), 15)):
            with self.subTest(row=row, flag=flag):
                self.setUp()
                self.fakes.flag(*flag)
                step = self.start([row], [self.field(0, 0, 1, {'name': 'ta'})])
                step()
                self.assertNotIn(f'channel ta {channel} 2', self.lines())

    # T3BackEndServer#1001 review: a flag at home (overlapping its stand) or carried never decides; a type is blocked
    # as soon as it is seen, and a later one is added.
    def test_the_box_blocks_each_flag_type_whatever_the_flag_answers(self):
        self.fakes.flag(7, False)  # At home, overlapping its stand.
        self.fakes.flag(9, False)  # Carried, a different type.
        step = self.start([self.TA_ROW], [self.field(0, 0, 1, {'name': 'ta'})])
        step()
        step()
        self.assertEqual((self.lines().count('channel ta 7 2'), self.lines().count('channel ta 9 2')), (1, 1))
        self.assertFalse(any(line.startswith(('FORCE_FIELD_FLAG_UNBLOCKED', 'FORCE_FIELD_ACCESS_UNAVAILABLE'))
                             for line in self.lines()))
        self.fakes.flag(11, True)  # Thrown: a type not seen before.
        step()
        self.assertEqual(self.lines().count('channel ta 11 2'), 1)

    def test_a_field_that_passes_shots_still_passes_the_disc_and_mortar(self):
        for passable in ('team', 'enemy', 'none', 'all'):
            for channel in (7, 1, 23):
                with self.subTest(passable=passable, flag=channel):
                    self.setUp()
                    self.fakes.flag(channel, True)
                    step = self.start([gate('A', 1, passable, 0)], [self.field(0, 0, 1, {'name': 'f'})])
                    step()
                    self.assertIn('all f 0', self.lines())
                    self.assertNotIn('channel f 1 2', self.lines())
                    self.assertNotIn('channel f 23 2', self.lines())
                    if channel != 7:
                        self.assertIn(f'FORCE_FIELD_FLAG_UNBLOCKED|gate=A|channel={channel}|conflict_shots_'
                                      + ('disc' if channel == 1 else 'mortar'), self.lines())

    def test_the_rules_notice_is_read_strictly(self):
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        body = source[source.index('local forceFieldRules={}'):source.index('local mirror_field_access=')]
        lua = LuaRuntime()
        receive, rules, log = lua.execute('local log={};local function report(t) log[#log+1]=t end\n' + body
                                          + '\nreturn receive_force_field_rules,forceFieldRules,log')
        receive(None, 'players=team|shots=none')
        self.assertEqual((rules.players, rules.shots), ('team', 'none'))
        receive(None, 'players=team|shots=none')  # The host's resend for a new pawn: no change, no report.
        self.assertEqual(list(log.values()).count('FORCE_FIELD_RULES_RECEIVED|players=team|shots=none'), 1)
        receive(None, 'players=|shots=|flags=pass')  # T3BackEndServer#1001: flags only when the lobby chose it.
        self.assertEqual((rules.players, rules.shots, rules.flags), (None, None, 'pass'))
        receive(None, 'players=team|shots=none')  # A host that chose no flags: back to the rows' own.
        self.assertEqual((rules.players, rules.shots, rules.flags), ('team', 'none', None))
        receive(None, 'players=|shots=all')
        self.assertEqual((rules.players, rules.shots), (None, 'all'))
        for bad in ('players=friends|shots=all', 'players=team|shots=enemy', 'players=team', '',
                    'players=team|shots=all|flags=sometimes', 'players=team|shots=all|flags='):
            receive(None, bad)
            self.assertEqual((rules.players, rules.shots), (None, 'all'))
        self.assertEqual(list(log.values()).count('FORCE_FIELD_RULES_REJECTED'), 6)

    def test_both_copies_of_the_notice_hook_hand_the_rules_notice_on(self):
        for path in ('lua/client.lua', 'runtime-fixes/mission_boundary_warning.lua'):
            source = (ROOT / path).read_text(encoding='utf-8')
            # Exercise the visual filter and dispatch together, including when other tags follow the rules.
            start = source.index('local visual=tag==')
            stop = source.index('if receive and same(row.ps:GetWorld(),row.world) then', start)
            route = self.lua.execute('return function(tag,env) local row={visualsOnly=true}\n'
                                     + source[start:stop] + 'return receive end end')
            env = self.lua.table(forceFieldRules='rules', crewHealth='health', inventoryVisit='visit')
            self.assertEqual(route('t3forcefieldrulesv1', env), 'rules', path)
            self.assertIsNone(route('t3forcefieldrulesv10', env), path)
        self.assertIn(' forceFieldRules=receive_force_field_rules,\n', (ROOT / 'lua/client.lua').read_text(encoding='utf-8'))

    # vehicle-force-field-pass (T3BackEndServer#995): the client's vehicle sweep leaves out the same fields as the host.
    def vehicle_env(self, gates, rules=None):
        actor = self.field(1000, 0, 1, {'name': 'f'})
        self.lua.execute('return function(a) local b=a.Box '
                         'b.K2_GetComponentLocation=function() return {X=1000,Y=0,Z=100} end '
                         'b.GetScaledBoxExtent=function() return {X=10,Y=300,Z=200} end '
                         'b.K2_GetComponentRotation=function() return {Pitch=0,Yaw=0,Roll=0} end end')(actor)
        self.fakes.actors[1] = actor
        descriptors = self.lua.execute(f'return {{DraftT2005={{world="{WORLD}",shield_access={{{",".join(gates)}}}}}}}')
        env = self.fakes.env(descriptors)
        if rules:
            env.rules = self.lua.table(**rules)
        tick = self.access(env)
        tick(self.fakes.gs, self.fakes.pc)
        hull = self.lua.execute('return function(x) return {{component={K2_GetComponentLocation=function() '
                                'return {X=x,Y=0,Z=100} end},extent={X=100,Y=100,Z=100}}} end')

        move = self.lua.execute('return function(x) return {X=x,Y=0,Z=0} end')

        def passes(team, x=5000, dx=100):
            out = env.vehicle_ignores(team, hull(x), move(dx))
            return len(out) == 1 and out[1].GetAddress(out[1]) == 'f'
        return passes

    def test_vehicles_pass_only_where_the_row_or_lobby_says_so(self):
        ta = ('{id="TA",team=1,power_group="G1",passable="team",shots="none",vehicles="players",'
              'position_cm={1000,0,100},yaw_degrees=0,half_size_cm={300,200}}')
        passes = self.vehicle_env([ta])
        self.assertEqual((passes(1), passes(2)), (True, False))
        self.assertEqual((passes(None), passes(0), passes(255)), (False, False, False))  # No team: nothing.
        self.assertTrue(passes(2, 1050, 100))      # Inside: out through the nearer side.
        self.assertTrue(passes(2, 1050, 0))        # Inside: turning in place.
        self.assertFalse(passes(2, 1050, -100))    # Inside: toward the centre, never through.
        self.assertFalse(passes(2, 1150, -100))    # Touching the face from outside, driving in.
        t2 = self.vehicle_env([gate('B', 1, 'team', 1000)])
        self.assertEqual((t2(1), t2(2), t2(2, 1050)), (False, False, False))  # T2 rows: as before.
        lobby = self.vehicle_env([gate('B', 1, 'team', 1000)], rules={'players': 'enemy'})
        self.assertEqual((lobby(1), lobby(2)), (False, True))
        self.assertEqual((lobby(None), lobby(0), lobby(255)), (False, False, False))  # No team: nothing.

    def test_the_vehicle_runtime_gets_the_mirror_with_the_vehicles_fleet_team(self):
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        start = source.index('fieldIgnores=function(pawn,_,boxes,delta)')
        body = source[start:source.index('vehicleFieldFailed=true', start)]
        self.assertIn('vehicleEnv.fleet.lookup(pawn)', body)
        self.assertIn('if not row then return {} end', body)
        self.assertIn('return mirrorFieldEnv.vehicle_ignores(row.team,boxes,delta)', body)
        self.assertIn('vehicles=start(vehicleEnv)', source)
        self.assertIn('local mirrorFieldEnv,vehicleFieldFailed=nil,false\n', source)
        self.assertLess(source.index('local mirrorFieldEnv,vehicleFieldFailed'), start)
        for path in ('runtime-fixes/vehicle_ground.lua', 'runtime-fixes/vehicle_station.lua'):
            self.assertIn('fieldIgnores', (ROOT / path).read_text(encoding='utf-8'), path)

    def test_a_failure_is_reported_once(self):
        step = self.start([gate('A', 1, 'all', 0)], [self.field(0, 0, 1, {'name': 'f'})])
        self.lua.execute('return function(a) a[1].Box.SetCollisionEnabled=function() error("no") end end')(
            self.fakes.actors)
        step()
        step()
        self.assertEqual(len([line for line in self.lines() if line.startswith('FORCE_FIELD_ACCESS_UNAVAILABLE|')]), 1)

    def test_it_runs_every_tick_and_the_entry_keeps_the_host_rows(self):
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertIn('-- T3_FORCE_FIELD_ACCESS_V1', source)
        self.assertRegex(source, r'local function observe_markers\(pc,ps,gs\)\n(?: .*\n)*? +mirror_field_access\(gs,pc\)\n')
        self.assertIn('scope=scope,schedule=function(ms,fn) ExecuteInGameThreadWithDelay(ms,fn) end', source)
        entry = (ROOT / 'client_entry.py').read_text(encoding='utf-8')
        self.assertIn('  row.shield_access=kept\n', entry)


class UprightPositionTest(unittest.TestCase):
    """#1171. Use the field poll's own clock and engine objects with independently arriving values."""

    def setUp(self):
        case = ForceFieldAccessTest()
        case.setUp()
        self.case = case
        self.lua, self.fakes = case.lua, case.fakes
        self.lua.execute('seconds=0; os.clock=function()return seconds end')

    def poll(self, step, count=1, interval=.05):
        for _ in range(count):
            self.lua.globals().seconds += interval
            step()
        self.assertFalse(any(s.startswith('FORCE_FIELD_ACCESS_UNAVAILABLE') for s in self.case.lines()))

    def panel(self, index, team):
        return (f'{{id="Panel{index}",team={team},power_group="G{team}",passable="team",shots="none",'
                f'position_cm={{{1100 + 9000 * index},200,300}},yaw_degrees=90,half_size_cm={{3172.62,1131.217}}}}')

    def test_four_panels_on_join_repair_and_repossession(self):
        for team in (1, 2):
            with self.subTest(team=team):
                self.setUp()
                rows = [self.panel(i, i // 2 + 1) for i in range(4)]
                step = self.case.start(rows, [])
                for cycle in ('join', 'repair'):
                    self.fakes.respawn(team, cycle)
                    for i in range(4):
                        self.fakes.actors[i + 1] = self.case.field(0, 0, i // 2 + 1, {'name': str(i)})
                    before = len(self.case.lines())
                    self.poll(step, 1 if cycle == 'join' else 60)
                    self.assertEqual(len(self.case.lines()), before)
                    # New wrappers, same identities. Only the other team's pawn is present when the poses settle.
                    self.fakes.respawn(3 - team, 'other')
                    for i in range(4):
                        self.fakes.actors[i + 1] = self.case.field(1100 + 9000 * i, 200, i // 2 + 1, {'name': str(i)})
                    self.poll(step, 10)
                    self.fakes.respawn(team, 'back')
                    self.poll(step, 10)
                    lines = self.case.lines()[before:]
                    for i in range(4):
                        self.assertEqual(lines.count(f'collision {i} 3'), 1)
                        self.assertEqual(lines.count(f'all {i} 2'), 1)
                    self.assertCountEqual([s for s in lines if s.startswith('ignore ')],
                                          [f'ignore {"back" if i // 2 + 1 == team else "other"} {i} true'
                                           for i in range(4)])
                    for i in range(4):
                        self.fakes.actors[i + 1] = None
                    self.poll(step)

    def test_team_and_position_can_finish_in_either_order(self):
        for first in ('team', 'position', 'together'):
            with self.subTest(first=first):
                self.setUp()
                actor = self.case.field(0, 0, 0, {'name': 'a'})
                self.lua.execute("""
                  local a=...
                  a.x,a.team=0,0
                  a.GetTeamId=function()return a.team end
                  a.K2_GetActorLocation=function()return {X=a.x,Y=200,Z=300} end
                """, actor)
                step = self.case.start([self.panel(0, 1)], [actor])
                self.poll(step, 8)
                if first == 'position':
                    actor.x = 1100
                if first == 'team':
                    actor.team = 1
                self.poll(step, 8)
                self.assertEqual(self.case.lines(), [])
                actor.team, actor.x = 1, 1100
                self.poll(step, 10)
                self.assertEqual(self.case.lines().count('ignore c1 a true'), 1)

    def test_unchanged_positions_skip_gate_searches_across_fresh_wrappers(self):
        # One distant actor. A second search is due only when its coordinates change.
        self.lua.execute("""
          reads,searches,x=0,0,8000
          function wrap(a)
           a.K2_GetActorLocation=function()reads=reads+1;return {X=x,Y=200,Z=300} end
           return a
          end
          function observe(row)
           local point=row.position_cm
           row.position_cm=nil
           return setmetatable(row,{__index=function(_,k)
            if k=='position_cm' then searches=searches+1;return point end
           end})
          end
        """)
        step = self.case.start(['observe(' + self.panel(0, 1) + ')'], [])
        for _ in range(250):
            self.fakes.actors[1] = self.lua.globals().wrap(self.case.field(8000, 200, 1, {'name': 'x'}))
            self.poll(step, interval=.01)
        self.assertEqual(self.case.lines(), [])
        self.assertLessEqual(self.lua.globals().reads, 12)
        self.assertEqual(self.lua.globals().searches, 1)
        self.lua.globals().x = 1100
        self.poll(step, 10)
        self.assertEqual(self.case.lines().count('collision x 3'), 1)
        self.assertEqual(self.lua.globals().searches, 2)
        settled = self.lua.globals().reads
        self.poll(step, 100)
        self.assertEqual(self.lua.globals().reads, settled)

    def test_position_retry_applies_only_to_the_current_unowned_field(self):
        for changed in ('GetOwner', 'GetInstigator', 'HasAuthority', 'GetTeamId', 'GetAddress', 'GetFullName', 'Box'):
            with self.subTest(changed=changed):
                self.setUp()
                actor = self.case.field(0, 0, 1, {'name': 'a'})
                step = self.case.start([self.panel(0, 1)], [actor])
                self.poll(step)
                self.lua.execute("""
                  local a,method=...
                  a.K2_GetActorLocation=function()
                   if method=='Box' then a.Box=nil
                   elseif method=='GetTeamId' then a[method]=function()return 2 end
                   elseif method=='GetAddress' or method=='GetFullName' then a[method]=function()return 'new' end
                   else a[method]=function()return a end end
                   return {X=1100,Y=200,Z=300}
                  end
                """, actor, changed)
                self.poll(step, interval=.3)
                self.assertEqual(self.case.lines(), [])
                self.fakes.actors[1] = self.case.field(1100, 200, 1, {'name': 'a'})
                self.poll(step)
                self.assertEqual(self.case.lines().count('collision a 3'), 1)

    def test_leaving_and_returning_checks_the_new_position_at_once(self):
        actor = self.case.field(0, 0, 1, {'name': 'a'})
        step = self.case.start([self.panel(0, 1)], [actor])
        self.poll(step, 3)
        gs = self.fakes.gs
        self.fakes.gs = None
        self.poll(step)
        self.fakes.gs = gs
        self.fakes.actors[1] = self.case.field(1100, 200, 1, {'name': 'a'})
        self.poll(step)
        self.assertEqual(self.case.lines().count('collision a 3'), 1)

    def test_a_new_layout_uses_the_tilted_box_even_for_the_same_identity(self):
        descriptors = self.lua.execute(f'return {{map={{world="{WORLD}",shield_access={{{self.panel(0, 1)}}}}}}}')
        tick = self.case.access(self.fakes.env(descriptors))

        def step():
            tick(self.fakes.gs, self.fakes.pc)

        self.fakes.actors[1] = self.case.field(0, 0, 1, {'name': 'field'})
        self.poll(step, 3)
        self.assertEqual(self.case.lines(), [])
        tilted, actor = self.case.tilted(roll=-39.4)
        descriptors.map.shield_access = self.lua.execute(f'return {{{tilted}}}')
        self.fakes.actors[1] = actor
        self.poll(step)
        self.assertEqual(self.case.lines().count('ignore c1 field true'), 1)


if __name__ == '__main__':
    unittest.main()
