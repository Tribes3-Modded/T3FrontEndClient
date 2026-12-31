"""Guards for the Starter half of Tribes 2 lightning storms (T3BackEndServer#1283)."""
from hashlib import sha256
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest

try:
    from lupa.lua54 import LuaRuntime
except ImportError:  # pragma: no cover - CI installs lupa
    LuaRuntime = None

import client_entry
from client_preparation import MAP_SOUNDS_STAGED
from tools.match_runtime_files import RELEASE_ONLY, required

ROOT = Path(__file__).parent
LIGHTNING_LUA = (ROOT / 'runtime-fixes' / 'lightning_client.lua').read_text(encoding='utf-8')
BOUNDARY_LUA = (ROOT / 'runtime-fixes' / 'mission_boundary_warning.lua').read_text(encoding='utf-8')

HARNESS = r'''
function FName(s) return {__fname = s, ToString = function(self) return self.__fname end} end

local function make_env(opts)
    opts = opts or {}
    local clock = opts.start_time or 10.0
    local reports, actors, sounds_2d, sounds_3d, timers = {}, {}, {}, {}, {}
    local next_id = 0
    local current_world = opts.world or {addr = 1001, name = 'World /Game/Maps/Community/Test/Test.Test'}
    local current_cam = opts.cam or {X = 0, Y = 0, Z = 1000}

    local function wrap_world(w)
        return {
            GetAddress = function() return w.addr end,
            GetFullName = function() return w.name end,
        }
    end

    local function make_pc(w)
        return {
            GetFullName = function() return 'ValPlayerController ' .. w.name .. ':PersistentLevel.ValPlayerController_0' end,
            GetWorld = function() return wrap_world(w) end,
            IsLocalPlayerController = function() return true end,
            HasAuthority = function() return false end,
            PlayerCameraManager = {
                GetCameraLocation = function() return {X = current_cam.X, Y = current_cam.Y, Z = current_cam.Z} end,
            },
        }
    end

    local function make_gs(w)
        return {
            GetWorld = function() return wrap_world(w) end,
            GetFullName = function() return 'ValGameState ' .. w.name .. ':PersistentLevel.ValGameState_0' end,
        }
    end

    local function make_dmi(idx)
        local dmi = {
            __alive = true,
            vectors = {},
            scalars = {},
            GetFullName = function() return 'MaterialInstanceDynamic /Engine/Transient.DMI_' .. idx end,
            SetVectorParameterValue = function(self, name, val)
                self.vectors[name:ToString()] = val
            end,
            SetScalarParameterValue = function(self, name, val)
                self.scalars[name:ToString()] = val
            end,
        }
        return dmi
    end

    local function make_ism(idx)
        local comp = {
            __alive = true,
            collision_enabled = nil,
            channels = {},
            cast_shadow = true,
            visible = true,
            mesh = nil,
            material = nil,
            instances = {},
            updates = 0,
            dirty_flushes = 0,
            GetFullName = function() return 'InstancedStaticMeshComponent /Engine/Transient.ISM_' .. idx end,
            SetCollisionEnabled = function(self, v) self.collision_enabled = v end,
            SetCollisionResponseToChannel = function(self, ch, resp) self.channels[ch] = resp end,
            SetCastShadow = function(self, v) self.cast_shadow = v end,
            SetVisibility = function(self, v) self.visible = v end,
            SetStaticMesh = function(self, m) self.mesh = m; return true end,
            SetMaterial = function(self, slot, mat) self.material = mat end,
            AddInstance = function(self, xf, world_space)
                if opts.fail_add_instance then error('add_instance_unverified') end
                self.instances[#self.instances + 1] = {xf = xf, world = world_space}
                return #self.instances - 1
            end,
            UpdateInstanceTransform = function(self, i, xf, world_space, dirty, teleport)
                if opts.fail_update_instance then error('update_instance_unverified') end
                self.updates = self.updates + 1
                if dirty then self.dirty_flushes = self.dirty_flushes + 1 end
                self.instances[i + 1] = {xf = xf, world = world_space}
                return true
            end,
        }
        return comp
    end

    local gameplay = {
        __alive = true,
        SpawnSound2D = function(_, world, sound, vol, pitch)
            sounds_2d[#sounds_2d + 1] = {sound = sound.path, volume = vol, pitch = pitch, at = clock}
            return {__alive = true}
        end,
        SpawnSoundAtLocation = function(_, world, sound, loc, rot, vol, pitch)
            sounds_3d[#sounds_3d + 1] = {sound = sound.path, loc = loc, volume = vol, pitch = pitch, at = clock}
            return {__alive = true}
        end,
    }

    local mat_lib = {
        __alive = true,
        CreateDynamicMaterialInstance = function(_, comp, parent)
            next_id = next_id + 1
            return make_dmi(next_id)
        end,
    }

    local function valid(o) return type(o) == 'table' and o.__alive ~= false end

    local seed = 42
    local function det_rng()
        seed = (seed * 1103515245 + 12345) % 2147483648
        return seed / 2147483648.0
    end

    local env = {
        valid = valid,
        report = function(msg) reports[#reports + 1] = msg end,
        scope = function() if opts.fail_scope then error('scope_lost') end end,
        rng = opts.rng or det_rng,
        now = function() return clock end,
        schedule = function(ms, fn) timers[#timers + 1] = {ms = ms, fn = fn} end,
        load_asset = function(path)
            if opts.missing_assets and opts.missing_assets[path] then return nil end
            return {__alive = true, path = path}
        end,
        load_class = function(path)
            if opts.missing_classes and opts.missing_classes[path] then return nil end
            return {__alive = true, path = path}
        end,
        find_object = function(path)
            if path == '/Script/Engine.Default__GameplayStatics' then return gameplay end
            if path == '/Script/Engine.Default__KismetMaterialLibrary' then return mat_lib end
            return {__alive = true, path = path}
        end,
        spawn_actor = function()
            if opts.fail_spawn then error('spawn_unverified') end
            next_id = next_id + 1
            local aid = next_id
            local a = {
                __alive = true,
                bReplicates = false,
                collision_enabled = true,
                destroyed = false,
                components = {},
                GetAddress = function() return 5000 + aid end,
                GetFullName = function() return 'Actor /Engine/Transient.LightningActor_' .. aid end,
                SetActorEnableCollision = function(self, v) self.collision_enabled = v end,
                AddComponentByClass = function(self)
                    next_id = next_id + 1
                    local c = make_ism(next_id)
                    self.components[#self.components + 1] = c
                    return c
                end,
                K2_DestroyActor = function(self)
                    self.destroyed = true
                    self.__alive = false
                end,
            }
            actors[#actors + 1] = a
            return a
        end,
        get_context = function()
            lookups = (lookups or 0) + 1
            return wrap_world(current_world), make_pc(current_world)
        end,
        max_live_strikes = opts.max_live_strikes,
        max_strips_per_strike = opts.max_strips_per_strike,
    }

    local function step(dt_s)
        clock = clock + dt_s
        local pending = timers
        timers = {}
        for _, t in ipairs(pending) do t.fn() end
    end

    local function set_world(addr, name)
        current_world = {addr = addr, name = name}
    end

    return {
        env = env, reports = reports, actors = actors,
        sounds_2d = sounds_2d, sounds_3d = sounds_3d, timers = function() return timers end,
        step = step, set_world = set_world,
        pc = function() return make_pc(current_world) end,
        gs = function() return make_gs(current_world) end,
    }
end

local function sample_bolt()
    return {
        count = 3, major_nodes = 10, major_angle_deg = 30,
        minor_nodes = 4, minor_angle_deg = 15,
        split_chance = 0.3, split_angle_deg = {20, 40},
        split_length = {0.5, 1.5}, split_width = 0.3,
        start_spread_s = {0.0, 0.25}, life_s = 1.0,
        fade_start_s = 0.2, strike_life_s = 1.6,
    }
end

local function sample_descriptor(opts)
    opts = opts or {}
    local storm = {
        id = opts.storm_id or '162',
        center_cm = {0, 0, 30000},
        size_cm = {50000, 50000, 30000},
        strikes_per_minute = 12,
        strike_width_cm = 262.5,
        chance_to_hit_target = 0.5,
        strike_radius_cm = 2100,
        bolt_start_radius_cm = 2100,
        strike_damage = 0.4,
        color = {1, 1, 1, 1},
        fade_color = {0.1, 0.1, 1, 1},
        use_fog = true,
        strike_cue = opts.strike_cue == nil and 'lightning_strike' or opts.strike_cue,
        thunder_cue = opts.thunder_cue == nil and 'lightning_thunder' or opts.thunder_cue,
        bolt = nil,
    }
    local lightning = {
        format = 1,
        storms = {storm},
    }
    if not opts.no_bolt then
        storm.bolt = sample_bolt()
        lightning.bolt_material = '/Game/Community/Stonehenge/Lightning/M_LightningBolt.M_LightningBolt'
        lightning.bolt_texture = '/Game/Community/Stonehenge/Lightning/T_LightningBolt.T_LightningBolt'
    end
    local cues = opts.no_cues and nil or {
        lightning_strike = {
            id = 'lightning_strike',
            choices = {{asset = '/Game/Community/SoundPacks/T2/ENV/SW_lightning_impact.SW_lightning_impact', weight = 1, volume = 1, pitch = 1}},
            volume = {1, 1}, pitch = {1, 1}, inner = 2100, outer = 15750,
        },
        lightning_thunder = {
            id = 'lightning_thunder',
            choices = {
                {asset = '/Game/Community/SoundPacks/T2/ENV/SW_ctmelody1.SW_ctmelody1', weight = 2, volume = 1, pitch = 1},
                {asset = '/Game/Community/SoundPacks/T2/ENV/SW_ctmelody2.SW_ctmelody2', weight = 2, volume = 1, pitch = 1},
            },
            volume = {1, 1}, pitch = {1, 1}, everywhere = true,
            delay = {speed_m_s = 346.5, horizontal = true},
        },
    }
    return {name = 'Stonehenge_nef', lightning = lightning, lightning_cues = cues}
end
'''


