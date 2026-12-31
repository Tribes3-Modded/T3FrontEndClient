-- FIX(t2-lightning-client) T3BackEndServer#1283: Starter half of Tribes 2 lightning storms.
-- Reads the map's objectives.lua lightning table and sounds.json cues (row.lightning_cues),
-- receives T3LightningStrikeV1 via the shared ClientMessage hook, draws camera-facing flickering
-- bolts on a non-replicated, non-colliding, shadowless local actor (one InstancedStaticMeshComponent
-- per bolt), and plays 3D strike and distance-delayed 2D thunder cues.
-- Known difference (Tribes3MapTool#565, T3BackEndServer#1283): storm.use_fog is validated but not
-- applied separately; the bolt uses M_LightningBolt as compiled.
-- Depends on: client_entry.py copying row.lightning and resolving row.lightning_cues;
-- runtime-fixes/mission_boundary_warning.lua dispatching t3lightningstrikev1 as a visual notice;
-- lua/client.lua wiring observe_lightning for players and spectators; tools/match_runtime_files.py
-- listing runtime-fixes/lightning_client.lua in RELEASE_ONLY.
-- FIX(t2-lightning-sound-distance) T3BackEndServer#1283: a strike cue with a non-linear distance.model is played
-- linear and named once (MAP_SOUNDS_MODEL_LINEAR), as placed sounds do; thunder is played 2D at the cue volume
-- wherever the strike was, as T2 plays it with no position, and a thunder cue that carries a distance is named
-- once (LIGHTNING_THUNDER_DISTANCE).
-- Depends on: client_entry.py map_sound_cues carrying a non-linear distance.model on the cue row.

local M = {}

local MAX_STORMS = 8
local MAX_COORD_CM = 1e7
local MAX_STRIKES_PER_MINUTE = 600
local MAX_STRIKE_WIDTH_CM = 50000
local MAX_STRIKE_RADIUS_CM = 100000
local MAX_BOLT_START_RADIUS_CM = 100000
local MAX_STRIKE_DAMAGE = 10
local STEP_MS = 33
-- Calculated from 50,000 runs of T2's bolt rules on Stonehenge_nef, TWL_Minotaur and TWL_Reversion:
-- min=81, median=237, p99=421, p99.9=489, max=561. 512 keeps >99.9% of T2 bolts uncut.
local MAX_STRIPS_PER_STRIKE = 512
-- T2 storm maps have at most 1 strike alive at once (2/6/12 spm x 1.6 s); lobby has no rate setting;
-- contract max 600 spm x 1.6 s = 16 (+1 boundary +1 margin = 18).
local MAX_LIVE_STRIKES = 18
-- Flicker updates per step for all live strikes together: one full strike. The newest strikes flicker; when many are
-- alive at once the older ones keep their shape, so a step never costs more than one strike.
local MAX_UPDATES_PER_STEP = MAX_STRIPS_PER_STRIKE
local SPLIT_DEPTH = 4
local SPLIT_KEEP_PROB = 0.70
local SPLIT_MIN_WIDTH_CM = 75.0
local THUNDER_IMMEDIATE_S = 0.03
local CHANNELS = 32
local RESPONSE_IGNORE = 0
local PLANE_ASSET = '/Engine/BasicShapes/Plane.Plane'
local ISM_CLASS = '/Script/Engine.InstancedStaticMeshComponent'
local ZERO_ROT = {Pitch = 0, Yaw = 0, Roll = 0}
local IDENTITY_TRANSFORM = {
 Rotation = {X = 0, Y = 0, Z = 0, W = 1},
 Translation = {X = 0, Y = 0, Z = 0},
 Scale3D = {X = 1, Y = 1, Z = 1},
}

M.MAX_STRIPS_PER_STRIKE = MAX_STRIPS_PER_STRIKE
M.MAX_LIVE_STRIKES = MAX_LIVE_STRIKES
M.STEP_MS = STEP_MS

local function is_finite(v)
 return type(v) == 'number' and v == v and v ~= math.huge and v ~= -math.huge
end

local function is_int(v)
 return is_finite(v) and v % 1 == 0
end

local function seq_len(t)
 if type(t) ~= 'table' then return nil end
 local n = #t
 local count = 0
 for k in pairs(t) do
  if type(k) ~= 'number' or k < 1 or k > n or k % 1 ~= 0 then return nil end
  count = count + 1
 end
 if count ~= n then return nil end
 return n
end

local function check_vec3(v, lo, hi, strict_lo)
 if seq_len(v) ~= 3 then return nil end
 local out = {}
 for i = 1, 3 do
  local x = v[i]
  if not is_finite(x) then return nil end
  if strict_lo then
   if not (x > lo and x <= hi) then return nil end
  else
   if not (x >= lo and x <= hi) then return nil end
  end
  out[i] = x
 end
 return out
end

local function check_rgba(v)
 if seq_len(v) ~= 4 then return nil end
 local out = {}
 for i = 1, 4 do
  local x = v[i]
  if not is_finite(x) or x < 0 or x > 1 then return nil end
  out[i] = x
 end
 return out
end

local function check_pair(v, lo, hi, strict_lo)
 if seq_len(v) ~= 2 then return nil end
 local a, b = v[1], v[2]
 if not is_finite(a) or not is_finite(b) or a > b then return nil end
 if strict_lo then
  if not (a > lo and b <= hi) then return nil end
 else
  if not (a >= lo and b <= hi) then return nil end
 end
 return {a, b}
end

local function valid_asset_path(v)
 return type(v) == 'string' and #v <= 256
  and v:match('^/Game/Community/[A-Za-z0-9_]+/Lightning/[A-Za-z0-9_]+%.[A-Za-z0-9_]+$') ~= nil
end

local function valid_cue_id(v)
 return type(v) == 'string' and #v >= 1 and #v <= 128
  and v:match('^[A-Za-z0-9_][A-Za-z0-9_%.%:%-]*$') ~= nil
end

local function validate_bolt(b)
 if type(b) ~= 'table' then return nil, 'bolt_not_table' end
 if not is_int(b.count) or b.count < 1 or b.count > 16 then return nil, 'bolt_count' end
 if not is_int(b.major_nodes) or b.major_nodes < 2 or b.major_nodes > 64 then return nil, 'bolt_major_nodes' end
 if not is_finite(b.major_angle_deg) or b.major_angle_deg < 0 or b.major_angle_deg > 180 then return nil, 'bolt_major_angle' end
 if not is_int(b.minor_nodes) or b.minor_nodes < 1 or b.minor_nodes > 32 then return nil, 'bolt_minor_nodes' end
 if not is_finite(b.minor_angle_deg) or b.minor_angle_deg < 0 or b.minor_angle_deg > 180 then return nil, 'bolt_minor_angle' end
 if not is_finite(b.split_chance) or b.split_chance < 0 or b.split_chance > 1 then return nil, 'bolt_split_chance' end
 local sa = check_pair(b.split_angle_deg, 0, 180, false)
 if not sa then return nil, 'bolt_split_angle' end
 local sl = check_pair(b.split_length, 0, 10, true)
 if not sl then return nil, 'bolt_split_length' end
 if not is_finite(b.split_width) or b.split_width <= 0 or b.split_width > 1 then return nil, 'bolt_split_width' end
 local sp = check_pair(b.start_spread_s, 0, 10, false)
 if not sp then return nil, 'bolt_start_spread' end
 if not is_finite(b.life_s) or b.life_s <= 0 or b.life_s > 30 then return nil, 'bolt_life_s' end
 if not is_finite(b.fade_start_s) or b.fade_start_s < 0 or b.fade_start_s > b.life_s then return nil, 'bolt_fade_start_s' end
 if not is_finite(b.strike_life_s) or b.strike_life_s < b.life_s or b.strike_life_s > 60 then return nil, 'bolt_strike_life_s' end
 return {
  count = b.count, major_nodes = b.major_nodes, major_angle_deg = b.major_angle_deg,
  minor_nodes = b.minor_nodes, minor_angle_deg = b.minor_angle_deg,
  split_chance = b.split_chance, split_angle_deg = sa, split_length = sl,
  split_width = b.split_width, start_spread_s = sp,
  life_s = b.life_s, fade_start_s = b.fade_start_s, strike_life_s = b.strike_life_s,
 }
end

function M.validate(raw)
 if type(raw) ~= 'table' then return nil, 'lightning_not_table' end
 if not is_int(raw.format) or raw.format ~= 1 then return nil, 'lightning_format' end
 local has_mat, has_tex = raw.bolt_material ~= nil, raw.bolt_texture ~= nil
 if has_mat ~= has_tex then return nil, 'lightning_bolt_assets_unpaired' end
 if has_mat and (not valid_asset_path(raw.bolt_material) or not valid_asset_path(raw.bolt_texture)) then
  return nil, 'lightning_bolt_asset_path'
 end
 local count = seq_len(raw.storms)
 if not count or count < 1 or count > MAX_STORMS then return nil, 'lightning_storms_count' end
 local storms, by_id = {}, {}
 for i = 1, count do
  local s = raw.storms[i]
  if type(s) ~= 'table' then return nil, 'storm_not_table' end
  if type(s.id) ~= 'string' or #s.id < 1 or #s.id > 40 or not s.id:match('^[A-Za-z0-9_%-]+$') then
   return nil, 'storm_id'
  end
  if by_id[s.id] then return nil, 'storm_id_duplicate' end
  local center = check_vec3(s.center_cm, -MAX_COORD_CM, MAX_COORD_CM, false)
  if not center then return nil, 'storm_center_cm' end
  local size = check_vec3(s.size_cm, 0, MAX_COORD_CM, true)
  if not size then return nil, 'storm_size_cm' end
  if not is_int(s.strikes_per_minute) or s.strikes_per_minute < 1 or s.strikes_per_minute > MAX_STRIKES_PER_MINUTE then
   return nil, 'storm_strikes_per_minute'
  end
  if not is_finite(s.strike_width_cm) or s.strike_width_cm <= 0 or s.strike_width_cm > MAX_STRIKE_WIDTH_CM then
   return nil, 'storm_strike_width_cm'
  end
  if not is_finite(s.chance_to_hit_target) or s.chance_to_hit_target < 0 or s.chance_to_hit_target > 1 then
   return nil, 'storm_chance_to_hit_target'
  end
  if not is_finite(s.strike_radius_cm) or s.strike_radius_cm < 0 or s.strike_radius_cm > MAX_STRIKE_RADIUS_CM then
   return nil, 'storm_strike_radius_cm'
  end
  if not is_finite(s.bolt_start_radius_cm) or s.bolt_start_radius_cm < 0 or s.bolt_start_radius_cm > MAX_BOLT_START_RADIUS_CM then
   return nil, 'storm_bolt_start_radius_cm'
  end
  if not is_finite(s.strike_damage) or s.strike_damage < 0 or s.strike_damage > MAX_STRIKE_DAMAGE then
   return nil, 'storm_strike_damage'
  end
  local color = check_rgba(s.color)
  if not color then return nil, 'storm_color' end
  local fade = check_rgba(s.fade_color)
  if not fade then return nil, 'storm_fade_color' end
  if type(s.use_fog) ~= 'boolean' then return nil, 'storm_use_fog' end
  if s.strike_cue ~= nil and not valid_cue_id(s.strike_cue) then return nil, 'storm_strike_cue' end
  if s.thunder_cue ~= nil and not valid_cue_id(s.thunder_cue) then return nil, 'storm_thunder_cue' end
  local bolt = nil
  if s.bolt ~= nil then
   if not has_mat then return nil, 'storm_bolt_requires_assets' end
   local b, why = validate_bolt(s.bolt)
   if not b then return nil, why end
   bolt = b
  end
  local entry = {
   id = s.id, center_cm = center, size_cm = size,
   strikes_per_minute = s.strikes_per_minute, strike_width_cm = s.strike_width_cm,
   chance_to_hit_target = s.chance_to_hit_target, strike_radius_cm = s.strike_radius_cm,
   bolt_start_radius_cm = s.bolt_start_radius_cm, strike_damage = s.strike_damage,
   color = color, fade_color = fade, use_fog = s.use_fog,
   strike_cue = s.strike_cue, thunder_cue = s.thunder_cue, bolt = bolt,
  }
  storms[i] = entry
  by_id[s.id] = entry
 end
 return {
  format = 1,
  bolt_material = raw.bolt_material,
  bolt_texture = raw.bolt_texture,
  storms = storms,
  by_id = by_id,
 }
end

function M.parse_strike(text)
 if type(text) ~= 'string' or #text == 0 or #text > 256 then return nil, 'message_type' end
 local parts = {}
 local start = 1
 while true do
  local bar = text:find('|', start, true)
  if not bar then
   parts[#parts + 1] = text:sub(start)
   break
  end
  parts[#parts + 1] = text:sub(start, bar - 1)
  start = bar + 1
  if #parts > 9 then return nil, 'field_count' end
 end
 if #parts ~= 9 then return nil, 'field_count' end
 if parts[1] ~= '1' then return nil, 'format' end
 local seq = tonumber(parts[2])
 if not is_int(seq) or seq < 1 then return nil, 'seq' end
 local storm_id = parts[3]
 if #storm_id < 1 or #storm_id > 40 or not storm_id:match('^[A-Za-z0-9_%-]+$') then return nil, 'storm_id' end
 local x, y, z = tonumber(parts[4]), tonumber(parts[5]), tonumber(parts[6])
 if not (is_finite(x) and is_finite(y) and is_finite(z))
  or math.abs(x) > MAX_COORD_CM or math.abs(y) > MAX_COORD_CM or math.abs(z) > MAX_COORD_CM then
  return nil, 'position'
 end
 local kind = parts[7]
 if kind ~= 'none' and kind ~= 'player' and kind ~= 'vehicle' then return nil, 'kind' end
 local tid = tonumber(parts[8])
 if not is_int(tid) or tid < 0 then return nil, 'target_id' end
 local hit = parts[9]
 if hit ~= '0' and hit ~= '1' then return nil, 'hit' end
 return {
  seq = seq, storm_id = storm_id,
  x = x, y = y, z = z,
  kind = kind, target_id = tid, hit = hit == '1',
 }
end

local function vec_sub(a, b) return {a[1] - b[1], a[2] - b[2], a[3] - b[3]} end
local function vec_len(v) return math.sqrt(v[1] * v[1] + v[2] * v[2] + v[3] * v[3]) end
local function vec_norm(v)
 local l = vec_len(v)
 if l < 1e-6 then return {0, 0, -1}, 0 end
 return {v[1] / l, v[2] / l, v[3] / l}, l
end
local function vec_cross(a, b)
 return {
  a[2] * b[3] - a[3] * b[2],
  a[3] * b[1] - a[1] * b[3],
  a[1] * b[2] - a[2] * b[1],
 }
end

local function random_dir(axis, min_deg, max_deg, rng)
 local u = vec_norm(axis)
 local ref = math.abs(u[3]) < 0.9 and {0, 0, 1} or {1, 0, 0}
 local t1 = vec_norm(vec_cross(u, ref))
 local t2 = vec_cross(u, t1)
 local angle = math.rad(min_deg + (max_deg - min_deg) * rng())
 local phi = rng() * math.pi * 2
 local ca, sa = math.cos(angle), math.sin(angle)
 local cp, sp = math.cos(phi), math.sin(phi)
 return {
  u[1] * ca + (t1[1] * cp + t2[1] * sp) * sa,
  u[2] * ca + (t1[2] * cp + t2[2] * sp) * sa,
  u[3] * ca + (t1[3] * cp + t2[3] * sp) * sa,
 }
end

function M.generate_nodes(start_pt, end_pt, num_nodes, max_angle_deg, rng)
 local dir, overall = vec_norm(vec_sub(end_pt, start_pt))
 if num_nodes <= 2 or overall < 1e-3 then
  return {{start_pt[1], start_pt[2], start_pt[3]}, {end_pt[1], end_pt[2], end_pt[3]}}
 end
 local min_dist = overall / (num_nodes - 1)
 local cos_a = math.cos(math.rad(max_angle_deg))
 local max_dist = cos_a > 0.05 and (min_dist / cos_a) or min_dist
 local nodes = {{start_pt[1], start_pt[2], start_pt[3]}}
 local cur_dir = dir
 for i = 2, num_nodes - 1 do
  local prev = nodes[i - 1]
  local seg_len = min_dist + (max_dist - min_dist) * rng()
  local sdir = random_dir(cur_dir, 0, max_angle_deg, rng)
  local pt = {prev[1] + sdir[1] * seg_len, prev[2] + sdir[2] * seg_len, prev[3] + sdir[3] * seg_len}
  nodes[i] = pt
  cur_dir = vec_norm(vec_sub(end_pt, pt))
 end
 nodes[num_nodes] = {end_pt[1], end_pt[2], end_pt[3]}
 return nodes
end

function M.build_strike_bolts(storm, end_pt, rng, max_strips)
 local b = storm.bolt
 if not b then return {} end
 rng = rng or math.random
 max_strips = max_strips or MAX_STRIPS_PER_STRIKE
 local top_z = storm.center_cm[3] + storm.size_cm[3] * 0.5
 local r = storm.bolt_start_radius_cm
 local trunk_strips = (b.major_nodes - 1) * math.max(1, b.minor_nodes - 1)
 local total_trunks = trunk_strips * b.count
 local budget = {remaining = math.max(0, max_strips - total_trunks)}
 local total_remaining = max_strips
 local bolts = {}
 for idx = 1, b.count do
  local sx = end_pt[1] + (rng() * 2 - 1) * r
  local sy = end_pt[2] + (rng() * 2 - 1) * r
  local start_pt = {sx, sy, top_z}
  local major = M.generate_nodes(start_pt, end_pt, b.major_nodes, b.major_angle_deg, rng)
  local splits = {}
  local function create_split(sp, ep, depth, w)
   if depth <= 0 or budget.remaining < 4 or rng() > SPLIT_KEEP_PROB then return end
   if w < SPLIT_MIN_WIDTH_CM then w = SPLIT_MIN_WIDTH_CM end
   budget.remaining = budget.remaining - 4
   local s_dir, s_len = vec_norm(vec_sub(ep, sp))
   splits[#splits + 1] = {
    major = M.generate_nodes(sp, ep, 3, 30, rng),
    width = w,
    minor_nodes = 3,
    minor_angle_deg = 10,
   }
   local d1 = random_dir(s_dir, 10, 45, rng)
   local l1 = (0.5 + rng()) * s_len
   local e1 = {ep[1] + d1[1] * l1, ep[2] + d1[2] * l1, ep[3] + d1[3] * l1}
   local d2 = random_dir(s_dir, 10, 45, rng)
   local l2 = (0.5 + rng()) * s_len
   local e2 = {ep[1] + d2[1] * l2, ep[2] + d2[2] * l2, ep[3] + d2[3] * l2}
   create_split(ep, e1, depth - 1, w * b.split_width)
   create_split(ep, e2, depth - 1, w * b.split_width)
  end
  for i = 1, #major - 1 do
   if rng() <= b.split_chance then
    local p1, p2 = major[i], major[i + 1]
    local seg_dir, seg_len = vec_norm(vec_sub(p2, p1))
    local nd = random_dir(seg_dir, b.split_angle_deg[1], b.split_angle_deg[2], rng)
    local nl = (b.split_length[1] + (b.split_length[2] - b.split_length[1]) * rng()) * seg_len
    local se = {p1[1] + nd[1] * nl, p1[2] + nd[2] * nl, p1[3] + nd[3] * nl}
    create_split(p1, se, SPLIT_DEPTH, storm.strike_width_cm * b.split_width)
   end
  end
  local render_time = b.start_spread_s[1] + (b.start_spread_s[2] - b.start_spread_s[1]) * rng()
  local strip_count = math.min(trunk_strips + #splits * 4, total_remaining)
  total_remaining = math.max(0, total_remaining - strip_count)
  bolts[idx] = {
   major = major,
   splits = splits,
   width = storm.strike_width_cm,
   minor_nodes = b.minor_nodes,
   minor_angle_deg = b.minor_angle_deg,
   render_time = render_time,
   life_s = b.life_s,
   fade_start_s = b.fade_start_s,
   elapsed = 0,
   started = false,
   is_fading = false,
   done = false,
   strip_count = strip_count,
  }
 end
 return bolts
end

function M.roll_bolt_strips(bolt, rng, max_count)
 rng = rng or math.random
 local strips = {}
 local limit = max_count or MAX_STRIPS_PER_STRIKE
 local function append_chain(major, minor_nodes, minor_angle, width)
  for i = 1, #major - 1 do
   if #strips >= limit then return end
   if minor_nodes <= 2 then
    strips[#strips + 1] = {a = major[i], b = major[i + 1], width = width}
   else
    local minors = M.generate_nodes(major[i], major[i + 1], minor_nodes, minor_angle, rng)
    for j = 1, #minors - 1 do
     if #strips >= limit then return end
     strips[#strips + 1] = {a = minors[j], b = minors[j + 1], width = width}
    end
   end
  end
 end
 append_chain(bolt.major, bolt.minor_nodes, bolt.minor_angle_deg, bolt.width)
 for _, sp in ipairs(bolt.splits) do
  if #strips >= limit then break end
  append_chain(sp.major, sp.minor_nodes, sp.minor_angle_deg, sp.width)
 end
 return strips
end

local function basis_to_quat(u, v, w)
 -- Rotation matrix with columns u (X), v (Y), w (Z).
 local m00, m01, m02 = u[1], v[1], w[1]
 local m10, m11, m12 = u[2], v[2], w[2]
 local m20, m21, m22 = u[3], v[3], w[3]
 local tr = m00 + m11 + m22
 local x, y, z, qw
 if tr > 0 then
  local s = math.sqrt(tr + 1.0) * 2
  qw, x, y, z = 0.25 * s, (m21 - m12) / s, (m02 - m20) / s, (m10 - m01) / s
 elseif m00 > m11 and m00 > m22 then
  local s = math.sqrt(1.0 + m00 - m11 - m22) * 2
  qw, x, y, z = (m21 - m12) / s, 0.25 * s, (m01 + m10) / s, (m02 + m20) / s
 elseif m11 > m22 then
  local s = math.sqrt(1.0 + m11 - m00 - m22) * 2
  qw, x, y, z = (m02 - m20) / s, (m01 + m10) / s, 0.25 * s, (m12 + m21) / s
 else
  local s = math.sqrt(1.0 + m22 - m00 - m11) * 2
  qw, x, y, z = (m10 - m01) / s, (m02 + m20) / s, (m12 + m21) / s, 0.25 * s
 end
 return {X = x, Y = y, Z = z, W = qw}
end

function M.strip_transform(a, b, width_cm, cam)
 local mx, my, mz = (a[1] + b[1]) * 0.5, (a[2] + b[2]) * 0.5, (a[3] + b[3]) * 0.5
 local u, seg_len = vec_norm(vec_sub(b, a))
 if seg_len < 1e-3 then
  return {
   Rotation = {X = 0, Y = 0, Z = 0, W = 1},
   Translation = {X = mx, Y = my, Z = mz},
   Scale3D = {X = 0, Y = 0, Z = 0},
  }
 end
 local to_cam = {cam.X - mx, cam.Y - my, cam.Z - mz}
 local v, vlen = vec_norm(vec_cross(to_cam, u))
 if vlen < 1e-3 then
  local ref = math.abs(u[3]) < 0.9 and {0, 0, 1} or {1, 0, 0}
  v = vec_norm(vec_cross(ref, u))
 end
 local w = vec_cross(u, v)
 return {
  Rotation = basis_to_quat(u, v, w),
  Translation = {X = mx, Y = my, Z = mz},
  Scale3D = {X = seg_len / 100.0, Y = width_cm / 100.0, Z = 1.0},
 }
end

function M.thunder_delay_s(cue, cam, pt)
 local delay = cue and cue.delay
 if type(delay) ~= 'table' or not is_finite(delay.speed_m_s) or delay.speed_m_s <= 0 then
  return 0
 end
 local dx = cam.X - pt[1]
 local dy = cam.Y - pt[2]
 local dz = delay.horizontal and 0 or (cam.Z - pt[3])
 local dist_m = math.sqrt(dx * dx + dy * dy + dz * dz) / 100.0
 return dist_m / delay.speed_m_s
end

function M.strike_distance_gain(cue, cam, pt)
 if not cue or not cue.outer or cue.flat then return 1, true end
 local dx, dy, dz = pt[1] - cam.X, pt[2] - cam.Y, pt[3] - cam.Z
 local d = math.sqrt(dx * dx + dy * dy + dz * dz)
 if d >= cue.outer then return 0, false end
 local inner = cue.inner or 0
 if d <= inner or cue.outer <= inner then return 1, true end
 return (cue.outer - d) / (cue.outer - inner), true
end

local function pick_range(range, rng)
 if type(range) ~= 'table' then return 1 end
 local a, b = range[1] or 1, range[2] or range[1] or 1
 return a + (b - a) * rng()
end

local function pick_choice(choices, rng)
 if type(choices) ~= 'table' or #choices == 0 then return nil end
 local total = 0
 for _, c in ipairs(choices) do total = total + (c.weight or 1) end
 if total <= 0 then return choices[1] end
 local roll = rng() * total
 for _, c in ipairs(choices) do
  roll = roll - (c.weight or 1)
  if roll <= 0 then return c end
 end
 return choices[#choices]
end

-- Runtime service factory. Holds zero engine objects between strikes (#1248).
local function create_service(env)
 local valid = assert(env.valid)
 local report = assert(env.report)
 local scope = assert(env.scope)
 local rng = env.rng or math.random
 local now_fn = env.now or os.clock
 local schedule_fn = env.schedule or function(ms, fn)
  ExecuteInGameThreadWithDelay(ms, fn)
 end
 local load_asset = env.load_asset or function(path)
  local o = StaticFindObject(path)
  if not valid(o) then o = LoadAsset(path) end
  return o
 end
 local load_class = env.load_class or function(path)
  local c = StaticFindObject(path)
  if not valid(c) then c = LoadAsset(path) end
  return c
 end
 local find_object = env.find_object or StaticFindObject
 local spawn_actor = env.spawn_actor or function(context, transform)
  local api = find_object('/Script/Engine.Default__GameplayStatics')
  local class = find_object('/Script/Engine.Actor')
  if not valid(api) or not valid(class) then return nil end
  local actor = api:BeginDeferredActorSpawnFromClass(context, class, transform, 1, nil, 0)
  if not valid(actor) then return nil end
  local finished = api:FinishSpawningActor(actor, transform, 0)
  if not valid(finished) or finished:GetAddress() ~= actor:GetAddress() then return nil end
  return actor
 end
 local get_context = env.get_context -- returns (world, pc) looked up fresh each time
 local max_live = env.max_live_strikes or MAX_LIVE_STRIKES
 local max_strips = env.max_strips_per_strike or MAX_STRIPS_PER_STRIKE

 -- Plain Lua state only; zero UObjects kept between strikes.
 local world_key = nil
 local active_config = nil
 local active_cues = nil
 local last_seq = 0
 local live_strikes = {}
 local pending_thunder = {}
 local timer_running = false
 local timer_token = 0
 -- The local controller, only while the timer runs: looking it up again walks every object, too much for each 33 ms.
 local timer_pc, timer_pc_name = nil, nil
 local bolts_disabled = false
 local flicker_disabled = false
 local reported = {}

 local function report_once(key, line)
  if not reported[key] then
   reported[key] = true
   report(line)
  end
 end

 local function same_identity(obj, saved_name)
  if not obj or not saved_name or not valid(obj) then return false end
  local ok, name = pcall(function() return obj:GetFullName() end)
  return ok and name == saved_name
 end

 local function destroy_strike(strike)
  if strike.actor and same_identity(strike.actor, strike.actor_name) then
   pcall(function() strike.actor:K2_DestroyActor() end)
  end
  strike.actor = nil
  strike.actor_name = nil
  strike.bolts = nil
 end

 local function clear_all()
  for i = #live_strikes, 1, -1 do
   destroy_strike(live_strikes[i])
   live_strikes[i] = nil
  end
  pending_thunder = {}
  last_seq = 0
  world_key = nil
  active_config = nil
  active_cues = nil
  bolts_disabled = false
  flicker_disabled = false
  timer_running = false
  timer_pc, timer_pc_name = nil, nil
  timer_token = timer_token + 1
 end

 local function current_world_and_pc()
  if same_identity(timer_pc, timer_pc_name) then
   local w = timer_pc:GetWorld()
   if valid(w) then return w, timer_pc end
  end
  if get_context then return get_context() end
  local pcs = FindAllOf('ValPlayerController') or {}
  for _, pc in ipairs(pcs) do
   if valid(pc) and pc:IsLocalPlayerController() and not pc:HasAuthority() then
    local w = pc:GetWorld()
    if valid(w) then return w, pc end
   end
  end
  return nil, nil
 end

 local function camera_location(pc)
  if not valid(pc) then return nil end
  local mgr = pc.PlayerCameraManager
  if not valid(mgr) then return nil end
  local ok, loc = pcall(function() return mgr:GetCameraLocation() end)
  if ok and type(loc) == 'table' and is_finite(loc.X) and is_finite(loc.Y) and is_finite(loc.Z) then
   return loc
  end
  return nil
 end

 local function play_cue(world, pc, cue_id, at_pt, is_2d)
  if not cue_id or not active_cues then return end
  local cue = active_cues[cue_id]
  if not cue then
   report_once('cue_missing:' .. cue_id, 'LIGHTNING_SOUND_UNAVAILABLE|cue=' .. cue_id .. '|reason=missing')
   return
  end
  local choice = pick_choice(cue.choices, rng)
  if not choice or not choice.asset then
   report_once('cue_empty:' .. cue_id, 'LIGHTNING_SOUND_UNAVAILABLE|cue=' .. cue_id .. '|reason=no_asset')
   return
  end
  local sound = load_asset(choice.asset)
  if not valid(sound) then
   report_once('cue_load:' .. cue_id, 'LIGHTNING_SOUND_UNAVAILABLE|cue=' .. cue_id .. '|reason=asset_load')
   return
  end
  local gameplay = find_object('/Script/Engine.Default__GameplayStatics')
  if not valid(gameplay) then return end
  local volume = pick_range(cue.volume, rng) * (choice.volume or 1)
  local pitch = math.max(0.1, math.min(4.0, pick_range(cue.pitch, rng) * (choice.pitch or 1)))
  if is_2d then
   -- T2 thunder is played with no position (game/fx/lightning.cc:551, :618), so it is heard at the cue
   -- volume wherever the strike was. A thunder cue that carries a distance is still played that way,
   -- and named once so the export can be corrected to distance null.
   if cue.outer ~= nil and not cue.everywhere then
    report_once('thunder_distance:' .. cue_id, 'LIGHTNING_THUNDER_DISTANCE|cue=' .. cue_id .. '|played=2d')
   end
   local ok, err = pcall(gameplay.SpawnSound2D, gameplay, world, sound, volume, pitch, 0, nil, false, true)
   if not ok then
    report_once('cue_2d:' .. cue_id, 'LIGHTNING_SOUND_UNAVAILABLE|cue=' .. cue_id .. '|reason=' .. tostring(err):sub(1, 140))
   end
  else
   local cam = camera_location(pc)
   local level, audible = 1, true
   if cam then level, audible = M.strike_distance_gain(cue, cam, at_pt) end
   if not audible or level <= 0 then return end
   -- Played linear, as placed sounds do; a non-linear model is named once (MAP_SOUNDS_MODEL_LINEAR).
   if cam and cue.model and cue.outer and not cue.flat then
    report_once('model:' .. tostring(cue.model), 'MAP_SOUNDS_MODEL_LINEAR|model=' .. tostring(cue.model))
   end
   local loc = {X = at_pt[1], Y = at_pt[2], Z = at_pt[3]}
   local ok, err = pcall(gameplay.SpawnSoundAtLocation, gameplay, world, sound, loc, ZERO_ROT, volume * level, pitch, 0, nil, nil, true)
   if not ok then
    report_once('cue_3d:' .. cue_id, 'LIGHTNING_SOUND_UNAVAILABLE|cue=' .. cue_id .. '|reason=' .. tostring(err):sub(1, 140))
   end
  end
 end

 local function set_bolt_color(dmi, rgba, alpha_override)
  local a = alpha_override ~= nil and alpha_override or rgba[4]
  dmi:SetVectorParameterValue(FName('BoltColor'), {R = rgba[1], G = rgba[2], B = rgba[3], A = 1.0})
  dmi:SetScalarParameterValue(FName('BoltAlpha'), a)
 end

 local function create_strike_actor(world, pc, storm, end_pt)
  if bolts_disabled or not storm.bolt or not active_config.bolt_material then return nil end
  local cam = camera_location(pc)
  if not cam then return nil end
  local ism_class = load_class(ISM_CLASS)
  if not valid(ism_class) then
   bolts_disabled = true
   report_once('ism_class', 'LIGHTNING_BOLT_UNAVAILABLE|reason=ism_class_missing')
   return nil
  end
  local plane = load_asset(PLANE_ASSET)
  if not valid(plane) then
   bolts_disabled = true
   report_once('plane_mesh', 'LIGHTNING_BOLT_UNAVAILABLE|reason=plane_mesh_missing')
   return nil
  end
  local parent_mat = load_asset(active_config.bolt_material)
  if not valid(parent_mat) then
   bolts_disabled = true
   report_once('bolt_mat', 'LIGHTNING_BOLT_UNAVAILABLE|reason=bolt_material_missing')
   return nil
  end
  local mat_lib = find_object('/Script/Engine.Default__KismetMaterialLibrary')
  if not valid(mat_lib) then
   bolts_disabled = true
   report_once('mat_lib', 'LIGHTNING_BOLT_UNAVAILABLE|reason=material_library_missing')
   return nil
  end

  local actor = spawn_actor(world, IDENTITY_TRANSFORM)
  if not valid(actor) then return nil end
  local ok_name, actor_name = pcall(function() return actor:GetFullName() end)
  if not ok_name or type(actor_name) ~= 'string' then
   pcall(function() actor:K2_DestroyActor() end)
   return nil
  end

  local ok_setup, setup_err = pcall(function()
   -- Non-replicated, non-colliding, shadowless local actor that never blocks sight/crosshair traces.
   actor:SetActorEnableCollision(false)
   if actor.bReplicates == true then actor.bReplicates = false end
   local bolts = M.build_strike_bolts(storm, end_pt, rng, max_strips)
   for _, bolt in ipairs(bolts) do
    local comp = actor:AddComponentByClass(ism_class, true, IDENTITY_TRANSFORM, false)
    assert(valid(comp), 'ism_component_failed')
    comp:SetCollisionEnabled(0)
    for ch = 0, CHANNELS - 1 do
     comp:SetCollisionResponseToChannel(ch, RESPONSE_IGNORE)
    end
    comp:SetCastShadow(false)
    comp:SetVisibility(false, false)
    assert(comp:SetStaticMesh(plane) ~= false, 'plane_set_static_mesh_failed')
    local dmi = mat_lib:CreateDynamicMaterialInstance(comp, parent_mat, FName('None'), 0)
    assert(valid(dmi), 'dmi_create_failed')
    comp:SetMaterial(0, dmi)
    set_bolt_color(dmi, storm.color, storm.color[4])
    local strips = M.roll_bolt_strips(bolt, rng, bolt.strip_count)
    for _, seg in ipairs(strips) do
     local xf = M.strip_transform(seg.a, seg.b, seg.width, cam)
     comp:AddInstance(xf, true)
    end
    bolt.instance_count = #strips
    bolt.comp = comp
    bolt.comp_name = comp:GetFullName()
    bolt.dmi = dmi
    bolt.dmi_name = dmi:GetFullName()
   end
   return bolts
  end)

  if not ok_setup then
   pcall(function() actor:K2_DestroyActor() end)
   bolts_disabled = true
   local reason = tostring(setup_err):gsub('[|\r\n]', ' '):sub(1, 160)
   report_once('bolt_setup', 'LIGHTNING_BOLT_UNAVAILABLE|reason=' .. reason)
   return nil
  end

  return {
   actor = actor,
   actor_name = actor_name,
   storm_id = storm.id,
   color = storm.color,
   fade_color = storm.fade_color,
   strike_life_s = storm.bolt.strike_life_s,
   age = 0,
   bolts = setup_err,
  }
 end

 local function ensure_timer(owner)
  if timer_running then return end
  if #live_strikes == 0 and #pending_thunder == 0 then return end
  timer_running = true
  timer_pc, timer_pc_name = owner, owner:GetFullName()
  local my_token = timer_token
  local last_t = now_fn()
  local tick
  local function step()
   scope()
   local world, pc = current_world_and_pc()
   if not valid(world) or not valid(pc) then
    clear_all()
    return
   end
   local cur_key = world:GetFullName() .. '|' .. tostring(world:GetAddress())
   if cur_key ~= world_key then
    clear_all()
    return
   end

   local now = now_fn()
   local dt = math.max(0, math.min(0.25, now - last_t))
   last_t = now

   -- Fire due thunder cues.
   for i = #pending_thunder, 1, -1 do
    local item = pending_thunder[i]
    if now >= item.due then
     table.remove(pending_thunder, i)
     play_cue(world, pc, item.cue_id, nil, true)
    end
   end

   -- Advance live strikes (33 ms minor-node flicker until fade, then fade_color + alpha).
   local cam = #live_strikes > 0 and camera_location(pc) or nil
   local budget = MAX_UPDATES_PER_STEP
   for i = #live_strikes, 1, -1 do
    local strike = live_strikes[i]
    strike.age = strike.age + dt
    if strike.age >= strike.strike_life_s or not same_identity(strike.actor, strike.actor_name) then
     destroy_strike(strike)
     table.remove(live_strikes, i)
    else
     for _, bolt in ipairs(strike.bolts) do
      if not bolt.done and same_identity(bolt.comp, bolt.comp_name) and same_identity(bolt.dmi, bolt.dmi_name) then
       bolt.elapsed = bolt.elapsed + dt
       if not bolt.started then
        if bolt.elapsed >= bolt.render_time then
         bolt.started = true
         bolt.elapsed = 0
         bolt.is_fading = false
         pcall(function()
          set_bolt_color(bolt.dmi, strike.color, strike.color[4])
          bolt.comp:SetVisibility(true, false)
         end)
        end
       end
       if bolt.started then
        if bolt.elapsed >= bolt.life_s then
         bolt.done = true
         pcall(function() bolt.comp:SetVisibility(false, false) end)
        elseif bolt.elapsed > bolt.fade_start_s then
         bolt.is_fading = true
         local pct_done = bolt.elapsed / bolt.life_s
         local pct_fade = pct_done + (bolt.fade_start_s / bolt.life_s)
         local alpha = math.max(0, 1.0 - pct_fade) * strike.fade_color[4]
         pcall(set_bolt_color, bolt.dmi, strike.fade_color, alpha)
        elseif cam and not flicker_disabled and bolt.instance_count > 0 and bolt.instance_count <= budget then
         budget = budget - bolt.instance_count
         -- T2 re-rolls minor flicker points every step until the fade starts.
         local strips = M.roll_bolt_strips(bolt, rng, bolt.instance_count)
         local n = math.min(#strips, bolt.instance_count)
         local ok_upd, upd_err = pcall(function()
          for s = 1, n do
           local xf = M.strip_transform(strips[s].a, strips[s].b, strips[s].width, cam)
           bolt.comp:UpdateInstanceTransform(s - 1, xf, true, s == n, true)
          end
         end)
         if not ok_upd then
          flicker_disabled = true
          local reason = tostring(upd_err):gsub('[|\r\n]', ' '):sub(1, 140)
          report_once('flicker', 'LIGHTNING_FLICKER_UNAVAILABLE|reason=' .. reason)
         end
        end
       end
      end
     end
    end
   end

   if #live_strikes == 0 and #pending_thunder == 0 then
    timer_running = false
    timer_pc, timer_pc_name = nil, nil
    return
   end
   schedule_fn(STEP_MS, tick)
  end
  function tick()
   if not timer_running or my_token ~= timer_token then return end
   -- A failed step never leaves a bolt standing in the air: everything goes, and the next strike starts afresh.
   local ok, why = pcall(step)
   if not ok then
    local reason = tostring(why):gsub('[|\r\n]', ' '):sub(1, 160)
    report_once('step', 'LIGHTNING_STEP_ERROR|reason=' .. reason)
    clear_all()
   end
  end
  schedule_fn(STEP_MS, tick)
 end

 local service = {}

 function service.clear()
  clear_all()
 end

 function service.sync(gs, pc, descriptor)
  if not gs or not pc or not valid(gs) or not valid(pc) then
   if world_key ~= nil then clear_all() end
   return false
  end
  local raw = type(descriptor) == 'table' and descriptor.lightning or nil
  if raw == nil then
   if world_key ~= nil then clear_all() end
   return false
  end
  local w_gs, w_pc = gs:GetWorld(), pc:GetWorld()
  if not valid(w_gs) or not valid(w_pc) or w_gs:GetAddress() ~= w_pc:GetAddress() then
   if world_key ~= nil then clear_all() end
   return false
  end
  local key = w_gs:GetFullName() .. '|' .. tostring(w_gs:GetAddress())
  if key == world_key and active_config ~= nil then
   return true
  end
  clear_all()
  local clean, why = M.validate(raw)
  if not clean then
   local map_id = tostring(descriptor.name or 'unknown')
   report_once('bad|' .. map_id, 'LIGHTNING_DISABLED|map=' .. map_id .. '|reason=' .. tostring(why))
   return false
  end
  world_key = key
  active_config = clean
  active_cues = type(descriptor.lightning_cues) == 'table' and descriptor.lightning_cues or nil
  last_seq = 0
  return true
 end

 function service.receive(pc, text)
  if not active_config or not world_key or not valid(pc) then return false end
  local w = pc:GetWorld()
  if not valid(w) or (w:GetFullName() .. '|' .. tostring(w:GetAddress())) ~= world_key then return false end
  local msg, why = M.parse_strike(text)
  if not msg then
   report_once('msg|' .. tostring(why), 'LIGHTNING_MESSAGE_DROPPED|reason=' .. tostring(why))
   return false
  end
  if msg.seq <= last_seq then return false end
  local storm = active_config.by_id[msg.storm_id]
  if not storm then
   report_once('storm|' .. msg.storm_id, 'LIGHTNING_MESSAGE_DROPPED|reason=unknown_storm|storm=' .. msg.storm_id)
   return false
  end
  last_seq = msg.seq
  local end_pt = {msg.x, msg.y, msg.z}

  -- Sounds play even when a storm has no bolt block or when bolt drawing is unavailable.
  if storm.strike_cue then
   play_cue(w, pc, storm.strike_cue, end_pt, false)
  end
  if storm.thunder_cue and active_cues then
   local tcue = active_cues[storm.thunder_cue]
   if tcue then
    local cam = camera_location(pc)
    local delay_s = cam and M.thunder_delay_s(tcue, cam, end_pt) or 0
    if delay_s <= THUNDER_IMMEDIATE_S then
     play_cue(w, pc, storm.thunder_cue, nil, true)
    else
     pending_thunder[#pending_thunder + 1] = {due = now_fn() + delay_s, cue_id = storm.thunder_cue}
    end
   else
    report_once('cue_missing:' .. storm.thunder_cue, 'LIGHTNING_SOUND_UNAVAILABLE|cue=' .. storm.thunder_cue .. '|reason=missing')
   end
  end

  -- Bolt drawing (skipped if storm has no bolt block).
  if storm.bolt and not bolts_disabled then
   while #live_strikes >= max_live do
    destroy_strike(live_strikes[1])
    table.remove(live_strikes, 1)
   end
   -- A bolt that can't be made is left out; the sounds and the match go on.
   local ok, strike = pcall(create_strike_actor, w, pc, storm, end_pt)
   if not ok then
    bolts_disabled = true
    local reason = tostring(strike):gsub('[|\r\n]', ' '):sub(1, 160)
    report_once('bolt_setup', 'LIGHTNING_BOLT_UNAVAILABLE|reason=' .. reason)
   elseif strike then
    live_strikes[#live_strikes + 1] = strike
   end
  end

  ensure_timer(pc)
  return true
 end

 function service.state()
  return {
   world_key = world_key,
   last_seq = last_seq,
   live_count = #live_strikes,
   thunder_count = #pending_thunder,
   timer_running = timer_running,
   bolts_disabled = bolts_disabled,
   flicker_disabled = flicker_disabled,
  }
 end

 return service
end

return setmetatable(M, {__call = function(_, env) return create_service(env) end})
