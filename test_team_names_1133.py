"""Players read Phoenix and Diamond Sword for the teams, never Blue and Red (#1133)."""
import hidden_windows  # noqa: F401
import ast
from pathlib import Path
import re
import unittest

from desktop_launcher import score_line, team_name

ROOT = Path(__file__).resolve().parent
# Colours of weapon parts, not teams.
COLOURS = {'phoenix_menu_panels.py': {'Red', 'Blue'}}
SOURCES = ('desktop_launcher.py', 'boundary_controls.py', 'community_game.py', 'startup_progress.py',
           'phoenix_menu_panels.py', 'ubuntu_starter.py', 'experimental/direct-hosting/src/direct_client.py')


class TeamNamesTest(unittest.TestCase):
    def test_guard_one_name_per_team(self):
        self.assertEqual([team_name(team) for team in ('blue', 'red')], ['Phoenix', 'Diamond Sword'])
        self.assertEqual(score_line({'blue': 5, 'red': 2}), 'Phoenix 5 – 2 Diamond Sword')

    def test_guard_no_text_calls_a_team_blue_or_red(self):
        for name in SOURCES:
            source = (ROOT / name).read_text(encoding='utf-8')
            with self.subTest(source=name):
                texts = {node.value for node in ast.walk(ast.parse(source))
                         if isinstance(node, ast.Constant) and isinstance(node.value, str)
                         and re.search(r'\b(Blue|Red)\b|\b(blue|red) team\b', node.value)}
                self.assertEqual(texts - COLOURS.get(name, set()), set())
                self.assertEqual(re.findall(r"(?:\bteam|\bside|\['team'\])\.(?:title|capitalize)\(\)", source), [])


if __name__ == '__main__':
    unittest.main()
