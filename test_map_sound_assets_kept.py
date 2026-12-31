"""Map sounds keep the sound assets they load for the match (T3FrontEndClient#1059, map-sound-assets-kept)."""
from pathlib import Path
import unittest

try:
    from lupa.lua54 import LuaRuntime
except ImportError:  # pragma: no cover - CI installs lupa
    LuaRuntime = None

ROOT = Path(__file__).parent
WATER = (ROOT / 'lua' / 'damnation_water.lua').read_text(encoding='utf-8')
CLIENT = (ROOT / 'lua' / 'client.lua').read_text(encoding='utf-8')
LOADER = WATER[WATER.index('local function asset_loader'):WATER.index('local function spatial_audio')]
FACTORY = WATER[WATER.index('local function factory(env)'):]
SOUND = '/Script/Engine.SoundBase'

# A small engine: a loaded asset stays findable only while something holds it, as the garbage collector decides.
ENGINE = r'''
SOUND='/Script/Engine.SoundBase'
local next_address=100
local function object(fields)
    next_address=next_address+1
    local o=fields or {}
    o.address=next_address
    function o:GetAddress() return self.address end
    return o
end
sound_class=object({name='SoundBase'})
attenuation_class=object({name='SoundAttenuation'})
in_memory,loads,reports,holders={},{},{},{}
function valid(o) return type(o)=='table' and not o.gone end
function report(line) reports[#reports+1]=line end
function StaticFindObject(path)
    if path==SOUND then return sound_class end
    if path=='/Script/Engine.SoundAttenuation' then return attenuation_class end
    if path=='/Script/Engine.AudioComponent' then return object({name='AudioComponentClass'}) end
    return in_memory[path]
end
function load_asset(path)
    loads[#loads+1]=path
    local class=path:find('Attenuation',1,true) and attenuation_class or sound_class
    local asset=object({path=path})
    function asset:IsA(expected) return expected==class end
    in_memory[path]=asset
    return asset
end
function collect()
    local held={}
    for _,c in ipairs(holders) do
        if valid(c) and valid(c.owner) and c.Sound then held[c.Sound]=true end
    end
    for path,asset in pairs(in_memory) do
        if not held[asset] then asset.gone=true;in_memory[path]=nil end
    end
end
function game_state()
    local gs=object({components=0})
    function gs:AddComponentByClass(class,manual,transform,deferred)
        assert(valid(class) and manual==true and deferred==false and transform.Scale3D.X==1)
        self.components=self.components+1
        local c=object({owner=self,bAutoActivate=true,plays=0})
        function c:GetOwner() return self.owner end
        function c:SetSound(asset) self.Sound=asset end
        function c:IsPlaying() return self.playing==true end
        function c:Play() self.plays=self.plays+1;self.playing=true end
        function c:K2_DestroyComponent(caller) assert(caller==self);self.destroyed=true;self.gone=true end
        holders[#holders+1]=c
        return c
    end
    return gs
end
function count(list,line)
    local n=0
    for _,value in ipairs(list) do if value==line then n=n+1 end end
    return n
end
'''


