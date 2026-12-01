"""Fit the initial outer window within the work area, including native decorations."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desktop import _fit_window


class WindowGeometryTests(unittest.TestCase):
    def test_scaled_screen_small_screen_and_secondary_monitor(self):
        samples = (
            ((0, 0, 1536, 824), 16, 59),        # Reported 1920x1080 monitor at 125%, Tk unaware.
            ((0, 0, 1920, 1030), 18, 72),       # Per-monitor aware.
            ((0, 0, 910, 480), 16, 59),         # Shorter than the usual 550-pixel minimum.
            ((-1600, -180, 0, 650), 16, 59),    # Left monitor, vertically staggered.
            ((45, 70, 755, 590), 16, 59),        # Work area inset at top and left.
        )
        for area, frame_width, frame_height in samples:
            with self.subTest(area=area):
                w, h, x, y = _fit_window(area, frame_width, frame_height)
                l, t, r, b = area
                right_gap = r - (x + w + frame_width)
                bottom_gap = b - (y + h + frame_height)
                self.assertGreaterEqual(min(x-l, y-t, right_gap, bottom_gap), 12)
                self.assertLessEqual(abs(right_gap - (x-l)), 1)
                self.assertLessEqual(abs(bottom_gap - (y-t)), 1)
                self.assertTrue(0 < w <= 1200 and 0 < h <= 820)


if __name__ == "__main__":
    unittest.main()
