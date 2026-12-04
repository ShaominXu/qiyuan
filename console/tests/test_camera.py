import sys
import time
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from camera import Camera, JpegFrames


class CameraTests(unittest.TestCase):
    def test_frames_split_across_packets(self):
        parser = JpegFrames()
        self.assertEqual(parser.feed(b'noise\xff'), [])
        self.assertEqual(parser.feed(b'\xd8abc\xff'), [])
        self.assertEqual(parser.feed(b'\xd9\xff\xd8def\xff\xd9'), [b'\xff\xd8abc\xff\xd9', b'\xff\xd8def\xff\xd9'])

    def test_stale_frames_are_not_presented_as_live(self):
        camera = Camera()
        try:
            camera.frame = b'\xff\xd8image\xff\xd9'
            camera.frame_time = time.monotonic()-3
            self.assertIsNone(camera.latest()[0])
            camera.frame_time = time.monotonic()
            self.assertEqual(camera.latest()[0], camera.frame)
            camera.stop()
            self.assertIsNone(camera.latest()[0])
        finally:
            camera.close()

    def test_invalid_camera_rejected_without_starting_process(self):
        camera = Camera()
        try:
            with self.assertRaises(ValueError):
                camera.start('192.168.1.7', 'untrusted;command')
            self.assertIsNone(camera.process)
        finally:
            camera.close()

    def test_incomplete_frame_buffer_is_bounded(self):
        with self.assertRaises(ValueError):
            JpegFrames().feed(b'\xff\xd8'+b'x'*4_000_001)


if __name__ == '__main__':
    unittest.main()
