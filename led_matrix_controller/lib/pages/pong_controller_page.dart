import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../providers/app_state.dart';
import '../services/game_session.dart';
import '../widgets/game_control_button.dart';

class PongControllerPage extends ConsumerStatefulWidget {
  const PongControllerPage({super.key});

  @override
  ConsumerState<PongControllerPage> createState() => _PongControllerPageState();
}

class _PongControllerPageState extends ConsumerState<PongControllerPage> {
  final GameSession _session = GameSession(game: 'pong');
  Timer? _stateTimer;
  Timer? _sendTimer;
  double? _pendingPosition;
  DateTime? _lastSend;

  bool _connecting = true;
  bool _live = false;
  bool _handlingPop = false;
  bool _exitDespiteLeaveError = false;
  String? _error;
  String? _notice;
  String _opponent = 'ai';
  String _team = 'red';
  String _paddle = 'top';
  int _scoreRed = 0;
  int _scoreBlue = 0;
  int _yourScore = 0;
  int _theirScore = 0;
  double _finger = 0.5;

  static const _red = Color(0xFFEF4444);
  static const _blue = Color(0xFF3B82F6);

  @override
  void initState() {
    super.initState();
    _connect();
  }

  @override
  void dispose() {
    _session.closing = true;
    _session.stop();
    _stateTimer?.cancel();
    _sendTimer?.cancel();
    _session.leave(_host());
    super.dispose();
  }

  String _host() => ref.read(fppIpProvider);

