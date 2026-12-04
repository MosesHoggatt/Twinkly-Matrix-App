# Snake on this Lightwall tree

Wired into the same session owner as Pong and Life. Join still uses
`gamemode_selection` (`0` classic, `1` modern) and `GAME_LIMITS["snake"] = 16`.

## Wall death

Both modes **die on the wall** (head leaves the board). To switch to wraparound
later, change `SnakeMatch._out_of_board` and the classic bounds check in
`SnakeMatch._resolve` (`logic.py`). Keep path collision the same.

## Play region

`resolve_snake_play_region` in `constants.py` is the only place that picks the
rectangle. It calls `play_region.region_for_game("snake")`, the same helper
Tetris, Pong, Life, and Invaders use: the snake override when one is stored,
otherwise the shared rectangle. `run_snake` passes that tuple into `Snake` as
the match size and the blit origin. One LED is one cell, so Snake does not
letterbox a fixed board the way `_present_game` does for the other games.
If the helper fails, or the rect does not fit the wall, Snake uses the full wall.

The phone calls `ApiService.getPlayRegion(game: 'snake')` and uses `effective`
(the override or the shared rect). If that route is missing, the controller
keeps 90×50.

## How a round starts

1. Games → Snake → Classic or Modern → `SnakeControllerPage`.
2. `GameSession.join` posts `/api/game/join` with `game: "snake"` and
   `gamemode_selection`. The response includes `input_port` (5010).
3. The page opens one `RawDatagramSocket` and sends a JSON datagram on every
   joystick change. Classic sends `dir` (`U|D|L|R`). Modern sends `h` in radians
   (0 = right, positive clockwise). `seq` is monotonic. Latest seq wins.
4. Heartbeat and leave stay on `GameSession`. State is polled every 500 ms.
   The phone reads `color`, `alive`, `snake_status`, `length`, `score`,
   `respawn_in`, and `input_port`.
5. `_monitor_wall_games` starts `run_snake` when the first snake player joins
   and stops it when the last leaves. A join for a different game is rejected
   while Snake has players. The loop holds the overlay and does not shut the
   matrix down; the monitor does that, then resumes idle-off.
6. CLI: `python3 main.py --mode snake`.

`run_snake` ticks at 60 Hz and renders at 30 Hz. Classic still steps one cell
at a time (`CROSS_AXIS_SECONDS / long_axis`).

## Files

- `TwinklyWall/games/snake/` — rules, UDP mailbox, wall driver, tests
- `TwinklyWall/game_players.py` — limit and public state keys
- `TwinklyWall/main.py` — `run_snake` and the monitor table
- `TwinklyWall/api_server.py` — join `input_port`, state fields
- `led_matrix_controller/lib/pages/snake_controller_page.dart`
- `led_matrix_controller/lib/pages/games_page.dart` — Snake entry and mode dialog
- `led_matrix_controller/lib/services/game_session.dart` — keeps `input_port` from join
- `led_matrix_controller/lib/pages/play_region_page.dart` — Snake override row
