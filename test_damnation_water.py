"""Check splash contact math without launching the retail game."""

import unittest
from pathlib import Path

try:
    from lupa.lua54 import LuaRuntime
except ImportError:
    LuaRuntime = None


@unittest.skipUnless(LuaRuntime, "Lua 5.4 test runtime required")
class DamnationWaterContactTests(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime()
        source = Path(__file__).parent / "lua" / "damnation_water.lua"
        self.lua.globals().liquid_runtime = source.as_posix()
        _, self.contact, *_ = self.lua.execute(source.read_text(encoding="utf-8"))
        self.surface = self.lua.table(z=100, xmin=0, xmax=1000, ymin=0, ymax=1000)

    def point(self, x, z):
        return self.lua.table(X=x, Y=200, Z=z)

    def test_basin_entry_and_exit_interpolate_at_the_waterline(self):
        a, b = self.point(200, 170), self.point(400, 30)
        for previous, current, direction in ((a, b, "enter"), (b, a, "exit")):
            self.assertEqual(self.contact(previous, current, self.surface, .05), (300, 200, 2800, direction, True))

    def test_dry_ground_parallel_flight_and_small_bobbing_do_not_splash(self):
        for a, b in ((self.point(1100, 200), self.point(1300, 0)),
                     (self.point(0, 200), self.point(100, 190)),
                     (self.point(200, 102), self.point(200, 98))):
            self.assertIsNone(self.contact(a, b, self.surface, .05))

    def test_ski_landing_registers_above_surface_and_takeoff_does_not(self):
        self.surface.ski = True
        a, b = self.point(200, 150), self.point(300, 112)
        self.assertEqual(self.contact(a, b, self.surface, .05), (300, 200, 760, "enter", True))
        self.assertIsNone(self.contact(b, a, self.surface, .05))

    def test_authored_river_keeps_its_map_sounds_without_a_separate_profile_pack(self):
        self.lua.execute('''
            local _,_,surface,profiles=assert(loadfile(liquid_runtime))()
            local sound='/Game/Community/ReversionTWLT2/Edition2026/Audio/SW_RVT2_Splash_Medium.SW_RVT2_Splash_Medium'
            local row=surface({
                id='ReversionWater',liquid_type='river_water',splash_pool_tag='CwSplash',
                box_min_cm={-100,-100,-100},box_max_cm={100,100,100},surface_z_cm=0,
                proposed_global_assets={sounds={medium=sound}},
            },profiles({{format=1,profiles={river_water={range=4000}}}},error,'T2'))
            assert(row.profile.sounds.medium==sound and row.tag=='CwSplash')
            assert(row.profile.authored_range and row.profile.range==4000)
        ''')

    def test_authored_water_uses_stock_audio_when_a_wave_is_missing(self):
        self.check_authored_water_splashes(None, None)

    def test_selected_ta_pack_keeps_unbound_or_missing_splash_audio_silent(self):
        for binding in (None, 'missing', 'override'):
            with self.subTest(binding=binding):
                self.check_authored_water_splashes('TA', binding)

    def test_guard_ta_lava_uses_only_the_bound_cue_for_each_crossing(self):
        prefix = '/Game/Community/Water/Audio/'
        override = prefix + 'Override.Override'
        for binding, entry, leave in ((None, None, None), ('missing', None, None),
                                      ('entry_only', override, None), ('exit_only', None, override),
                                      ('override', override, override)):
            with self.subTest(binding=binding):
                self.assertEqual(self.check_authored_water_splashes('TA', binding, 'lava'), (entry, leave))
        for sound_set in (None, 'T2'):
            with self.subTest(sound_set=sound_set):
                self.assertEqual(self.check_authored_water_splashes(sound_set, None, 'lava'),
                                 (prefix + 'S.S', prefix + 'E.E'))

    def test_authored_water_uses_combined_speed_only_for_t2_audio(self):
        for sound_set in ("T2", "TA"):
            with self.subTest(sound_set=sound_set):
                self.check_authored_water_splashes(sound_set, "diagonal")

    def test_only_t2_exit_audio_plays_during_the_visual_cooldown(self):
        for sound_set in ("T2", "TA"):
            with self.subTest(sound_set=sound_set):
                self.check_authored_water_splashes(sound_set, "rapid")

    def test_guard_a_reused_splash_slot_or_world_is_never_called(self):
        self.check_authored_water_splashes('T2', 'reused')

    def test_undo_proof_the_splash_slot_guard(self):
        import tempfile
        source = (Path(__file__).parent / 'lua' / 'damnation_water.lua').read_text(encoding='utf-8')
        undone = source.replace('valid(k.o) and full_name(k.o)==k.name', 'valid(k.o)')
        self.assertNotEqual(undone, source)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'damnation_water.lua'
            path.write_text(undone, encoding='utf-8')
            self.lua.globals().liquid_runtime = path.as_posix()
            with self.assertRaises(Exception) as caught:
                self.check_authored_water_splashes('T2', 'reused')
        self.assertIn('a reused splash slot was called', str(caught.exception))

    def test_guard_hyphenated_liquid_id_keeps_entry_and_exit(self):
        cue = '/Game/Community/Water/Audio/Override.Override'
        for kind in ('river_water', 'stagnant_water', 'lava'):
            with self.subTest(kind=kind):
                sounds = self.check_authored_water_splashes('TA', 'override', kind, 'pool-2')
                if kind == 'lava':
                    self.assertEqual(sounds, (cue, cue))

    def test_guard_liquid_id_limits_are_separate_from_pool_and_profile_names(self):
        self.lua.execute('''
            local _,_,surface,profiles=assert(loadfile(liquid_runtime))()
            local defaults=profiles(nil,error)
            local item={liquid_type='lava',splash_pool_tag='CwSplash',
                        box_min_cm={-30,-40,-50},box_max_cm={50,60,70},surface_z_cm=0}
            for _,id in ipairs({'pool-2','pool_2',string.rep('A',39)..'-',string.rep('B',64)}) do
                item.id=id
                assert(surface(item,defaults).id==id)
            end
            for _,id in ipairs({false,3,{},'','a b','x/y','x|y','x.y','x-'..string.char(0),
                                string.rep('A',40)..'-',string.rep('B',65)}) do
                item.id=id
                assert(not pcall(surface,item,defaults))
            end
            item.id,item.splash_pool_tag='pool-2','pool-tag'
            assert(not pcall(surface,item,defaults))
            local warnings={}
            profiles({{format=1,profiles={['new-name']={}}}},function(w)warnings[#warnings+1]=w end)
            assert(#warnings==1 and warnings[1]:find('liquid_profile_pack_entry_invalid',1,true))
        ''')

    def check_authored_water_splashes(self, sound_set, binding, liquid_type='river_water', pool_id='TestPool'):
        return self.lua.execute('''
            local sound_set,binding,liquid_type,pool_id=...
            local factory,contact,surface,profiles,tier=assert(loadfile(liquid_runtime))()
            local prefix='/Game/Community/Water/Audio/'
            local lava=liquid_type=='lava'
            local packs={{format=1,profiles={[liquid_type]={minimum=500,medium=800,hard=2000,vfx={scale={medium=1.2}},
                   sounds={medium=prefix..'S.S',exit=prefix..'E.E'},attenuation=prefix..'A.A'}}},
                   {format=2,profiles={[liquid_type]={minimum=2000}}}}
            local liquid={id=pool_id,liquid_type=liquid_type,splash_pool_tag='CwSplash',
                          box_min_cm={-1000,-1000,-100},box_max_cm={1000,1000,0},surface_z_cm=0,
                          overrides={minimum=600,vfx={scale={exit=.45}}},tint={.2,.3,.4}}
            if lava then
                -- The old entry sound can only load from the map. The exit sound comes from the profile.
                packs[1].profiles.lava.sounds.medium=prefix..'Missing.Missing'
                liquid.proposed_global_assets={sounds={medium=prefix..'S.S'}}
            end
            local row=surface(liquid,profiles(packs,function()end))
            local clean={}
            for k,v in pairs(liquid) do clean[k]=v end
            clean.id,clean.tint,clean.overrides='Clean',nil,nil
            clean.box_min_cm,clean.box_max_cm={1000,-1000,-100},{2000,1000,0}
            local shared=profiles(packs,function()end)
            assert(surface(liquid,shared).profile.vfx.scale.exit==.45)
            assert(surface(clean,shared).profile.vfx.scale.exit==.6)
            clean.overrides={vfx={scale={easy=0}}}
            assert(not pcall(surface,clean,shared))
            clean.overrides=nil
            assert(row.profile.minimum==600 and row.profile.medium==800)
            assert(tier(row.profile,700,'enter')=='easy' and tier(row.profile,1400,'enter')=='medium')
            assert(tier(row.profile,2205,'enter')=='hard' and tier(row.profile,2205,'exit')=='exit')
            assert(not pcall(surface,{id='bad',liquid_type='river_water',splash_pool_tag='CwSplash',
                box_min_cm={-1000,-1000,-100},box_max_cm={1000,1000,0},surface_z_cm=20},profiles(packs,function()end)))
            local t,nextTick,x,z,camera=0,nil,40,35,{X=20,Y=20,Z=150}
            local world={GetAddress=function()return 1 end,
                GetFullName=function(self)return self.full_name or 'World /Game/Test.Test' end}
            local fromWorld=function()return world end
            local events,sounds,cues={},{},{}
            local sound_class,attenuation_class={},{}
            local material={GetFullName=function(self)return self.full_name or 'MaterialInstanceDynamic Splash' end}
            function material:SetScalarParameterValue() self.calls=(self.calls or 0)+1 end
            material.color={R=.1,G=.8,B=.9,A=.7}
            function material:K2_GetVectorParameterValue(name) assert(name=='SplashColor');return self.color end
            function material:SetVectorParameterValue(name,value) assert(name=='SplashColor');self.color=value end
            local mesh={GetMaterial=function()return {}end,SetMaterial=function()end,
                        GetCollisionEnabled=function()return 0 end}
            local tag={get=function()return {ToString=function()return 'CwSplash' end}end}
            local actor={GetWorld=fromWorld,StaticMeshComponent=mesh,Tags={ForEach=function(_,f)f(1,tag)end},
                         GetFullName=function(self)return self.full_name or 'StaticMeshActor /Game/Test.Test:PersistentLevel.Splash' end}
            function actor:K2_TeleportTo(p)self.impact=p; return true end
            function actor:SetActorScale3D(v)self.size=v.X end
            function actor:SetActorHiddenInGame(value)self.hidden=value end
            function FindAllOf(class)assert(class=='StaticMeshActor');return {actor}end
            function FName(value)return value end
            local pawn={GetAddress=function()return 2 end,bInitialized=true,IsA=function()return true end,
                K2_GetActorLocation=function()return {X=x,Y=45,Z=z+20}end,
                CapsuleComponent={GetScaledCapsuleHalfHeight=function()return 20 end}}
            local player={GetWorld=fromWorld,GetPawn=function()return pawn end}
            local gs={GetFullName=function()return 'TestMap:PersistentLevel.State' end,GetWorld=fromWorld,
                PlayerArray={ForEach=function(_,f)f(1,{get=function()return player end})end}}
            local pc={PlayerCameraManager={GetCameraLocation=function()return camera end}}
            local statics={GetTimeSeconds=function()return t end}
            math.random=function()return 1 end
            function statics:SpawnSoundAtLocation(context,asset,p,rotation,gain,pitch,start,attenuation,concurrency,automatic)
                assert(context==gs and automatic and start==0 and math.abs(pitch-1.06)<.00001)
                local cue=cues[#cues]
                local exit=cue=='liquid.water.exit' or cue=='liquid.lava.exit' or not binding and #sounds==1
                local base_gain=exit and .42 or cue=='liquid.water.enter.hard' and .89 or .71
                assert(math.abs(gain-base_gain*1.10)<.00001 and asset and attenuation and p.Z==0)
                sounds[#sounds+1]=asset.path
            end
            function StaticFindObject(path)
                if path:find('GameplayStatics') then return statics end
                if path:find('KismetMaterialLibrary') then return {CreateDynamicMaterialInstance=function()return material end} end
                if path=='/Script/Engine.SoundBase' then return sound_class end
                if path=='/Script/Engine.SoundAttenuation' then return attenuation_class end
                if path=='/Script/Valhalla.ValCharacter' then return {} end
            end
            function LoadAsset(path)
                if (not lava and path==prefix..'S.S') or path==prefix..'Missing.Missing' then return nil end
                local kind=path==prefix..'A.A' and attenuation_class or sound_class
                return {path=path,IsA=function(_,class)return class==kind end}
            end
            function ExecuteInGameThreadWithDelay(ms,cb)assert(ms==50);nextTick=cb end
            local descriptor={name='TestMap',world='TestMap:',liquids={false,liquid,clean},
                liquid_profile_packs=packs,sound_set=sound_set}
            if binding then
                local cue=prefix..(binding=='missing' and 'Missing.Missing' or 'Override.Override')
                descriptor.resolve_sound=function(event)
                    if (binding=='diagonal' or binding=='rapid') and event:sub(1,6)=='armor.' then return end
                    cues[#cues+1]=event
                    if binding=='entry_only' and event=='liquid.lava.exit' then return end
                    if binding=='exit_only' and event=='liquid.lava.enter.medium' then return end
                    return {{asset=cue,volume=1,pitch=1,volume_jitter=.10,pitch_jitter=.06}}
                end
            end
            local tick=factory({valid=function(v)return v~=nil and v~=false end,descriptors={descriptor},
                report=function(line)events[#events+1]=line end})
            tick(gs,pc);nextTick()
            if binding=='diagonal' then x=125 end
            z=-35;t=.05;nextTick()
            assert(table.concat(events,string.char(10)):find('LIQUID_SPLASH|id='..pool_id..'|',1,true))
            assert(material.color.G==.3 and material.color.A==1)
            assert(actor.size==((binding=='diagonal' and sound_set=='T2') and 1.4 or 1.2))
            assert(actor.impact.Z==23 and actor.hidden==false, 'splash FX still shows')
            if lava then
                local entry,prior=sounds[1],#sounds
                t=.20;nextTick()
                z=35;t=.26;nextTick()
                assert(actor.size==.45 and prior<=1 and #sounds<=prior+1)
                if binding then assert(cues[1]=='liquid.lava.enter.medium' and cues[2]=='liquid.lava.exit') end
                for _,line in ipairs(events) do assert(not line:find('LIQUID_AUDIO_ERROR',1,true),line) end
                return entry,sounds[prior+1]
            end
            if binding=='reused' then
                -- #922: the splash actor's and material's slots come back as other objects; the world loop never
                -- calls them again, and ends once its world is another object at the same address.
                actor.full_name,material.full_name='SomethingElse 9','SomethingElse 10'
                actor.hidden,actor.size,material.calls='untouched','untouched',0
                t=5;nextTick()
                z=35;t=5.3;nextTick();z=-35;t=5.6;nextTick()
                assert(actor.hidden=='untouched' and actor.size=='untouched' and material.calls==0,
                    'a reused splash slot was called')
                world.full_name='SomethingElse 11'
                local tick_once=nextTick;nextTick=nil;tick_once()
                assert(nextTick==nil,'the loop kept running on another world')
                return
            end
            if binding then
                local entry=binding=='diagonal' and sound_set=='T2'
                    and 'liquid.water.enter.hard' or 'liquid.water.enter.medium'
                assert(cues[1]==entry,'unexpected authored cue '..tostring(cues[1]))
            end
            if binding=='rapid' then
                local exit_count=sound_set=='T2' and 1 or 0
                local impact=actor.impact
                z=35;t=.10;nextTick()
                assert(#sounds==1+exit_count, 'the entry cooldown swallowed the first T2 exit sound')
                if exit_count==1 then assert(cues[#cues]=='liquid.water.exit') end
                assert(actor.impact==impact, 'the first exit bypassed the visual cooldown')
                z=-35;t=.15;nextTick()
                z=35;t=.20;nextTick()
                assert(#sounds==1+exit_count and actor.impact==impact, 'rapid crossings replayed audio or FX')
                z=-35;t=.26;nextTick()
                assert(#sounds==2+exit_count and actor.impact~=impact, 'exit audio delayed a valid visual entry')
                impact=actor.impact
                z=35;t=.31;nextTick()
                assert(#sounds==2+2*exit_count and actor.impact==impact, 'exit did not respect separate cooldowns')
                return
            end
            t=.20;nextTick()
            z=35;t=.26;nextTick()
            if not sound_set then
                assert(sounds[1]:find('Land_Water_02.Land_Water_02',1,true) and sounds[2]==prefix..'E.E')
            elseif binding=='override' or binding=='diagonal' then
                assert(sounds[1]==prefix..'Override.Override' and sounds[2]==sounds[1])
            else
                assert(#sounds==0, 'selected TA pack should not play other splash waves')
            end
            assert(actor.size==.45)
            local last_time=.26
            if binding=='diagonal' then
                local previous_sounds,last_impact=#sounds,actor.impact
                t=.65;z=-5;nextTick()
                x=x+35;z=5;t=.70;nextTick()
                assert(#sounds==previous_sounds+(sound_set=='T2' and 1 or 0), 'wrong authored diagonal exit audio')
                if sound_set=='T2' then assert(cues[#cues]=='liquid.water.exit') end
                assert(actor.impact==last_impact, 'diagonal audio-only exit spawned a visual')
                x=x+12;z=-40;t=.75;nextTick()
                assert(actor.impact~=last_impact, 'audio-only exit suppressed a later visual entry')
                last_time=.75
            end
            if not sound_set then
                x=1100;t=.40;nextTick()
                z=-35;t=.48;nextTick()
                assert(actor.impact.X==1100 and material.color.G==.8 and material.color.A==.7)
                z=35;t=.50;nextTick()
                last_time=.50
            end
            local prior_count=#sounds
            camera={X=20000,Y=20000,Z=20000}
            t=last_time+.17;nextTick();t=last_time+.21;z=binding=='diagonal' and 35 or -35;nextTick()
            assert(#sounds==prior_count)
            local joined=table.concat(events,string.char(10))
            assert(joined:find('LIQUID_READY|map=TestMap',1,true) and joined:find('LIQUID_ENTRY_SKIPPED',1,true))
            assert(not joined:find('LIQUID_ERROR',1,true) and not joined:find('LIQUID_AUDIO_ERROR',1,true))
        ''', sound_set, binding, liquid_type, pool_id)

    def run_tagged_layout(self, level, case=None):
        # #738. Both versions of a portable map have identical tags and no authored liquids.
        # A complete legacy layout works under either name. Explicit liquid data takes precedence.
        from community_maps import custom_definitions

        definition = custom_definitions({'Coast': {
            'label': 'Coast', 'asset_group': 'Coast', 'level': level}})['Coast']
        world = f'{definition.package}.{definition.level}:'
        return self.lua.execute("""
            local prefix,case=...
            local factory=assert(loadfile(liquid_runtime))()
            local function valid(o) return type(o)=='table' end
            local world={GetAddress=function() return 1 end,
                         GetFullName=function() return 'World '..prefix end}
            local function get_world() return world end
            local gs={GetWorld=get_world,GetFullName=function() return 'GameState '..prefix..'State' end}
            local actors,ready,loops={},'',0
            for i=1,89 do
                local label=i<=77 and ('DamnationSkiWater%02d'):format(i) or 'DamnationSplash'
                local value={ToString=function() return label end}
                local tags={ForEach=function(_,f) f(1,{get=function() return value end}) end}
                actors[i]={Tags=tags,GetWorld=get_world,
                    GetFullName=function() return 'StaticMeshActor '..prefix..'Tile_'..i end,
                    K2_GetActorLocation=function() return {X=i*220000,Y=0,Z=0} end,
                    StaticMeshComponent={GetMaterial=function() return nil end}}
            end
            if case=='short' then table.remove(actors) end
            if case=='duplicate splash' or case=='duplicate surface' then
                local last=case=='duplicate splash' and 89 or 77
                table.remove(actors,last)
                local tags=actors[last-1].Tags
                local once=tags.ForEach
                function tags:ForEach(f) once(self,f);once(self,f) end
            end
            if case=='other world' then
                actors[1].GetWorld=function() return {GetAddress=function() return 2 end} end
            end
            local scans=0
            function FindAllOf(kind)
                if kind~='StaticMeshActor' then return {} end
                scans=scans+1
                return actors
            end
            function StaticFindObject() return {GetTimeSeconds=function() return 0 end} end
            function FName(value) return value end
            function ExecuteInGameThreadWithDelay() loops=loops+1 end
            local function report(line)
                assert(not line:find('ERROR',1,true),line)
                if line:find('_READY',1,true) then ready=line end
            end
            local descriptor={name='Coast',world=prefix}
            if case=='empty' then descriptor.liquids={} end
            factory({valid=valid,report=report,descriptors={Coast=descriptor}})(gs,nil)
            return ready,loops,scans
        """, world, case)
    def test_complete_tagged_water_layout_survives_a_level_rename(self):
        for level in ('Arena_Damnation_2026_P', 'Arena_Coast_P'):
            with self.subTest(level=level):
                self.assertEqual(self.run_tagged_layout(level), ('LIQUID_READY|map=Coast|surfaces=77|splash_pool=12', 1, 1))
                for case in ('short', 'other world'):
                    with self.subTest(case=case):
                        self.assertEqual(self.run_tagged_layout(level, case), ('', 0, 1))
                # FIX(water-search-once) T3FrontEndClient#1146: an explicit empty list is the map saying it has no
                # liquids, so nothing is searched (it searched once for stock water before).
                with self.subTest(case='empty'):
                    self.assertEqual(self.run_tagged_layout(level, 'empty'), ('', 0, 0))

    def test_repeated_tags_cannot_replace_a_missing_water_actor(self):
        for case in ('duplicate splash', 'duplicate surface'):
            with self.subTest(case=case):
                self.assertEqual(self.run_tagged_layout('Arena_Coast_P', case), ('', 0, 1))

    def test_community_water_uses_stock_sound_and_effect_without_a_descriptor(self):
        self.check_detected_water_splashes(None, None)

    def test_detected_water_respects_selected_ta_silence_and_valid_overrides(self):
        for binding in (None, 'missing', 'override'):
            with self.subTest(binding=binding):
                self.check_detected_water_splashes('TA', binding)

    def test_detected_t2_water_uses_audio_gates_without_suppressing_visuals(self):
        self.check_detected_water_splashes('T2', 'thresholds')

    def test_geometry_detection_recovers_when_water_loads_after_the_first_scan(self):
        for discovery in ("late", "dry"):
            with self.subTest(discovery=discovery):
                self.check_detected_water_splashes(None, None, discovery)

    # FIX(water-search-once) T3FrontEndClient#1146: one search per world; only an added level searches again.
    def test_guard_a_dry_world_is_searched_once(self):
        self.check_detected_water_splashes(None, None, 'dry')

    def test_guard_late_water_comes_with_an_added_level(self):
        self.check_detected_water_splashes(None, None, 'late')

    def test_guard_a_map_change_starts_a_fresh_search(self):
        self.check_detected_water_splashes(None, None, 'map change')

    def test_guard_without_the_level_list_a_world_keeps_one_search(self):
        self.check_detected_water_splashes(None, None, 'unwatched')

    def test_guard_a_map_listing_no_liquids_is_not_searched(self):
        self.assertEqual(self.run_tagged_layout('Arena_Coast_P', 'empty'), ('', 0, 0))

    def undone_water_search(self, old, new, check, message):
        import tempfile
        source = (Path(__file__).parent / 'lua' / 'damnation_water.lua').read_text(encoding='utf-8')
        undone = source.replace(old, new)
        self.assertNotEqual(undone, source)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'damnation_water.lua'
            path.write_text(undone, encoding='utf-8')
            self.lua.globals().liquid_runtime = path.as_posix()
            with self.assertRaises(Exception) as caught:
                check()
        self.assertIn(message, str(caught.exception))

    def test_undo_proof_searching_without_an_added_level_fails_the_dry_guard(self):
        self.undone_water_search('if not count or count==levels_seen and last==last_level_seen then return end',
                                 'if not count then return end',
                                 self.test_guard_a_dry_world_is_searched_once, 'searched again without an added level')

    def test_undo_proof_late_water_needs_the_level_watch(self):
        self.undone_water_search('levels_seen,last_level_seen=watch_levels(world)', 'searching=false',
                                 self.test_guard_late_water_comes_with_an_added_level, 'an added level')

    def test_undo_proof_a_map_change_needs_a_fresh_search(self):
        self.undone_water_search('searching,levels_seen,last_level_seen=true,nil,nil', 'searching=true',
                                 self.test_guard_a_map_change_starts_a_fresh_search, 'new world was not searched')

    def test_undo_proof_an_empty_liquid_list_skips_the_search(self):
        import tempfile
        source = (Path(__file__).parent / 'lua' / 'damnation_water.lua').read_text(encoding='utf-8')
        undone = source.replace("and next(descriptor.liquids)==nil then", "and false then")
        self.assertNotEqual(undone, source)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'damnation_water.lua'
            path.write_text(undone, encoding='utf-8')
            self.lua.globals().liquid_runtime = path.as_posix()
            self.assertEqual(self.run_tagged_layout('Arena_Coast_P', 'empty'), ('', 0, 1))

    def check_detected_water_splashes(self, sound_set, binding, discovery=None):
        self.lua.execute('''
            local sound_set,binding,discovery=...
            local factory=assert(loadfile(liquid_runtime))()
            local override='/Game/Community/Water/Audio/Splash.Splash'
            local missing='/Game/Community/Water/Audio/Missing.Missing'
            local water='/Game/Community/Stonehenge/Wildlands2026/Materials/M_Lake.M_Lake'
            local acid='/Game/Community/HighOctane/Toxic2026/Materials/M_Acid.M_Acid'
            local rain='/Game/Community/RaindanceT2/Edition2026/Water/'
            local world_address=1
            local world={GetAddress=function()return world_address end,GetFullName=function()return 'World /Game/Test.Test' end}
            -- UWorld.Levels: the persistent level; a level streamed in later is appended (FIX(water-search-once)).
            local levels={{GetAddress=function()return 100 end}}
            if discovery~='unwatched' then
                world.Levels=setmetatable({GetArrayNum=function()return #levels end},{__index=function(_,i)return levels[i] end})
            end
            local function fromWorld()return world end
            local function mesh(path,collision,offset,sheet)
                return {GetCollisionEnabled=function()return collision end,offset=offset,
                        StaticMesh=sheet and {GetFullName=function()return 'StaticMesh '..sheet end} or nil,
                        GetMaterial=function()return {GetFullName=function()return 'Material '..path end}end,
                        K2_LineTraceComponent=function(_,p,...)assert(collision~=0)
                            -- UE4SS refuses any count but 9 (FIX(trace-component-arity), #710).
                            if select('#',...)~=8 then error('UFunction expected 9 parameters, received '..(select('#',...)+1)) end
                            return p.X>offset end}
            end
            local actors={}
            for _,component in ipairs({mesh(water,0,300),mesh(acid,1,600),mesh(water,1,0),
                                       mesh(rain..'M_RT2_Water.M_RT2_Water',0,900,rain..'SM_RT2_WaterSurface.SM_RT2_WaterSurface'),
                                       mesh(rain..'M_RT2_Water.M_RT2_Water',0,1200)}) do
                local actor_name='StaticMeshActor /Game/Test.Test:PersistentLevel.Water'..#actors
                actors[#actors+1]={GetWorld=fromWorld,StaticMeshComponent=component,GetFullName=function()return actor_name end}
            end
            local visible,scans=not discovery,0
            function FindAllOf(kind)
                assert(kind=='StaticMeshActor')
                scans=scans+1
                return visible and actors or {}
            end
            function FName(value)return value end
            local now,x,z,update=0,-30,150,nil
            local listener
            local has_pawn=true
            local pawn={GetAddress=function()return 2 end,bInitialized=true,IsA=function()return true end,
                GetClass=function()
                    return {GetFName=function()return {ToString=function()return 'Light'end}end}
                end,
                K2_GetActorLocation=function()return {X=x,Y=0,Z=z+80}end,
                CapsuleComponent={GetScaledCapsuleHalfHeight=function()return 80 end}}
            local player={GetWorld=fromWorld,GetPawn=function()if has_pawn then return pawn end end}
            local gs={GetFullName=function()return 'Class /Game/Maps/Community/Map.Test:PersistentLevel.State' end,
                GetWorld=fromWorld,PlayerArray={ForEach=function(_,f)f(1,{get=function()return player end})end}}
            local pc={PlayerCameraManager={GetCameraLocation=function()return listener or {X=x,Y=0,Z=z+80}end}}
            local events,sounds,effects={},{},{}
            local sound_class,fx_class,character_class={},{},{}
            local statics={GetTimeSeconds=function()return now end}
            function statics:SpawnSoundAtLocation(context,asset,point)
                assert(context==gs and point.Z==100)
                sounds[#sounds+1]=asset.path
                return {}
            end
            local niagara={}
            function niagara:SpawnSystemAtLocation(context,asset,point,rotation,size,destroy,activate,pool)
                assert(context==gs and point.Z==106 and destroy and activate and pool==0)
                effects[#effects+1]=asset.path
                return {}
            end
            local system={}
            function system:GetComponentBounds(component,origin,extent)
                origin.Origin={X=component.offset,Y=0,Z=99}
                extent.BoxExtent={X=100,Y=100,Z=1}
            end
            function StaticFindObject(path)
                if path:find('GameplayStatics') then return statics end
                if path:find('KismetSystemLibrary') then return system end
                if path:find('NiagaraFunctionLibrary') then return niagara end
                if path=='/Script/Engine.SoundBase' then return sound_class end
                if path=='/Script/Niagara.NiagaraSystem' then return fx_class end
                if path=='/Script/Valhalla.ValCharacter' then return character_class end
            end
            function LoadAsset(path)
                if path==missing then return nil end
                local is_sound=path==override or path:find('/Game/Audio/',1,true)
                local expected=is_sound and sound_class or fx_class
                return {path=path,IsA=function(_,class)return class==expected end}
            end
            function ExecuteInGameThreadWithDelay(ms,cb)assert(ms==50);update=cb end
            local descriptors
            if sound_set then
                descriptors={{world='/Game/Maps/Community/Map.Test',sound_set=sound_set,
                    resolve_sound=function(_, armor_event)
                        local path=binding=='thresholds' and '/Game/Audio/Test/'..armor_event
                            or binding=='override' and override or binding=='missing' and missing
                        if path then return {{asset=path,volume=1,pitch=1}} end
                    end}}
            end
            local tick=factory({valid=function(v)return v~=nil end,report=function(e)events[#events+1]=e end,
                                descriptors=descriptors})
            tick(gs,pc)
            if discovery then
                assert(scans==1 and update==nil,'first scan should see no water')
                for t=1,30 do now=t*.5;tick(gs,pc) end
                assert(scans==1 and update==nil,'a world was searched again without an added level')
                if discovery=='unwatched' then
                    levels[2]={GetAddress=function()return 101 end};visible=true;now=20;tick(gs,pc)
                    assert(scans==1 and update==nil,'a world without its level list was searched again')
                    local unavailable=0
                    for _,e in ipairs(events) do if e:find('WATER_LEVEL_WATCH_UNAVAILABLE',1,true) then unavailable=unavailable+1 end end
                    assert(unavailable==1,'the missing level list should be reported once')
                    return
                end
                if discovery=='dry' then return end
                if discovery=='map change' then
                    world_address=2;now=21;tick(gs,pc)
                    assert(scans==2,'the new world was not searched')
                    for t=1,10 do now=21+t;tick(gs,pc) end
                    assert(scans==2 and update==nil,'the new world was searched again without an added level')
                    return
                end
                visible=true;now=20;tick(gs,pc)
                assert(scans==1,'water without an added level was searched for again')
                levels[2]={GetAddress=function()return 101 end};now=21;tick(gs,pc)
                assert(scans==2 and update,'late water should start splash processing once an added level brings it')
                levels[3]={GetAddress=function()return 102 end};now=22;tick(gs,pc)
                assert(scans==2,'an initialized world should only have one splash monitor')
            end
            assert(events[1]=='WATER_SPLASH_READY|surfaces=2|splash_pool=0')
            local function sample(at,height,dt)
                now=now+(dt or .05);x=at;z=height;update()
            end
            if binding=='thresholds' then
                local dt=.0625 -- exact binary interval for the boundary speeds
                local function crossing(speed,direction,event,at,lateral,visual)
                    at=at or 900
                    local rise=(direction=='exit' and -speed or speed)*dt
                    local start=at==50 and 140 or 100+rise/2
                    local previous_sounds,previous_effects=#sounds,#effects
                    local half_travel=(lateral or 0)*dt/2
                    has_pawn=false;sample(at-half_travel,start,dt)
                    has_pawn=true;sample(at-half_travel,start,dt);sample(at+half_travel,start-rise,dt)
                    local expected_effects=previous_effects+(visual==false and 0 or 1)
                    assert(#effects==expected_effects,'unexpected visual at '..speed..' '..direction)
                    if event then
                        assert(#sounds==previous_sounds+1 and sounds[#sounds]=='/Game/Audio/Test/liquid.water.'..event..'.light',
                               'wrong cue at '..speed..' '..direction)
                    else
                        assert(#sounds==previous_sounds,'audio below the T2 gate at '..speed..' '..direction)
                    end
                end
                crossing(419,'enter')
                crossing(420,'enter','enter.easy')
                crossing(960,'enter','enter.easy',50) -- collision plane
                crossing(1049,'enter','enter.easy')
                crossing(1050,'enter','enter.medium')
                crossing(2099,'enter','enter.medium')
                crossing(2100,'enter','enter.hard')
                crossing(750,'enter','enter.medium',900,1000)
                crossing(1260,'enter','enter.hard',900,1680)
                crossing(419,'enter',nil,900,1800)
                crossing(524,'exit')
                crossing(525,'exit')
                crossing(526,'exit','exit')
                crossing(350,'exit','exit',900,400)
                crossing(105,'exit',nil,900,490,false)
                crossing(105,'exit','exit',900,525,false)
                listener={X=900,Y=6300,Z=100}
                crossing(1100,'enter')
                crossing(1100,'exit')
                listener.Y=10200
                crossing(2300,'enter','enter.hard')
                listener.Y=10500
                crossing(2300,'enter')
                return
            end
            sample(-30,150);sample(-30,102)
            sample(300,150);sample(300,102)
            sample(600,150);sample(600,102)
            sample(1200,150);sample(1200,90)
            sample(1010,150);sample(1010,90)
            assert(#sounds==0 and #effects==0)
            sample(1010,150)
            local audible=not sound_set or binding=='override'
            local function check_splash(number,tier,retail)
                assert(#effects==number and effects[number]:find('NS_Sprint_Footstep_WaterSplash_A',1,true))
                assert(#sounds==(audible and number or 0),'detected water used unexpected fallback audio')
                if audible then
                    assert(sounds[number]:find(sound_set and override or retail,1,true))
                end
                assert(events[#events]=='WATER_SPLASH|tier='..tier..'|fx=true|audio='..tostring(audible))
            end
            sample(50,150);sample(50,102)
            check_splash(1,'medium','Land_Water_02.Land_Water_02')
            for _=1,5 do sample(900,150) end
            sample(900,102)
            assert(#effects==1)
            sample(900,92)
            check_splash(2,'easy','Land_Water_01.Land_Water_01')
            for _=1,5 do sample(900,92) end
            sample(900,150)
            check_splash(3,'exit','Land_Water_01.Land_Water_01')
        ''', sound_set, binding, discovery)

    def test_t2_timing_uses_the_selected_pack_without_hard_coded_waves(self):
        self.lua.execute('''
            local _,_,_,profiles,tier,pick=assert(loadfile(liquid_runtime))()
            local report=function()end
            local p=profiles(nil,report,'T2').stagnant_water
            assert(p.minimum==420 and p.medium==1050 and p.hard==2100 and p.exit==525)
            assert(tier(p,900,'enter')=='easy' and tier(p,1500,'enter')=='medium' and tier(p,2500,'enter')=='hard')
            assert(pick(p.sounds,'easy','light')==nil and pick(p.sounds,'exit','heavy')==nil)
            local stock=profiles(nil,report).stagnant_water
            assert(stock.minimum==367.5 and stock.medium==735 and stock.hard==2205 and stock.exit==367.5)
        ''')

    def test_water_footsteps_require_grounded_travel_and_verified_pairs(self):
        source = Path(self.lua.globals().liquid_runtime).read_text(encoding='utf-8')
        code = source[source.index('local function water_steps'):source.index('local function underwater_loops')]
        self.lua.execute(code + '''
            local valid=function(v)return v~=nil end
            assert(not water_steps(function(event) if event:match('lf$') then return event end end,valid))
            local steps=water_steps(function(event)return event end,valid)
            local lake={water=true,zmin=-500,z=0,xmin=-500,xmax=1000,ymin=-500,ymax=500}
            local move={IsMovingOnGround=function(self)return not self.air end,
                        IsSkiing=function(self)return self.ski end}
            local pawn={GetHealth=function(self)return self.hp end,hp=100,CharacterMovement=move}
            local old,t=nil,0
            local function walk(x,z,weight,dt)
                t=t+(dt or .05)
                local sample={X=x,Y=0,Z=z}
                local cue,profile=steps(pawn,{lake},sample,old,90,dt or .05,t,function()return weight end)
                old=sample
                return cue,profile
            end
            for _,weight in ipairs({'light','medium','heavy'}) do
                for _,depth in ipairs({20,100,200}) do
                    local kind=depth==200 and 'uw' or depth==100 and weight=='light' and 'wade' or 'water'
                    local prefix='armor.footstep.'..weight..'.'..kind..'.'
                    old=nil
                    assert(not walk(0,-depth,weight))
                    for i=1,8 do
                        local cue,profile=walk(i*25,-depth,weight)
                        if i%4==0 then
                            assert(cue==prefix..(i==4 and 'lf' or 'rf'))
                            assert(profile.range==(depth==200 and 3150 or 6300))
                            assert(profile.inner==profile.range/6)
                        else assert(not cue) end
                    end
                end
            end
            for _,reason in ipairs({'air','ski','bIsJetpackActive','dead','dry','teleport','gap','still','lava'}) do
                old=nil
                assert(not walk(0,-20,'light'))
                assert(not walk(80,-20,'light'))
                move[reason]=true
                pawn.hp=reason=='dead' and 0 or 100
                lake.water=reason~='lava'
                local x=reason=='teleport' and 600 or reason=='still' and 80 or 100
                assert(not walk(x,reason=='dry' and 5 or -20,'light',reason=='gap' and .3 or .05))
                move[reason]=false
                pawn.hp=100
                lake.water=true
                assert(not walk(x+30,-20,'light'))
            end
        ''')

    def test_t2_breath_follows_submersion_armor_and_closest_loop_range(self):
        source = Path(self.lua.globals().liquid_runtime).read_text(encoding='utf-8')
        code = source[source.index('local function held_objects'):source.index('local function pack_ambience')] + source[source.index('local function underwater_loops'):source.index('local function factory(env)')]
        self.lua.execute(code + '''
            local function valid(o) return o~=nil end
            local env={valid=valid,signature=function()end,report=function(line)error(line)end}
            local waves={default={{asset='standard'}},female={{asset='female'}},bioderm={{asset='bio'}}}
            local function load(asset) return asset end
            local update,clear=underwater_loops(env,load,{{asset='jet'}},nil,waves)
            local x,name,hp,ended=0,'SK_Light_Female_01',100,false
            local gs={HasMatchEnded=function()return ended end}
            local pc={PlayerCameraManager={GetCameraLocation=function()return {X=x,Y=0,Z=-100}end}}
            local mesh={GetFName=function()return {ToString=function()return name end}end}
            local pawn={Mesh={GetSkeletalMeshAsset=function()return mesh end},
                        GetHealth=function()return hp end,CharacterMovement={bIsJetpackActive=false}}
            local lake={water=true,zmin=-200,z=0,xmin=-10,xmax=10,ymin=-10,ymax=10}
            local row={pawn=pawn,capsule={},position={X=0,Y=0,Z=-100},top=-10}
            local playing,count={},0
            function FName(text)return text end
            local gameplay={}
            function gameplay:SpawnSoundAttached(asset,capsule,_,_,_,_,_,gain)
                assert(capsule==row.capsule and not playing[asset])
                count=count+1
                local audio={gain=gain,IsPlaying=function()return true end}
                function audio:SetVolumeMultiplier(value) self.gain=value end
                function audio:Stop() playing[asset]=nil end
                local audio_name='AudioComponent '..count
                function audio:GetFullName() return audio_name end
                playing[asset]=audio
                return audio
            end
            local function step(now) update(gameplay,gs,pc,{lake},{[1]=row},now) end
            step(1);x=525;step(2)
            assert(count==1 and playing.female.gain==1)
            x=1837.5;step(3);assert(playing.female.gain==0.5)
            pawn.CharacterMovement.bIsJetpackActive=true
            x=3150;step(4);assert(not playing.female and playing.jet)
            x=0;name='SK_Bioderm_Heavy';step(5);assert(playing.bio and playing.jet)
            row.top=0;step(6);assert(next(playing)==nil)
            name='SK_Unknown';row.top=-1;step(7);assert(playing.standard)
            hp=0;step(8);assert(next(playing)==nil)
            hp=100;pawn.Mesh=nil;step(9);assert(playing.standard)
            ended=true;step(10);assert(next(playing)==nil)
            ended=false;step(11);clear();assert(next(playing)==nil)
        ''')

    def test_underwater_audio_tracks_jet_and_swim_bubbles_independently(self):
        self.lua.execute('''
            local factory=assert(loadfile(liquid_runtime))()
            local t,x,z,listener,next_tick=0,0,-30,0,nil
            local swim_speed,health=0,100
            local present,ended,loop=true,false,nil
            local started,stopped=0,0
            local bubble_loop,bubble_started,bubble_stopped=nil,0,0
            local bubble_attempts,fail_bubble=0,false
            local world={GetAddress=function()return 1 end,GetFullName=function()return 'World /Game/Test.Test' end}
            local from_world=function()return world end
            local capsule={GetScaledCapsuleHalfHeight=function()return 20 end}
            local pawn={GetAddress=function()return 2 end,bInitialized=true,IsA=function()return true end,
                K2_GetActorLocation=function()return {X=x,Y=0,Z=z}end,CapsuleComponent=capsule,
                GetVelocity=function()return {X=0,Y=0,Z=swim_speed}end,GetHealth=function()return health end,
                CharacterMovement={bIsJetpackActive=true}}
            local player={GetWorld=from_world,GetPawn=function()return pawn end}
            local gs={GetFullName=function()return 'TestMap:PersistentLevel.State' end,GetWorld=from_world,
                HasMatchEnded=function()return ended end,
                PlayerArray={ForEach=function(_,f)if present then f(1,{get=function()return player end}) end end}}
            local eye=0
            local pc={PlayerCameraManager={GetCameraLocation=function()return {X=listener,Y=0,Z=eye}end}}
            local class={}
            local function sound_base(_,kind)return kind==class end
            local jet_wave,bubble_wave={IsA=sound_base},{IsA=sound_base}
            local wet,entries,exits=false,0,0
            local room={}
            function StaticConstructObject(cls,owner)
                assert(cls==room and owner==gs)
                return {}
            end
            local statics={GetTimeSeconds=function()return t end}
            function statics:ActivateReverbEffect(context,effect,tag,priority,gain,fade)
                assert(context==gs and tag=='PhoenixT2Water' and not wet)
                assert(effect.GainHF==0.01 and effect.DecayTime==1.49 and gain==0.6 and fade>0)
                wet=true;entries=entries+1
            end
            function statics:DeactivateReverbEffect(context,tag)
                assert(context==gs and tag=='PhoenixT2Water' and wet)
                wet=false;exits=exits+1
            end
            function statics:SpawnSoundAttached(sound,c,pin,location,rotation,mode,destroy_on_detach,
                    gain,pitch,start,attenuation,concurrency,auto_destroy)
                assert(c==capsule and pin=='None' and mode==0 and destroy_on_detach and auto_destroy)
                assert(pitch==1 and start==0 and attenuation==nil and concurrency==nil)
                if sound==bubble_wave then
                    bubble_attempts=bubble_attempts+1
                    if fail_bubble then error('Bubble wave temporarily unavailable') end
                end
                local component={playing=true,gain=gain,IsPlaying=function(self)return self.playing end,
                    SetVolumeMultiplier=function(self,value)self.gain=value end}
                local component_name='AudioComponent '..tostring(component)
                function component:GetFullName() return component_name end
                function component:Stop()
                    assert(self.playing)
                    self.playing=false
                    if sound==jet_wave then stopped=stopped+1 else bubble_stopped=bubble_stopped+1 end
                end
                if sound==jet_wave then
                    started=started+1;loop=component
                else
                    assert(sound==bubble_wave);bubble_started=bubble_started+1;bubble_loop=component
                end
                return component
            end
            function StaticFindObject(path)
                if path:find('GameplayStatics') then return statics end
                if path=='/Script/Engine.ReverbEffect' then return room end
                if path=='/Script/Engine.SoundBase' or path=='/Script/Valhalla.ValCharacter' then return class end
            end
            function FindAllOf()return {}end
            function FName(value)return value end
            function LoadAsset(path)
                if path=='WetJet' then return jet_wave end
                if path=='Bubbles' then return bubble_wave end
            end
            function ExecuteInGameThreadWithDelay(ms,callback)assert(ms==50);next_tick=callback end
            local function step()
                t=t+.05
                next_tick()
            end
            local descriptor={name='TestMap',world='TestMap:',sound_set='T2',liquids={{id='water',
                liquid_type='river_water',splash_pool_tag='Splash',box_min_cm={-1000,-1000,-200},
                box_max_cm={1000,1000,0},surface_z_cm=0}},
                resolve_sound=function(event)
                    if event=='armor.jet.underwater' then return {{asset='WetJet'}} end
                    if event=='armor.underwater.bubbles' then return {{asset='Bubbles'}} end
                end}
            local errors={}
            local env={valid=function(v)return v~=nil and v~=false end,
                descriptors={descriptor},signature=function()end,report=function(line)
                    if line:find('_ERROR|',1,true) then errors[#errors+1]=line end
                end}
            local configure=factory(env)
            configure(gs,pc);step();step()
            assert(started==1 and stopped==0 and loop.gain==1 and not wet)
            eye=-10;step();step();assert(wet and entries==1)
            eye=-201;step();assert(not wet and exits==1)
            eye=-10;step();assert(wet and entries==2)
            listener=3000;step();assert(not wet and started==1 and loop.gain>0 and loop.gain<1)
            z=-10;step();assert(stopped==1 and not loop.playing) -- partly above the surface
            z=-30;step();assert(started==2)
            pawn.CharacterMovement.bIsJetpackActive=false;step();assert(stopped==2)
            pawn.CharacterMovement.bIsJetpackActive=true;step();assert(started==3)
            present=false;step();assert(stopped==3)
            present=true;step();assert(started==4)
            ended=true;step();assert(stopped==4)
            ended=false;step();assert(started==5)
            configure(nil,nil);step();assert(stopped==5 and started==5)
            configure(gs,pc);step();assert(started==6)
            z=-220;step();assert(stopped==6) -- below the authored volume
            x,z=1200,-30;step();assert(started==6)
            assert(bubble_started==0)
            listener=0;step();assert(wet and started==6)
            ended=true;step();assert(not wet)
            ended=false;step();assert(wet)
            configure(nil,nil);assert(not wet and entries==exits)
            configure(gs,pc)
            x=0
            pawn.CharacterMovement.bIsJetpackActive=false
            swim_speed=105;step();assert(bubble_started==0)
            swim_speed=106;step();step();assert(bubble_started==1 and bubble_loop.playing and started==6)
            pawn.CharacterMovement.bIsJetpackActive=true;step()
            assert(bubble_started==1 and started==7 and loop.playing)
            swim_speed=0;step();assert(bubble_stopped==1 and loop.playing)
            swim_speed=-106;step();assert(bubble_started==2 and bubble_loop.playing)
            pawn.CharacterMovement.bIsJetpackActive=false;step()
            assert(stopped==7 and bubble_loop.playing)
            pawn.CharacterMovement.bIsJetpackActive=true;step()
            health=0;step();assert(stopped==8 and bubble_stopped==2)
            health=100;z=-10;step();assert(started==8 and bubble_started==2)
            configure(nil,nil);assert(not wet)
            descriptor.sound_set='TA'
            configure=factory(env)
            z=-30;configure(gs,pc);step();assert(not wet and started==8 and bubble_started==2)
            assert(#errors==0,table.concat(errors,', '))

            descriptor.sound_set='T2'
            configure=factory(env)
            fail_bubble=true
            local previous_attempts=bubble_attempts
            configure(gs,pc);step()
            assert(started==9 and loop.playing, 'bubble failure must leave the jet playing')
            assert(bubble_attempts==previous_attempts+1 and bubble_started==2)
            for _=1,4 do step() end
            assert(bubble_attempts==previous_attempts+1, 'retry must wait between spawn attempts')
            fail_bubble=false
            for _=1,3 do step() end
            assert(started==9 and loop.playing and bubble_started==3 and bubble_loop.playing)
            assert(bubble_attempts==previous_attempts+2)
            assert(#errors==1 and errors[1]:find('Bubble wave temporarily unavailable',1,true))
            configure(nil,nil)
            assert(not loop.playing and not bubble_loop.playing and not wet)
            -- A spectator can move the camera through the surface without
            -- a pawn or any selected loop cues. Travel retires the old tick.
            present=false
            descriptor.resolve_sound=nil
            configure=factory(env)
            configure(gs,pc);step();assert(wet)
            eye=0;step();assert(not wet)
            eye=-1;step();assert(wet)
            local stale=next_tick
            world.GetAddress=function()return 2 end
            descriptor.sound_set='TA'
            configure(gs,pc);stale();step();assert(not wet and entries==exits)
            descriptor.sound_set='T2'
            world.GetAddress=function()return 3 end
            present=true
            descriptor.resolve_sound=function(event)
                if event=='armor.jet.underwater' then return {{asset='WetJet'}} end
            end
            env.signature=function(path)
                if path:find('DeactivateReverbEffect',1,true) then error('missing reverb API') end
            end
            configure(gs,pc);step();step()
            assert(not wet and loop.playing and #errors==2 and errors[2]:find('missing reverb API',1,true))
            configure(nil,nil)
            assert(not loop.playing)
        ''')

    def test_guard_a_map_whose_zones_carry_reverb_gets_no_second_underwater_room(self):
        # Guard for zone-reverb-from-pack (T3FrontEndClient#920): the T2 export's water zone plays the T2-ENV table's
        # UNDERWATER from the zone player; the built-in room (PhoenixT2Water) stays out so the water has one reverb.
        # Without zone reverb the built-in room still plays, as before.
        self.lua.execute('''
            local factory=assert(loadfile(liquid_runtime))()
            local t,eye,next_tick=0,-10,nil
            local world={GetAddress=function()return 1 end,GetFullName=function()return 'World /Game/Test.Test' end}
            local from_world=function()return world end
            local gs={GetFullName=function()return 'TestMap:PersistentLevel.State' end,GetWorld=from_world,
                HasMatchEnded=function()return false end,GetServerWorldTimeSeconds=function()return t end,
                PlayerArray={ForEach=function()end}}
            local pc={GetWorld=from_world,PlayerCameraManager={GetCameraLocation=function()return {X=0,Y=0,Z=eye}end}}
            local room,tags={},{}
            function StaticConstructObject(cls,owner) assert(cls==room and owner==gs);return {} end
            local statics={GetTimeSeconds=function()return t end}
            local last_effect
            function statics:ActivateReverbEffect(context,effect,tag,priority,gain,fade)
                tags[#tags+1]=tag;last_effect=effect
                if tag=='PhoenixMapZone' then
                    assert(effect.GainHF==0.01 and effect.LateGain==7.0794578 and gain==1 and fade==0 and priority==0)
                end
            end
            function statics:DeactivateReverbEffect() end
            function StaticFindObject(path)
                if path:find('GameplayStatics') then return statics end
                if path=='/Script/Engine.ReverbEffect' then return room end
                return {}
            end
            function FindAllOf()return {}end
            function FName(value)return value end
            function LoadAsset()end
            function ExecuteInGameThreadWithDelay(ms,callback)next_tick=callback end
            local planes={{1,0,0,1000},{-1,0,0,1000},{0,1,0,1000},{0,-1,0,1000},{0,0,1,0},{0,0,-1,200}}
            local effect={Density=0.36449997,Diffusion=1,Gain=0.31622777,GainHF=0.01,DecayTime=1.49,DecayHFRatio=0.1,
                ReflectionsGain=0.59634832,ReflectionsDelay=0.007,LateGain=7.0794578,LateDelay=0.011,
                AirAbsorptionGainHF=0.9942601,RoomRolloffFactor=0}
            local descriptor={name='TestMap',world='TestMap:',sound_set='T2',liquids={{id='water',
                liquid_type='river_water',splash_pool_tag='Splash',box_min_cm={-1000,-1000,-200},
                box_max_cm={1000,1000,0},surface_z_cm=0}},
                map_zones={{id='WaterBlock_1',priority=0,box={-1001,-1001,-201,1001,1001,1},
                    pieces={{box={-1001,-1001,-201,1001,1001,1},planes=planes}},
                    reverb={effect=effect,volume=1,fade=0}}}}
            local errors={}
            local env={valid=function(v)return v~=nil and v~=false end,descriptors={descriptor},signature=function()end,
                report=function(line) if line:find('_ERROR|',1,true) then errors[#errors+1]=line end end}
            local configure=factory(env)
            configure(gs,pc)
            for _=1,10 do t=t+.05;next_tick() end
            assert(#errors==0,table.concat(errors,', '))
            assert(#tags==1 and tags[1]=='PhoenixMapZone',table.concat(tags,','))
            configure(nil,nil)
            tags={}
            descriptor.map_zones=nil
            configure=factory(env)
            configure(gs,pc)
            for _=1,10 do t=t+.05;next_tick() end
            assert(#tags==1 and tags[1]=='PhoenixT2Water',table.concat(tags,','))
            -- Without the pack's table the room keeps today's numbers...
            assert(last_effect.GainHF==0.01 and last_effect.LateGain==7.0795 and last_effect.Density==0.3645)
            configure(nil,nil)
            -- ...and with it, T2-ENV's own UNDERWATER row (from the table, whatever its numbers).
            tags={}
            descriptor.underwater_reverb={Density=0.5,Diffusion=1,Gain=0.25,GainHF=0.02,DecayTime=2,DecayHFRatio=0.2,
                ReflectionsGain=0.5,ReflectionsDelay=0.01,LateGain=6,LateDelay=0.02,AirAbsorptionGainHF=0.99,
                RoomRolloffFactor=0}
            configure=factory(env)
            configure(gs,pc)
            for _=1,10 do t=t+.05;next_tick() end
            assert(#tags==1 and tags[1]=='PhoenixT2Water',table.concat(tags,','))
            for field,value in pairs(descriptor.underwater_reverb) do assert(last_effect[field]==value,field) end
            configure(nil,nil)
        ''')

    def test_ambient_voices_follow_camera_distance_and_stop_after_match(self):
        source = (Path(__file__).parent / 'lua' / 'damnation_water.lua').read_text(encoding='utf-8')
        code = source[source.index('local function held_objects'):source.index('local function factory')]
        lua = LuaRuntime()
        lua.execute(r'''
        local spawned={}
        local game={}
        function game:SpawnSoundAtLocation(_,asset,location,_,volume,pitch)
            local voice={asset=asset,location=location,volume=volume,pitch=pitch,playing=true}
            function voice:Stop() self.playing=false end
            function voice:GetFullName() return 'AudioComponent '..tostring(self) end
            function voice:IsPlaying() return self.playing end
            function voice:SetVolumeMultiplier(value) self.volume=value end
            spawned[#spawned+1]=voice
            return voice
        end
        function StaticFindObject() return game end
        '''+code+r'''
        local world={GetAddress=function() return 1 end}
        local now,ended,x=0,false,0
        local phase='GamePhase.GameplayStartPhase'
        local gs={r_GameplayPhaseInfo={Phase={TagName={ToString=function()
            return phase
        end}}}}
        function gs:GetWorld() return world end
        function gs:HasMatchEnded() return ended end
        function gs:GetServerWorldTimeSeconds() return now end
        local pc={PlayerCameraManager={GetCameraLocation=function() return {X=x,Y=0,Z=0} end}}
        function pc:GetWorld() return world end
        local tick=pack_ambience({valid=function(o) return type(o)=='table' end,
            signature=function() end},function(asset) return asset=='Birds' and asset end)
        local far={choices={{asset='Birds',weight=1,volume=0.25,pitch=0.75}},
            x=1000,y=0,z=0,radius=100,inner=0}
        local near={event='native.event',x=0,y=0,z=0,radius=100,inner=20}
        local row={ambient_sounds={far,near},resolve_sound=function()
            return {{asset='Missing',volume=1},{asset='Birds',volume=0.5}}
        end}
        tick(gs,pc,row)
        assert(#spawned==1 and spawned[1].asset=='Birds' and spawned[1].volume==0.5)
        now,x=1,60
        tick(gs,pc,row)
        assert(#spawned==1 and spawned[1].volume==0.25)
        now,x=2,1000
        tick(gs,pc,row)
        assert(#spawned==2 and not spawned[1].playing and spawned[2].playing)
        assert(spawned[2].volume==0.25 and spawned[2].pitch==0.75)
        now,phase,x=3,'GamePhase.OvertimePhase',1050
        tick(gs,pc,row)
        assert(#spawned==2 and spawned[2].playing)
        assert(spawned[2].volume==0.125)
        now,phase=4,'GamePhase.SuddenDeath'
        tick(gs,pc,row)
        assert(#spawned==2 and spawned[2].playing)
        ended=true
        tick(gs,pc,row)
        assert(not spawned[2].playing)
        ''')

    def test_placed_lava_spawn_failure_keeps_river_playing_and_can_recover(self):
        source = (Path(__file__).parent / 'lua' / 'damnation_water.lua').read_text(encoding='utf-8')
        code = source[source.index('local function held_objects'):source.index('local function underwater_loops')]
        self.lua.execute(code + r'''
        local now, failed_spawns, errors = 0, 0, {}
        local spawned = {}
        local world = {GetAddress=function() return 1 end}
        local gs = {GetWorld=function() return world end, HasMatchEnded=function() return false end,
                    GetServerWorldTimeSeconds=function() return now end}
        local pc = {GetWorld=gs.GetWorld,
                    PlayerCameraManager={GetCameraLocation=function() return {X=0,Y=0,Z=0} end}}
        local lava = '/Game/Community/SoundPacks/T2/ENV/Environment/SW_lavahiss.SW_lavahiss'
        local river = '/Game/Community/SoundPacks/T2/ENV/Environment/SW_river1.SW_river1'
        local function placement(event, x)
            return {event=event,x=x,y=0,z=0,radius=3000,inner=0}
        end
        local descriptor = {ambient_sounds={placement('placed.lava', 10),placement('placed.river', 20)},
                            resolve_sound=function(event)
                                return {{asset=event=='placed.lava' and lava or river}}
                            end}
        local gameplay = {}
        function gameplay:SpawnSoundAtLocation(_, sound)
            if sound==lava and now<5 then
                failed_spawns=failed_spawns+1
                error('lava fixture is temporarily unavailable')
            end
            local voice={asset=sound,playing=true}
            function voice:Stop() self.playing=false end
            function voice:GetFullName() return 'AudioComponent '..tostring(self) end
            function voice:IsPlaying() return self.playing end
            function voice:SetVolumeMultiplier() end
            spawned[#spawned+1]=voice
            return voice
        end
        function StaticFindObject() return gameplay end
        local tick = pack_ambience({valid=function(value) return type(value)=='table' end,
                                    signature=function() end,
                                    report=function(line) errors[#errors+1]=line end},
                                   function(asset) return asset end)
        tick(gs,pc,descriptor) -- Game phase has yet to replicate.
        assert(#spawned==0 and failed_spawns==0)
        gs.r_GameplayPhaseInfo={Phase={TagName={ToString=function() return 'GamePhase.SuddenDeath' end}}}
        tick(gs,pc,descriptor)
        assert(#spawned==1 and spawned[1].asset==river and failed_spawns==1)
        now=1
        tick(gs,pc,descriptor)
        assert(#spawned==1 and failed_spawns==1 and spawned[1].playing)
        now=5
        tick(gs,pc,descriptor)
        assert(#spawned==2 and spawned[2].asset==lava and spawned[1].playing)
        assert(#errors==1 and errors[1]:find('PACK_AMBIENT_SPAWN_ERROR|index=1|',1,true))
        ''')

    def test_t2_splash_gain_by_armor_and_authored_range(self):
        source = Path(self.lua.globals().liquid_runtime).read_text(encoding='utf-8')
        code = source[source.index('local function spatial_audio'):source.index('local function play_stock_splash')]
        self.lua.execute(code + '''
            local _,_,_,profiles=assert(loadfile(liquid_runtime))()
            local sound={{asset='pack',volume=1,pitch=1}}
            local gameplay,point,volume={},{X=0,Y=0,Z=0}
            function gameplay:SpawnSoundAtLocation(_,_,_,_,gain) volume=gain;return {} end
            local pc={PlayerCameraManager={GetCameraLocation=function()return {X=0,Y=point.distance,Z=0} end}}
            local play=spatial_audio(function(x)return x~=nil end,error,function(x)return x end)
            local function check(profile,armor,tier,inner,outer,t2)
                for _,v in ipairs({{inner,1},{(inner+outer)/2,.5},{outer,0}}) do
                    point.distance,volume=v[1],0
                    play(gameplay,{},pc,profile,tier,point,{},nil,armor,sound,false,t2~=false)
                    assert(math.abs(volume-profile.gain[tier]*v[2])<.000001,armor..tier..v[1])
                end
            end
            local p=profiles(nil,error,'T2').river_water
            for _,armor in ipairs({'light','medium','heavy'}) do
                for _,tier in ipairs({'easy','medium','hard','exit'}) do
                    if armor=='light' and tier=='hard' then check(p,armor,tier,2100,10500)
                    else check(p,armor,tier,1050,6300) end
                end
            end
            check(p,'light','hard',p.inner,p.range,false)
            local pack={format=1,profiles={river_water={inner=300,range=4000}}}
            check(profiles({pack},error,'T2').river_water,'light','hard',300,4000)
        ''')

    def test_splash_pack_assets_take_precedence_with_legacy_fallback(self):
        source = (Path(__file__).parent / 'lua' / 'damnation_water.lua').read_text(encoding='utf-8')
        code = source[source.index('local function spatial_audio'):source.index('local function play_stock_splash')]
        selector = source[source.index('local function pick_sound'):source.index('local function armor_weight')]
        LuaRuntime().execute(selector+code+r'''
        local last
        local gameplay={}
        function gameplay:SpawnSoundAtLocation(_,sound,_,_,volume,pitch,start_time)
            last={sound=sound,volume=volume,pitch=pitch,start_time=start_time}
            return last
        end
        local valid=function(actor) return type(actor)=='table' end
        local noop=function() end
        local load=function(path)
            if path=='legacy' or path=='pack' then return path end
        end
        local play=spatial_audio(valid,noop,load)
        local location={X=0,Y=0,Z=0}
        local pc={PlayerCameraManager={GetCameraLocation=function() return location end}}
        local profile={range=1000,inner=0,sounds={easy='legacy'},gain={easy=0.5},volume_jitter=0,pitch_jitter=0}
        assert(play(gameplay,{},pc,profile,'easy',location,{},nil,'light',{{asset='missing'},{asset='pack',volume=0.6,pitch=1.3}}))
        assert(last.sound=='pack' and last.volume==0.3 and last.pitch==1.3)
        assert(play(gameplay,{},pc,profile,'easy',location,{},'legacy','light',{{asset='missing'}}))
        assert(last.sound=='legacy' and last.volume==0.5 and last.pitch==1)
        profile.gain.exit=profile.gain.easy
        local candidates={{asset='missing',start_time=.020},
                          {asset='pack',volume=.6,pitch=1.3,start_time=.060}}
        assert(play(gameplay,{},pc,profile,'exit',location,{},'legacy','medium',candidates))
        assert(last.sound=='pack' and last.volume==.3 and last.pitch==1.3 and last.start_time==.060)
        assert(play(gameplay,{},pc,profile,'easy',location,{},'legacy','medium',candidates))
        assert(last.sound=='pack' and last.start_time==0)
        assert(play(gameplay,{},pc,profile,'exit',location,{},'legacy','medium',{{asset='missing',start_time=.060}}))
        assert(last.sound=='legacy' and last.start_time==0)
        ''')

    def test_cooked_splash_registers_only_its_loose_community_asset(self):
        root = Path(__file__).parent / 'lua'
        client = (root / 'client.lua').read_text(encoding='utf-8')
        register = client[client.index('local function load_community_asset'):
                          client.index('-- FIX(client-scope-once)')]
        liquid = (root / 'damnation_water.lua').read_text(encoding='utf-8')
        loader = liquid[liquid.index('local function asset_loader'):liquid.index('local function spatial_audio')]
        self.lua.execute(register+loader+r'''
        local path='/Game/Community/SoundPacks/T2/ENV/Splash.Splash'
        local missing='/Game/Community/SoundPacks/T2/ENV/Missing.Missing'
        local retail='/Game/Audio/Water.Water'
        local kind='/Script/Engine.SoundBase'
        local class={}
        local sound={IsA=function(_,expected) return expected==class end}
        local scans,misses={},{}
        function valid(o) return type(o)=='table' end
        function signature() end
        function StaticFindObject(name) if name==kind then return class end end
        function LoadAsset(name)
            if name==path and #scans>0 then return sound end
            return nil,false
        end
        function loaded()
            return {GetAssetRegistry=function()
                return {ScanFilesSynchronous=function(_,files,force)
                    assert(#files==1 and force==false)
                    scans[#scans+1]=files[1]
                end}
            end}
        end
        local load=asset_loader(valid,function(line) misses[#misses+1]=line end,load_community_asset)
        assert(load(path,kind)==sound and load(path,kind)==sound)
        assert(#scans==1 and scans[1]=='/Game/Community/SoundPacks/T2/ENV/Splash.uasset')
        assert(load(missing,kind)==nil and load(missing,kind)==nil)
        assert(#scans==2 and scans[2]=='/Game/Community/SoundPacks/T2/ENV/Missing.uasset')
        assert(load(retail,kind)==nil and #scans==2 and #misses==2)
        ''')

    def test_lava_has_no_implicit_water_or_t2_cues_and_keeps_authored_sounds(self):
        self.lua.execute('''
            local _,_,surface,profiles,_,pick=assert(loadfile(liquid_runtime))()
            local lava={id='LavaLake',liquid_type='lava',splash_pool_tag='CwLavaSplash',
                box_min_cm={-100,-100,-100},box_max_cm={100,100,100},surface_z_cm=0}
            local defaults=profiles(nil,function()end,'T2')
            local row=surface(lava,defaults)
            assert(row.water==false and row.liquid_type=='lava')
            assert(pick(row.profile.sounds,'easy','heavy')==nil and pick(row.profile.sounds,'exit','medium')==nil)
            local custom='/Game/Community/Firestorm/Audio/SW_Sizzle.SW_Sizzle'
            lava.overrides={sounds={exit={heavy=custom}}}
            local over=surface(lava,defaults)
            assert(pick(over.profile.sounds,'exit','heavy')==custom)
            assert(pick(over.profile.sounds,'exit','light')==nil)
        ''')

    def test_armor_resolution_only_reports_an_unknown_class_once(self):
        self.lua.execute('''
            local _,_,_,_,_,_,armor=assert(loadfile(liquid_runtime))()
            local events={}
            local report=function(line)events[#events+1]=line end
            local rules={light={'light'},medium={'medium'},heavy={'heavy'}}
            local seen={}
            assert(armor('BP_Topaz_Heavy_Character_C',rules,report,seen)=='heavy')
            assert(armor('bp_light_pawn',rules,report,seen)=='light')
            assert(armor('BP_Mystery_C',rules,report,seen)=='medium')
            assert(armor('BP_Mystery_C',rules,report,seen)=='medium')
            assert(#events==1 and events[1]=='LIQUID_ARMOR_UNRESOLVED|class=bp_mystery_c')
        ''')
