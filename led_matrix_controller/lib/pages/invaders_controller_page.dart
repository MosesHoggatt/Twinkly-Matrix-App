import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../providers/app_state.dart';
import '../services/game_session.dart';
import '../widgets/game_control_button.dart';

class InvadersControllerPage extends ConsumerStatefulWidget {
  const InvadersControllerPage({super.key});

  @override
  ConsumerState<InvadersControllerPage> createState() => _InvadersControllerPageState();
}

class _InvadersControllerPageState extends ConsumerState<InvadersControllerPage> {
  final GameSession _session = GameSession(game: 'invaders');
  Timer? _stateTimer;

  bool _connecting = true;
  bool _live = false;
  bool _handlingPop = false;
  bool _exitDespiteLeaveError = false;
  String? _error;
  int _score = 0;
  int _hiScore = 0;
  int _lives = 3;
  int _wave = 1;
  String _phase = 'playing';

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
    final error = await _session.join(_host());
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
      _score = (data['score'] as num?)?.toInt() ?? _score;
      _hiScore = (data['hi_score'] as num?)?.toInt() ?? _hiScore;
      _lives = (data['lives'] as num?)?.toInt() ?? _lives;
      _wave = (data['wave'] as num?)?.toInt() ?? (data['level'] as num?)?.toInt() ?? _wave;
      final phase = data['phase']?.toString();
      if (phase == 'gameover' || phase == 'playing') _phase = phase!;
    });
  }

  void _send(String cmd) {
    if (!_live || _session.closing || _phase == 'gameover') return;
    unawaited(_session.command(_host(), cmd));
  }

  Future<void> _restart() async {
    if (!_live || _session.closing || _phase != 'gameover') return;
    final error = await _session.command(_host(), 'RESTART');
    if (!mounted) return;
    if (error != null) {
      setState(() => _error = error);
      return;
    }
    setState(() {
      _error = null;
      _phase = 'playing';
      _score = 0;
      _lives = 3;
      _wave = 1;
    });
    _refresh();
  }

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
          title: const Text('Invaders'),
          centerTitle: true,
          backgroundColor: const Color(0xFF14532D),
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
                  color: Colors.lightGreenAccent,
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
    final over = _phase == 'gameover';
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
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 8),
          child: Row(
            children: [
              Expanded(child: _stat('SCORE', '$_score')),
              Expanded(child: _stat('HI-SCORE', '$_hiScore')),
              Expanded(child: _stat('LIVES', '$_lives')),
            ],
          ),
        ),
        Text(
          over ? 'GAME OVER' : 'Wave $_wave',
          style: TextStyle(
            color: over ? Colors.redAccent : Colors.white70,
            fontSize: over ? 28 : 16,
            fontWeight: FontWeight.w800,
          ),
        ),
        const Spacer(),
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
          child: Text(
            over ? 'Restart deals a new game. Back leaves the wall.' : 'Hold left or right. One shot at a time.',
            textAlign: TextAlign.center,
            style: const TextStyle(color: Colors.white54, fontSize: 14),
          ),
        ),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16),
          child: SizedBox(
            height: 96,
            child: Row(
              children: [
                Expanded(
                  child: GameControlButton(
                    icon: Icons.arrow_back,
                    label: 'Left',
                    color: const Color(0xFF22C55E),
                    enableAutoRepeat: true,
                    onPressed: over ? null : () => _send('LEFT'),
                    onReleased: over ? null : () => _send('STOP'),
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: GameControlButton(
                    icon: Icons.arrow_forward,
                    label: 'Right',
                    color: const Color(0xFF22C55E),
                    enableAutoRepeat: true,
                    onPressed: over ? null : () => _send('RIGHT'),
                    onReleased: over ? null : () => _send('STOP'),
                  ),
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 12),
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 0, 16, 20),
          child: SizedBox(
            height: 112,
            width: double.infinity,
            child: over
                ? GameControlButton(
                    icon: Icons.replay,
                    label: 'Restart',
                    color: Colors.amber,
                    onPressed: _restart,
                  )
                : GameControlButton(
                    icon: Icons.local_fire_department,
                    label: 'FIRE',
                    color: const Color(0xFFEF4444),
                    onPressed: () => _send('FIRE'),
                  ),
          ),
        ),
      ],
    );
  }

  Widget _stat(String label, String value) {
    return Column(
      children: [
        Text(label, style: const TextStyle(color: Color(0xFF86EFAC), fontSize: 13, fontWeight: FontWeight.w700)),
        const SizedBox(height: 4),
        Text(value, style: const TextStyle(color: Colors.white, fontSize: 28, fontWeight: FontWeight.w800)),
      ],
    );
  }
}