@unittest.skipUnless(LuaRuntime, 'Lua 5.4 test runtime required')
class LightningClientLuaTests(unittest.TestCase):
    def run_lua(self, body):
        lua = LuaRuntime()
        loader = lua.execute('return function(src) return assert(load(src))() end')
        api = loader(LIGHTNING_LUA)
        lua.globals().LIGHTNING = api
        return lua.execute(HARNESS + '\n' + body)

    def test_map_without_lightning_does_nothing(self):
        self.run_lua(r'''
            local h = make_env()
            local svc = LIGHTNING(h.env)
            assert(svc.sync(h.gs(), h.pc(), {name = 'Drydock'}) == false)
            assert(svc.receive(h.pc(), '1|1|162|100|200|300|none|0|0') == false)
            assert(#h.actors == 0 and #h.timers() == 0 and #h.reports == 0)
            local st = svc.state()
            assert(st.timer_running == false and st.live_count == 0)
        ''')

    def test_bad_storm_table_disables_only_lightning_once(self):
        self.run_lua(r'''
            local h = make_env()
            local svc = LIGHTNING(h.env)
            local bad = {name = 'BadMap', lightning = {format = 99, storms = {}}}
            assert(svc.sync(h.gs(), h.pc(), bad) == false)
            assert(svc.sync(h.gs(), h.pc(), bad) == false)
            assert(#h.reports == 1 and h.reports[1]:find('LIGHTNING_DISABLED|map=BadMap|reason=lightning_format', 1, true))
            assert(svc.receive(h.pc(), '1|1|162|0|0|0|none|0|0') == false)
        ''')

    def test_cue_id_up_to_128_chars_accepted(self):
        self.run_lua(r'''
            local d = sample_descriptor({strike_cue = string.rep('a', 128), thunder_cue = string.rep('b', 128)})
            local clean, why = LIGHTNING.validate(d.lightning)
            assert(clean ~= nil, tostring(why))
            local bad = sample_descriptor({strike_cue = string.rep('a', 129)})
            local c2, w2 = LIGHTNING.validate(bad.lightning)
            assert(c2 == nil and w2 == 'storm_strike_cue')
        ''')

    def test_bad_repeated_and_unknown_storm_messages_dropped(self):
        self.run_lua(r'''
            local h = make_env()
            local svc = LIGHTNING(h.env)
            assert(svc.sync(h.gs(), h.pc(), sample_descriptor()) == true)
            assert(svc.receive(h.pc(), '2|1|162|0|0|0|none|0|0') == false)
            assert(svc.receive(h.pc(), '1|1|162|0|0|0|bogus|0|0') == false)
            assert(svc.receive(h.pc(), '1|1|999|0|0|0|none|0|0') == false)
            assert(#h.actors == 0)
            assert(svc.receive(h.pc(), '1|5|162|100|200|300|player|7|1') == true)
            assert(#h.actors == 1)
            -- Repeated or older sequence numbers are dropped.
            assert(svc.receive(h.pc(), '1|5|162|100|200|300|none|0|0') == false)
            assert(svc.receive(h.pc(), '1|4|162|100|200|300|none|0|0') == false)
            assert(#h.actors == 1)
        ''')

    def test_storm_without_bolt_draws_nothing_but_plays_sounds(self):
        self.run_lua(r'''
            local h = make_env({cam = {X = 0, Y = 0, Z = 0}})
            local svc = LIGHTNING(h.env)
            assert(svc.sync(h.gs(), h.pc(), sample_descriptor({no_bolt = true})) == true)
            assert(svc.receive(h.pc(), '1|1|162|34650|0|99999|none|0|0') == true)
            -- Zero bolt actors spawned.
            assert(#h.actors == 0)
            -- Outside 15750 cm outer radius: strike 3D sound is silent, thunder queued for 346.5m / 346.5 = 1.0s.
            assert(#h.sounds_3d == 0)
            assert(#h.sounds_2d == 0)
            h.step(0.5)
            assert(#h.sounds_2d == 0)
            h.step(0.6)
            assert(#h.sounds_2d == 1)
            -- Within 2100 cm in 3D: strike 3D sound plays at full volume, thunder <= 0.03s plays immediately.
            assert(svc.receive(h.pc(), '1|2|162|500|0|500|none|0|0') == true)
            assert(#h.sounds_3d == 1 and h.sounds_3d[1].volume == 1.0)
            assert(#h.sounds_2d == 2)
        ''')

    def test_bolt_ends_at_message_point_and_local_actor_is_noncolliding_shadowless(self):
        self.run_lua(r'''
            local h = make_env({cam = {X = 0, Y = 0, Z = 1000}})
            local d = sample_descriptor()
            local clean = LIGHTNING.validate(d.lightning)
            local bolts = LIGHTNING.build_strike_bolts(clean.storms[1], {1234, -567, 890})
            assert(#bolts == 3)
            for _, b in ipairs(bolts) do
                local last = b.major[#b.major]
                assert(last[1] == 1234 and last[2] == -567 and last[3] == 890)
                local first = b.major[1]
                assert(first[3] == 45000) -- center_cm.z (30000) + size_cm.z/2 (15000)
                assert(math.abs(first[1] - 1234) <= 2100.01 and math.abs(first[2] + 567) <= 2100.01)
            end
            local svc = LIGHTNING(h.env)
            assert(svc.sync(h.gs(), h.pc(), d) == true)
            assert(svc.receive(h.pc(), '1|1|162|1234|-567|890|none|0|0') == true)
            assert(#h.actors == 1)
            local a = h.actors[1]
            assert(a.collision_enabled == false)
            assert(a.bReplicates == false)
            assert(#a.components == 3)
            for _, c in ipairs(a.components) do
                assert(c.collision_enabled == 0)
                assert(c.cast_shadow == false)
                for ch = 0, 31 do
                    assert(c.channels[ch] == 0, 'channel ' .. ch)
                end
            end
        ''')

    def test_flicker_rerolls_until_fade_then_stops_and_expires_cleanly(self):
        self.run_lua(r'''
            local h = make_env({cam = {X = 0, Y = 0, Z = 1000}})
            local svc = LIGHTNING(h.env)
            assert(svc.sync(h.gs(), h.pc(), sample_descriptor({no_cues = true})) == true)
            assert(svc.receive(h.pc(), '1|1|162|500|0|0|none|0|0') == true)
            local comps = h.actors[1].components
            -- Advance past max start_spread_s (0.25) in 33ms steps while still pre-fade.
            for _ = 1, 9 do h.step(0.033) end
            local updates_before_fade = 0
            for _, c in ipairs(comps) do
                updates_before_fade = updates_before_fade + c.updates
                assert(c.dirty_flushes > 0)
            end
            assert(updates_before_fade > 0, 'expected 33ms flicker updates before fade')
            -- Advance well into fade (> 0.25 + 0.25s = 0.50s).
            for _ = 1, 10 do h.step(0.033) end
            local updates_in_fade = 0
            for _, c in ipairs(comps) do updates_in_fade = updates_in_fade + c.updates end
            -- Advance another 0.20s inside fade: no more flicker updates should happen.
            for _ = 1, 6 do h.step(0.033) end
            local updates_later_fade = 0
            for _, c in ipairs(comps) do
                updates_later_fade = updates_later_fade + c.updates
                assert(c.material.vectors.BoltColor.B == 1 and c.material.vectors.BoltColor.R < 0.2)
            end
            assert(updates_later_fade == updates_in_fade, 'flicker must stop once fading')
            -- Advance past strike_life_s (1.6s): actor destroyed, timer stops, zero objects kept.
            for _ = 1, 35 do h.step(0.033) end
            assert(h.actors[1].destroyed == true)
            local st = svc.state()
            assert(st.live_count == 0 and st.thunder_count == 0 and st.timer_running == false)
        ''')

    def test_unverified_calls_fail_quietly_once_and_keep_sounds_running(self):
        self.run_lua(r'''
            -- Case 1: AddInstance fails -> bolt disabled once, sounds still play.
            local h1 = make_env({cam = {X = 0, Y = 0, Z = 0}, fail_add_instance = true})
            local s1 = LIGHTNING(h1.env)
            assert(s1.sync(h1.gs(), h1.pc(), sample_descriptor()) == true)
            assert(s1.receive(h1.pc(), '1|1|162|500|0|0|none|0|0') == true)
            assert(s1.receive(h1.pc(), '1|2|162|500|0|0|none|0|0') == true)
            assert(#h1.actors == 1 and h1.actors[1].destroyed == true)
            assert(#h1.reports == 1 and h1.reports[1]:find('LIGHTNING_BOLT_UNAVAILABLE', 1, true))
            assert(#h1.sounds_3d == 2 and #h1.sounds_2d == 2)

            -- Case 2: UpdateInstanceTransform fails -> flicker falls back once, bolt stays alive.
            local h2 = make_env({cam = {X = 0, Y = 0, Z = 0}, fail_update_instance = true})
            local s2 = LIGHTNING(h2.env)
            assert(s2.sync(h2.gs(), h2.pc(), sample_descriptor({no_cues = true})) == true)
            assert(s2.receive(h2.pc(), '1|1|162|500|0|0|none|0|0') == true)
            for _ = 1, 10 do h2.step(0.033) end
            assert(#h2.reports == 1 and h2.reports[1]:find('LIGHTNING_FLICKER_UNAVAILABLE', 1, true))
            assert(h2.actors[1].destroyed == false)
        ''')

    def test_map_change_clears_strikes_thunder_and_seq(self):
        self.run_lua(r'''
            local h = make_env({cam = {X = 0, Y = 0, Z = 0}})
            local svc = LIGHTNING(h.env)
            local d = sample_descriptor()
            assert(svc.sync(h.gs(), h.pc(), d) == true)
            assert(svc.receive(h.pc(), '1|7|162|34650|0|0|none|0|0') == true)
            assert(#h.actors == 1 and svc.state().thunder_count == 1 and svc.state().last_seq == 7)
            -- Switch to a new world: destroys old strike, drops thunder, resets seq.
            h.set_world(2002, 'World /Game/Maps/Community/Minotaur/Minotaur.Minotaur')
            assert(svc.sync(h.gs(), h.pc(), d) == true)
            assert(h.actors[1].destroyed == true)
            assert(svc.state().live_count == 0 and svc.state().thunder_count == 0 and svc.state().last_seq == 0)
            -- seq=1 in the new world is accepted.
            assert(svc.receive(h.pc(), '1|1|162|500|0|0|none|0|0') == true)
            assert(#h.actors == 2)
        ''')

    def test_strip_and_live_strike_caps(self):
        self.run_lua(r'''
            -- Strip cap 512 holds even under extreme bolt settings.
            local d = sample_descriptor()
            d.lightning.storms[1].bolt.split_chance = 1.0
            d.lightning.storms[1].bolt.count = 8
            local clean = LIGHTNING.validate(d.lightning)
            local bolts = LIGHTNING.build_strike_bolts(clean.storms[1], {0, 0, 0}, function() return 0.1 end)
            local total = 0
            for _, b in ipairs(bolts) do total = total + b.strip_count end
            assert(total <= LIGHTNING.MAX_STRIPS_PER_STRIKE, 'strip cap exceeded: ' .. total)

            -- Live-strike cap (18 default; tested with 3 for speed): oldest destroyed first.
            local h = make_env({max_live_strikes = 3})
            local svc = LIGHTNING(h.env)
            assert(svc.sync(h.gs(), h.pc(), sample_descriptor({no_cues = true})) == true)
            for seq = 1, 5 do
                assert(svc.receive(h.pc(), '1|' .. seq .. '|162|100|0|0|none|0|0') == true)
            end
            assert(svc.state().live_count == 3)
            assert(h.actors[1].destroyed == true and h.actors[2].destroyed == true)
            assert(h.actors[3].destroyed == false and h.actors[5].destroyed == false)
        ''')

    def test_a_failed_step_removes_the_bolts_and_the_next_strike_works(self):
        self.run_lua(r'''
            local opts = {cam = {X = 0, Y = 0, Z = 0}}
            local h = make_env(opts)
            local svc = LIGHTNING(h.env)
            local d = sample_descriptor({no_cues = true})
            assert(svc.sync(h.gs(), h.pc(), d) == true)
            assert(svc.receive(h.pc(), '1|1|162|500|0|0|none|0|0') == true)
            opts.fail_scope = true
            h.step(0.033)
            assert(h.actors[1].destroyed == true, 'no bolt may stay standing')
            assert(svc.state().timer_running == false and #h.timers() == 0)
            assert(#h.reports == 1 and h.reports[1]:find('LIGHTNING_STEP_ERROR|', 1, true))
            opts.fail_scope = false
            assert(svc.sync(h.gs(), h.pc(), d) == true)
            assert(svc.receive(h.pc(), '1|2|162|500|0|0|none|0|0') == true)
            h.step(0.033)
            assert(svc.state().live_count == 1 and svc.state().timer_running == true)
        ''')

    def test_a_bolt_that_cannot_be_spawned_leaves_the_sounds(self):
        self.run_lua(r'''
            local h = make_env({cam = {X = 0, Y = 0, Z = 0}, fail_spawn = true})
            local svc = LIGHTNING(h.env)
            assert(svc.sync(h.gs(), h.pc(), sample_descriptor()) == true)
            for seq = 1, 2 do assert(svc.receive(h.pc(), '1|' .. seq .. '|162|500|0|0|none|0|0') == true) end
            assert(#h.sounds_3d == 2 and #h.sounds_2d == 2)
            assert(#h.reports == 1 and h.reports[1]:find('LIGHTNING_BOLT_UNAVAILABLE|', 1, true))
        ''')

    def test_many_strikes_share_one_strikes_updates_per_step(self):
        self.run_lua(r'''
            local h = make_env({cam = {X = 0, Y = 0, Z = 0}})
            local svc = LIGHTNING(h.env)
            local d = sample_descriptor({no_cues = true})
            d.lightning.storms[1].bolt.start_spread_s = {0, 0}
            d.lightning.storms[1].bolt.fade_start_s = 1.0
            assert(svc.sync(h.gs(), h.pc(), d) == true)
            for seq = 1, 10 do assert(svc.receive(h.pc(), '1|' .. seq .. '|162|500|0|0|none|0|0') == true) end
            local function updates(actor)
                local n = 0
                for _, c in ipairs(actor.components) do n = n + c.updates end
                return n
            end
            h.step(0.033)
            local before = {}
            for i, a in ipairs(h.actors) do before[i] = updates(a) end
            h.step(0.033)
            local total = 0
            for i, a in ipairs(h.actors) do total = total + updates(a) - before[i] end
            assert(total > 0 and total <= LIGHTNING.MAX_STRIPS_PER_STRIKE, 'updates in one step: ' .. total)
            assert(updates(h.actors[10]) > before[10], 'the newest strike flickers')
        ''')

    def test_the_controller_is_looked_up_once_and_not_kept(self):
        self.run_lua(r'''
            local h = make_env({cam = {X = 0, Y = 0, Z = 0}})
            local svc = LIGHTNING(h.env)
            assert(svc.sync(h.gs(), h.pc(), sample_descriptor({no_cues = true})) == true)
            local held = setmetatable({}, {__mode = 'k'})
            do
                local pc = h.pc(); held[pc] = true
                assert(svc.receive(pc, '1|1|162|500|0|0|none|0|0') == true)
            end
            for _ = 1, 5 do h.step(0.033) end
            assert(lookups == nil, 'no search through all objects in a step')
            for _ = 1, 60 do h.step(0.033) end
            assert(svc.state().timer_running == false)
            collectgarbage(); collectgarbage()
            assert(next(held) == nil, 'the controller is let go with the last strike')
        ''')

    def test_missing_cue_leaves_bolt_and_reports_once(self):
        self.run_lua(r'''
            local h = make_env()
            local svc = LIGHTNING(h.env)
            local d = sample_descriptor()
            d.lightning_cues.lightning_strike = nil
            assert(svc.sync(h.gs(), h.pc(), d) == true)
            assert(svc.receive(h.pc(), '1|1|162|500|0|0|none|0|0') == true)
            assert(svc.receive(h.pc(), '1|2|162|500|0|0|none|0|0') == true)
            assert(#h.actors == 2)
            assert(#h.reports == 1 and h.reports[1]:find('LIGHTNING_SOUND_UNAVAILABLE|cue=lightning_strike', 1, true))
        ''')


    def test_strike_cue_non_linear_model_named_once(self):
        self.run_lua(r'''
            local h = make_env({cam = {X = 0, Y = 0, Z = 0}})
            local svc = LIGHTNING(h.env)
            local d = sample_descriptor({no_bolt = true})
            d.lightning_cues.lightning_strike.model = 'logarithmic'
            assert(svc.sync(h.gs(), h.pc(), d) == true)
            -- Two strikes within the outer distance: played linear, the model named once.
            assert(svc.receive(h.pc(), '1|1|162|500|0|500|none|0|0') == true)
            assert(svc.receive(h.pc(), '1|2|162|600|0|500|none|0|0') == true)
            assert(#h.sounds_3d == 2 and h.sounds_3d[1].volume == 1.0)
            local named = 0
            for _, line in ipairs(h.reports) do
                if line == 'MAP_SOUNDS_MODEL_LINEAR|model=logarithmic' then named = named + 1 end
            end
            assert(named == 1, 'model named ' .. named .. ' times')
        ''')

    def test_strike_cue_linear_model_not_named(self):
        self.run_lua(r'''
            local h = make_env({cam = {X = 0, Y = 0, Z = 0}})
            local svc = LIGHTNING(h.env)
            assert(svc.sync(h.gs(), h.pc(), sample_descriptor({no_bolt = true})) == true)
            assert(svc.receive(h.pc(), '1|1|162|500|0|500|none|0|0') == true)
            assert(#h.sounds_3d == 1)
            for _, line in ipairs(h.reports) do
                assert(not line:find('MAP_SOUNDS_MODEL_LINEAR', 1, true), line)
            end
        ''')

    def test_thunder_heard_at_cue_volume_at_any_distance(self):
        self.run_lua(r'''
            -- T2 thunder has no position, so a far strike and a near strike give the same thunder volume.
            local h = make_env({cam = {X = 0, Y = 0, Z = 0}})
            local svc = LIGHTNING(h.env)
            assert(svc.sync(h.gs(), h.pc(), sample_descriptor({no_bolt = true})) == true)
            assert(svc.receive(h.pc(), '1|1|162|500|0|500|none|0|0') == true)
            assert(#h.sounds_2d == 1)
            assert(svc.receive(h.pc(), '1|2|162|300000|0|0|none|0|0') == true)
            for _ = 1, 40 do h.step(0.5) end
            assert(#h.sounds_2d == 2, 'thunder played ' .. #h.sounds_2d)
            assert(h.sounds_2d[1].volume == h.sounds_2d[2].volume and h.sounds_2d[2].volume == 1.0)
            assert(#h.sounds_3d == 1, 'only the near strike sound is 3D')
            for _, line in ipairs(h.reports) do
                assert(not line:find('LIGHTNING_THUNDER_DISTANCE', 1, true), line)
            end
        ''')

    def test_thunder_cue_with_distance_still_2d_and_named_once(self):
        self.run_lua(r'''
            local h = make_env({cam = {X = 0, Y = 0, Z = 0}})
            local svc = LIGHTNING(h.env)
            local d = sample_descriptor({no_bolt = true})
            local t = d.lightning_cues.lightning_thunder
            t.everywhere = nil
            t.inner, t.outer = 10000, 640000
            assert(svc.sync(h.gs(), h.pc(), d) == true)
            -- Far strike: thunder waits for the delay, then plays 2D at the cue volume, not faded.
            assert(svc.receive(h.pc(), '1|1|162|300000|0|0|none|0|0') == true)
            assert(#h.sounds_2d == 0)
            for _ = 1, 40 do h.step(0.5) end
            assert(#h.sounds_2d == 1 and h.sounds_2d[1].volume == 1.0)
            assert(#h.sounds_3d == 0)
            -- Near strike: thunder at once, still one line.
            assert(svc.receive(h.pc(), '1|2|162|500|0|500|none|0|0') == true)
            assert(#h.sounds_2d == 2 and h.sounds_2d[2].volume == 1.0)
            local named = 0
            for _, line in ipairs(h.reports) do
                if line == 'LIGHTNING_THUNDER_DISTANCE|cue=lightning_thunder|played=2d' then named = named + 1 end
            end
            assert(named == 1, 'thunder distance named ' .. named .. ' times')
            assert(#h.actors == 0)
        ''')

    def test_mission_boundary_warning_routes_lightning_to_spectators_too(self):
        lua = LuaRuntime()
        lua.execute(r'''
            function FName(s) return {__s = s, ToString = function(self) return self.__s end} end
            hook_post = nil
            function RegisterHook(path, pre, post) hook_post = post; return 1, 2 end
            function ExecuteInGameThreadWithDelay() return 1 end
            local noticePath = '/Script/Engine.PlayerController:ClientMessage'
            local noticeFields = {{'S','StrProperty',0},{'Type','NameProperty',16},{'MsgLifeTime','FloatProperty',24}}
            function StaticFindObject(path)
                if path == noticePath then
                    return {
                        GetFullName = function() return 'Function ' .. path end,
                        ForEachProperty = function(_, cb)
                            for _, f in ipairs(noticeFields) do
                                cb({
                                    GetFullName = function() return f[2] .. ' ' .. path .. ':' .. f[1] end,
                                    GetOffset_Internal = function() return f[3] end,
                                })
                            end
                        end,
                    }
                end
                return nil
            end
        ''')
        factory = lua.execute(BOUNDARY_LUA)
        lua.execute('''
            got = {}
            world = {GetAddress=function() return 77 end, GetFullName=function() return "World T" end}
            ps = {GetWorld=function() return world end, GetAddress=function() return 88 end, GetFullName=function() return "PS" end}
            pc = {GetWorld=function() return world end, GetAddress=function() return 99 end, GetFullName=function() return "PC" end, IsLocalPlayerController=function() return true end, PlayerState=ps}
        ''')
        pc, ps = lua.globals().pc, lua.globals().ps
        env = lua.eval('''{
            valid=function(o) return type(o)=='table' end,
            scope=function() end,
            report=function() end,
            signature=function() end,
            boundary_warnings=false,
            lightningStrike=function(p, text, tag) got[#got+1] = {text=text, tag=tag} end,
        }''')
        refresh = factory(env)
        # Visuals-only spectator mode still receives T3LightningStrikeV1.
        refresh(pc, ps, True)
        lua.execute('''
            hook_post(
                {get = function() return pc end},
                {get = function() return '1|3|162|10|20|30|none|0|0' end},
                {get = function() return FName('T3LightningStrikeV1') end}
            )
            assert(#got == 1 and got[1].text == '1|3|162|10|20|30|none|0|0' and got[1].tag == 't3lightningstrikev1')
        ''')


