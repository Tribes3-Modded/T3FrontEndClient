from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


class EnemyPingRadiusTests(unittest.TestCase):
    def test_only_the_live_local_pawn_with_the_stock_radius_is_adjusted(self):
        source = (Path(__file__).parent / 'lua/client.lua').read_text(encoding='utf-8')
        start = source.index('local function configure_enemy_ping(')
        end = source.index('local function client_tick(', start)
        runtime = LuaRuntime()
        configure = runtime.execute(
            'local function valid(value) return value ~= nil end\n'
            'local function same_object(left,right) return left ~= nil and left == right end\n'
            + source[start:end] + '\nreturn configure_enemy_ping')
        runtime.eval("""
function(configure)
    local world, otherWorld = {}, {}
    local pc, stranger = {}, {}
    local pawn = {Controller=pc, bInitialized=true, PlayerState={r_bDead=false}}
    pawn.GetWorld=function() return world end
    pc.Pawn=pawn
    local name='Class /Script/Valhalla.ValPingComponent'
    local component = {EnemyCheckRadius=150,EnemyCheckRange=30000,EnemyCheckLenience=0,
                       BestPingableCheckAngle=15,EnemyCheckTraceChannel=3}
    component.GetOuter=function()return pawn end
    component.GetClass=function()return {GetFullName=function()return name end}end
    pawn.PingComponent=component
    configure(pc,pawn,world)
    configure(pc,pawn,world)
    assert(component.EnemyCheckRadius==260 and component.EnemyCheckRange==30000
        and component.EnemyCheckLenience==0 and component.BestPingableCheckAngle==15
        and component.EnemyCheckTraceChannel==3)

    component.EnemyCheckRadius=180
    configure(pc,pawn,world)
    assert(component.EnemyCheckRadius==180)
    component.EnemyCheckRadius=150
    configure(pc,pawn,otherWorld)
    stranger.Pawn=pawn
    configure(stranger,pawn,world)
    pawn.PlayerState.r_bDead=true
    configure(pc,pawn,world)
    pawn.PlayerState.r_bDead=false
    name='Class /Script/Other.Component'
    configure(pc,pawn,world)
    name='Class /Script/Valhalla.ValPingComponent'
    component.GetOuter=function()return {} end
    configure(pc,pawn,world)
    assert(component.EnemyCheckRadius==150)
end
""")(configure)


if __name__ == '__main__':
    unittest.main()
