"""Window geometry helpers keep captures and synthetic mouse input inside the game client area."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lumine2_client.env import game_env, windows_input


class CaptureCropTests(unittest.TestCase):
    def test_window_capture_drops_title_bar(self):
        # 1280x720 client under a 31px title bar, captured as a 1280x751 window image.
        window = (0, 0, 1280, 751)
        client = (0, 31, 1280, 751)
        self.assertEqual(game_env.client_capture_crop((751, 1280, 3), window, client),
                         (0, 31, 1280, 751))

    def test_window_capture_drops_side_and_bottom_borders(self):
        window = (0, 0, 1296, 759)
        client = (8, 39, 1288, 759)
        self.assertEqual(game_env.client_capture_crop((759, 1296, 3), window, client),
                         (8, 39, 1288, 759))

    def test_client_only_capture_is_left_unchanged(self):
        window = (0, 0, 1280, 751)
        client = (0, 31, 1280, 751)
        self.assertEqual(game_env.client_capture_crop((720, 1280, 3), window, client),
                         (0, 0, 1280, 720))

    def test_crop_scales_with_capture_resolution(self):
        window = (0, 0, 1280, 751)
        client = (0, 31, 1280, 751)
        self.assertEqual(game_env.client_capture_crop((1502, 2560, 3), window, client),
                         (0, 62, 2560, 1502))

    def test_physical_pixel_geometry_under_dpi_scaling(self):
        # 150% display: 1920x1080 client under a 47px title bar in a 1924x1127 window.
        window = (104, 31, 2028, 1158)
        client = (106, 78, 2026, 1158)
        self.assertEqual(game_env.client_capture_crop((1127, 1924, 3), window, client),
                         (2, 47, 1922, 1127))

    def test_invalid_geometry_keeps_the_whole_frame(self):
        self.assertEqual(game_env.client_capture_crop((720, 1280, 3), (0, 0, 0, 0), (0, 0, 1280, 720)),
                         (0, 0, 1280, 720))


class CursorClampTests(unittest.TestCase):
    rect = (100, 50, 1380, 770)

    def test_point_inside_is_unchanged(self):
        self.assertEqual(windows_input.clamp_point_to_rect(500, 400, self.rect), (500, 400))

    def test_points_outside_are_clamped_inside_with_margin(self):
        self.assertEqual(windows_input.clamp_point_to_rect(-200, 400, self.rect), (101, 400))
        self.assertEqual(windows_input.clamp_point_to_rect(5000, 400, self.rect), (1378, 400))
        self.assertEqual(windows_input.clamp_point_to_rect(500, -20, self.rect), (500, 51))
        self.assertEqual(windows_input.clamp_point_to_rect(500, 5000, self.rect), (500, 768))


if __name__ == "__main__":
    unittest.main()
