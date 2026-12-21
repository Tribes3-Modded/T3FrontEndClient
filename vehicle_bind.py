"""Render-only repairs for the pinned TA-VEH 2026.12.20.001 and TA-BASE 2026.12.21.001 cooks.

TA-BASE 2026.12.21.001 ships the same terminal and pad mesh bytes as 2026.12.19.002 through 2026.12.20.002
(same source_sha), so the same repair applies.

An extra component transform displaced rigid parts of three meshes. Undo
it and rebuild the surface tangents. Skeletons, normals, UVs, material
sections and sockets stay intact. Retire each layout when its pack advances.
"""
from dataclasses import dataclass
from hashlib import sha256
from math import acos, sqrt
from struct import Struct, pack_into, unpack_from

from asset_packs import AssetPackRefused


@dataclass(frozen=True)
class _Layout:
    mesh: str
    source_sha: str
    position_sha: str
    render_sha: str
    joints: int
    indices: int
    triangles: int
    vertices: int
    uv_sets: int
    # End vertex (exclusive), palette offset, bone count per material.
    sections: tuple

    @property
    def positions(self):
        return self.indices + self.triangles * 6 + 16

    @property
    def frames(self):
        return self.positions + self.vertices * 12 + 26

    @property
    def uv(self):
        return self.frames + self.vertices * 8 + 8

    @property
    def weights(self):
        return self.uv + self.vertices * 4 * self.uv_sets + 34


# Exact LOD0 buffers of the three verified UE 5.3 exports. No map,
# manifest or server can specify offsets, lengths or repair operations.
# TA-VEH 2026.12.20.001 keeps 2026.12.19.001's SK_VEH_Beowulf bytes (55e606be), so TANK still applies.
PACK_SHA = '0cf018905ae2a83462cfe4a9acf3467f98fe88b39724b7e04056fed1d648e0e7'
# FIX(ta-base-station-repin) T3BackEndServer#872: TA-BASE 2026.12.21.001 keeps the earlier terminal and pad meshes.
# Depends on: vehicle_assets.STATION pinning the same pack.json sha256.
BASE_SHA = '743e38ab5a57f54407a523af94cc40033fdc1c812e212e273253fddba9c07f07'
TANK = _Layout(
    'Beowulf/SK_VEH_Beowulf.uexp',
    '55e606beb4a7754ce1914055473cac18cf48d49d5c999ebb95915d7ae72f7432',
    '85be9c67c0bce79b86189679ed1244cf2826c02edf420a16d2b564765acb9e39',
    'ad581d0ff842a447ff13a8ab158ba76931740d1a06aec68dff42cfd5d8ceddd3',
    104, 13948, 24474, 23212, 2, ((13921, 13530, 50), (23212, 13701, 2)))
TERMINAL = _Layout(
    'VehicleStation/SK_STN_Vehicle.uexp',
    '200ee61432e385cddc84f98388fe62556716187ebcac65482767aff8bc14afc8',
    '049b15d33deb2805c7ac4dc39d850b0d721e216e6d0d743dcbac9834693ff99d',
    'a48d84c815481f35f993d9936d94b15741ca122e2e8c0208559c265a422580a7',
    17, 4484, 3322, 4091, 1, ((4031, 4308, 5), (4091, 4389, 4)))
PAD = _Layout(
    'VehiclePad/SK_STN_VehicleSpawner.uexp',
    '54f89db6671994d0e79b23d7823975e3da38bace125a755b4abee036b51213c4',
    'ee9f6f65a251de18205fd358d70a55cf3ce013e0110e0ba3e107785d1190c493',
    '904ab2112534dca4c94023948460af4053264a8621ccd5bfbda7c7353c9d7521',
    112, 14772, 8846, 10235, 1, ((10203, 14378, 52), (10235, 14553, 1)))
_PARENT = 2431 + 4 + 8
_VECTOR = Struct('<3f')


def _undo_pose(point, pose):
    """Apply the inverse of a unit quaternion and translation."""
    x, y, z, w, tx, ty, tz = pose
    a, b, c = point[0] - tx, point[1] - ty, point[2] - tz
    u, v, h = 2 * (y*c - z*b), 2 * (z*a - x*c), 2 * (x*b - y*a)
    return (a - w*u + y*h - z*v, b - w*v + z*u - x*h, c - w*h + x*v - y*u)


