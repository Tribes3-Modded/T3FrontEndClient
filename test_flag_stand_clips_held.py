"""FIX(flag-stand-clips-held) T3FrontEndClient#1188: each drawn flag stand's Open and Close clips are loaded before play
and held for the match by hidden, never-played SkeletalMeshComponents on the game state; the stand's pose and when its
clips play are unchanged; a holder that can't be made or doesn't read back falls back to today's load."""
import tempfile
import unittest
from pathlib import Path

from lupa.lua54 import LuaError

import test_asset_packs as tap
from test_asset_packs import ROOT

HOLDERS = r'''function()
 HOLDERS,LOADS={},{}
 ON_ASSET_LOAD=function(path) if path:find('FlagStand',1,true) then LOADS[#LOADS+1]={path=path,preload=lateLoadPreload} end end
 GS_ADD=function(gs,class)
  local h={calls=0,AnimationData={}}
  function h:GetOwner() return gs end
  function h:GetFullName() return 'SkeletalMeshComponent /Game/M.M:GS.Holder_'..tostring(self) end
  function h:SetComponentTickEnabled(v) self.tick=v end
  function h:SetCollisionEnabled(v) self.collision=v end
  function h:SetVisibility(v) self.visible=v end
  function h:OverrideAnimationData(a,loop,play,pos,rate)
   self.calls=self.calls+1;self.looping,self.playing=loop,play
   self.AnimationData={AnimToPlay=HOLD_BACK~='empty' and a or nil}
  end
  function h:K2_DestroyComponent() self.destroyed=true end
  HOLDERS[#HOLDERS+1]=h
  return h
 end
end'''


