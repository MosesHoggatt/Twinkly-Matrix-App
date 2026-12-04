
# TODO
    # Piece not locking when it should if rapidly rotating and moving
    # Scoring
        # Combo recognition
        # Perfect clear recognition (for later games)

    ### Get an AI evaluation of my codebase, and use it to ensure perfect commercial accuracy ###
    # Docstrings for each function
    # Remove all magic numbers by abstracting them into a constants file.
    # Apply OOP principles
    # Properly us ENUMs, instead of passing in indices and converting them to ENUMs
    # Abstract out the ENUMs that are nested inside of other classes to their own file.
    # Better comments explaining thought processes
    # Better variable names

import os
import pygame
import numpy
import copy
from .tetromino import Tetromino, RandomBag, RandomStyle, TetrominoType
from game_players import set_player_score_data, get_active_players_for_game
from players import set_input_handler
from .enums import Gamemode
from .constants import ( # TODO : Refactor to group constants by category to make importing less ugly
    GAME_NAME, GRID_WIDTH, GRID_HEIGHT, GRID_PIXEL_SIZE, 
    BORDER_COLOR, BORDER_THICKNESS,
    RGBA_OFF_PIXEL_GRAY, RGB_WHITE, RGB_BLACK, RGBA_INVISIBLE_BLACK, FULL_OPACITY_ALPHA,
    TETROMINO_COLORS, TETROMINO_GHOST_ALPHA, KICK_OFFSETS, Rotation, KickPieceGroup,
    LINE_FADE_TIME_SECONDS, GAME_OVER_FILENAME, CLASSIC_FIRST_LEVEL_GOAL_FLOOR,
    CLASSIC_NEXT_LEVEL_BASE_GOAL, CLASSIC_NES_FPS, CLASSIC_START_LEVEL_INDEX, CLASSIC_LINES_CLEARED_SCORE_REWARD,
    CLASSIC_POINTS_PER_SOFT_DROP_STEP, CLASSIC_SOFT_DROP_SPEED_DIVISOR, CLASSIC_LEVEL_INDEX_SCORE_OFFSET,
    MODERN_MAX_MOVES_WHILE_DOWN, MODERN_BASE_DROP_SPEED, MODERN_SPEED_MULTIPLIER, MODERN_MAX_DOWN_TIME_SECONDS,
    MODERN_START_LEVEL_INDEX, MODERN_LINES_CLEARED_POINTS_REWARD, MODERN_NEXT_LEVEL_BASE_GOAL, MODERN_RESET_DOWN_GAP,
    MODERN_POINTS_TO_SCORE_MULTPLIER,
)

def phase_label(is_playing: bool) -> str:
    """Phase string published on GET /api/game/state."""
    return "playing" if is_playing else "gameover"


def load_game_over_surface():
    """Load game-over art. PNG when SDL_image is present, otherwise BMP.

    pygame built without SDL_image can only decode Windows BMP files.
    If that BMP is missing too, draw a small stand-in so init can finish.
    convert_alpha() needs a display mode, which tests and main.py already set.
    """
    assets_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assets')
    if pygame.image.get_extended():
        path = os.path.join(assets_dir, GAME_OVER_FILENAME)
        return pygame.image.load(path).convert_alpha()

    bmp_name = os.path.splitext(GAME_OVER_FILENAME)[0] + '.bmp'
    bmp_path = os.path.join(assets_dir, bmp_name)
    if os.path.isfile(bmp_path):
        return pygame.image.load(bmp_path).convert_alpha()

    surface = pygame.Surface((32, 16))
    surface.fill(RGB_BLACK)
    pygame.draw.rect(surface, RGB_WHITE, (4, 4, 24, 8))
    return surface.convert_alpha()


