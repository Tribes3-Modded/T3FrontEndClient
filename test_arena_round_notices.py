"""TA Arena's between-round notices, respawn announcements and match end on the client (M10, TrArenaMessage)."""

from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

SOURCE = (Path(__file__).with_name('lua') / 'client.lua').read_text(encoding='utf-8')
BLOCK = 'local COUNTDOWN_SECONDS,' + SOURCE.split('local COUNTDOWN_SECONDS,', 1)[1].split('local refresh_rounds_goal=', 1)[0]


class ArenaRoundNoticeTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime()
        self.tracker = self.lua.execute(BLOCK + '\nreturn arena_round_notices()')
        self.now = 1000

    def at(self, seconds, **state):
        self.now += seconds
        base = dict(round=1, live=False, rounds=2, mine=0, theirs=0, ownLeft=25, enemyLeft=25, alive=True, others=4)
        base.update(state)
        notice = self.tracker.observe(self.lua.table_from(base), self.now)
        return None if notice is None else dict(notice)

    def end(self, seconds=1):
        self.now += seconds
        notice = self.tracker.observe(None, self.now)
        return None if notice is None else dict(notice)

    def test_countdown_fight_round_end_and_next_round(self):
        self.assertIsNone(self.at(0, round=0))
        self.assertEqual(self.at(1), {'title': 'ROUND 1', 'detail': 'begins in 20   ·   Rounds 0 - 0', 'urgent': False})
        self.assertEqual(self.at(16)['detail'], 'begins in 4   ·   Rounds 0 - 0')
        self.assertTrue(self.at(0)['urgent'])
        self.assertEqual(self.at(4, live=True), {'title': 'FIGHT!'})
        self.assertIsNone(self.at(3, live=True))
        self.assertEqual(self.at(600, mine=1), {'title': 'ROUND 1 WON', 'detail': 'Rounds 1 - 0   ·   next round in 5'})
        self.assertEqual(self.at(4, mine=1)['detail'], 'Rounds 1 - 0   ·   next round in 1')
        self.assertEqual(self.at(1, round=2, mine=1)['title'], 'ROUND 2')

    def test_lost_and_drawn_rounds(self):
        self.at(0, live=True)
        self.assertEqual(self.at(1, theirs=1)['title'], 'ROUND 1 LOST')
        self.at(1, round=2, theirs=1)
        self.at(20, round=2, theirs=1, live=True)
        self.assertEqual(self.at(1, round=2, theirs=1)['title'], 'ROUND 2 DRAWN')

    def test_joining_mid_countdown_or_mid_round(self):
        self.assertEqual(self.at(0, round=2, mine=1)['detail'], 'begins shortly   ·   Rounds 1 - 0')
        fresh = ArenaRoundNoticeTest('test_joining_mid_countdown_or_mid_round')
        fresh.setUp()
        self.assertIsNone(fresh.at(0, live=True))

    def test_match_won_shows_until_the_end_and_after_the_goal_drops(self):
        self.at(0, round=2, mine=1, live=True)
        self.assertEqual(self.at(1, round=2, mine=2), {'title': 'YOUR TEAM WINS THE MATCH', 'detail': 'Rounds 2 - 0', 'over': True})
        # The host ends the match: the goal leaves the rounds range and the winner's score becomes its rounds won.
        self.assertEqual(self.end(), {'title': 'YOUR TEAM WINS THE MATCH', 'detail': 'Rounds 2 - 0', 'over': True})
        self.assertEqual(self.end(30)['title'], 'YOUR TEAM WINS THE MATCH')

    def test_match_lost_seen_only_after_the_goal_drops(self):
        # A 1 Hz client can miss the last rounds goal; the final scores still name the winner.
        self.at(0, round=2, theirs=1, live=True, ownLeft=0, enemyLeft=7)
        self.assertEqual(self.end(), {'title': 'YOUR TEAM LOSES THE MATCH', 'detail': 'Rounds 0 - 2', 'over': True})

    def test_respawn_announcements_once_each_for_the_own_team(self):
        self.at(0, live=True)
        self.at(3, live=True)
        self.assertIsNone(self.at(1, live=True, ownLeft=11))
        self.assertEqual(self.at(1, live=True, ownLeft=10), {'line': '10 team respawns remain'})
        self.assertEqual(self.at(1, live=True, ownLeft=9), {'line': '10 team respawns remain'})
        self.assertIsNone(self.at(3, live=True, ownLeft=8))
        self.assertEqual(self.at(1, live=True, ownLeft=5), {'line': '5 team respawns remain'})
        self.assertEqual(self.at(4, live=True, ownLeft=0, others=2),
                         {'line': 'Team respawns depleted   ·   No respawns remain'})
        self.assertEqual(self.at(4, live=True, ownLeft=0, others=0), {'line': 'You are the last man standing'})
        # The enemy's pool never announces to this player.
        self.assertIsNone(self.at(4, live=True, ownLeft=0, others=0, enemyLeft=0))

    def test_announcements_reset_each_round(self):
        self.at(0, live=True)
        self.at(3, live=True, ownLeft=10)
        self.at(600, mine=1, ownLeft=10)
        self.at(5, round=2, mine=1)
        self.at(20, round=2, mine=1, live=True)
        self.assertEqual(self.at(3, round=2, mine=1, live=True, ownLeft=10), {'line': '10 team respawns remain'})


if __name__ == '__main__':
    unittest.main()
