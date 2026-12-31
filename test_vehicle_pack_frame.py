"""Exercise pack-driven seat and Eye placement with synthetic network actors."""
import unittest

from lupa.lua54 import LuaRuntime

import test_vehicle_client as client
import test_vehicle_model as model


class VehicleSeatFrameTests(unittest.TestCase):
    start = client.VehicleClientTests.start
    assert_healthy = client.VehicleClientTests.assert_healthy

    def test_mount_and_lean_follow_the_source_frame(self):
        lua = LuaRuntime()
        lua.execute(model.FIXTURE.replace('/TA/VEH/', '/T2/VEH/'))
        lua.globals().factory = lua.execute(model.MODEL.read_text(encoding='utf8'))
        lua.globals().make = lua.execute(model.FLEET_SOURCE.read_text(encoding='utf8'))
        lua.execute("""
            env.rows={vehicles={pack='T2-VEH'},packs={{id='T2-VEH',sha256='046ff924'..string.rep('a',56)}}}
            local c=env.choice
            c.spec.pack='T2-VEH';c.spec.forward_x=true;c.spec.scale=2
            c.spec.paints={c.spec.paints[1],c.spec.paints[1],c.spec.paints[1]}
            c.seats.Seat_Driver={name='Seat_Driver',bone='Driver',socket='Mount0',visible=true,
                place={location={3,4,5},rotation={1,2,3}}}
            local fleet=make(env,{c},factory)
            local m=fleet.observer('scout_flier',3)
            local place=m.seatPlace(false)
            assert(place.visible and place.bone=='Driver' and place.name=='Seat_Driver')
            assert(place.location[1]==6 and place.location[2]==8 and place.location[3]==10 and place.rotation[2]==2)
            m.prepare(world)
            local a,why=m.localPilot(p,2)
            assert(a,why)
            local root=a.RootComponent
            assert(root.socket:ToString()=='T2_VEH_046ff924_scout_flier_T2_I3')
            assert(root.RelativeRotation.Yaw==0)
            m.pilotPose(p,{Pitch=0,Yaw=-90,Roll=-30})
            assert(math.abs(root.RelativeRotation.Pitch-30)<.0001)
            local body=m.bodyRotation(root.RelativeRotation)
            assert(math.abs(body.Roll+30)<.0001 and math.abs(body.Yaw+90)<.0001)
            env.rows.vehicles.sha256=string.rep('b',64)
            assert(not pcall(make,env,{c},factory))
            env.rows.vehicles.sha256=nil
            c.spec.pack='TA-VEH'
            assert(not pcall(make,env,{c},factory))
        """)

    def test_eye_on_a_banked_vehicle_moves_with_the_source_socket(self):
        run = self.start(client.WEAPON_FIXTURE + client.CAMERA_FIXTURE + """
            env.rows.vehicles.choices={{spec={forward_x=true,role='scout_flier',scale=2},eye={location={3,4,5}}}}
        """)
        self.lua.globals().modelFactory = self.lua.execute(model.MODEL.read_text(encoding='utf8'))
        run("""
            local car=vehicle(13,'scout_flier')
            local row=visible[13]
            row.model=modelFactory({choice={spec={forward_x=true},seats={Seat_Driver={name='Seat_Driver'}}}})
            local root=row.actor.RootComponent
            root.RelativeRotation={Pitch=0,Yaw=0,Roll=0}
            possess(car);tick();tick()
            local function check(x,y,z)
             local at=camera.RootComponent.loc
             assert(math.abs(at.X-x)<.001 and math.abs(at.Y-y)<.001 and math.abs(at.Z-z)<.001)
            end
            check(6,8,10)
            root.RelativeRotation={Pitch=0,Yaw=0,Roll=30}
            tick()
            check(6,8*math.cos(math.rad(30))+5,10*math.cos(math.rad(30))-4)
            assert(#probes==0)
            possess(p);tick()
            assert(camera.dead)
        """)

    def test_only_available_passenger_seats_are_offered(self):
        for single in (False, True):
            with self.subTest(single=single):
                run = self.start('env.rows.roles={grav_cycle={driver_only=' + str(single).lower() + '}}')
                run("crewVehicle(42,'grav_cycle');tick();tick({G=true})")
                self.assertEqual('board|42' in str(client.VehicleClientTests.actions(self)), not single)
