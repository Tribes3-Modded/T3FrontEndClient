"""A map row naming a pack cue plays the cue's own graph (T3FrontEndClient#943, pack-cue-graph-player)."""
import json
import re
from pathlib import Path
import unittest

try:
    from lupa.lua54 import LuaRuntime
except ImportError:  # pragma: no cover - CI installs lupa
    LuaRuntime = None

import client_entry
from test_map_sound_player import FAKES, PLAYER, SOURCE as SOURCE_LUA

ROOT_DIR = Path(__file__).parent

ASSET = '/Game/Community/SoundPacks/TA/ENV/AUD_ENV_Demo/SW_{0}.SW_{0}'
DEFAULTS = {'cue': {'VolumeMultiplier': 0.75, 'PitchMultiplier': 1.0, 'MaxConcurrentPlayCount': 16},
            'wave': {'Volume': 0.75, 'Pitch': 1.0},
            'looping': {'bLoopIndefinitely': True, 'LoopCountMin': 1000000.0, 'LoopCountMax': 1000000.0},
            'modulator': {'VolumeMin': 0.95, 'VolumeMax': 1.05, 'PitchMin': 0.95, 'PitchMax': 1.05},
            'random': {'bRandomizeWithoutReplacement': True},
            'attenuation': {'RadiusMin': 400.0, 'RadiusMax': 4000.0, 'bAttenuate': True, 'bSpatialize': True,
                            'dBAttenuationAtMax': -60.0},
            'delay': {}, 'mixer': {}, 'concatenator': {}}


def wave(name):
    return {'kind': 'wave', 'wave': f'AUD_ENV_Demo.{name}', 'asset': ASSET.format(name)}


def node(kind, *children, **properties):
    return {'kind': kind, 'properties': properties, 'children': list(children)}


def cracking():
    """Tatarus' tree cracking: forever wait 120-1000 s, pick one of 5, play it once."""
    return {'id': 'AUD_ENV_Demo.Cues.A_CUE_Cracking', 'properties': {'VolumeMultiplier': 0.7},
            'graph': node('attenuation', node('looping', node('modulator', node(
                'delay', node('random', *(wave(f'Crack_{i}') for i in range(1, 6)), Weights=[1.0] * 5),
                DelayMin=120.0, DelayMax=1000.0), PitchMin=0.5, PitchMax=0.5, VolumeMin=0.8, VolumeMax=0.8)),
                DistanceAlgorithm='ATTENUATION_Linear', RadiusMin=1000.0, RadiusMax=3000.0)}


DURATIONS = {ASSET.format(name): 2.0 for name in ['Hum', 'Left', 'Right'] + [f'Crack_{i}' for i in range(1, 6)]}


def plan(event):
    return client_entry.pack_cue_plan(event, DEFAULTS, DURATIONS)


