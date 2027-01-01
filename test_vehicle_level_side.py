"""Starter #1117. Drive alongside a teammate using the ordinary steering and movement steps."""
import unittest

import test_vehicle_hold as hold
import test_vehicle_motion as motion


class LevelSideTests(unittest.TestCase):
    def drive(self, side, hz, miss, source=None):
        before = f"directory=[[{motion.RUNTIME.as_posix()}/]];" + motion.PLAYERS
        if source:
            before += """
            local original=loadfile
            function loadfile(path)
             if path:find('vehicle_hold.lua',1,true) then return assert(load([====[%s]====])) end
             return original(path)
            end
            """ % source
        vm = motion.VehicleMotionTests.start(self, 'grav_cycle', 95, motion.BOX, before=before)
        vm.execute("""
            local y,hz,miss=...
            local teammate=player(me.at.X+70,y,2,nil)
            local frame=0
            function teammate.CapsuleComponent:GetScaledCapsuleHalfHeight()
             if frame<=miss then
              if y>0 then error('height unavailable') end
              return nil
             end
             return 90
            end
            for i=1,4 do frame=i;run(1/hz,hz,{W=true}) end
        """, side, hz, miss)
        self.assertEqual(vm.eval('me.at.Y'), 0, 'straight line')
        self.assertEqual(vm.eval('apart'), 0)
        self.assertGreater(vm.eval('me.at.X'), 0)
        return vm.eval('me.at.X')

    def test_guard_drive_straight_alongside_a_teammate_on_the_right(self):
        for hz in (30, 60, 144):
            with self.subTest(hz=hz):
                self.assertAlmostEqual(self.drive(90, hz, 1), self.drive(90, hz, 0))

    def test_guard_drive_straight_alongside_a_teammate_on_the_left(self):
        for hz in (30, 60, 144):
            with self.subTest(hz=hz):
                self.assertAlmostEqual(self.drive(-90, hz, 4), self.drive(-90, hz, 0))

    def test_guard_both_drives_need_the_measured_side(self):
        start = hold.SOURCE.index('   -- FIX(vehicle-level-side)')
        end = hold.SOURCE.index('   -- Unread, or deep inside:', start)
        for side in (-90, 90):
            with self.subTest(side=side):
                with self.assertRaisesRegex(AssertionError, 'straight line'):
                    self.drive(side, 60, 1, hold.SOURCE[:start] + hold.SOURCE[end:])

    def test_only_one_level_box_at_the_players_height_supplies_this_side(self):
        for change in ('', 'rot.Pitch=1', 'rot.Roll=-1', 'boxes[2]=boxes[1]', 'b.at.Z=41',
                       'b.CapsuleComponent.GetScaledCapsuleRadius=nil', 'b.GetClass=nil',
                       'b.at.Y=40', 'b.CapsuleComponent.GetScaledCapsuleHalfHeight=function() return 1 end'):
            with self.subTest(change=change):
                vm = hold.rules()
                vm.execute("""
                    b=body('Medium',nil,nil,70,90)
                    b.CapsuleComponent.GetScaledCapsuleHalfHeight=nil
                    rot={Pitch=0,Yaw=0,Roll=0}
                    boxes[1].component.K2_GetComponentRotation=function() return rot end
                """ + change)
                self.assertEqual(vm.eval('select(3,hold.sides(car,boxes)(b))'), 'centre' if change else 'side')