class LightningClientEntryTests(unittest.TestCase):
    def test_map_sound_cues_resolves_strike_and_thunder_cues(self):
        doc = {
            'format': 1, 'set': 'T2', 'source_game': 'tribes2',
            'emitters': [], 'zones': [], 'triggers': [], 'not_carried': [],
            'cues': [
                {
                    'id': 'lightning_strike',
                    'sound': {'clip': 'fx/misc/lightning_impact.wav'},
                    'volume': [1.0, 1.0], 'pitch': [1.0, 1.0],
                    'distance': {'attenuate': True, 'spatial': True, 'model': 'linear',
                                 'inner_cm': 2100.0, 'outer_cm': 15750.0, 'lpf': None},
                },
                {
                    'id': 'lightning_thunder',
                    'sound': {'choices': [
                        {'clip': 'fx/environment/ctmelody1.wav', 'weight': 2, 'volume': 1.0, 'pitch': 1.0},
                        {'clip': 'fx/environment/ctmelody2.wav', 'weight': 2, 'volume': 1.0, 'pitch': 1.0},
                    ]},
                    'volume': [1.0, 1.0], 'pitch': [1.0, 1.0], 'distance': None,
                    'delay': {'speed_m_s': 346.5, 'horizontal': True},
                },
            ],
        }
        waves = {
            'audio/fx/misc/lightning_impact.wav': '/Game/Community/SoundPacks/T2/ENV/SW_lightning_impact.SW_lightning_impact',
            'audio/fx/environment/ctmelody1.wav': '/Game/Community/SoundPacks/T2/ENV/SW_ctmelody1.SW_ctmelody1',
            'audio/fx/environment/ctmelody2.wav': '/Game/Community/SoundPacks/T2/ENV/SW_ctmelody2.SW_ctmelody2',
        }
        cues, skipped = client_entry.map_sound_cues(doc, waves)
        self.assertEqual(skipped, {})
        self.assertEqual(set(cues), {'lightning_strike', 'lightning_thunder'})
        self.assertEqual(cues['lightning_strike']['inner'], 2100.0)
        self.assertEqual(cues['lightning_strike']['outer'], 15750.0)
        self.assertTrue(cues['lightning_thunder']['everywhere'])
        self.assertEqual(cues['lightning_thunder']['delay'], {'speed_m_s': 346.5, 'horizontal': True})

        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp).resolve()
            raw = json.dumps(doc).encode('utf-8')
            (run / MAP_SOUNDS_STAGED).write_bytes(raw)
            row = {'path': 'lua/Stonehenge/sounds.json', 'bytes': len(raw), 'sha256': sha256(raw).hexdigest()}
            buf = io.StringIO()
            with redirect_stdout(buf):
                lines = client_entry._map_sound_calls('Stonehenge', run, row, {'T2': waves}, False)
            self.assertEqual(len(lines), 1)
            self.assertIn('row.lightning_cues=', lines[0])
            self.assertNotIn('row.ambient_sounds=nil', lines[0])


    def test_map_sound_cues_carry_non_linear_distance_model(self):
        def cue(cue_id, model):
            return {
                'id': cue_id,
                'sound': {'clip': 'fx/misc/lightning_impact.wav'},
                'volume': [1.0, 1.0], 'pitch': [1.0, 1.0],
                'distance': {'attenuate': True, 'spatial': True, 'model': model,
                             'inner_cm': 2100.0, 'outer_cm': 15750.0, 'lpf': None},
            }
        doc = {
            'format': 1, 'set': 'T2', 'source_game': 'tribes2',
            'emitters': [], 'zones': [], 'triggers': [], 'not_carried': [],
            'cues': [
                cue('linear_strike', 'linear'),
                cue('log_strike', 'logarithmic'),
                {
                    'id': 'lightning_thunder',
                    'sound': {'clip': 'fx/environment/ctmelody1.wav'},
                    'volume': [1.0, 1.0], 'pitch': [1.0, 1.0], 'distance': None,
                    'delay': {'speed_m_s': 346.5, 'horizontal': True},
                },
            ],
        }
        waves = {
            'audio/fx/misc/lightning_impact.wav': '/Game/Community/SoundPacks/T2/ENV/SW_lightning_impact.SW_lightning_impact',
            'audio/fx/environment/ctmelody1.wav': '/Game/Community/SoundPacks/T2/ENV/SW_ctmelody1.SW_ctmelody1',
        }
        cues, skipped = client_entry.map_sound_cues(doc, waves)
        self.assertEqual(skipped, {})
        self.assertNotIn('model', cues['linear_strike'])
        self.assertEqual(cues['log_strike']['model'], 'logarithmic')
        self.assertEqual(cues['log_strike']['outer'], 15750.0)
        self.assertTrue(cues['lightning_thunder']['everywhere'])
        self.assertNotIn('model', cues['lightning_thunder'])
        self.assertNotIn('outer', cues['lightning_thunder'])

    def test_release_packaging_includes_lightning_client_in_release_only(self):
        self.assertIn('runtime-fixes/lightning_client.lua', RELEASE_ONLY)
        self.assertIn('runtime-fixes/lightning_client.lua', required(ROOT))


if __name__ == '__main__':
    unittest.main()