class PlanTests(unittest.TestCase):
    def test_guard_a_cue_compiles_with_its_saved_values_and_the_class_defaults(self):
        # Guard for pack-cue-graph-player (#943): saved values win, the pack's class defaults fill the rest.
        compiled = plan(cracking())
        self.assertEqual((compiled['v'], compiled['p'], compiled['max']), (0.7, 1.0, 16))
        att = compiled['root']
        self.assertEqual((att['k'], att['m'], att['r'], att['on'], att['spatial']), ('att', 'linear', [1000.0, 3000.0], True, True))
        loop = att['c']
        self.assertEqual((loop['k'], loop['n']), ('loop', -1))
        modulator = loop['c']
        self.assertEqual((modulator['v'], modulator['p']), ([0.8, 0.8], [0.5, 0.5]))
        delay = modulator['c']
        self.assertEqual((delay['k'], delay['lo'], delay['hi']), ('delay', 120.0, 1000.0))
        pick = delay['c']
        self.assertEqual((pick['k'], pick['w'], pick['norep']), ('rand', [1.0] * 5, True))
        self.assertEqual(pick['c'][0], {'k': 'wave', 'a': ASSET.format('Crack_1'), 'd': 2.0, 'tp': 1.0, 'hold': False})

    def test_a_wave_a_looping_node_replays_back_to_back_is_held(self):
        hum = {'id': 'AUD_ENV_Demo.Cues.Hum', 'properties': {}, 'graph': node('looping', node('modulator', wave('Hum')))}
        self.assertTrue(plan(hum)['root']['c']['c']['hold'])
        gap = {'id': 'x', 'properties': {}, 'graph': node('looping', node('concatenator', wave('Hum')))}
        self.assertFalse(plan(gap)['root']['c']['c'][0]['hold'])

    def test_a_counted_loop_keeps_its_counts(self):
        event = {'id': 'x', 'properties': {}, 'graph': node('looping', wave('Hum'), bLoopIndefinitely=False,
                                                              LoopCountMin=2.0, LoopCountMax=2.0)}
        self.assertEqual(plan(event)['root']['n'], [2.0, 2.0])

    def test_an_unknown_node_or_a_missing_wave_leaves_the_cue_to_todays_path(self):
        self.assertIsNone(plan({'id': 'x', 'properties': {}, 'graph': node('looping', node('soundnodefuture', wave('Hum')))}))
        self.assertIsNone(plan({'id': 'x', 'properties': {}, 'graph': wave('Missing')}))
        self.assertIsNone(client_entry.pack_cue_plan(cracking(), {}, DURATIONS))  # no class defaults

    def test_guard_a_looping_random_of_several_choices_plays_once_and_picks_again(self):
        # Guard for pack-cue-graph-player (#943): 'hold' follows the Map Tool's import rule exactly; a looping Random
        # of several choices is played once per pass (picked again), one of a single choice is held.
        several = {'id': 'x', 'properties': {}, 'graph': node('looping', node('random', wave('Left'), wave('Right'),
                                                                                   Weights=[1.0, 1.0]))}
        self.assertEqual([w['hold'] for w in plan(several)['root']['c']['c']], [False, False])
        one = {'id': 'x', 'properties': {}, 'graph': node('looping', node('random', wave('Left'), Weights=[1.0]))}
        self.assertTrue(plan(one)['root']['c']['c'][0]['hold'])

    def test_guard_a_cue_without_a_plan_says_why_and_the_map_names_it_once(self):
        # Guard for pack-cue-graph-player (#943): nothing is left out unnamed; one MAP_SOUND_CUE_PLANS line per map
        # counts the rows not played, by reason, and the nodes played through.
        for graph, reason in ((node('soundnodefuture', wave('Hum')), 'node:soundnodefuture'),
                              ({'kind': 'SoundNodeMixer', 'note': 'Node is outside this package.'}, 'node:SoundNodeMixer'),
                              (node('attenuation', None), 'empty_input'),
                              (wave('Missing'), 'wave_without_asset_or_length')):
            why = set()
            self.assertIsNone(client_entry.pack_cue_plan({'id': 'x', 'properties': {}, 'graph': graph}, DEFAULTS,
                                                         DURATIONS, why))
            self.assertIn(reason, why)
        import inspect
        text = inspect.getsource(client_entry._map_sound_calls)
        self.assertIn("MAP_SOUND_CUE_PLANS|map={map_id}|rows={len(cue_rows)}|cues={len(used)}", text)
        self.assertIn("|not_played=", text)
        self.assertIn("|not_modelled=", text)

    def test_guard_only_a_pack_with_class_defaults_gives_plans(self):
        # Guard for pack-cue-graph-player (#943): an older pack (no node_defaults) keeps today's event table and no
        # plans, so a Starter never plays a modulator or a wave with values the pack does not carry.
        import inspect
        text = inspect.getsource(client_entry.packaged_sounds)
        self.assertIn("isinstance(document.get('node_defaults'), dict)", text)
        self.assertIn("pack_cue_plan(event, document['node_defaults'], durations, why)", text)


