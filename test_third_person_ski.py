"""Exercise the local retail ski-animation repair without changing movement."""

from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


SOURCE = Path(__file__).with_name('lua') / 'client.lua'
FIXTURE = r'''
local f={world={},scheduled={},errors={}}
local function valid(obj) return type(obj)=='table' and not obj.invalid end
local function same_object(left,right) return valid(left) and valid(right) and left==right end
local function scope() end
local function report(message) f.errors[#f.errors+1]=message end
local function ExecuteInGameThreadWithDelay(ms,callback)
    assert(ms==25)
    if f.timerUnavailable then return end
    assert(#f.scheduled==0)
    f.scheduled[1]=callback
    return 1
end
function f.pulse()
    local nextTick=assert(table.remove(f.scheduled,1))
    nextTick()
end
local retail='AnimBlueprintGeneratedClass /Game/Animations/ABP_CharPlayer.ABP_CharPlayer_C'
function f.pawn(pc,parallel)
    local anim={CharProxy={bIsSkiing=false},bUseMultiThreadedAnimationUpdate=parallel}
    function anim:GetClass() return {GetFullName=function() return self.class or retail end} end
    local pawn={Controller=pc,bInitialized=true,alive=true,animation=anim,world=f.world}
    pawn.CharacterMovement={skiing=false,IsSkiing=function(self) return self.skiing end}
    pawn.Mesh={GetAnimInstance=function() return pawn.animation end}
    function pawn:IsAlive() return self.alive end
    function pawn:GetWorld() return self.world end
    return pawn,anim
end
local pc={world=f.world,third=true,localPlayer=true,authority=false}
function pc:GetWorld() return self.world end
function pc:IsThirdPerson() return self.third end
function pc:IsLocalPlayerController() return self.localPlayer end
function pc:HasAuthority() return self.authority end
f.pc=pc
f.pawn1,f.anim1=f.pawn(pc,true)
pc.Pawn=f.pawn1
'''


class ThirdPersonSkiTest(unittest.TestCase):
    def run_lua(self, assertions):
        source = SOURCE.read_text(encoding='utf-8')
        start = source.index('local thirdPersonSki=(function()')
        end = source.index('local function client_tick(sys)', start)
        self.assertIn('thirdPersonSki(pc,world)', source[end:])
        wrapper = 'function f.start() thirdPersonSki(pc,f.world) end\n'
        self.assertTrue(LuaRuntime().execute(FIXTURE + source[start:end] + wrapper + assertions))

    def test_ski_uses_stock_blend_and_releases_compatibility_on_stop(self):
        self.run_lua(r'''
f.start()
assert(f.anim1.bUseMultiThreadedAnimationUpdate and not f.anim1.CharProxy.bIsSkiing)
f.pawn1.CharacterMovement.skiing=true
f.pulse()
assert(not f.anim1.bUseMultiThreadedAnimationUpdate and not f.anim1.CharProxy.bIsSkiing)
f.pulse()
assert(f.anim1.CharProxy.bIsSkiing)
f.anim1.CharProxy.bIsSkiing=false -- Native animation proxy was rebuilt.
f.pulse()
assert(f.anim1.CharProxy.bIsSkiing)
f.pawn1.CharacterMovement.skiing=false
f.pulse()
assert(not f.anim1.CharProxy.bIsSkiing and f.anim1.bUseMultiThreadedAnimationUpdate)
assert(#f.errors==0)
return true
''')

    def test_preserves_native_skiing_and_existing_single_threaded_setting(self):
        self.run_lua(r'''
f.pawn1.CharacterMovement.skiing=true
f.anim1.CharProxy.bIsSkiing=true
f.start()
f.pulse()
assert(f.anim1.bUseMultiThreadedAnimationUpdate)
f.pc.third=false
f.pulse()
assert(f.anim1.CharProxy.bIsSkiing and #f.scheduled==0)

local replacement,anim=f.pawn(f.pc,false)
f.pc.Pawn=replacement
f.pc.third=true
replacement.CharacterMovement.skiing=true
f.start()
assert(anim.CharProxy.bIsSkiing and not anim.bUseMultiThreadedAnimationUpdate)
replacement.alive=false
f.pulse()
assert(not anim.CharProxy.bIsSkiing and not anim.bUseMultiThreadedAnimationUpdate)
assert(#f.scheduled==0)
return true
''')

    def test_camera_world_and_pawn_changes_release_the_previous_mesh(self):
        self.run_lua(r'''
f.pawn1.CharacterMovement.skiing=true
f.start()
f.pulse()
local replacement,anim=f.pawn(f.pc,true)
replacement.CharacterMovement.skiing=true
f.pc.Pawn=replacement
f.pulse()
assert(not f.anim1.CharProxy.bIsSkiing and f.anim1.bUseMultiThreadedAnimationUpdate)
f.pulse()
assert(anim.CharProxy.bIsSkiing and not anim.bUseMultiThreadedAnimationUpdate)
f.pc.world={}
f.pulse()
assert(not anim.CharProxy.bIsSkiing and anim.bUseMultiThreadedAnimationUpdate)
assert(#f.scheduled==0)
f.pc.world=f.world
f.start()
f.pulse()
f.pc.third=false
f.pulse()
assert(not anim.CharProxy.bIsSkiing and anim.bUseMultiThreadedAnimationUpdate)
assert(#f.scheduled==0)
return true
''')

    def test_never_writes_to_a_peer_or_a_nonretail_animation(self):
        self.run_lua(r'''
local peer,anim=f.pawn({},true)
peer.CharacterMovement.skiing=true
f.pc.Pawn=peer
f.start()
assert(not anim.CharProxy.bIsSkiing and anim.bUseMultiThreadedAnimationUpdate)
assert(#f.scheduled==0)
f.pc.Pawn=f.pawn1
f.anim1.class='OtherAnimationClass'
f.pawn1.CharacterMovement.skiing=true
f.start()
f.pulse()
assert(not f.anim1.CharProxy.bIsSkiing and f.anim1.bUseMultiThreadedAnimationUpdate)
return true
''')

    def test_timer_failure_restores_animation_and_stops_retrying(self):
        self.run_lua(r'''
f.pawn1.CharacterMovement.skiing=true
f.timerUnavailable=true
f.start()
assert(not f.anim1.CharProxy.bIsSkiing and f.anim1.bUseMultiThreadedAnimationUpdate)
assert(#f.errors==1 and #f.scheduled==0)
f.start()
assert(#f.errors==1 and #f.scheduled==0)
return true
''')
