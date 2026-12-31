"""Starter #748. Exercise the real chase tick and cleanup with failing attachments."""
import unittest

import test_vehicle_client as client


class ChaseGunTest(unittest.TestCase):
    start = client.VehicleClientTests.start
    assert_healthy = client.VehicleClientTests.assert_healthy

    def ride(self, before=''):
        run = self.start(client.WEAPON_FIXTURE + client.CAMERA_FIXTURE)
        run("""
            function part(parent)
             local c=object();c.parent=parent;c.kids={};c.visible=true;c.writes=0
             function c:GetAttachParent()return self.parent end
             function c:GetNumChildrenComponents()return #self.kids end
             function c:GetChildComponent(i)return self.kids[i+1] end
             function c:IsVisible()return self.visible end
             function c:SetVisibility(v,propagate)
              assert(not propagate);self.writes=self.writes+1;self.visible=v
             end
             if parent then table.insert(parent.kids,c) end
             return c
            end
            gun=part();first=part(gun);socket=part(gun);arc=part(socket)
            function p:GetGunMesh1P()return gun end
            function move()socket.kids={};arc.parent=part();arc.parent.kids={arc} end
            function failOnce()
             local n=0
             function arc:GetAttachParent()
              n=n+1;if n==1 then error('transient') end
              return self.parent
             end
            end
            tick()
        """)
        run(before)
        run("mount(13,'grav_cycle')")
        return run

    def test_unreadable_sibling(self):
        for fault in ("function first:IsVisible()error('read')end",
                      "function first:GetNumChildrenComponents()error('count')end",
                      "function gun:GetChildComponent(n)if n==0 then error('child')end return self.kids[n+1] end",
                      "function first:SetVisibility()error('write')end"):
            with self.subTest(fault=fault):
                self.ride(fault)("""
                    tick({},.3);assert(not arc.visible and arc.writes==1)
                    possess(p);tick();assert(arc.visible and arc.writes==2)
                    local n=0
                    for _,e in ipairs(events) do if e:match('^VEHICLE_GUN_EFFECTS_UNAVAILABLE') then n=n+1 end end
                    assert(n==1)
                """)

    def test_revalidate_after_read(self):
        for change in ("move()", "p.Controller=object()", "gun=part()", "arc.world=object()"):
            with self.subTest(change=change):
                self.ride("function arc:IsVisible() " + change + ";return true end")(
                    "assert(arc.visible and arc.writes==0);possess(p);tick();assert(arc.writes==0)")

    def test_one_retry_only_for_failed_child(self):
        self.ride()("""
            failOnce();possess(p);tick()
            assert(first.visible and not arc.visible)
            tick();tick();assert(arc.visible and arc.writes==2 and first.writes==2)
            local n=0
            for _,e in ipairs(events) do if e=='VEHICLE_GUN_EFFECTS_HIDDEN|3' then n=n+1 end end
            assert(n==1)
        """)

    def test_gun_temporarily_missing(self):
        self.ride()("""
            local saved=gun;gun=nil;possess(p);tick()
            assert(not arc.visible);gun=saved;tick();assert(arc.visible and arc.writes==2)
        """)

    def test_retry_cannot_follow_another_owner(self):
        for change in ("move()", "gun=part()", "p.Controller=object()", "arc.world=object()", "arc.dead=true",
                       "function arc:GetAddress() return gun end"):
            with self.subTest(change=change):
                self.ride()("failOnce();possess(p);tick();" + change +
                            ";tick();tick();assert(not arc.visible and arc.writes==1)")

    def test_retry_is_bounded(self):
        self.ride()("""
            local n=0
            function arc:GetAttachParent()n=n+1;error('gone') end
            possess(p);for i=1,12 do tick() end
            assert(n==2 and arc.writes==1 and first.visible)
        """)

    def test_shutdown_has_no_next_tick(self):
        self.ride()("failOnce();service.stop();assert(arc.visible and arc.writes==2 and first.visible)")

    def test_partial_hide(self):
        self.ride("""
            local set=arc.SetVisibility
            function arc:SetVisibility(v,c)
             set(self,v,c);if not v then error('late') end
            end
        """)("assert(not arc.visible);possess(p);tick();assert(arc.visible and arc.writes==2)")

    def test_immediate_remount(self):
        self.ride()("""
            failOnce();possess(p);tick();assert(not arc.visible)
            mount(13,'grav_cycle');assert(not arc.visible)
            possess(p);tick();assert(arc.visible and arc.writes==2)
        """)

    def test_replacement_body(self):
        self.ride()("""
            failOnce();possess(p);tick()
            local q=object();q.Controller=pc;q.PlayerState=ps
            env.infantry=function(v)return v==q or v==p end
            possess(q);tick();assert(not arc.visible and arc.writes==1)
        """)

    def test_remount_with_another_transient_read(self):
        for change, restored in (("", True), ("move()", False), ("gun=part()", False)):
            with self.subTest(change=change):
                run = self.ride()
                run("failOnce();possess(p);tick();failOnce();mount(13,'grav_cycle');assert(not arc.visible)")
                run(change + "\npossess(p);tick();tick()")
                run("assert(arc.visible and arc.writes==2)" if restored else
                    "assert(not arc.visible and arc.writes==1)")

    def test_gun_read_can_transfer_attachment(self):
        transfer = """
            function p:GetGunMesh1P() move();return gun end
        """
        with self.subTest(action="hide"):
            self.ride("function arc:IsVisible() " + transfer + " return true end")(
                "assert(arc.visible and arc.writes==0)")
        with self.subTest(action="restore"):
            self.ride()("function arc:GetAttachParent() " + transfer + " return self.parent end\n"
                        "possess(p);tick();tick();assert(not arc.visible and arc.writes==1)")

    def test_shutdown_during_gun_scan_does_not_hide_after_cleanup(self):
        for change in ("service.stop()", "function p:GetGunMesh1P()if not stopped then stopped=true;service.stop() end return gun end"):
            with self.subTest(change=change):
                self.ride("function arc:IsVisible() " + change + " return true end")(
                    "assert(arc.visible and arc.writes==0 and first.visible and socket.visible)")
        self.ride()("assert(not arc.visible);service.stop();assert(arc.visible and arc.writes==2)")

    def test_gun_read_can_transfer_body_on_an_ordinary_ride(self):
        for change in ("p.Controller=object()", "p.PlayerState=object()"):
            with self.subTest(change=change):
                self.ride("function arc:IsVisible() function p:GetGunMesh1P() " + change +
                          " return gun end return true end")("assert(arc.visible and arc.writes==0)")