  Future<void> _connect() async {
    setState(() {
      _connecting = true;
      _live = false;
      _error = null;
    });
    try {
      await _session.ensurePlayerId();
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _connecting = false;
        _error = 'Could not start a player session: $e';
      });
      return;
    }
    final prefs = await SharedPreferences.getInstance();
    final saved = prefs.getString('pong_team');
    final requested = (saved == 'red' || saved == 'blue') ? saved! : ref.read(pongTeamProvider);
    final error = await _session.join(_host(), team: requested);
    if (!mounted || _session.closing) {
      if (error == null) await _session.leave(_host());
      return;
    }
    if (error != null) {
      setState(() {
        _connecting = false;
        _live = false;
        _error = error;
      });
      return;
    }
    setState(() {
      _connecting = false;
      _live = true;
      _error = null;
      _team = _session.team ?? requested;
      _paddle = _session.paddle ?? 'top';
      _notice = _session.lastJoinMessage;
    });
    _session.startHeartbeat(_host(), (message) {
      if (mounted && _live) setState(() => _error = message);
    });
    _stateTimer?.cancel();
    _stateTimer = Timer.periodic(const Duration(milliseconds: 400), (_) => _refresh());
    _refresh();
  }

  Future<void> _refresh() async {
    final data = await _session.fetchState(_host());
    if (!mounted || data == null || _session.closing) return;
    setState(() {
      _scoreRed = (data['score_red'] as num?)?.toInt() ??
          (data['score_left'] as num?)?.toInt() ??
          (data['score'] as num?)?.toInt() ??
          _scoreRed;
      _scoreBlue = (data['score_blue'] as num?)?.toInt() ??
          (data['score_right'] as num?)?.toInt() ??
          (data['lines'] as num?)?.toInt() ??
          _scoreBlue;
      _opponent = data['opponent']?.toString() ?? _opponent;
      final side = (data['team'] ?? data['side'])?.toString();
      final paddle = data['paddle']?.toString();
      final index = data['player_index'];
      if (index is int) _session.playerIndex = index;
      if (side == 'red' || side == 'left') {
        _team = 'red';
      } else if (side == 'blue' || side == 'right') {
        _team = 'blue';
      } else if (index is int) {
        _team = index < 2 ? 'red' : 'blue';
      }
      if (paddle == 'top' || paddle == 'bottom') {
        _paddle = paddle!;
      } else if (index is int) {
        _paddle = index.isEven ? 'top' : 'bottom';
      }
      _yourScore = (data['your_score'] as num?)?.toInt() ?? (_team == 'red' ? _scoreRed : _scoreBlue);
      _theirScore = (data['their_score'] as num?)?.toInt() ?? (_team == 'red' ? _scoreBlue : _scoreRed);
    });
  }

  void _moveTo(double position) {
    final clamped = position.clamp(0.0, 1.0);
    setState(() => _finger = clamped);
    _pendingPosition = clamped;
    final now = DateTime.now();
    if (_lastSend != null && now.difference(_lastSend!) < const Duration(milliseconds: 40)) {
      _sendTimer ??= Timer(const Duration(milliseconds: 40), _flushPaddle);
      return;
    }
    _flushPaddle();
  }

  void _flushPaddle() {
    _sendTimer?.cancel();
    _sendTimer = null;
    final position = _pendingPosition;
    if (position == null || !_live) return;
    _lastSend = DateTime.now();
    _pendingPosition = null;
    _session.command(_host(), 'PADDLE', {'position': position});
  }

  String get _teamLabel => _team == 'blue' ? 'Blue' : 'Red';

  String get _paddleLabel => _paddle == 'bottom' ? 'bottom' : 'top';

  Color get _teamColor => _team == 'blue' ? _blue : _red;

  String get _versusLabel => _opponent == 'human' ? 'vs the other team' : 'vs AI';

  Future<void> _leaveAndPop() async {
    if (_handlingPop) return;
    _handlingPop = true;
    try {
      if (_exitDespiteLeaveError) {
        _session.closing = true;
        _session.stop();
        if (mounted) Navigator.of(context).pop();
        return;
      }
      _session.closing = true;
      _session.stop();
      _stateTimer?.cancel();
      final left = await _session.leave(_host());
      if (!mounted) return;
      if (left) {
        Navigator.of(context).pop();
      } else {
        setState(() {
          _session.closing = false;
          _exitDespiteLeaveError = true;
          _error = 'Could not leave the game. Press back again to exit.';
        });
        _session.startHeartbeat(_host(), (message) {
          if (mounted) setState(() => _error = message);
        });
      }
    } finally {
      _handlingPop = false;
    }
  }

  @override
  Widget build(BuildContext context) {
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _leaveAndPop();
      },
      child: Scaffold(
        backgroundColor: Colors.black,
        appBar: AppBar(
          title: Text(_live ? 'Pong · $_teamLabel' : 'Pong'),
          centerTitle: true,
          backgroundColor: _team == 'blue' ? const Color(0xFF1E3A8A) : const Color(0xFF7F1D1D),
        ),
        body: _live ? _buildLive() : _buildConnecting(),
      ),
    );
  }

  Widget _buildConnecting() {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            if (_connecting) ...[
              const CircularProgressIndicator(),
              const SizedBox(height: 16),
              const Text('Connecting to the wall...', style: TextStyle(color: Colors.white70)),
            ] else ...[
              Text(
                _error ?? 'Not connected.',
                textAlign: TextAlign.center,
                style: const TextStyle(color: Colors.white, fontSize: 16),
              ),
              const SizedBox(height: 20),
              SizedBox(
                width: double.infinity,
                height: 64,
                child: GameControlButton(
                  icon: Icons.refresh,
                  label: 'Retry',
                  color: Colors.lightBlueAccent,
                  onPressed: _connect,
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildLive() {
    return Column(
      children: [
        if (_error != null)
          Material(
            color: Colors.red.shade900,
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
              child: Text(_error!, style: const TextStyle(color: Colors.white)),
            ),
          ),
        if (_notice != null)
          Material(
            color: Colors.blue.shade900,
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
              child: Text(_notice!, style: const TextStyle(color: Colors.white)),
            ),
          ),
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
          child: Column(
            children: [
              Text(
                'You are $_teamLabel · $_paddleLabel',
                style: TextStyle(color: _teamColor, fontSize: 22, fontWeight: FontWeight.w800),
              ),
              const SizedBox(height: 2),
              Text(_versusLabel, style: const TextStyle(color: Colors.white54, fontSize: 14)),
              const SizedBox(height: 10),
              Row(
                children: [
                  Expanded(child: _scoreTile('Red', _scoreRed, color: _red, yours: _team == 'red')),
                  const SizedBox(width: 12),
                  Expanded(child: _scoreTile('Blue', _scoreBlue, color: _blue, yours: _team == 'blue')),
                ],
              ),
              const SizedBox(height: 8),
              Text(
                'You $_yourScore   ·   Them $_theirScore',
                style: const TextStyle(color: Colors.white70, fontSize: 16),
              ),
            ],
          ),
        ),
        Expanded(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(16, 8, 16, 8),
            child: LayoutBuilder(
              builder: (context, constraints) {
                return Listener(
                  behavior: HitTestBehavior.opaque,
                  onPointerDown: (event) => _moveTo(event.localPosition.dy / constraints.maxHeight),
                  onPointerMove: (event) => _moveTo(event.localPosition.dy / constraints.maxHeight),
                  onPointerUp: (_) => _flushPaddle(),
                  onPointerCancel: (_) => _flushPaddle(),
                  child: CustomPaint(
                    painter: _PaddleTrackPainter(
                      position: _finger,
                      color: _teamColor,
                    ),
                    child: const SizedBox.expand(),
                  ),
                );
              },
            ),
          ),
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
          child: Text(
            'Drag anywhere. Your finger moves your $_teamLabel $_paddleLabel paddle.',
            textAlign: TextAlign.center,
            style: const TextStyle(color: Colors.white54, fontSize: 14),
          ),
        ),
      ],
    );
  }

  Widget _scoreTile(String label, int score, {required Color color, required bool yours}) {
    return Column(
      children: [
        Text(
          label,
          style: TextStyle(color: color, fontSize: 14, fontWeight: yours ? FontWeight.w800 : FontWeight.w600),
        ),
        Text(
          '$score',
          style: TextStyle(color: color, fontSize: 32, fontWeight: FontWeight.w800),
        ),
      ],
    );
  }
}

class _PaddleTrackPainter extends CustomPainter {
  _PaddleTrackPainter({required this.position, required this.color});

  final double position;
  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final track = RRect.fromRectAndRadius(Offset.zero & size, const Radius.circular(24));
    canvas.drawRRect(track, Paint()..color = const Color(0xFF121820));
    canvas.drawRRect(
      track,
      Paint()
        ..color = const Color(0xFF3D4C5C)
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2,
    );

    const paddleHeight = 72.0;
    const paddleWidth = 28.0;
    final travel = (size.height - paddleHeight).clamp(0.0, size.height);
    final top = position.clamp(0.0, 1.0) * travel;
    final rect = RRect.fromRectAndRadius(
      Rect.fromLTWH((size.width - paddleWidth) / 2, top, paddleWidth, paddleHeight),
      const Radius.circular(12),
    );
    canvas.drawRRect(rect, Paint()..color = color);
  }

  @override
  bool shouldRepaint(covariant _PaddleTrackPainter oldDelegate) {
    return oldDelegate.position != position || oldDelegate.color != color;
  }
}