RUNNER = r'''
resumes=0
local resume=coroutine.resume
coroutine.resume=function(...) resumes=resumes+1;return resume(...) end
gs.HasMatchEnded=function() return ended==true end
local rolls={}
math.random=function(a,b)
    local r=table.remove(rolls,1) or 0.5
    if a then return a+math.floor(r*(b-a+1)) end
    return r
end
function roll(...) for _,r in ipairs({...}) do rolls[#rolls+1]=r end end
tick,clear=map_sound_player({valid=function(o) return type(o)=='table' end,
    report=function(line) reports[#reports+1]=line end},function(asset) return asset end)
function cue_row(id,event,x_cm) return {id=id,event=event,x=x_cm or 0,y=0,z=0,volume={1,1},pitch={1,1},mode='event'} end
function step(seconds) now=now+seconds;tick(gs,pc,descriptor) end
function live()
    local out={}
    for _,v in ipairs(spawned) do if v.playing then out[#out+1]=v.asset end end
    return table.concat(out,',')
end
'''


@unittest.skipUnless(LuaRuntime, 'Lua 5.4 test runtime required')
class PlayerTests(unittest.TestCase):
    def lua(self, plans, rows, body):
        runtime = LuaRuntime()
        runtime.execute(FAKES + PLAYER + RUNNER)
        runtime.execute('descriptor={map_sounds=' + client_entry.pack_lua(rows) + ',map_sound_plans='
                        + client_entry.pack_lua(plans) + '}')
        return runtime.execute(body)

    def test_guard_a_spot_cue_waits_plays_once_per_pass_and_picks_again(self):
        # Guard for pack-cue-graph-player (#943): Looping over Delay over Random repeats forever with a new wait
        # (the first included) and a new pick each pass, never the same crack twice in a round; each crack plays
        # once at the cue's volume x the modulator's x the distance fade (the wave's own is on its asset), and stops after its length.
        event = cracking()
        result = self.lua({event['id']: plan(event)}, [{'id': 'a', 'event': event['id'], 'x': 2000, 'y': 0, 'z': 0,
                                                       'volume': [1, 1], 'pitch': [1, 1], 'mode': 'event'}], r'''
        roll(0,0,0,0,0.5,0.0)    -- the row's volume and pitch, then each pass: modulator volume, pitch, delay (560 s), pick
        step(0)
        local first=#spawned     -- nothing yet: the first wait comes first
        step(560)
        local crack,volume,pitch=spawned[1].asset,spawned[1].volume,spawned[1].pitch
        step(3.9)                -- a 2 s wave at pitch 0.5 lasts 4 s
        local still=spawned[1].playing
        roll(0,0,0.0,0.0)        -- delay 120 s; the first crack is not picked again
        step(0.3)                -- updates come every 0.25 s
        local stopped=not spawned[1].playing
        step(120)
        return first,crack,volume,pitch,still,stopped,spawned[2].asset,#spawned
        ''')
        first, crack, volume, pitch, still, stopped, second, count = result
        self.assertEqual(first, 0)
        self.assertEqual(crack, ASSET.format('Crack_1'))
        self.assertAlmostEqual(volume, 0.7 * 0.8 * 0.5)  # distance 2000 in 1000-3000: half; the wave's own on its asset
        self.assertAlmostEqual(pitch, 0.5)
        self.assertTrue(still)
        self.assertTrue(stopped)
        self.assertEqual((second, count), (ASSET.format('Crack_2'), 2))

    def test_a_held_loop_plays_one_component_and_returns_with_the_listener(self):
        hum = {'id': 'AUD_ENV_Demo.Cues.Hum', 'properties': {},
               'graph': node('attenuation', node('looping', wave('Hum')), RadiusMin=100.0, RadiusMax=1000.0,
                             DistanceAlgorithm='ATTENUATION_Linear')}
        result = self.lua({hum['id']: plan(hum)}, [{'id': 'h', 'event': hum['id'], 'x': 0, 'y': 0, 'z': 0,
                                                   'volume': [1, 1], 'pitch': [1, 1], 'mode': 'event'}], r'''
        step(0);step(10);step(10)
        local one=#spawned
        x=5000;step(1)
        local away=playing()
        x=0;step(1)
        return one,away,playing(),#spawned
        ''')
        self.assertEqual(result, (1, 0, 1, 2))

    def test_a_mixer_plays_together_and_its_loop_waits_for_both(self):
        both = {'id': 'AUD_ENV_Demo.Cues.Both', 'properties': {},
                'graph': node('looping', node('delay', node('mixer', wave('Left'), wave('Right'), InputVolume=[1.0, 0.5]),
                                              DelayMin=10.0, DelayMax=10.0))}
        result = self.lua({both['id']: plan(both)}, [{'id': 'm', 'event': both['id'], 'everywhere': True,
                                                     'volume': [1, 1], 'pitch': [1, 1], 'mode': 'event'}], r'''
        step(0);step(10)
        local together=live()
        step(2.1);step(9)
        local quiet=playing()
        step(1)
        return together,quiet,#spawned,spawned[2].volume
        ''')
        self.assertEqual(result[:3], (f"{ASSET.format('Left')},{ASSET.format('Right')}", 0, 4))
        self.assertAlmostEqual(result[3], 0.75 * 0.5)  # the wave's own 0.75 is on its asset

    def test_guard_the_waves_own_volume_and_pitch_are_left_to_the_asset(self):
        # Guard for pack-wave-gain-once (#943): the imported SoundWave carries its own Volume and Pitch (Map Tool
        # sound-pack-wave-gain) and the engine applies them; the plan must not carry them into the spawn as well.
        event = {'id': 'AUD_ENV_Demo.Cues.Hum', 'properties': {'VolumeMultiplier': 1.0}, 'graph': wave('Hum')}
        event['graph']['properties'] = {'Volume': 0.4, 'Pitch': 1.0}
        compiled = plan(event)
        self.assertNotIn('v', compiled['root'])
        rows = [{'id': 'h', 'event': event['id'], 'everywhere': True, 'volume': [1, 1], 'pitch': [1, 1], 'mode': 'event'}]
        self.assertAlmostEqual(self.lua({event['id']: compiled}, rows, 'step(0) return spawned[1].volume'), 1.0)

    def test_guard_cue_rows_ask_for_a_voice_below_the_games_own_sounds(self):
        # Guard for map-sound-priority (#945, #943): every wave a cue row plays asks at Priority 0.1, set before its
        # one Play restart, like the wave rows beside it.
        hum = {'id': 'AUD_ENV_Demo.Cues.Hum', 'properties': {},
               'graph': node('attenuation', node('looping', wave('Hum')), RadiusMin=100.0, RadiusMax=100000.0)}
        rows = [{'id': f'c{i}', 'event': hum['id'], 'x': 10 * i, 'y': 0, 'z': 0, 'volume': [1, 1], 'pitch': [1, 1],
                 'mode': 'event'} for i in range(16)]
        rows += [{'id': f'w{i}', 'choices': [{'asset': f'w{i}.wav', 'weight': 1, 'volume': 1, 'pitch': 1}],
                  'volume': [1, 1], 'pitch': [1, 1], 'x': 10 * i, 'y': 0, 'z': 0, 'inner': 100, 'outer': 100000,
                  'mode': 'continuous'} for i in range(16)]
        result = self.lua({hum['id']: plan(hum)}, rows, r'''
        step(0);step(1)
        local low,once=0,0
        for _,c in ipairs(spawned) do
            if c.played_priority==0.1 then low=low+1 end
            if c.replays==1 then once=once+1 end
        end
        return #spawned,low,once
        ''')
        self.assertEqual(result, (32, 32, 32))

    def test_guard_placed_rows_have_no_cue_cap_and_a_dropped_voice_returns(self):
        # Guard for pack-cue-graph-player (#943): 48 rows of one cue capped at 16 (Bella Omega's tree wind) each play
        # when the listener comes near them, and a voice the engine drops comes back while the listener stays.
        hum = {'id': 'AUD_ENV_Demo.Cues.Hum', 'properties': {'MaxConcurrentPlayCount': 16},
               'graph': node('attenuation', node('looping', wave('Hum')), RadiusMin=100.0, RadiusMax=1000.0)}
        rows = [{'id': f'r{i}', 'event': hum['id'], 'x': 5000 * i, 'y': 0, 'z': 0, 'volume': [1, 1],
                 'pitch': [1, 1], 'mode': 'event'} for i in range(48)]
        result = self.lua({hum['id']: plan(hum)}, rows, r'''
        local heard=0
        for i=0,47 do
            x=5000*i;step(1)
            if playing()==1 then heard=heard+1 end
        end
        for _,c in ipairs(spawned) do c.playing=false end  -- the engine drops every voice
        step(0.5)
        return heard,playing()
        ''')
        self.assertEqual(result, (48, 1))

    def test_a_counted_loop_plays_its_count_plus_the_first_pass(self):
        event = {'id': 'AUD_ENV_Demo.Cues.Twice', 'properties': {},
                 'graph': node('looping', node('delay', wave('Hum'), DelayMin=1.0, DelayMax=1.0),
                               bLoopIndefinitely=False, LoopCountMin=2.0, LoopCountMax=2.0)}
        rows = [{'id': 't', 'event': event['id'], 'everywhere': True, 'volume': [1, 1], 'pitch': [1, 1], 'mode': 'event'}]
        self.assertEqual(self.lua({event['id']: plan(event)}, rows, 'for _=1,200 do step(0.25) end return #spawned'), 3)

    def test_pitch_is_held_to_ues_range_and_a_sequence_keeps_its_input_volumes(self):
        event = {'id': 'AUD_ENV_Demo.Cues.Seq', 'properties': {},
                 'graph': node('modulator', node('concatenator', wave('Left'), wave('Right'), InputVolume=[1.0, 0.5]),
                               PitchMin=3.0, PitchMax=3.0, VolumeMin=1.0, VolumeMax=1.0)}
        rows = [{'id': 's', 'event': event['id'], 'everywhere': True, 'volume': [1, 1], 'pitch': [1, 1], 'mode': 'event'}]
        result = self.lua({event['id']: plan(event)}, rows, r'''
        step(0)
        local p1,v1=spawned[1].pitch,spawned[1].volume
        step(0.75)   -- 2 s at pitch 2.0 lasts 1 s
        local early=#spawned
        step(0.5)
        return p1,v1,early,#spawned,spawned[2].volume
        ''')
        self.assertAlmostEqual(result[0], 2.0)
        self.assertEqual(result[2:4], (1, 2))
        self.assertAlmostEqual(result[4], result[1] * 0.5)

    def test_guard_cue_voices_stop_at_the_match_end_and_a_map_change(self):
        # Guard for pack-cue-graph-player (#943): nothing of a cue plays on after the match or the map.
        hum = {'id': 'AUD_ENV_Demo.Cues.Hum', 'properties': {}, 'graph': node('looping', wave('Hum'))}
        rows = [{'id': 'h', 'event': hum['id'], 'everywhere': True, 'volume': [1, 1], 'pitch': [1, 1], 'mode': 'event'}]
        result = self.lua({hum['id']: plan(hum)}, rows, r'''
        step(0)
        local before=playing()
        ended=true;step(1)
        local at_end=playing()
        step(30)
        local after=#spawned
        ended=false;set_world(2);step(1)
        local new_map=playing()
        set_world(3);step(1)
        return before,at_end,after,new_map,spawned[2].playing
        ''')
        self.assertEqual(result, (1, 0, 1, 1, False))

    def test_waiting_cues_cost_nothing_between_their_due_times(self):
        # Bella Omega has 50 cue rows that loop over a delay: 50 waiting voices are not resumed between due times.
        event = cracking()
        event['properties']['MaxConcurrentPlayCount'] = 64  # a cap TA saves on some cues, so all 50 start
        rows = [{'id': f'r{i}', 'event': event['id'], 'x': 0, 'y': 0, 'z': 0, 'volume': [1, 1], 'pitch': [1, 1],
                 'mode': 'event'} for i in range(50)]
        result = self.lua({event['id']: plan(event)}, rows, r'''
        step(0)
        local started=resumes
        for _=1,400 do step(0.25) end     -- 100 s, all waiting (the shortest wait is 120 s)
        return started,resumes-started,#spawned
        ''')
        self.assertEqual(result, (50, 0, 0))


if __name__ == '__main__':
    unittest.main()
