"""A speed setting succeeds only when the player's movement component returns the requested value."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


class MovementReadbackTests(unittest.TestCase):
    def run_case(self, check):
        lua = LuaRuntime()
        source = Path(__file__).parent / 'runtime-fixes/movement_limits.lua'
        lua.globals().factory = lua.execute(source.read_text(encoding='utf-8'))
        lua.execute("""
            local live,queued=true,nil
            local lines={}
            local function report(s) lines[#lines+1]=s end
            local function count(prefix)
             local n=0
             for _,s in ipairs(lines) do if s:sub(1,#prefix)==prefix then n=n+1 end end
             return n
            end
            function ExecuteInGameThreadWithDelay(ms,f) assert(ms==25 and not queued);queued=f end
            local function tick(n)
             for _=1,n or 1 do local f=assert(queued);queued=nil;f() end
            end
            local function float(x) return (string.unpack('f',string.pack('f',x))) end
            local function address(self) return self.id end
            local function valid(o) return o and not o.invalid end
            local function body(id,speed)
             local p={id=-id,bInitialized=true,GetAddress=address,GetClass=function()
              return {GetFullName=function() return 'Class.BP_TopazCharacter_Light_C' end} end}
             local raw={MaxJetpackSpeed=speed,MaxSkiSpeed=6200,MaxMoveSpeedWhileHoldingFlag=5700,
               BrakingDecelerationJetpacking=250,JetpackBrakingDecelerationWithFlag=85,
               FallingZTerminalVelocity=-8000,TerminalVelocityOverride=18000,AirResistanceWithFlag=.01}
             local writes={}
             p.CharacterMovement=setmetatable({id=id,GetAddress=address,GetOwner=function() return p end},{
              __index=function(_,k) if p.read then p.read(k) end;return raw[k] end,
              __newindex=function(_,k,v)
               writes[k]=(writes[k] or 0)+1
               if not p.write or p.write(k,v,writes[k]) then raw[k]=float(v) end
              end})
             return p,raw,writes
            end
            local p,raw,writes=body(1,8960)
            local function start(rules,caps)
             local service=factory({valid=valid,report=report,rules=rules,caps=caps})
             service.start(function() return {p} end,function()return live end)
             return service
            end
            local function stop()
             live=false;tick();assert(not queued)
            end
            local jet='MaxJetpackSpeed'
            local ok='MOVEMENT_LIMIT_SET|jet_speed_limit_kmh|MaxJetpackSpeed|'
        """ + check)

    def test_guard_retry_once_for_same_body_and_accept_returned_float(self):
        for setting in (0, 400):
            with self.subTest(setting=setting):
                self.run_case("""
                    p.write=function(_,_,n) return n>1 end
                    local target=SETTING==0 and 1e9 or float(SETTING/.036)
                    start({jet_speed_limit_kmh=SETTING})
                    assert(raw[jet]==8960 and count(ok)==0)
                    tick(3);assert(writes[jet]==1)
                    tick();assert(raw[jet]==target and writes[jet]==2 and count(ok)==1)
                    tick(40);assert(writes[jet]==2)
                    raw[jet]=8960;tick();assert(raw[jet]==target and count(ok)==1)
                    stop();assert(raw[jet]==8960)
                """.replace('SETTING', str(setting)))

    def test_guard_delayed_value_needs_no_second_write(self):
        self.run_case("""
            p.write=function(_,_,n) return n>1 end
            start({jet_speed_limit_kmh=400})
            assert(count(ok)==0)
            raw[jet]=float(400/.036);tick(10)
            assert(writes[jet]==1 and count(ok)==1)
            stop();assert(raw[jet]==8960)
        """)

    def test_guard_exact_receipt_after_late_exception_and_wrong_rounding(self):
        for fault in ("error('late')", "p.read=function()p.read=nil;error('read')end"):
            with self.subTest(fault=fault):
                self.run_case("""
                    p.write=function(k,v,n)
                     if n==1 then raw[k]=float(v);FAULT end
                     return true
                    end
                    start({jet_speed_limit_kmh=400})
                    tick(9);assert(writes[jet]==1 and count(ok)==1)
                    stop();assert(raw[jet]==8960)
                """.replace('FAULT', fault))
        self.run_case("""
            local wrong=float(400/.036)-1/1024
            p.write=function(k,v)raw[k]=wrong;return false end
            start({jet_speed_limit_kmh=400});tick(20);stop()
            assert(count(ok)==0 and writes[jet]==1 and raw[jet]==wrong)
        """)

    def test_guard_permanent_refusal_is_bounded_and_other_fields_still_work(self):
        for failure in ('return false', "error('denied')"):
            with self.subTest(failure=failure):
                self.run_case("""
                    p.write=function(k) if k==jet then FAILURE end;return true end
                    start({},{light=1000})
                    assert(raw.MaxSkiSpeed==1e9 and raw.FallingZTerminalVelocity==-1e9)
                    tick(200)
                    assert(writes[jet]==2 and count(ok)==0 and count('MOVEMENT_LIMIT_ERROR|')==1)
                    stop()
                    assert(writes[jet]==2 and raw.MaxSkiSpeed==6200 and raw.FallingZTerminalVelocity==-8000)
                    assert(count('MOVEMENT_LIMITS_RESTORED|6')==1)
                """.replace('FAILURE', failure))

    def test_guard_do_not_overwrite_changed_value_or_owner(self):
        for change in ('raw[jet]=8100', 'p.CharacterMovement.GetOwner=function()return nil end',
                       'p.read=function(k) if k==jet then p.id=-99 end end', 'p.id=-99'):
            with self.subTest(change=change):
                self.run_case("""
                    p.write=function(_,_,n) return n>1 end
                    start({jet_speed_limit_kmh=0})
                    CHANGE
                    local observed=raw[jet]
                    tick(20);stop()
                    assert(writes[jet]==1 and raw[jet]==observed and count(ok)==0)
                """.replace('CHANGE', change))

    def test_guard_check_the_target_again_before_writing(self):
        with self.subTest(action='first read'):
            self.run_case("""
                p.read=function(k) if k==jet then p.id=-99;p.read=nil end end
                start({jet_speed_limit_kmh=0});tick(20);stop()
                assert(raw[jet]==8960 and not writes[jet] and count(ok)==0)
            """)
        for action in ('retry', 'restore'):
            with self.subTest(action=action):
                self.run_case("""
                    local retry='ACTION'=='retry'
                    p.write=function(_,_,n) return not retry or n>1 end
                    start({jet_speed_limit_kmh=0})
                    if retry then tick(3) end
                    local reads=0
                    p.CharacterMovement.GetOwner=function()
                     reads=reads+1
                     if reads==2 then raw[jet]=8100 end
                     return p
                    end
                    if retry then tick() end
                    stop();assert(raw[jet]==8100 and writes[jet]==1)
                """.replace('ACTION', action))

    def test_guard_fresh_body_and_new_setting_do_not_inherit_a_retry(self):
        self.run_case("""
            p.write=function(_,_,n) return n>1 end
            start({jet_speed_limit_kmh=0})
            local old,attempts=raw,writes
            rawset(p.CharacterMovement,'invalid',true)
            p,raw,writes=body(1,6720)
            tick();assert(writes[jet]==1 and raw[jet]==1e9 and count(ok)==1)
            tick(8);stop();assert(old[jet]==8960 and attempts[jet]==1 and raw[jet]==6720)
            live=true
            start({jet_speed_limit_kmh=360})
            tick(8);assert(raw[jet]==10000)
            stop();assert(raw[jet]==6720)
        """)

    def test_guard_an_absent_body_misses_its_retry_window(self):
        self.run_case("""
            p.write=function(_,_,n) return n>1 end
            start({jet_speed_limit_kmh=0});p.bInitialized=false
            tick(8);p.bInitialized=true;tick(8);stop()
            assert(raw[jet]==8960 and writes[jet]==1 and count(ok)==0)
        """)

    def test_guard_restore_never_changes_a_reassigned_body(self):
        self.run_case("""
            start({jet_speed_limit_kmh=0})
            assert(raw[jet]==1e9)
            local other=body(2,6720)
            other.CharacterMovement=p.CharacterMovement
            p.CharacterMovement.GetOwner=function()return other end
            stop()
            assert(raw[jet]==1e9 and writes[jet]==1 and count('MOVEMENT_LIMITS_RESTORED|0')==1)
        """)

    def test_guard_restoration_checks_each_field_and_survives_setter_failure(self):
        for failure in ('return false', "error('refused')", "raw[k]=v;error('late')",
                        "p.read=function()p.read=nil;error('read')end;return false"):
            with self.subTest(failure=failure):
                self.run_case("""
                    start({jet_speed_limit_kmh=0,ski_speed_limit_kmh=0,jet_brake='off'})
                    raw.MaxSkiSpeed=7070
                    p.write=function(k,v) if k==jet then FAILURE end;return true end
                    stop()
                    assert(raw.MaxSkiSpeed==7070 and raw.BrakingDecelerationJetpacking==250)
                    assert(raw.JetpackBrakingDecelerationWithFlag==85)
                    local restored=raw[jet]==8960 and 3 or 2
                    assert(count('MOVEMENT_LIMITS_RESTORED|'..restored)==1)
                """.replace('FAILURE', failure))
