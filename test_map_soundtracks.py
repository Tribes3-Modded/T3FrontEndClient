from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
import unittest
from unittest.mock import patch

import map_soundtracks as music


class SoundtrackDownloadTest(unittest.TestCase):
    def setUp(self):
        self.data = (b'track part one', b'track part two')
        self.content = b''.join(self.data)
        self.pin = sha256(self.content).hexdigest()
        self.chunks = tuple((sha256(chunk).hexdigest(), len(chunk)) for chunk in self.data)
        self.blobs = {f'starter-file-{pin}.bin': chunk for (pin, _), chunk in zip(self.chunks, self.data)}

    def test_download_verifies_both_chunks_and_complete_track(self):
        fetch = lambda name, limit: self.blobs[name]
        self.assertEqual(music.fetch_track(fetch, self.chunks, self.pin), self.content)
        with self.assertRaisesRegex(ValueError, 'track verification'):
            music.fetch_track(fetch, self.chunks[::-1], self.pin)
        with self.assertRaisesRegex(ValueError, 'chunk verification'):
            music.fetch_track(lambda name, limit: b'!' * limit, self.chunks, self.pin)

    def test_tracks_are_exposed_after_verification_and_cached(self):
        with TemporaryDirectory() as temp:
            workspace = Path(temp).resolve()
            track = 'rollercoaster.mp3'
            routes = {'Rollercoaster2026': (track,)}
            stop = Event()
            with patch.dict(music.REMOTE_TRACKS, {track: (self.pin, self.chunks)}), \
                    patch('starter_update.fetcher', return_value=lambda name, limit: self.blobs[name]) as fetcher:
                for i in range(2):
                    run = workspace / str(i)
                    run.mkdir()
                    output = run / track
                    worker = Thread(target=music.download_tracks,
                                    args=(workspace, run, workspace, routes, {track: output},
                                          'Rollercoaster2026', stop))
                    worker.start()
                    deadline = time.monotonic() + 3
                    try:
                        while not output.is_file() and time.monotonic() < deadline:
                            time.sleep(0.01)
                        self.assertEqual(output.read_bytes(), self.content)
                    finally:
                        stop.set()
                        worker.join(timeout=3)
                    self.assertFalse(worker.is_alive())
                    stop.clear()
                fetcher.assert_called_once()


if __name__ == '__main__':
    unittest.main()
