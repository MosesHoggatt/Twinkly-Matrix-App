"""Game-over image loading. Dummy video only; no mmap, Flask, or network."""

import os
import sys
import types
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

game_players = types.ModuleType("game_players")
game_players.set_player_score_data = lambda *args, **kwargs: None
game_players.get_active_players_for_game = lambda *args, **kwargs: []
players = types.ModuleType("players")
players.set_input_handler = lambda *args, **kwargs: None
sys.modules.setdefault("game_players", game_players)
sys.modules.setdefault("players", players)

import pygame

from games.tetris.constants import RGB_BLACK, RGB_WHITE
from games.tetris.enums import Gamemode
from games.tetris.tetris import Tetris

ASSETS_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "games", "tetris", "assets")
)
PNG_PATH = os.path.join(ASSETS_DIR, "game_over_screen.png")
BMP_PATH = os.path.join(ASSETS_DIR, "game_over_screen.bmp")
FALLBACK_SIZE = (32, 16)


def _spy_image_load(loaded):
    real_load = pygame.image.load

    def spy(path, *args, **kwargs):
        loaded.append(os.path.basename(str(path)))
        return real_load(path, *args, **kwargs)

    return spy


class TetrisAssetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        pygame.display.set_mode((1, 1))

    @classmethod
    def tearDownClass(cls):
        pygame.quit()

    def make_game(self):
        canvas = pygame.Surface((80, 50), pygame.SRCALPHA)
        return Tetris(canvas, True, 0, Gamemode.CLASSIC)

    def test_png_kept_and_bmp_is_plain_windows_bmp(self):
        with open(PNG_PATH, "rb") as handle:
            png_header = handle.read(8)
        with open(BMP_PATH, "rb") as handle:
            bmp_header = handle.read(34)

        self.assertEqual(png_header, b"\x89PNG\r\n\x1a\n")
        self.assertEqual(bmp_header[:2], b"BM")
        dib_size = int.from_bytes(bmp_header[14:18], "little")
        bpp = int.from_bytes(bmp_header[28:30], "little")
        compression = int.from_bytes(bmp_header[30:34], "little")
        self.assertEqual(dib_size, 40)
        self.assertEqual(bpp, 24)
        self.assertEqual(compression, 0)

    def test_tetris_loads_png_when_sdl_image_present(self):
        if not pygame.image.get_extended():
            self.skipTest("this pygame was built without SDL_image")

        loaded = []
        with mock.patch("pygame.image.load", side_effect=_spy_image_load(loaded)):
            game = self.make_game()

        self.assertEqual(loaded, ["game_over_screen.png"])
        png = pygame.image.load(PNG_PATH).convert_alpha()
        pixel = (png.get_width() // 2, png.get_height() // 3)
        self.assertEqual(game.game_over_image.get_size(), png.get_size())
        self.assertEqual(tuple(game.game_over_image.get_at(pixel)), tuple(png.get_at(pixel)))

    def test_tetris_loads_bmp_without_sdl_image(self):
        loaded = []
        with mock.patch("pygame.image.get_extended", return_value=False), \
                mock.patch("pygame.image.load", side_effect=_spy_image_load(loaded)):
            game = self.make_game()

        self.assertEqual(loaded, ["game_over_screen.bmp"])
        bmp = pygame.image.load(BMP_PATH).convert_alpha()
        pixel = (bmp.get_width() // 2, bmp.get_height() // 3)
        self.assertEqual(game.game_over_image.get_size(), bmp.get_size())
        self.assertEqual(tuple(game.game_over_image.get_at(pixel)), tuple(bmp.get_at(pixel)))

    def test_tetris_draws_fallback_when_bmp_missing(self):
        loaded = []
        real_isfile = os.path.isfile

        def hide_bmp(path):
            if os.path.basename(str(path)) == "game_over_screen.bmp":
                return False
            return real_isfile(path)

        with mock.patch("pygame.image.get_extended", return_value=False), \
                mock.patch("os.path.isfile", side_effect=hide_bmp), \
                mock.patch("pygame.image.load", side_effect=_spy_image_load(loaded)):
            game = self.make_game()

        image = game.game_over_image
        self.assertEqual(loaded, [])
        self.assertEqual(image.get_size(), FALLBACK_SIZE)
        self.assertEqual(tuple(image.get_at((0, 0)))[:3], RGB_BLACK)
        self.assertEqual(tuple(image.get_at((4, 4)))[:3], RGB_WHITE)
        self.assertEqual(tuple(image.get_at((27, 11)))[:3], RGB_WHITE)
        self.assertEqual(tuple(image.get_at((31, 15)))[:3], RGB_BLACK)


if __name__ == "__main__":
    unittest.main()