@unittest.skipUnless(LuaRuntime, 'Lua 5.4 test runtime required')
class SoundKeeperTests(unittest.TestCase):
    def run_lua(self, body, keeper=True):
        setup = (r'''
        local keeper=sound_keeper(valid,report)
        gs=game_state()
        load=asset_loader(valid,report,load_asset,function(path,asset) keeper(gs,path,asset) end)
        ''' if keeper else r'''
        gs=game_state()
        load=asset_loader(valid,report,load_asset)
        ''')
        LuaRuntime().execute(ENGINE + LOADER + setup + body)

    PLAY_COLLECT_PLAY = r'''
        local wave='/Game/Community/SoundPacks/TA/ENV/ab/SW_1.SW_1'
        assert(load(wave,SOUND))
        collect()
        assert(load(wave,SOUND))
        collect()
        assert(load(wave,SOUND))
        '''

    def test_guard_a_sound_loads_once_per_match(self):
        self.run_lua(self.PLAY_COLLECT_PLAY + r'''
        assert(#loads==1,'the wave was loaded '..#loads..' times')
        assert(#holders==1 and gs.components==1,'one holder per sound')
        ''')

    def test_guard_proof_without_the_holders_every_collection_reloads(self):
        # The undo proof: the loader without a keeper (the code before this fix) loads the wave after each collection.
        self.run_lua(self.PLAY_COLLECT_PLAY + r'''
        assert(#loads==3,'expected a load after each collection, got '..#loads)
        ''', keeper=False)

    def test_guard_holders_never_play(self):
        self.run_lua(r'''
        for i=1,5 do assert(load('/Game/Community/S/SW_'..i..'.SW_'..i,SOUND)) end
        assert(#holders==5)
        for _,c in ipairs(holders) do
            assert(c.plays==0 and not c:IsPlaying() and c.bAutoActivate==false,'a holder plays or can activate')
        end
        ''')

    def test_a_holder_that_plays_stops_the_keeping(self):
        self.run_lua(r'''
        local add=gs.AddComponentByClass
        function gs:AddComponentByClass(...) local c=add(self,...);c.playing=true;return c end
        assert(load('/Game/Community/S/SW_1.SW_1',SOUND),'the sound is still returned')
        assert(#reports==1 and reports[1]:find('^MAP_SOUNDS_KEEP_UNAVAILABLE|'),reports[1])
        assert(load('/Game/Community/S/SW_2.SW_2',SOUND) and #holders==1,'no more holders after a failure')
        ''')

    def test_guard_a_new_game_state_starts_a_new_set(self):
        # A map change or leaving the match takes the game state and its holders; nothing gone is called again.
        self.run_lua(r'''
        local wave='/Game/Community/S/SW_1.SW_1'
        assert(load(wave,SOUND))
        local old,first=gs,holders[1]
        old.gone,first.gone=true,true
        function first:GetOwner() error('a gone holder was called') end
        function first:SetSound() error('a gone holder was called') end
        collect()
        gs=game_state()
        assert(load(wave,SOUND) and #loads==2,'the new world loads the wave once')
        assert(gs.components==1 and #holders==2)
        collect()
        assert(load(wave,SOUND) and #loads==2,'and keeps it')
        ''')

    def test_guard_two_worlds_leave_no_holder_from_the_first(self):
        # Review of #1059: an owner that is still there when the next one takes over lets go of every sound.
        self.run_lua(r'''
        for i=1,3 do assert(load('/Game/Community/S/SW_'..i..'.SW_'..i,SOUND)) end
        local first=gs
        gs=game_state()
        assert(load('/Game/Community/S/SW_9.SW_9',SOUND))
        local left=0
        for i=1,3 do
            local h=holders[i]
            assert(h.owner==first and h.destroyed and h.Sound==nil,'holder '..i..' still holds its sound')
            if not h.gone then left=left+1 end
        end
        assert(left==0 and #holders==4 and gs.components==1)
        collect()
        for i=1,3 do assert(StaticFindObject('/Game/Community/S/SW_'..i..'.SW_'..i)==nil,'the first world kept a sound') end
        assert(StaticFindObject('/Game/Community/S/SW_9.SW_9'),'the new world lost its sound')
        ''')

    def test_a_failure_stops_keeping_until_the_next_game_state(self):
        self.run_lua(r'''
        local add=gs.AddComponentByClass
        function gs:AddComponentByClass() error('refused') end
        assert(load('/Game/Community/S/SW_1.SW_1',SOUND) and #holders==0 and #reports==1)
        gs=game_state()
        assert(load('/Game/Community/S/SW_2.SW_2',SOUND) and #holders==1,'a new game state keeps again')
        ''')

    def test_guard_a_fault_in_keeping_never_stops_the_sound(self):
        self.run_lua(r'''
        gs={}
        for i=1,3 do assert(load('/Game/Community/S/SW_'..i..'.SW_'..i,SOUND),'the sound still loads') end
        assert(#holders==0 and #reports==1 and reports[1]:find('MAP_SOUNDS_KEEP_UNAVAILABLE',1,true),'named once')
        ''')

    def test_guard_the_cap_stops_new_holders_until_a_new_game_state(self):
        self.run_lua(r'''
        for i=1,520 do assert(load('/Game/Community/S/SW_'..i..'.SW_'..i,SOUND),'sound '..i..' not returned') end
        assert(#holders==512,'holders: '..#holders)
        assert(count(reports,'MAP_SOUNDS_KEEP_FULL|count=512')==1 and #reports==1,table.concat(reports,','))
        collect()
        assert(load('/Game/Community/S/SW_1.SW_1',SOUND) and #loads==520,'a kept sound stays loaded')
        assert(load('/Game/Community/S/SW_600.SW_600',SOUND) and #loads==521,'past the cap, sounds still load')
        gs.gone=true
        gs=game_state()
        assert(load('/Game/Community/S/SW_601.SW_601',SOUND) and gs.components==1,'a new game state counts from 0')
        ''')

    def test_only_sounds_get_a_holder(self):
        self.run_lua(r'''
        assert(load('/Game/Community/S/Attenuation_1.Attenuation_1','/Script/Engine.SoundAttenuation'))
        assert(#holders==0)
        ''')


class SoundKeeperWiringTests(unittest.TestCase):
    def test_guard_the_factory_keeps_on_the_game_state(self):
        self.assertIn('local keep_sound=sound_keeper(valid,report,env.keep)', FACTORY)
        self.assertIn('current_pc,current_state=pc,game_state', FACTORY)
        self.assertIn('local load=asset_loader(valid,report,env.load_asset,function(path,asset) '
                      'keep_sound(current_state,path,asset) end)', FACTORY)
        self.assertIn("if keep_sound and expected=='/Script/Engine.SoundBase' then keep_sound(path,asset) end",
                      LOADER)

    def test_the_client_passes_its_kept_object_check(self):
        start = CLIENT.index('local configure_water=assert(loadfile(@@DAMNATION_WATER@@))()({')
        self.assertIn('valid=valid,keep=keep,report=report', CLIENT[start:start + 300])
        self.assertLess(CLIENT.index('local function keep(o)'), start)


if __name__ == '__main__':
    unittest.main()