class Tetris:
    def __init__(self, canvas, HEADLESS, level, gamemode_selection, owner_id=None):
        ### Settings ###
        self.gamemode = Gamemode(gamemode_selection)
        self.headless = HEADLESS
        # Set when this well belongs to one phone. None keeps the original
        # shared-well binding used by the single-board unit tests.
        self.owner_id = owner_id
        self.board_index = 0
        self.board_count = 1
        self._bind_canvas(canvas)

        match self.gamemode:
            case Gamemode.CLASSIC:
                self.randomizer = RandomBag(RandomStyle.SIMPLE)
            case Gamemode.MODERN:
                self.randomizer = RandomBag(RandomStyle.BAG)

        self.dead_grid  = [[0 for element in range(GRID_WIDTH)] for row in range(GRID_HEIGHT)]
        self.game_over_image = load_game_over_surface()
        self.fading_lines = [] # Structure: [ (line_index 1, alpha 1.0, time_elapsed 0.0) ] # TODO : Objectify so that structure is built-in
        # Rows stay in the well until every fade in the group finishes, then drop once.
        self._line_clear_active = False
        self._rows_pending_removal = []
        self._lock_out_of_bounds_pending = False

        ### Leveling ###
        # Kept so restart() returns to the same start level. See _start_level_index.
        self._requested_start_level = level
        self.score = 0 # For the scoreboard
        self.points = 0 # Progresses towards goal
        self.total_lines_cleared = 0
        self.combo = 0
        self.drop_interval = 0.0
        self.drop_time_elapsed = 0.0
        self.next_level_goal = 0
        
        self._initialize_gamemode_specific_parameters()
       
        self._calc_drop_speed() # Also called each time we level up
        self.players = get_active_players_for_game(GAME_NAME)
        self.live_tetromino = None
        self.cannot_move_down = False
        self.is_playing = True
        # PAUSE toggles this. is_playing stays true so the well does not
        # switch to game-over art and restart() still refuses.
        self.paused = False

        self._spawn_tetromino()
        self._update_scoreboard()

    def _bind_canvas(self, canvas):
        """Point drawing at a new surface. The well, score, and piece stay."""
        self.screen = canvas
        canvas_cells_tall = self.screen.get_height() / GRID_PIXEL_SIZE
        self.screen_grid_height = int(numpy.round(canvas_cells_tall))
        # Rows are 0..GRID_HEIGHT-1. A ceiling of canvas height (25 when the
        # canvas is 50px) can never match a locked cell, so the top row is the ceiling.
        self.game_over_grid_ceiling = min(self.screen_grid_height, GRID_HEIGHT) - 1
        self.game_x_offset = (self.screen.get_width() / GRID_PIXEL_SIZE - GRID_WIDTH) - 1 # TODO : Determine why the -1 is needed
        self.game_y_offset = (self.screen.get_height() / GRID_PIXEL_SIZE - GRID_HEIGHT) - 1 # TODO : Determine why the -1 is needed

    def _initialize_gamemode_specific_parameters(self):
        # Hold is Modern-only. restart() runs this again, so the slot starts empty.
        self.held_piece = None
        self.hold_swap_used = False
        match self.gamemode:
            case Gamemode.CLASSIC:
                self.level_index = self._start_level_index()
                # This equation comes from the NES Tetris equation for determining the first level goal. It only happens at the start of the game
                self.next_level_goal = numpy.min(
                    (self.level_index * CLASSIC_NEXT_LEVEL_BASE_GOAL + CLASSIC_NEXT_LEVEL_BASE_GOAL,
                        numpy.max((CLASSIC_FIRST_LEVEL_GOAL_FLOOR, 
                                self.level_index * CLASSIC_NEXT_LEVEL_BASE_GOAL - CLASSIC_FIRST_LEVEL_GOAL_FLOOR))))
                self.lines_cleared = 0
                self.soft_drop_streak = 0 # Every cell that is soft-dropped adds a point as long as you don't release before the piece locks
                self.is_soft_dropping = False # Set by player input, equates to whether player is holding drop button
                # Press and release can share one queue drain, before the next tick.
                # The flag stays set until that tick has used it.
                self._soft_drop_release_pending = False
                self._soft_drop_tick_seen = False
                
            case Gamemode.MODERN:
                self.level_index = self._start_level_index()
                self.gravity = 0
                self.moves_while_down = 0
                self.down_time_elapsed = 0.0
                self.next_level_goal = MODERN_NEXT_LEVEL_BASE_GOAL * self.level_index

    def _draw_square(self, color, position, alpha = FULL_OPACITY_ALPHA):
        if len(color) == 3: # If color is in RGB form
            color = (*color, alpha) # Add opacity
        
        pygame.draw.rect(self.screen, color, (position[0], position[1], GRID_PIXEL_SIZE, GRID_PIXEL_SIZE))

    def _draw_border(self):
        x_left : int = int(self.game_x_offset * GRID_PIXEL_SIZE) - BORDER_THICKNESS
        x_right : int = int(self.game_x_offset * GRID_PIXEL_SIZE + (GRID_WIDTH * GRID_PIXEL_SIZE))
        pygame.draw.rect(self.screen, BORDER_COLOR, (x_left, 0, BORDER_THICKNESS, GRID_HEIGHT * GRID_PIXEL_SIZE,))
        pygame.draw.rect(self.screen, BORDER_COLOR, (x_right, 0, BORDER_THICKNESS, GRID_HEIGHT * GRID_PIXEL_SIZE,))

    def _draw_next_piece_preview(self):
        next_type = self.randomizer.next_piece
        if not isinstance(next_type, TetrominoType):
            print("ERROR: Invalid next tetromino")
            return

        tetromino = Tetromino(next_type)
        
        thickness = GRID_PIXEL_SIZE * tetromino.type.size
        x_left = int(self.game_x_offset * GRID_PIXEL_SIZE) - thickness - BORDER_THICKNESS
        pygame.draw.rect(self.screen, BORDER_COLOR, (x_left, 0, thickness, thickness)) 
        
        self._draw_tetromino(grid_position=(0 - tetromino.type.size, self.screen_grid_height - tetromino.type.size), tetromino=tetromino)

    def _draw_held_piece_preview(self):
        # Same left gutter as the next box, one cell below it. Chunk 10 owns the 3-piece queue.
        if not isinstance(self.held_piece, TetrominoType):
            return

        held = Tetromino(self.held_piece)
        next_type = self.randomizer.next_piece
        next_size = next_type.size if isinstance(next_type, TetrominoType) else held.type.size
        offset_cells = next_size + 1

        thickness = GRID_PIXEL_SIZE * held.type.size
        x_left = int(self.game_x_offset * GRID_PIXEL_SIZE) - thickness - BORDER_THICKNESS
        y_top = offset_cells * GRID_PIXEL_SIZE
        pygame.draw.rect(self.screen, BORDER_COLOR, (x_left, y_top, thickness, thickness))
        self._draw_tetromino(
            grid_position=(0 - held.type.size, self.screen_grid_height - held.type.size - offset_cells),
            tetromino=held,
        )

    def _draw_ghost_piece(self): # TODO : Write comment explaining this
        tetromino = copy.copy(self.live_tetromino)
        pos = self.live_tetromino.grid_position
        for y in range(pos[1], -tetromino.type.size, -1): 
            pos = (pos[0], y)
            if not self._check_move_validity(pos):
                pos = (pos[0], y + 1)
                break
        
        self._draw_tetromino(grid_position=pos, tetromino=tetromino, opacity=TETROMINO_GHOST_ALPHA)

    def _draw_tetromino(self, grid_position = None, tetromino = None, opacity = FULL_OPACITY_ALPHA):
        # Draw tetromino on top of dead_grid
        if grid_position is None:
            pos = self.live_tetromino.grid_position
        else:
            pos = grid_position
        if tetromino is None:
            tetromino = self.live_tetromino

        shape = tetromino.shape_instance
        for local_y, grid_y in enumerate(range(pos[1], pos[1] + tetromino.type.size)):
            y_position = GRID_HEIGHT - grid_y + self.game_y_offset
            y_position *= GRID_PIXEL_SIZE
            for local_x, grid_x in enumerate(range(pos[0], pos[0] + tetromino.type.size)):
                x_position = grid_x + self.game_x_offset 
                x_position *= GRID_PIXEL_SIZE
                is_cell_filled = shape[-local_y + tetromino.type.size -1][local_x] # Invert y because the origin is in the bottom left of the grid
                if is_cell_filled and tetromino.type is not None:
                    self._draw_square(tetromino.type.color, (x_position, y_position), opacity)

    def _draw_grid(self):
        if not self.headless:
            self.screen.fill(RGBA_OFF_PIXEL_GRAY) # Help the preview pixels to stand out from the black background
            pygame.display.flip()
        else:
            self.screen.fill(RGBA_INVISIBLE_BLACK)

        # Draw dead_grid
        for y_index, column in enumerate(self.dead_grid):
            y_position = GRID_HEIGHT - y_index + self.game_y_offset
            for x_index, value in enumerate(column): 
                x_position = x_index + self.game_x_offset 
                cell_index = self.dead_grid[y_index][x_index]
                pos = (x_position * GRID_PIXEL_SIZE, y_position * GRID_PIXEL_SIZE)
                color = RGB_WHITE
                color = TETROMINO_COLORS[cell_index] # TODO : OOB check Soft fail to default color

                self._draw_square(color, pos)

    def _drop_tetromino(self, is_soft_drop = False) -> bool:
        if not self.is_playing or self.live_tetromino is None or self._line_clear_active:
            return False
        if not self._move_tetromino(offset=(0, -1)):
            self.cannot_move_down = True
            return False

        match self.gamemode:
            case Gamemode.CLASSIC:
                # Count a held soft drop here. The points are awarded once, on lock.
                if is_soft_drop or self.is_soft_dropping:
                    self.soft_drop_streak += 1
            case Gamemode.MODERN:
                # Gravity is 0. Soft drop is 1 per cell. Hard drop scores on its own.
                if is_soft_drop:
                    self._award_score(CLASSIC_POINTS_PER_SOFT_DROP_STEP)

        self._refresh_grounded_lock()
        return True

    def _hard_drop_tetromino(self, was_player_called = False):
        if not self.is_playing:
            return
        for _ in range(GRID_HEIGHT):
            if not self.is_playing:
                return
            # is_soft_drop stays false so a hard drop does not also collect the 1-point steps.
            dropped = self._drop_tetromino(is_soft_drop=False)
            if dropped and was_player_called and self.gamemode == Gamemode.MODERN:
                self._award_score(2)
        if self.is_playing:
            self._lock_piece()

    def _spawn_tetromino(self, piece_type=None):
        # No argument pulls the preview. A hold swap passes the parked type and leaves the bag alone.
        if piece_type is None:
            piece_type = self.randomizer.pull_piece()
        size = piece_type.size

        spawn_position = ((GRID_WIDTH - size) // 2, GRID_HEIGHT - size) # TODO : Magic number?
        self.live_tetromino = Tetromino(piece_type, grid_position=spawn_position)
        if not self._check_move_validity(spawn_position):
            self._game_over()
   
    def _move_tetromino(self, offset) -> bool:
        new_position = (self.live_tetromino.grid_position[0] + offset[0], self.live_tetromino.grid_position[1] + offset[1])

        if not self._check_move_validity(test_position=new_position):
            return False
        self.live_tetromino.grid_position = new_position
        return True

    def _check_move_validity(self, test_position) -> bool:
        if test_position is None:
            test_position = self.live_tetromino.grid_position

        size = self.live_tetromino.type.size

        for local_y, grid_y in enumerate(range(test_position[1], test_position[1] + size)):
            for local_x, grid_x in enumerate(range(test_position[0], test_position[0] + size)):
                is_cell_filled = self.live_tetromino.shape_instance[-local_y + size - 1][local_x]
                if is_cell_filled: 
                    if grid_x < 0 or grid_y < 0 or grid_x >= GRID_WIDTH or grid_y >= GRID_HEIGHT: 
                        return False
                    if self.dead_grid[grid_y][grid_x] != 0:
                        return False
                    
        return True

    def _rotate_tetromino(self, clockwise = True) -> bool:
        if self.live_tetromino.type == TetrominoType.O_PIECE: # O (square) piece doesn't rotate
            return True

        loops = 1 if clockwise else 3 # Three rights make a left
        initial_shape = self.live_tetromino.shape_instance
        initial_rot = self.live_tetromino.rotation
        desired_rot = Rotation((initial_rot + loops) % 4)

        for _ in range(loops):
            self._rotate_shape_clockwise()

        rotated = False
        if self._check_move_validity(self.live_tetromino.grid_position):
            self.live_tetromino.rotation = desired_rot
            rotated = True
        else:
            piece_group = KickPieceGroup.I_PIECE if self.live_tetromino.type == TetrominoType.I_PIECE else KickPieceGroup.STANDARD
            for offset in KICK_OFFSETS[piece_group][clockwise][desired_rot]:
                if self._move_tetromino(offset):
                    self.live_tetromino.rotation = desired_rot
                    rotated = True
                    break
            if not rotated:
                self.live_tetromino.shape_instance = initial_shape
                self.live_tetromino.rotation = initial_rot

        self._refresh_grounded_lock()
        return rotated

    def _rotate_shape_clockwise(self):
        self.live_tetromino.shape_instance = [list(reversed(element)) for element in zip(*self.live_tetromino.shape_instance)]

    def _lock_piece(self):
        if not self.is_playing or self.live_tetromino is None:
            return

        pos = self.live_tetromino.grid_position
        size = self.live_tetromino.type.size
        locked_out_of_bounds = False

        for local_y, grid_y in enumerate(range(pos[1], pos[1] + size)):
            for local_x, grid_x in enumerate(range(pos[0], pos[0] + size)):
                is_cell_filled = self.live_tetromino.shape_instance[-local_y + size - 1][local_x] # Invert y because the origin is in the bottom left of the grid
                if not is_cell_filled:
                    continue
                if grid_y < 0 or grid_x < 0 or grid_x >= GRID_WIDTH or grid_y >= GRID_HEIGHT:
                    locked_out_of_bounds = True
                    continue
                self.dead_grid[grid_y][grid_x] = self.live_tetromino.type.value

        if self.gamemode == Gamemode.CLASSIC:
            self._award_score(self.soft_drop_streak)
            self.soft_drop_streak = 0

        self.cannot_move_down = False
        self.hold_swap_used = False
        # Flash completed rows before the stack drops and before the next piece exists.
        if self._begin_line_clear():
            self._lock_out_of_bounds_pending = locked_out_of_bounds
            self.live_tetromino = None
            return

        if locked_out_of_bounds or self._stack_reaches_ceiling():
            self._game_over()
            return

        self._spawn_tetromino()

    def _stack_reaches_ceiling(self) -> bool:
        ceiling = int(numpy.floor(self.game_over_grid_ceiling))
        if ceiling < 0:
            return False
        for y in range(ceiling, GRID_HEIGHT):
            if any(cell != 0 for cell in self.dead_grid[y]):
                return True
        return False

    def _refresh_grounded_lock(self):
        # y increases upward. One empty cell below clears the grounded flag so a
        # kick cannot lock in mid-air. The lock timer resets only after a real
        # unground with MODERN_RESET_DOWN_GAP cells of air below.
        if self.live_tetromino is None:
            return
        x, y = self.live_tetromino.grid_position
        if not self._check_move_validity((x, y - 1)):
            return
        two_below = (x, y - MODERN_RESET_DOWN_GAP)
        if self.cannot_move_down and self._check_move_validity(two_below):
            self._reset_down()
            return
        self.cannot_move_down = False

    def _reset_down(self):
        self.cannot_move_down = False
        if self.gamemode != Gamemode.MODERN:
            return
        self.down_time_elapsed = 0
        self.moves_while_down = 0

    def _moved(self, wants_to_lock = False):
        if self.gamemode != Gamemode.MODERN or not self.is_playing or not self.cannot_move_down:
            return
        if self.moves_while_down < MODERN_MAX_MOVES_WHILE_DOWN:
            self.moves_while_down += 1
            self.down_time_elapsed = 0
        else:
            self._lock_piece()

    def _calc_drop_speed(self):
        match self.gamemode:
            case Gamemode.MODERN: # This algorithm is used by Tetris Worlds to calculate how the drop interval decreases by level
                self.drop_interval = numpy.power((MODERN_BASE_DROP_SPEED - ((self.level_index - 1) * MODERN_SPEED_MULTIPLIER)), self.level_index - 1)
                
            case Gamemode.CLASSIC:
                frames_per_drop = 48 # TODO : Move magic number to constants
                match self.level_index: # Values match NES Marathon mode 
                    # TODO : Refactor with enum in constants file
                    case 0:
                        frames_per_drop = 48 
                    case 1:
                        frames_per_drop = 43 
                    case 2:
                        frames_per_drop = 38  
                    case 3: 
                        frames_per_drop = 33
                    case 4: 
                        frames_per_drop = 28
                    case 5: 
                        frames_per_drop = 23
                    case 6: 
                        frames_per_drop = 18
                    case 7: 
                        frames_per_drop = 13
                    case 8: 
                        frames_per_drop = 8
                    case 9: 
                        frames_per_drop = 6
                    case level if 10 <= level < 13: 
                        frames_per_drop = 5
                    case level if 13 <= level < 16: 
                        frames_per_drop = 4
                    case level if 16 <= level < 19: 
                        frames_per_drop = 3
                    case level if 19 <= level < 29: 
                        frames_per_drop = 2
                    case level if 29 <= level: 
                        frames_per_drop = 1

                self.drop_interval = frames_per_drop / CLASSIC_NES_FPS
                if self.is_soft_dropping:
                    self.drop_interval /= CLASSIC_SOFT_DROP_SPEED_DIVISOR

    def _full_row_indices(self):
        return [y for y, row in enumerate(self.dead_grid) if 0 not in row]

    def _begin_line_clear(self) -> bool:
        full_rows = self._full_row_indices()
        if not full_rows:
            return False
        self._rows_pending_removal = list(full_rows)
        self.fading_lines = [(y, int(FULL_OPACITY_ALPHA), 0.0) for y in full_rows]
        self._line_clear_active = True
        return True

    def _clear_lines(self):
        # One collapse for the whole group. Called only after every fade has finished.
        rows = list(self._rows_pending_removal)
        self._rows_pending_removal = []
        self.fading_lines = []
        self._line_clear_active = False
        if not rows:
            return

        remove = set(rows)
        kept = [row for y, row in enumerate(self.dead_grid) if y not in remove]
        for _ in range(GRID_HEIGHT - len(kept)):
            kept.append([0 for _column in range(GRID_WIDTH)])
        self.dead_grid = kept

        lines_cleared = len(rows)
        self.total_lines_cleared += lines_cleared
        self._score_lines(lines_cleared)

        if self._lock_out_of_bounds_pending or self._stack_reaches_ceiling():
            self._lock_out_of_bounds_pending = False
            self._game_over()
            return

        self._lock_out_of_bounds_pending = False
        self._spawn_tetromino()

    def _advance_line_fades(self, delta_time):
        # Rebuild the list. Popping inside the loop skips the next fade, and
        # returning on the first finished line leaves the rest frozen.
        still_fading = []
        for line_y, _alpha, time_elapsed in self.fading_lines:
            time_elapsed += delta_time
            if time_elapsed >= LINE_FADE_TIME_SECONDS:
                continue
            alpha = int(((LINE_FADE_TIME_SECONDS - time_elapsed) / LINE_FADE_TIME_SECONDS) * FULL_OPACITY_ALPHA)
            still_fading.append((line_y, alpha, time_elapsed))
        self.fading_lines = still_fading
        if self._line_clear_active and not self.fading_lines:
            self._clear_lines()

    def _draw_fading_lines(self):
        # Rows are still in place, so line_y is the row that is actually clearing.
        width = GRID_PIXEL_SIZE * GRID_WIDTH
        height = GRID_PIXEL_SIZE
        for line_y, alpha, _time_elapsed in self.fading_lines:
            transparent_layer = pygame.Surface((width, height), pygame.SRCALPHA)
            pygame.draw.rect(transparent_layer, (*RGB_WHITE, alpha), (0, 0, width, height))
            transparent_layer.set_alpha(alpha)
            start_x = self.game_x_offset * GRID_PIXEL_SIZE
            start_y = (GRID_HEIGHT - line_y + self.game_y_offset) * GRID_PIXEL_SIZE
            self.screen.blit(transparent_layer, (start_x, start_y, width, height))

    def _animate_line_clears(self, delta_time): # Runs every tick
        self._advance_line_fades(delta_time)
        self._draw_fading_lines()

    def _award_score(self, score_amount):
        if score_amount <= 0:
            return
        
        self.score += score_amount
        self._update_scoreboard()

    def _score_lines(self, lines_cleared):
        if lines_cleared <= 0:
            return
        
        match self.gamemode:
            case Gamemode.MODERN:
                points_award = MODERN_LINES_CLEARED_POINTS_REWARD[lines_cleared] 
                self.points += points_award
                score_award = (points_award * MODERN_POINTS_TO_SCORE_MULTPLIER) * self.level_index
                if score_award > 0:
                    self._award_score(score_award)
                if self.points >= self.next_level_goal:
                    self._level_up()

            case Gamemode.CLASSIC:
                score_award = CLASSIC_LINES_CLEARED_SCORE_REWARD[lines_cleared] * (self.level_index + CLASSIC_LEVEL_INDEX_SCORE_OFFSET)
                self._award_score(score_award)
                self.lines_cleared += lines_cleared
                if self.lines_cleared >= self.next_level_goal:
                    self._level_up()
                    self.lines_cleared = 0

    def _level_up(self):
        self.level_index += 1
        
        match self.gamemode:
            case Gamemode.MODERN:
                self.points -= self.next_level_goal
                self.next_level_goal = MODERN_NEXT_LEVEL_BASE_GOAL * self.level_index
            case Gamemode.CLASSIC:
                self.next_level_goal = CLASSIC_NEXT_LEVEL_BASE_GOAL

        self._update_scoreboard()
        self._calc_drop_speed()

    def _start_level_index(self):
        # Classic opens at 0 and Modern at 1. main.py's default argument is 1
        # and the tests pass 0, so those two values must not move the other mode.
        # Any other non-negative level is a real start level for this mode.
        default = CLASSIC_START_LEVEL_INDEX if self.gamemode == Gamemode.CLASSIC else MODERN_START_LEVEL_INDEX
        requested = self._requested_start_level
        if isinstance(requested, bool) or not isinstance(requested, int) or requested < 0:
            return default
        if self.gamemode == Gamemode.CLASSIC and requested == MODERN_START_LEVEL_INDEX:
            return default
        if self.gamemode == Gamemode.MODERN and requested == CLASSIC_START_LEVEL_INDEX:
            return default
        return requested

    def _apply_elapsed_gravity(self):
        # The wall still draws once per tick. A tick faster than the drop
        # interval (NES 1-frame drops, high Modern levels) falls one cell per
        # full interval that elapsed, then keeps the leftover time.
        interval = float(self.drop_interval)
        if interval <= 0.0:
            return
        elapsed = float(self.drop_time_elapsed)
        steps = int(elapsed // interval)
        if steps <= 0:
            return
        remainder = elapsed - (steps * interval)
        if remainder < 0.0 or remainder >= interval:
            remainder = 0.0
        self.drop_time_elapsed = remainder

        soft_drop = self.gamemode == Gamemode.CLASSIC and self.is_soft_dropping
        limit = steps if steps <= GRID_HEIGHT + 1 else GRID_HEIGHT + 1
        for _step in range(limit):
            if not self.is_playing or self._line_clear_active or self.live_tetromino is None:
                return
            if not self._drop_tetromino(is_soft_drop=soft_drop):
                return

    def _game_over(self):
        self.is_playing = False
        self.paused = False
        self._update_scoreboard()

    @property
    def phase(self) -> str:
        # Paused is still a live well. phase_label stays playing/gameover.
        if self.is_playing and self.paused:
            return "paused"
        return phase_label(self.is_playing)

    def toggle_pause(self):
        """PAUSE toggles. A second PAUSE resumes.

        The live piece, leftover drop timer, lock timer, and line fades stay
        where they are. Ignored after game over. is_playing stays true while
        paused, so restart() still returns False.
        """
        if not self.is_playing:
            return
        self.paused = not self.paused
        self._update_scoreboard()

    def snapshot_state(self) -> dict:
        return {
            "phase": self.phase,
            "score": self.score,
            "level": self.level_index,
            "lines": self.total_lines_cleared,
            "gamemode": self.gamemode.value,
        }

    def restart(self) -> bool:
        # Same Classic/Modern mode, new well. Refuses while a piece is still in play.
        if self.is_playing:
            return False

        match self.gamemode:
            case Gamemode.CLASSIC:
                self.randomizer = RandomBag(RandomStyle.SIMPLE)
            case Gamemode.MODERN:
                self.randomizer = RandomBag(RandomStyle.BAG)

        self.dead_grid = [[0 for element in range(GRID_WIDTH)] for row in range(GRID_HEIGHT)]
        self.fading_lines = []
        self._line_clear_active = False
        self._rows_pending_removal = []
        self._lock_out_of_bounds_pending = False
        self.score = 0
        self.points = 0
        self.total_lines_cleared = 0
        self.combo = 0
        self.drop_time_elapsed = 0.0
        self.live_tetromino = None
        self.cannot_move_down = False
        self._initialize_gamemode_specific_parameters()
        self._calc_drop_speed()
        self.is_playing = True
        self.paused = False
        self._spawn_tetromino()
        self._update_scoreboard()
        return self.is_playing

    def _draw_game_over_frame(self):
        self.screen.fill(RGB_BLACK)
        image_height = self.screen.get_height()
        image_width = GRID_WIDTH * GRID_PIXEL_SIZE
        scaled_image = pygame.transform.scale(self.game_over_image, (image_width, image_height))
        scaled_rect = scaled_image.get_rect()
        scaled_rect.center = (self.screen.get_width() / 2, self.screen.get_height() / 2) # Is the 2 a magic number here? # TODO : Refactor to a function
        self.screen.blit(scaled_image, scaled_rect)
        pygame.display.update()

    def tick(self, delta_time, fps): # Called in main
        if not self.is_playing:
            self._draw_game_over_frame()
            return

        # Paused draws this same frame and republishes the scoreboard, but
        # does not spend the drop timer, lock timer, or line-fade clock.
        if not self.paused:
            if not self._line_clear_active:
                match self.gamemode:
                    case Gamemode.MODERN:
                        if self.cannot_move_down:
                            self.down_time_elapsed += delta_time

                        if self.is_playing and self.down_time_elapsed >= MODERN_MAX_DOWN_TIME_SECONDS:
                            self._hard_drop_tetromino()
                            self.down_time_elapsed = 0
                            self.cannot_move_down = False
                    case Gamemode.CLASSIC:
                        if self.cannot_move_down:
                            self._lock_piece()

                if self.is_playing and not self._line_clear_active:
                    self.drop_time_elapsed += delta_time
                    # Gravity. Classic still counts a step when the soft-drop button is held.
                    self._apply_elapsed_gravity()

            self._finish_soft_drop_tick()

        if self._line_clear_active:
            # Advance before drawing so a finished flash collapses first and the
            # new piece is painted only on the well that remains.
            if not self.paused:
                self._advance_line_fades(delta_time)
            if not self.is_playing:
                self._draw_game_over_frame()
                return
            self._draw_grid()
            if self._line_clear_active:
                self._draw_fading_lines()
            elif self.live_tetromino is not None:
                self._draw_ghost_piece()
            self._draw_border()
            if self.live_tetromino is not None and not self._line_clear_active:
                self._draw_tetromino()
            self._draw_next_piece_preview()
            self._draw_held_piece_preview()
            if self.paused:
                self._update_scoreboard()
            return

        self._draw_grid()
        self._draw_ghost_piece()
        if self.paused:
            self._draw_fading_lines()
        else:
            self._animate_line_clears(delta_time)
        self._draw_border()
        self._draw_tetromino()
        self._draw_next_piece_preview()
        self._draw_held_piece_preview()

        if self.paused:
            self._update_scoreboard()

        if self.gamemode == Gamemode.CLASSIC:
            return

    def begin_play(self): # Called in main
        self._bind_input(self)   

    def _roster(self):
        """Phones this well should publish to and listen to.

        A side-by-side session sets owner_id so a second phone cannot drive
        or overwrite this board. Without an owner, every joined phone shares
        the well (the original single-board tests).
        """
        players = get_active_players_for_game(GAME_NAME)
        if self.owner_id:
            return [player for player in players if getattr(player, "player_id", None) == self.owner_id]
        return players

    def _update_scoreboard(self):
        # Re-read the roster so a phone that joined after the well opened still
        # sees phase. Restart stays on this well; it does not leave or join.
        self.players = self._roster()
        state = self.snapshot_state()
        for player in self.players:
            set_player_score_data(player.player_id, state["score"], state["level"], state["lines"])
            game_state = getattr(player, "game_state", None)
            if isinstance(game_state, dict):
                game_state["phase"] = state["phase"]
                game_state["gamemode"] = state["gamemode"]
                if self.owner_id:
                    game_state["board_index"] = self.board_index
                    game_state["board_count"] = self.board_count

    ## Inputs ##

    def _bind_input(self, tetris):
        players = self._roster()
        for player in players:
            def make_input_handler(board=tetris):
                def handle_tetris_input(player_obj, payload):
                    cmd = payload.get("cmd")  # TODO : Remove magic string, replace with constant
                    match cmd:
                        case "MOVE_LEFT":  # TODO : Remove magic string, replace with constant
                            board.move_piece_left()
                        case "MOVE_RIGHT":
                            board.move_piece_right()
                        case "ROTATE_RIGHT":
                            board.rotate_clockwise()
                        case "ROTATE_LEFT":
                            board.rotate_counterclockwise()
                        case "MOVE_DOWN":
                            board.drop_piece(True)
                        case "MOVE_DOWN_RELEASE":
                            board.drop_piece(False)
                        case "HARD_DROP":
                            board.hard_drop_piece()
                        case "STORE_PIECE":
                            board.store_piece()
                        case "PAUSE":
                            # Toggle. Ignored after game over. A second PAUSE
                            # resumes from the same piece and leftover drop timer.
                            board.toggle_pause()
                        case "RESTART":
                            board.restart()
                return handle_tetris_input
            set_input_handler(player.player_id, make_input_handler())
       
    def move_piece_left(self):
        if not self.is_playing or self.paused or self.live_tetromino is None:
            return
        self._move_tetromino(offset=(-1,0))
        self._refresh_grounded_lock()
        self._moved()

    def move_piece_right(self):
        if not self.is_playing or self.paused or self.live_tetromino is None:
            return
        self._move_tetromino(offset=(1,0))
        self._refresh_grounded_lock()
        self._moved()

    def rotate_clockwise(self):
        if not self.is_playing or self.paused or self.live_tetromino is None:
            return
        self._rotate_tetromino()
        self._moved()

    def rotate_counterclockwise(self):
        if not self.is_playing or self.paused or self.live_tetromino is None:
            return
        self._rotate_tetromino(clockwise=False)
        self._moved()

    def drop_piece(self, is_pressed):
        if not self.is_playing or self.paused:
            return
        match self.gamemode:
            case Gamemode.MODERN:
                if not is_pressed or self.live_tetromino is None:
                    return
                
                self._drop_tetromino(is_soft_drop=True)
                self._moved(wants_to_lock=True)
            case Gamemode.CLASSIC:
                if is_pressed:
                    self.is_soft_dropping = True
                    self._soft_drop_release_pending = False
                    self._calc_drop_speed()
                else:
                    self._release_soft_drop()

    def _release_soft_drop(self):
        # MOVE_DOWN_RELEASE in the same drain as MOVE_DOWN must not clear the
        # flag before the following tick has fallen at soft-drop speed.
        if self.is_soft_dropping and not self._soft_drop_tick_seen:
            self._soft_drop_release_pending = True
            return
        self._end_soft_drop()

    def _end_soft_drop(self):
        self.is_soft_dropping = False
        self._soft_drop_release_pending = False
        self._soft_drop_tick_seen = False
        self.soft_drop_streak = 0
        self._calc_drop_speed()

    def _finish_soft_drop_tick(self):
        if self.gamemode != Gamemode.CLASSIC:
            return
        if self.is_soft_dropping:
            self._soft_drop_tick_seen = True
        if self._soft_drop_release_pending:
            self._end_soft_drop()

    def hard_drop_piece(self):
        if not self.is_playing or self.paused or self.gamemode == Gamemode.CLASSIC or self.live_tetromino is None:
            return

        self._hard_drop_tetromino(was_player_called=True)
        self._moved(wants_to_lock=True)

    def store_piece(self):
        # Empty hold parks the live piece and spawns the preview (one bag pull).
        # The next press swaps that parked piece back in and does not pull.
        # A second swap waits until this piece locks. Classic ignores STORE_PIECE.
        if self.gamemode != Gamemode.MODERN or not self.is_playing or self.paused or self.live_tetromino is None:
            return
        if self.hold_swap_used:
            return

        parked_type = self.live_tetromino.type
        incoming = self.held_piece
        self.held_piece = parked_type
        if incoming is None:
            self._spawn_tetromino()
        else:
            self._spawn_tetromino(incoming)
            self.hold_swap_used = True

        if not self.is_playing:
            return
        self._reset_down()