def corrected_positions(raw, layout=TANK):
    """Return verified render bytes. Never write into a source or a mounted game."""
    if sha256(raw).hexdigest() != layout.source_sha:
        raise AssetPackRefused('Unexpected mesh data. Verify the asset pack.')
    chains = []
    poses = 2431 + 8 + layout.joints * 12
    for index in range(layout.joints):
        parent, = unpack_from('<i', raw, _PARENT + index * 12)
        pose = unpack_from('<7d', raw, poses + index * 80)
        chains.append((chains[parent] if parent >= 0 else ()) + (pose,))

    result = bytearray(raw)
    # All three cooks have one full-weight influence per vertex.
    first, positions, weights = 0, layout.positions, layout.weights
    for end, offset, count in layout.sections:
        bones = unpack_from(f'<{count}H', raw, offset)
        for vertex in range(first, end):
            pos = positions + vertex * _VECTOR.size
            point = _VECTOR.unpack_from(raw, pos)
            joint = bones[raw[weights + vertex * 8]]
            for pose in chains[joint]:
                point = _undo_pose(point, pose)
            _VECTOR.pack_into(result, pos, *point)
        first = end
    if sha256(result).hexdigest() != layout.position_sha:
        raise AssetPackRefused('Model render copy failed verification. Update the Starter.')
    return bytes(result)


def _unit(x, y, z):
    length = sqrt(x*x + y*y + z*z)
    return (x / length, y / length, z / length) if length > 1e-12 else (0., 0., 0.)


def _project(edge, normal):
    x, y, z = edge
    a, b, c = normal
    dot = x*a + y*b + z*c
    return _unit(x - dot*a, y - dot*b, z - dot*c)


def _edge(p, q):
    return q[0] - p[0], q[1] - p[1], q[2] - p[2]


def _tangents(result, layout):
    # UV0 drives the normal maps. UE generated the original tangent X
    # against the displaced triangles. Rebuild it from the corrected
    # surface, averaging projected face directions by corner angle.
    count, start, positions = layout.vertices, layout.frames, layout.positions
    uv_start, stride = layout.uv, layout.uv_sets * 4
    xyz = [_VECTOR.unpack_from(result, positions + i * 12) for i in range(count)]
    uv = [unpack_from('<2e', result, uv_start + i * stride) for i in range(count)]
    normals = [_unit(*unpack_from('<3b', result, start + i * 8 + 4)) for i in range(count)]
    totals = [[0., 0., 0.] for _ in range(count)]
    for face in range(layout.triangles):
        a, b, c = unpack_from('<3H', result, layout.indices + face * 6)
        du, dv = uv[b][0] - uv[a][0], uv[b][1] - uv[a][1]
        eu, ev = uv[c][0] - uv[a][0], uv[c][1] - uv[a][1]
        det = du * ev - dv * eu
        if not det:
            continue
        sign = 1 if det > 0 else -1
        ab, ac = _edge(xyz[a], xyz[b]), _edge(xyz[a], xyz[c])
        tangent = _unit(*(sign * (ab[i]*ev - ac[i]*dv) for i in range(3)))
        for i, j, k in ((a, b, c), (b, c, a), (c, a, b)):
            normal = normals[i]
            x, y, z = _project(_edge(xyz[i], xyz[j]), normal)
            u, v, w = _project(_edge(xyz[i], xyz[k]), normal)
            # Quantize the angle to avoid platform-specific libm rounding.
            weight = round(acos(max(-1., min(1., x*u + y*v + z*w))), 5)
            tx, ty, tz = _project(tangent, normal)
            totals[i][0] += tx * weight
            totals[i][1] += ty * weight
            totals[i][2] += tz * weight

    for i, total in enumerate(totals):
        x, y, z = _unit(*total)
        if x or y or z:  # Keep the authored fallback for degenerate UVs.
            pack_into('<3b', result, start + i * 8, round(127*x), round(127*y), round(127*z))


def corrected_render(raw, layout=TANK):
    """Build once per content cache. Only positions and tangent XYZ may change."""
    result = bytearray(corrected_positions(raw, layout))
    _tangents(result, layout)
    if sha256(result).hexdigest() != layout.render_sha:
        raise AssetPackRefused('Model surface verification failed. Update the Starter.')
    return bytes(result)
