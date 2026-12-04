import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:uuid/uuid.dart';
import '../providers/app_state.dart';
import '../providers/game_state.dart';
import '../widgets/game_control_button.dart';
import '../widgets/score_counter.dart';

class TetrisControllerPage extends ConsumerStatefulWidget {
  final int gamemode;

  const TetrisControllerPage({
    super.key,
    this.gamemode = 0,
  });

  @override
  ConsumerState<TetrisControllerPage> createState() => _TetrisControllerPageState();
}

class _TetrisControllerPageState extends ConsumerState<TetrisControllerPage>
    with WidgetsBindingObserver {
  static const Duration _httpTimeout = Duration(seconds: 5);

  String? _playerId;
  Timer? _heartbeatTimer;
  Timer? _scoreUpdateTimer;
  String? _errorMessage;
  int? _boardIndex;
  int? _boardCount;
  bool _sessionLive = false;
  bool _connecting = true;
  bool _sessionAttemptInFlight = false;
  bool _pageClosing = false;
  bool _handlingPop = false;
  bool _exitDespiteLeaveError = false;
  bool _restartInFlight = false;
  String? _restartError;
  int _sessionGeneration = 0;

  /// Holds the Pause/Resume label across one in-flight score poll.
  /// A poll that left before PAUSE landed must not flip the button back.
  /// The server phase wins once this expires, and foregrounding does not resume.
  DateTime? _phaseHoldUntil;
  String? _heldPhase;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _initializePlayer();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (!mounted) return;
    if (state == AppLifecycleState.inactive || state == AppLifecycleState.paused) {
      _pauseIfPlaying();
    }
  }

  void _reportError(String message, {bool replace = true}) {
    if (!mounted) return;
    if (!replace && _errorMessage != null) return;
    if (_errorMessage == message) return;
    setState(() => _errorMessage = message);
  }

  String _errorText(http.Response response, String fallback) {
    try {
      final decoded = jsonDecode(response.body);
      if (decoded is Map && decoded['error'] != null) {
        final err = decoded['error'].toString().trim();
        if (err.isNotEmpty) return err;
      }
    } catch (_) {}
    return '$fallback (HTTP ${response.statusCode})';
  }

  bool _stillCurrent(int generation) {
    return mounted && !_pageClosing && generation == _sessionGeneration;
  }

  void _stopSessionLoops() {
    _heartbeatTimer?.cancel();
    _heartbeatTimer = null;
    _scoreUpdateTimer?.cancel();
    _scoreUpdateTimer = null;
  }

  Future<void> _fetchGameScore(int generation) async {
    if (!_stillCurrent(generation) || _playerId == null) return;
    try {
      final fppIp = ref.read(fppIpProvider);
      final response = await http.get(
        Uri.parse('http://$fppIp:5000/api/game/state?game=tetris&player_id=$_playerId'),
      ).timeout(_httpTimeout);
      if (!_stillCurrent(generation)) return;

      if (response.statusCode != 200) {
        debugPrint('Score fetch failed: ${response.statusCode} ${response.body}');
        _reportError(_errorText(response, 'Could not read the score'), replace: false);
        return;
      }

      final data = jsonDecode(response.body);
      final score = data['score'] ?? 0;
      final level = data['level'] ?? 1;
      final lines = data['lines'] ?? 0;
      final reported = data['phase']?.toString();
      final phase = _phaseFromPoll(reported);
      final boardIndex = data['board_index'];
      final boardCount = data['board_count'];
      if (mounted && (boardIndex is num || boardCount is num)) {
        setState(() {
          if (boardIndex is num) _boardIndex = boardIndex.toInt();
          if (boardCount is num) _boardCount = boardCount.toInt();
        });
      }

      ref.read(gameScoreProvider.notifier).updateGameState(
        score: score,
        level: level,
        lines: lines,
        phase: phase,
      );
      if (phase != 'gameover' && _restartError != null && mounted) {
        setState(() => _restartError = null);
      }
    } catch (e) {
      debugPrint('Score fetch error: $e');
      if (!_stillCurrent(generation)) return;
      _reportError('Could not read the score: $e', replace: false);
    }
  }

  Future<void> _initializePlayer() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      var playerId = prefs.getString('player_id');
      if (playerId == null || playerId.isEmpty) {
        playerId = const Uuid().v4();
        await prefs.setString('player_id', playerId);
      }
      _playerId = playerId;
    } catch (e) {
      debugPrint('Player init error: $e');
      if (!mounted) return;
      setState(() {
        _connecting = false;
        _sessionLive = false;
        _errorMessage = 'Could not start a player session: $e';
      });
      return;
    }

    if (!mounted) return;
    await _establishSession();
  }

  /// Join, then keep the session alive. Retry calls this again.
  Future<void> _establishSession() async {
    if (_sessionAttemptInFlight || _pageClosing) return;
    _sessionAttemptInFlight = true;
    final generation = ++_sessionGeneration;
    _stopSessionLoops();
    if (mounted) {
      ref.read(gameScoreProvider.notifier).reset();
      _phaseHoldUntil = null;
      _heldPhase = null;
      setState(() {
        _connecting = true;
        _sessionLive = false;
        _errorMessage = null;
        _exitDespiteLeaveError = false;
      });
    }

    try {
      final joined = await _joinGame(generation);
      if (!_stillCurrent(generation)) {
        // Join can land after the user already backed out. Drop that session
        // so the wall does not keep a board with nobody controlling it.
        if (joined) {
          await _leaveGame();
        }
        return;
      }
      if (!joined) {
        setState(() {
          _connecting = false;
          _sessionLive = false;
        });
        return;
      }

      setState(() {
        _connecting = false;
        _sessionLive = true;
        _errorMessage = null;
      });
      _startSessionLoops(generation);
    } finally {
      _sessionAttemptInFlight = false;
    }
  }

  Future<void> _retrySession() => _establishSession();

  Future<bool> _joinGame(int generation) async {
    try {
      final fppIp = ref.read(fppIpProvider);
      final response = await http.post(
        Uri.parse('http://$fppIp:5000/api/game/join'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({
          'player_id': _playerId,
          'phone_id': 'Phone',
          'game': 'tetris',
          'gamemode_selection': widget.gamemode,
        }),
      ).timeout(_httpTimeout);

      if (!_stillCurrent(generation)) {
        return response.statusCode == 200;
      }
      if (response.statusCode == 200) {
        debugPrint('Joined Tetris game: ${response.body}');
        return true;
      }

      debugPrint('Failed to join game: ${response.statusCode} ${response.body}');
      _reportError(_errorText(response, 'Could not join Tetris'));
      return false;
    } catch (e) {
      debugPrint('Join game error: $e');
      if (_stillCurrent(generation)) {
        _reportError('Could not join Tetris: $e');
      }
      return false;
    }
  }

  void _startSessionLoops(int generation) {
    _stopSessionLoops();
    // One heartbeat immediately after a successful join, then every 3s.
    // Server idle timeout is 15s, so this interval cannot race the idle sweep.
    _sendHeartbeat(generation);
    _heartbeatTimer = Timer.periodic(const Duration(seconds: 3), (_) {
      _sendHeartbeat(generation);
    });
    _scoreUpdateTimer = Timer.periodic(const Duration(milliseconds: 500), (_) {
      _fetchGameScore(generation);
    });
  }

  Future<void> _sendHeartbeat(int generation) async {
    if (!_stillCurrent(generation) || _playerId == null) return;
    try {
      final fppIp = ref.read(fppIpProvider);
      final response = await http.post(
        Uri.parse('http://$fppIp:5000/api/game/heartbeat'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'player_id': _playerId}),
      ).timeout(_httpTimeout);
      if (!_stillCurrent(generation)) return;
      if (response.statusCode != 200) {
        debugPrint('Heartbeat failed: ${response.statusCode} ${response.body}');
        _reportError(_errorText(response, 'Lost contact with the wall'));
      }
    } catch (e) {
      debugPrint('Heartbeat error: $e');
      if (!_stillCurrent(generation)) return;
      _reportError('Lost contact with the wall: $e');
    }
  }

  Future<bool> _leaveGame() async {
    try {
      final fppIp = ref.read(fppIpProvider);
      debugPrint('🚀 Leaving Tetris game, sending leave request to $fppIp...');
      final response = await http.post(
        Uri.parse('http://$fppIp:5000/api/game/leave'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'player_id': _playerId}),
      ).timeout(_httpTimeout);
      if (response.statusCode == 200) {
        debugPrint('✅ Leave game response: ${response.statusCode}');
        return true;
      }
      debugPrint('Leave game failed: ${response.statusCode} ${response.body}');
      _reportError(
        '${_errorText(response, 'Could not leave the game')} Press back again to exit.',
      );
      return false;
    } catch (e) {
      debugPrint('❌ Leave game error: $e');
      _reportError('Could not leave the game: $e. Press back again to exit.');
      return false;
    }
  }

  /// Ask the live well to deal again. Stays on this page and does not re-join.
  Future<void> _restartGame() async {
    if (_restartInFlight || _pageClosing || !_sessionLive || _playerId == null) return;
    final generation = _sessionGeneration;
    setState(() {
      _restartInFlight = true;
      _restartError = null;
    });
    try {
      final fppIp = ref.read(fppIpProvider);
      final response = await http.post(
        Uri.parse('http://$fppIp:5000/api/game/heartbeat'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({
          'player_id': _playerId,
          'cmd': 'RESTART',
        }),
      ).timeout(_httpTimeout);
      if (!_stillCurrent(generation)) return;
      if (response.statusCode != 200) {
        setState(() => _restartError = _errorText(response, 'Could not restart'));
      }
    } catch (e) {
      debugPrint('Restart error: $e');
      if (!_stillCurrent(generation)) return;
      setState(() => _restartError = 'Could not restart: $e');
    } finally {
      if (mounted && generation == _sessionGeneration) {
        setState(() => _restartInFlight = false);
      }
    }
  }

  void _setPhaseLocal(String phase) {
    final score = ref.read(gameScoreProvider);
    if (score.phase == phase) return;
    ref.read(gameScoreProvider.notifier).updateGameState(
      score: score.score,
      level: score.level,
      lines: score.lines,
      phase: phase,
    );
  }

  void _holdDisplayedPhase(String phase) {
    _heldPhase = phase;
    _phaseHoldUntil = DateTime.now().add(const Duration(milliseconds: 1200));
    _setPhaseLocal(phase);
  }

  String _phaseFromPoll(String? reported) {
    final phase = reported == 'gameover' || reported == 'paused' ? reported! : 'playing';
    final holdUntil = _phaseHoldUntil;
    final held = _heldPhase;
    if (phase == 'gameover' ||
        held == null ||
        holdUntil == null ||
        !DateTime.now().isBefore(holdUntil) ||
        phase == held) {
      _heldPhase = null;
      _phaseHoldUntil = null;
      return phase;
    }
    return held;
  }

  /// PAUSE toggles on the well. The phone does not send a separate resume command.
  void _togglePause() {
    if (!_sessionLive || _pageClosing || _playerId == null) return;
    final score = ref.read(gameScoreProvider);
    if (score.phase == 'gameover') return;
    final next = score.phase == 'paused' ? 'playing' : 'paused';
    _holdDisplayedPhase(next);
    _sendCommand('PAUSE');
  }

  /// Backgrounding freezes a live game. Foregrounding leaves it paused.
  void _pauseIfPlaying() {
    if (!_sessionLive || _pageClosing || _playerId == null) return;
    final score = ref.read(gameScoreProvider);
    if (score.phase != 'playing') return;
    _holdDisplayedPhase('paused');
    _sendCommand('PAUSE');
  }

  Future<void> _sendCommand(String command) async {
    final generation = _sessionGeneration;
    if (!_sessionLive || _pageClosing || _playerId == null) return;
    try {
      final fppIp = ref.read(fppIpProvider);
      final response = await http.post(
        Uri.parse('http://$fppIp:5000/api/game/heartbeat'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({
          'player_id': _playerId,
          'cmd': command,
        }),
      ).timeout(_httpTimeout);
      if (!_stillCurrent(generation)) return;
      if (response.statusCode != 200) {
        debugPrint('Command failed: ${response.statusCode} ${response.body}');
        _reportError(_errorText(response, 'Command failed'));
      }
    } catch (e) {
      debugPrint('Command send failed: $e');
      if (!_stillCurrent(generation)) return;
      _reportError('Command failed: $e');
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _pageClosing = true;
    _stopSessionLoops();
    _leaveGame();
    super.dispose();
  }

  Widget _buildErrorBanner() {
    return Material(
      color: Colors.red.shade900,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(12, 8, 4, 8),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            const Icon(Icons.error_outline, color: Colors.white),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                _errorMessage ?? 'The wall may have dropped this session.',
                style: const TextStyle(color: Colors.white, fontSize: 14),
              ),
            ),
            SizedBox(
              width: 112,
              height: 44,
              child: GameControlButton(
                icon: Icons.refresh,
                label: 'Retry',
                color: Colors.white,
                labelSize: 14,
                onPressed: _sessionAttemptInFlight ? null : _retrySession,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildDisconnectedBody() {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            if (_connecting) ...[
              const CircularProgressIndicator(color: Colors.purpleAccent),
              const SizedBox(height: 16),
              const Text(
                'Connecting to the wall...',
                style: TextStyle(color: Colors.white70, fontSize: 16),
                textAlign: TextAlign.center,
              ),
            ] else ...[
              const Icon(Icons.cloud_off, color: Colors.redAccent, size: 48),
              const SizedBox(height: 16),
              Text(
                _errorMessage ?? 'Not connected to Tetris.',
                style: const TextStyle(color: Colors.white, fontSize: 16),
                textAlign: TextAlign.center,
              ),
              const SizedBox(height: 20),
              SizedBox(
                width: double.infinity,
                height: 64,
                child: GameControlButton(
                  icon: Icons.refresh,
                  label: 'Retry',
                  color: Colors.purpleAccent,
                  onPressed: _sessionAttemptInFlight ? null : _retrySession,
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildControls(BoxConstraints constraints) {
    final gameScore = ref.watch(gameScoreProvider);
    final height = constraints.maxHeight.isFinite ? constraints.maxHeight : 600.0;
    final width = constraints.maxWidth.isFinite ? constraints.maxWidth : 400.0;
    final paused = gameScore.phase == 'paused';

    // Score keeps a top band. Three rows share whatever height is left so
    // Hold, Soft, both rotates, left, right, and Pause stay on a ~500px phone.
    final scoreBand = (height * 0.13).clamp(64.0, 88.0).toDouble();
    final labelSize = (height * 0.026).clamp(12.0, 15.0).toDouble();
    final labelBlock = labelSize + 4;
    final sidePad = (width * 0.03).clamp(8.0, 18.0).toDouble();
    const minGap = 6.0;
    const between = 12.0;

    var circle = (height - scoreBand - (labelBlock * 3) - (minGap * 4)) / 3;
    final widest = (width - (sidePad * 2) - (between * 2)) / 3;
    if (circle > 132.0) circle = 132.0;
    if (circle < 48.0) circle = 48.0;
    // Width wins so three buttons in a row cannot sit on top of each other.
    if (widest > 0 && circle > widest) circle = widest;

    var rowExtent = circle + labelBlock;
    var free = height - scoreBand - (rowExtent * 3);
    if (free < minGap * 4) {
      circle = (circle - ((minGap * 4 - free) / 3)).clamp(40.0, circle).toDouble();
      rowExtent = circle + labelBlock;
      free = height - scoreBand - (rowExtent * 3);
    }
    final gap = free <= 0 ? 2.0 : free / 4;
    final bottomRow = gap;
    final middleRow = gap + rowExtent + gap;
    final topRow = gap + (rowExtent + gap) * 2;

    Widget button({
      required IconData icon,
      required Color color,
      required String label,
      required VoidCallback onPressed,
      VoidCallback? onHeld,
      VoidCallback? onReleased,
      bool enableAutoRepeat = false,
    }) {
      return GameControlButton(
        icon: icon,
        color: color,
        size: circle,
        label: label,
        labelSize: labelSize,
        onPressed: onPressed,
        onHeld: onHeld,
        onReleased: onReleased,
        enableAutoRepeat: enableAutoRepeat,
      );
    }

    return Stack(
      children: [
        Positioned(
          top: 8,
          left: 0,
          right: 0,
          child: Center(
            child: ScoreCounter(
              score: gameScore.score,
              level: gameScore.level,
              lines: gameScore.lines,
            ),
          ),
        ),
        // Hold is Modern only. Classic has no hold button; the server ignores STORE_PIECE.
        if (widget.gamemode == 1)
          Positioned(
            left: sidePad,
            bottom: topRow,
            child: button(
              icon: Icons.inventory_2,
              color: Colors.amber,
              label: 'Hold',
              onPressed: () => _sendCommand('STORE_PIECE'),
            ),
          ),
        Positioned(
          left: widget.gamemode == 1 ? null : (width - circle) / 2,
          right: widget.gamemode == 1 ? sidePad : null,
          bottom: topRow,
          child: button(
            icon: paused ? Icons.play_arrow : Icons.pause,
            color: paused ? Colors.lightGreen : Colors.deepPurpleAccent,
            label: paused ? 'Resume' : 'Pause',
            onPressed: _togglePause,
          ),
        ),
        Positioned(
          left: (width - circle) / 2,
          bottom: middleRow,
          child: button(
            icon: Icons.arrow_downward,
            color: Colors.orange,
            label: 'Soft',
            onPressed: () => _sendCommand('MOVE_DOWN'),
            // Classic holds soft drop: MOVE_DOWN repeats until release.
            // Modern keeps the 300ms hold as one HARD_DROP and does not also
            // stream MOVE_DOWN. A short tap still sends MOVE_DOWN, then release.
            // No separate Hard button: the long-press is the hard drop.
            onHeld: widget.gamemode == 0 ? null : () => _sendCommand('HARD_DROP'),
            onReleased: () => _sendCommand('MOVE_DOWN_RELEASE'),
            enableAutoRepeat: widget.gamemode == 0,
          ),
        ),
        Positioned(
          left: sidePad,
          bottom: bottomRow,
          child: button(
            icon: Icons.arrow_back,
            color: Colors.blue,
            label: 'Left',
            onPressed: () => _sendCommand('MOVE_LEFT'),
            enableAutoRepeat: true,
          ),
        ),
        Positioned(
          left: sidePad,
          bottom: middleRow,
          child: button(
            icon: Icons.rotate_left,
            color: Colors.cyan,
            label: 'Rotate',
            onPressed: () => _sendCommand('ROTATE_LEFT'),
            enableAutoRepeat: false,
          ),
        ),
        Positioned(
          right: sidePad,
          bottom: bottomRow,
          child: button(
            icon: Icons.arrow_forward,
            color: Colors.green,
            label: 'Right',
            onPressed: () => _sendCommand('MOVE_RIGHT'),
            enableAutoRepeat: true,
          ),
        ),
        Positioned(
          right: sidePad,
          bottom: middleRow,
          child: button(
            icon: Icons.rotate_right,
            color: Colors.pink,
            label: 'Rotate',
            onPressed: () => _sendCommand('ROTATE_RIGHT'),
            enableAutoRepeat: false,
          ),
        ),
        if (gameScore.phase == 'gameover')
          Positioned.fill(child: _buildGameOverPanel(gameScore)),
      ],
    );
  }

  Widget _buildGameOverPanel(GameScore gameScore) {
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: () {},
      child: ColoredBox(
        color: Colors.black.withOpacity(0.82),
        child: Center(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Text(
                  'Game Over',
                  style: TextStyle(
                    color: Colors.white,
                    fontSize: 36,
                    fontWeight: FontWeight.bold,
                  ),
                  textAlign: TextAlign.center,
                ),
                const SizedBox(height: 12),
                Text(
                  'Score ${gameScore.score}',
                  style: const TextStyle(color: Colors.white70, fontSize: 20),
                  textAlign: TextAlign.center,
                ),
                if (_restartError != null) ...[
                  const SizedBox(height: 12),
                  Text(
                    _restartError!,
                    style: const TextStyle(color: Colors.redAccent, fontSize: 14),
                    textAlign: TextAlign.center,
                  ),
                ],
                const SizedBox(height: 24),
                SizedBox(
                  width: double.infinity,
                  height: 64,
                  child: GameControlButton(
                    icon: Icons.replay,
                    label: _restartInFlight ? 'Restarting...' : 'Restart',
                    color: Colors.purpleAccent,
                    onPressed: _restartInFlight ? null : _restartGame,
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (bool didPop, dynamic result) async {
        if (didPop || _handlingPop) return;
        _handlingPop = true;
        debugPrint('👈 Back button pressed, leaving game before navigation...');
        try {
          if (_exitDespiteLeaveError) {
            _pageClosing = true;
            _stopSessionLoops();
            while (_sessionAttemptInFlight) {
              await Future.delayed(const Duration(milliseconds: 40));
              if (!mounted) return;
            }
            if (context.mounted) {
              Navigator.of(context).pop();
            }
            return;
          }

          _pageClosing = true;
          _stopSessionLoops();
          while (_sessionAttemptInFlight) {
            await Future.delayed(const Duration(milliseconds: 40));
            if (!mounted) return;
          }
          final left = await _leaveGame();
          if (!context.mounted) return;
          if (left) {
            Navigator.of(context).pop();
          } else {
            setState(() {
              _pageClosing = false;
              _exitDespiteLeaveError = true;
              _errorMessage ??= 'Could not leave the game. Press back again to exit.';
            });
          }
        } finally {
          _handlingPop = false;
        }
      },
      child: Scaffold(
        backgroundColor: Colors.black,
        appBar: AppBar(
          title: Text(
            _boardCount != null && _boardCount! > 1 && _boardIndex != null
                ? 'Tetris · Board ${_boardIndex! + 1}'
                : 'Tetris',
          ),
          centerTitle: true,
          backgroundColor: Colors.purple[900],
          elevation: 0,
        ),
        body: Column(
          children: [
            if (_sessionLive && _errorMessage != null) _buildErrorBanner(),
            Expanded(
              child: _sessionLive
                  ? LayoutBuilder(builder: (context, constraints) => _buildControls(constraints))
                  : _buildDisconnectedBody(),
            ),
          ],
        ),
      ),
    );
  }
}
