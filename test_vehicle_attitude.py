"""T3BackEndServer#1037: W and S tilt a hover in the air, through the real controls, hover rule and driver."""
import unittest

import test_vehicle_motion as motion

ROOM = """
do
 local plain=sweep
 sweep=function(a,b,boxes,delta) if delta.tilt then tilts=(tilts or 0)+1;return noRoom==true end;return plain(a,b,boxes,delta) end
end
"""
WATCH = """
do
 local set=pc.SetControlRotation
 function pc:GetControlRotation() return {Pitch=3,Yaw=yaw,Roll=stick or 0} end
 function pc:SetControlRotation(r) stick=r.Roll;set(self,r) end
end
"""


class VehicleAttitudeTests(motion.VehicleMotionTests):
    def fly(self, role='grav_cycle', height=60000):
        fixture = motion.FIXTURE
        motion.FIXTURE = fixture.replace('function build(role,at)', ROOM + 'function build(role,at)').replace(
            ' local row={pawn=pawn', ' hull=body\n local row={pawn=pawn')
        try:
            vm = self.start(role, height)
        finally:
            motion.FIXTURE = fixture
        vm.execute(WATCH)
        return vm

    def test_w_and_s_tilt_the_grav_cycle_and_letting_go_holds_it(self):
        vm = self.fly()
        vm.execute("""
            run(1,60,{W=true});assert(stick==-1)
            local down=-hull.RelativeRotation.Roll;assert(down<-8.5 and down>-10.4,down)
            run(1,60);assert(stick==0)
            local held=-hull.RelativeRotation.Roll;run(1,60)
            assert(math.abs(-hull.RelativeRotation.Roll-held)<.01)
            run(3,60,{S=true});assert(stick==1 and -hull.RelativeRotation.Roll>8)
        """)

    def test_the_beowulf_has_no_tilt_control(self):
        vm = self.fly('assault_tank')
        vm.execute('run(2,60,{W=true});assert(stick==0 and hull.RelativeRotation.Roll==0)')

    def test_the_mouse_tilts_where_the_numbers_say_so(self):
        vm = self.fly()
        vm.execute("""
            local plain=hover
            hover=function(role,floor,scale) return plain(role,floor,scale,nil,
             {control='mouse',mouse=.785,force=7*.785,damping=16,level=20,inertia=1,ground=7*.785/30}) end
            build('grav_cycle',{X=0,Y=0,Z=60000});run(.1,60)
        """ + WATCH + """
            local dy=0
            function pc:GetInputAnalogKeyState(k) return k.KeyName=='MouseY' and dy or 0 end
            run(1,60,{W=true});assert(stick==0 and math.abs(hull.RelativeRotation.Roll)<.01,'the throttle tilts it')
            dy=100;run(1,60);dy=0;assert(stick==1)
            run(8,60);assert(math.abs(-hull.RelativeRotation.Roll-15.95)<.1)
            dy=-100;run(1,60);assert(stick==-1)
        """)

    def test_a_tilt_without_room_is_refused_but_the_vehicle_still_drives(self):
        vm = self.fly()
        vm.execute("""
            noRoom=true
            run(1,60,{W=true})
            assert(tilts>30 and hull.RelativeRotation.Roll==0 and flat()>1000)
        """)

    def test_the_players_view_never_keeps_the_stick(self):
        for how in ("run(1/60,60,{W=true,G=true})", "driver.tick(pc,now+1,false)", "driver.close()",
                    "pc.Pawn=nil;driver.tick(pc,now+1,true)"):
            with self.subTest(how=how):
                vm = self.fly()
                vm.execute('run(.5,60,{W=true});assert(stick==-1);' + how + ';assert(stick==0)')


# Only this file's own tests: the shared ones run in test_vehicle_motion.
for _name in dir(motion.VehicleMotionTests):
    if _name.startswith('test_') and _name not in vars(VehicleAttitudeTests):
        setattr(VehicleAttitudeTests, _name, None)


if __name__ == '__main__':
    unittest.main()
