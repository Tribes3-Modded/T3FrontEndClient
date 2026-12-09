"""Who may pass a map's powered field, mirrored on the client (T3BackEndServer#338).

The host turns a field's blocking off for those it lets through, but only on its own copy. A player's predicted
movement runs against the client's copy, so TWL Minotaur's All Slow field still blocked everyone (DeadManWalking,
Dec 8). The client now applies the same rule to its copy of each host-spawned field.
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
 local box=object({SetCollisionEnabled=function(self,v) log[#log+1]=('collision %s %d'):format(opts.name or '?',v) end})
 return object({Box=box,GetFullName=function() return 'BP_Deployed_ForceField_C /Game/'..(opts.name or '?') end,
  GetAddress=function() return opts.name or '?' end,
  K2_GetActorLocation=function() return {X=x,Y=y,Z=0} end,GetTeamId=function() return team end,
  HasAuthority=function() return opts.authority==true end,
  GetOwner=function() return opts.owned and object({}) or nil end,GetInstigator=function() return nil end})
end
local actors={}
local clock=0
local pawnTeam,capsuleName=1,'c1'
local function capsule()
 return object({GetAddress=function() return capsuleName end,
  IgnoreActorWhenMoving=function(self,actor,on)
   log[#log+1]=('ignore %s %s %s'):format(capsuleName,actor:GetAddress(),tostring(on)) end})
end
local pawn
local function respawn(team,name)
 pawnTeam,capsuleName=team,name
 pawn=object({CapsuleComponent=capsule(),GetTeamId=function() return pawnTeam end})
end
respawn(1,'c1')
local pc=object({})
setmetatable(pc,{__index=function(t,k) if k=='Pawn' then return pawn end end})
return {log=log,actors=actors,field=field,respawn=respawn,pc=pc,tick=function() clock=clock+1 end,
 env=function(descriptors) return {valid=function(o) return o~=nil and o:IsValid() end,
  report=function(text) log[#log+1]=text end,descriptors=descriptors,
  find=function(name) assert(name=='BP_Deployed_ForceField_C') return actors end,
  now=function() return clock end} end,
 gs=object({GetFullName=function() return 'GameState @WORLD@PersistentLevel.GS' end})}
'''


def gate(ident, team, passable, x):
    access = f'passable="{passable}",' if passable else ''
    return (f'{{id="{ident}",team={team},power_group="G{team}",{access}position_cm={{{x},0,100}},'
            f'yaw_degrees=0,half_size_cm={{300,200}}}}')


def module():
    source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
    return re.search(r'-- FORCE_FIELD_ACCESS_BEGIN\n(.*?)-- FORCE_FIELD_ACCESS_END', source, re.S).group(1)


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

        def step():
            tick(self.fakes.gs, self.fakes.pc)
            self.fakes.tick()
        return step

    def test_an_all_field_stops_blocking_on_the_client(self):
        step = self.start([gate('T2Object77', 1, 'all', 0)], [self.field(0, 0, 1, {'name': 'f77'})])
        step()
        step()  # Once per field.
        self.assertEqual(self.lines(), ['collision f77 0', 'FORCE_FIELD_ACCESS|gate=T2Object77|passable=all'])

    def test_team_enemy_and_none_follow_the_hosts_rule_for_this_player(self):
        fields = [self.field(0, 0, 1, {'name': 'team'}), self.field(1000, 0, 1, {'name': 'enemy'}),
                  self.field(2000, 0, 1, {'name': 'none'}), self.field(3000, 0, 1, {'name': 'plain'})]
        step = self.start([gate('A', 1, 'team', 0), gate('B', 1, 'enemy', 1000), gate('C', 1, 'none', 2000),
                           gate('D', 1, None, 3000)], fields)
        step()
        self.assertEqual(self.lines(), ['ignore c1 team true', 'FORCE_FIELD_ACCESS|gate=A|passable=team',
                                        'ignore c1 plain true', 'FORCE_FIELD_ACCESS|gate=D|passable=team'])
        # Respawned on the other team: the old capsule is gone; the new one passes only the enemy-only field.
        self.fakes.respawn(2, 'c2')
        start = len(self.lines())
        step()
        step()
        self.assertEqual(self.lines()[start:], ['ignore c2 enemy true', 'FORCE_FIELD_ACCESS|gate=B|passable=enemy'])

    def test_a_team_change_on_the_same_capsule_takes_the_pass_back(self):
        step = self.start([gate('A', 1, 'team', 0)], [self.field(0, 0, 1, {'name': 'f'})])
        step()
        self.lua.execute('return function(f) f.respawn(2,"c1") end')(self.fakes)
        step()
        self.assertEqual(self.lines()[-1], 'ignore c1 f false')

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
        self.assertRegex(source, r'local function observe_markers\(pc,ps,gs\)\n(?: .*\n)*? mirror_field_access\(gs,pc\)\n')
        entry = (ROOT / 'client_entry.py').read_text(encoding='utf-8')
        self.assertIn('  row.shield_access=gates\n', entry)


if __name__ == '__main__':
    unittest.main()
