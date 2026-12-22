from pathlib import Path
import subprocess
import sys
import unittest

TOOLS = Path(__file__).resolve().parent / 'tools' / 'bot_training'


class TrainingDefaultTest(unittest.TestCase):
    def test_new_practice_defaults_to_native_katabatic(self):
        from community_maps import BY_ID
        self.assertTrue(BY_ID['Katabatic'].native)
        subprocess.run([sys.executable, '-B', '-c',
                        "from practice import MAP; assert MAP == 'Katabatic'"],
                       cwd=TOOLS, check=True)

        self.assertIn('env.map_id=={json.dumps(MAP)}', (TOOLS / 'train.py').read_text(encoding='utf8'))