class FlagStandClipsHeldTests(unittest.TestCase):
    run_lua = tap.ClientLuaTest.run_lua
    rows = tap.ClientLuaTest.rows
    LAYOUT = tap.ClientLuaTest.LAYOUT
    STAND_ROWS = tap.ClientLuaTest.STAND_ROWS
    ANIM_ROOT = tap.ClientLuaTest.ANIM_ROOT
    stand_anim_model = tap.ClientLuaTest.stand_anim_model
    drawn_stand = tap.ClientLuaTest.drawn_stand
    GRAB = ('[4]=function() FLAGS[1].home=false end,[7]=function() OPENED={STANDS[1].added[#STANDS[1].added].anim,'
            'STANDS[1].added[#STANDS[1].added].plays,STANDS[1].added[#STANDS[1].added].position} end,'
            '[10]=function() FLAGS[1].home=true end')

    def match(self, holders=True, extra='', ticks=13, steps=None):
        first = ('[1]=function() (' + HOLDERS + ')() ' + extra + ' end,') if holders else (
            '[1]=function() ' + extra + ' end,')
        log, _ = self.run_lua(self.rows(), self.LAYOUT, models=self.stand_anim_model(),
                              stands='{stand(1,1),stand(2,2)}', flag_stands=self.STAND_ROWS,
                              flags='{flag_actor(1,true),flag_actor(2,true)}', ticks=ticks, clock_step=0.3,
                              steps='{' + first + (steps if steps is not None else self.GRAB) + '}',
                              after_first='AFTER_FIRST=HOLDERS and #HOLDERS')
        return list(log.values()), self.lua.globals()

    def clip(self, name):
        return self.ANIM_ROOT + name + '.' + name

    def check_held(self, source=None):
        lines, g = self.match(steps='')
        holders = list(g.HOLDERS.values())
        self.assertEqual(sorted(h.AnimationData.AnimToPlay.path for h in holders),
                         sorted(self.clip(c) for c in ('A_BE_Open', 'A_BE_Close', 'A_DS_Open', 'A_DS_Close')))
        for h in holders:
            self.assertEqual((h.visible, h.collision, h.tick, h.playing, h.looping, h.calls, h.destroyed),
                             (False, 0, False, False, False, 1, None))
        self.assertEqual(g.AFTER_FIRST, 1, 'more than one file in a round')
        self.assertEqual([l for l in lines if l.startswith('FLAG_STAND_CLIP')], ['FLAG_STAND_CLIPS_HELD|files=4|kept=4'])
        held = [l for l in g.LOADS.values() if l.preload]
        self.assertEqual(len(held), 4, 'the preload did not mark its own loads')

    def test_guard_each_stands_clips_are_loaded_and_held_one_a_round(self):
        self.check_held()

    def stand_story(self, holders):
        lines, g = self.match(holders=holders)
        stands = {}
        for team in (1, 2):
            c = self.drawn_stand(team)
            stands[team] = (c.anim, c.plays, c.position, c.anims, c.playing)
        opened = (g.OPENED[1], g.OPENED[2], g.OPENED[3])
        return stands, opened, [l for l in lines if l.startswith('ASSET_PACK_FLAG_STAND')]

    def check_pose(self):
        self.assertEqual(self.stand_story(True), self.stand_story(False))
        stands, opened, _ = self.stand_story(True)
        self.assertEqual(opened, (self.clip('A_BE_Open'), 1, 0))
        self.assertEqual(stands[1][:4], (self.clip('A_BE_Close'), 2, 0, 3))

    def test_guard_the_stands_pose_and_when_its_clips_play_are_unchanged(self):
        """Holders on the game state never touch the stand: the same clips, positions and plays, at the same ticks."""
        self.check_pose()
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        body = source[source.index(' local function hold_stand_step('):source.index(' local function draw_stands(')]
        self.assertNotRegex(body, r'\bstand\b|SetAnimation\(|SetPosition|Play\(|SetSkeletalMesh|SetAnimationMode')

    def check_fallback(self, extra):
        """After a failed hold: said once, the holder gone, nothing more held or loaded early this world, and the
        stand still finds and plays its clips as today."""
        lines, g = self.match(extra=extra)
        said = [l for l in lines if l.startswith('FLAG_STAND_CLIP_HOLD_UNAVAILABLE|')]
        self.assertEqual(len(said), 1, lines)
        self.assertIn('FLAG_STAND_CLIPS_HELD|files=1|kept=0', lines)
        for h in (g.HOLDERS or {}).values():
            self.assertTrue(h.destroyed, 'a holder that did not read back was kept')
        self.assertLessEqual(len(list((g.HOLDERS or {}).values())), 1, 'more holders after a failure')
        self.assertEqual((g.OPENED[1], g.OPENED[2], g.OPENED[3]), (self.clip('A_BE_Open'), 1, 0))

    def test_guard_a_holder_that_cant_be_made_falls_back_to_todays_load(self):
        self.check_fallback('GS_ADD=nil')

    def test_guard_a_holder_that_reads_back_empty_falls_back_to_todays_load(self):
        self.check_fallback("HOLD_BACK='empty'")

    def test_guard_a_new_world_lets_them_go(self):
        lines, g = self.match(steps='[8]=function() WORLD_KEY=2 end', ticks=9)
        holders = list(g.HOLDERS.values())
        self.assertEqual(len([h for h in holders if h.destroyed]), 4, 'the old world\'s holders were kept')

    def test_undo_proof_the_guards_fail_without_the_fix(self):
        source = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        cases = (
            (self.test_guard_each_stands_clips_are_loaded_and_held_one_a_round,
             '   hold_stand_step(gs,key,stand_clip) -- flag-stand-clips-held\n', ''),
            (self.test_guard_each_stands_clips_are_loaded_and_held_one_a_round,
             '     holder:SetVisibility(false,false)\n', ''),
            (self.test_guard_each_stands_clips_are_loaded_and_held_one_a_round,
             '  if not standHeld.failed and valid(gs) then\n   lateLoadPreload=true -- pack-asset-in-memory marks a late load of ours as |preload\n',
             '  if not standHeld.failed and valid(gs) then\n'),
            (self.test_guard_a_holder_that_reads_back_empty_falls_back_to_todays_load,
             "     assert(valid(back) and back:GetAddress()==anim:GetAddress(),'not_kept')\n", ''),
            (self.test_guard_a_new_world_lets_them_go,
             '  if standHeld.world~=key then release_stand_clips();standHeld.world=key end\n',
             '  if standHeld.world~=key then standHeld.world=key end\n'),
        )
        # The undone source is a copy in a temporary folder that the fixture reads in place of the real one.
        for check, old, new in cases:
            with self.subTest(old.strip()[:60]):
                self.assertEqual(source.count(old), 1, old)
                with tempfile.TemporaryDirectory() as folder:
                    (Path(folder) / 'lua').mkdir()
                    (Path(folder) / 'lua/client.lua').write_bytes(source.replace(old, new).encode('utf-8'))
                    real, tap.ROOT = tap.ROOT, Path(folder)
                    try:
                        with self.assertRaises((AssertionError, LuaError)):
                            check()
                    finally:
                        tap.ROOT = real
        self.assertEqual((ROOT / 'lua/client.lua').read_text(encoding='utf-8'), source)


if __name__ == '__main__':
    unittest.main()
