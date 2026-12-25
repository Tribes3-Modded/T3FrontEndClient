"""FIX(vehicle-crease-slide) T3FrontEndClient#855 [MUST STAY ACTIVE]: vehicles slide along steep creases the way they
do on steep slopes. The shared contact law (vehicle_motion.lua's rise(), lift(), steepest() and contact()) is the same
file in the host and the Starter: gullies drive like slopes, and on faces too steep to climb the drive adds no lift."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime, LuaError

MOTION = Path(__file__).resolve().parent / 'runtime-fixes' / 'vehicle_motion.lua'

# Two faces of normal Z `wall` whose crease rises `deg` degrees along X; with `ahead`, they meet that far ahead of a
# hull at the origin, and probe() answers as vehicle_ground.lua's sweep does: the nearest face a move reaches, or false.
WORLD = """
local function vec(x,y,z) return {X=x,Y=y,Z=z} end
function crease(wall,deg,extra)
 local phi=math.rad(deg)
 local cosa=wall/math.cos(phi)
 local sina=math.sqrt(1-cosa^2)
 local u=vec(-math.sin(phi),0,math.cos(phi))
 local faces={}
 for _,k in ipairs({1,-1}) do faces[#faces+1]=vec(u.X*cosa,k*sina,u.Z*cosa) end
 if extra then faces[#faces+1]=extra end
 return faces
end
function probe(faces,ahead)
 return function(d)
  local best
  for _,n in ipairs(faces) do
   local into=d.X*n.X+d.Y*n.Y+d.Z*n.Z
   local t=into<0 and ahead*n.X/into
   if t and t>=0 and t<=1 and (not best or t<best.t) then best={t=t,normal=n} end
  end
  if best then return true,best end
  return false
 end
end
G=1996.8
-- Up the crease at `speed`, the drive pushing level on with `push` (cm/s2) for one 25 ms frame: the velocity the slide
-- along the faces leaves, the one the drive asked for, and the one the hull had without the drive.
function slid(faces,deg,speed,push,limit)
 local phi=math.rad(deg)
 local v=vec(speed*math.cos(phi),0,speed*math.sin(phi))
 local from=vec(v.X+push*.025,v.Y,v.Z-G*.025)
 local had=vec(v.X,v.Y,v.Z-G*.025)
 local out=M.along(from,faces)
 local r=M.rise(faces,{1,1},limit)
 if r then out=M.lift(out,from,had,faces,r) end
 return out,from,had,M.along(from,faces)
end
"""


class VehicleCreaseSlideTests(unittest.TestCase):
    """The shared functions themselves, at the Grav Cycle's own limit (.325: TA's push against its weight)."""

    LIMIT = .325

    def lua(self, undo=()):
        source = MOTION.read_text('utf-8')
        for old, new in undo:
            self.assertEqual(source.count(old), 1, old)
            source = source.replace(old, new)
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.globals().M = lua.execute(source)
        lua.execute(WORLD)
        return lua

    def within(self, lua):
        # Walls of normal Z .2 (78 degrees) whose crease rises 40 degrees: a gully the hull climbs, as a 40 degree slope.
        # The slide keeps the drive's own part, and so does the contact law with the hull's limit given.
        return lua.eval(f"""(function()
         local faces=crease(.2,40)
         assert(M.rise(faces,{{1,1}},{self.LIMIT})==nil,'a 40 degree gully counted as too steep')
         local out,_,had,free=slid(faces,40,3000,40000,{self.LIMIT})
         assert(out.Z==free.Z,'the drive was cut in a gully it climbs')
         local v={{X=3000,Y=0,Z=0}}
         local a=M.contact({{X=400,Y=0,Z=-G}},v,.025,.05,probe(faces,100))
         local b,touched=M.contact({{X=400,Y=0,Z=-G}},v,.025,.05,probe(faces,100),nil,{{limit={self.LIMIT},gravity=G}})
         assert(touched and a.X==b.X and a.Y==b.Y and a.Z==b.Z,'the contact law cut the drive in a gully it climbs')
         return out.Z-M.along(had,faces).Z
        end)()""")

    def beyond(self, lua):
        # Walls of normal Z .087 (85 degrees) whose crease rises 75 degrees: steeper than the hull climbs. The slide turns
        # up it what the hull had, never the drive's push.
        return lua.eval(f"""(function()
         local faces=crease(math.cos(math.rad(85)),75)
         local r=M.rise(faces,{{1,1}},{self.LIMIT})
         assert(r and r.Z>.9,'a 75 degree crease counted as one the hull climbs')
         local out,from,had,free=slid(faces,75,3000,40000,{self.LIMIT})
         local most=math.max(from.Z,M.along(had,faces).Z)
         assert(out.Z<=most+1e-6,('the drive lifted the hull %.1f cm/s up the crease'):format(out.Z-most))
         assert(free.Z>most+100,'the push would not have lifted it either')
         return out.Z,free.Z
        end)()""")

    def sliver(self, lua):
        # The same steep crease with a strip of level ground the hull grazes: it took 5 cm/s, the walls 1000 each.
        return lua.eval(f"""(function()
         local faces=crease(math.cos(math.rad(85)),75,{{X=0,Y=0,Z=1}})
         assert(M.rise(faces,{{1,1,1}},{self.LIMIT})==nil,'level ground of an equal share should make it ground')
         assert(M.rise(faces,{{1000,1000,5}},{self.LIMIT}),'a grazed sliver of ground turned a steep crease into ground')
         return true
        end)()""")

    def slower(self, lua):
        # Deflection-only: whatever the drive and the entry, the speed after the slide is never more than before it.
        return lua.eval(f"""(function()
         local faces=crease(math.cos(math.rad(85)),75)
         local r=M.rise(faces,{{1,1}},{self.LIMIT})
         for _,vx in ipairs({{300,1500,3000,6000}}) do
          for _,vz in ipairs({{-800,0,400,2000}}) do
           for _,push in ipairs({{0,5600,40000}}) do
            local from={{X=vx+push*.025,Y=0,Z=vz-G*.025}}
            local had={{X=vx,Y=0,Z=vz-G*.025}}
            local out=M.lift(M.along(from,faces),from,had,faces,r)
            local before=math.sqrt(from.X^2+from.Y^2+from.Z^2)
            local after=math.sqrt(out.X^2+out.Y^2+out.Z^2)
            assert(after<=before+1e-6,('faster after the slide: %.1f over %.1f'):format(after,before))
            assert(out.Z<=math.max(from.Z,M.along(had,faces).Z)+1e-6,'lifted past what the hull had')
           end
          end
         end
         return true
        end)()""")

    def test_guard_a_crease_within_the_limit_passes_the_drive(self):
        # Up the gully faster than the hull coasts: the drive's own part, as on a 40 degree slope.
        self.assertGreater(self.within(self.lua()), 100)

    def test_guard_a_crease_beyond_the_limit_drops_the_drive(self):
        self.beyond(self.lua())

    def test_guard_a_grazed_sliver_cannot_make_a_steep_crease_ground(self):
        self.sliver(self.lua())

    def test_guard_deflection_only_is_never_faster(self):
        self.slower(self.lua())

    def test_guard_the_limit_is_the_hulls_own_climb(self):
        # TA's Grav Cycle: a level push of 1100/18.17*.96 against its weight 1040*.0192 holds it on a face of normal Z
        # g/sqrt(p^2+g^2); a law that never pushes up is held to the walkable floor; one with no say too.
        lua = self.lua()
        p, g = 1100 / 18.17 * .96, 1040 * .0192
        got = lua.eval(f"M.steepest(function(n,s) return {p}*n.Z-{g}*math.sqrt(n.X^2+n.Y^2) end,.7)")
        self.assertAlmostEqual(got, g / (p * p + g * g) ** .5, places=6)
        self.assertEqual(lua.eval("M.steepest(function() return -1 end,.7)"), .7)
        self.assertEqual(lua.eval("M.steepest(function() return nil end,.7)"), .7)
        self.assertEqual(lua.eval("M.steepest(nil)"), .7)

    # The undo proofs: each rule taken out, and the guard on it fails.
    EVERY_FACE = (('local n=add({X=0,Y=0,Z=0},sum,1/l)\n', 'local n=normals[1]\n'),)
    EQUAL_SHARES = (('  local w=tonumber(took and took[i]) or 0\n', '  local w=1\n'),)
    DRIVE_KEPT = ((' if v.Z<=from.Z or r.Z<=1e-6 then return v end\n', ' if true then return v end\n'),)

    def test_the_guards_fail_without_each_rule(self):
        with self.assertRaisesRegex(LuaError, 'a 40 degree gully counted as too steep'):
            self.within(self.lua(self.EVERY_FACE))
        with self.assertRaisesRegex(LuaError, 'a grazed sliver of ground turned a steep crease into ground'):
            self.sliver(self.lua(self.EQUAL_SHARES))
        with self.assertRaisesRegex(LuaError, 'the drive lifted the hull [0-9.]+ cm/s up the crease'):
            self.beyond(self.lua(self.DRIVE_KEPT))
        with self.assertRaisesRegex(LuaError, 'faster after the slide|lifted past what the hull had'):
            self.slower(self.lua(self.DRIVE_KEPT))


if __name__ == '__main__':
    unittest.main()
