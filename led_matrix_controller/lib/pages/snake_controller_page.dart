import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../providers/app_state.dart';
import '../services/api_service.dart';
import '../services/game_session.dart';
import '../widgets/game_control_button.dart';

/// Phone controller for Lightwall Snake.
///
/// Join, heartbeat, leave, and the score poll stay on [GameSession].
/// Headings are UDP datagrams to port 5010 (or the port the join response
/// names) on every touch change, so a finger sample is not an HTTP request.
class SnakeControllerPage extends ConsumerStatefulWidget {
  /// 0 = classic (snap to 4 directions), 1 = modern (continuous heading).
  final int gamemode;

  /// True when status already had players, so this phone did not pick the mode.
  final bool modeLocked;

  const SnakeControllerPage({super.key, this.gamemode = 0, this.modeLocked = false});

  @override
  ConsumerState<SnakeControllerPage> createState() => _SnakeControllerPageState();
}

class _SnakeControllerPageState extends ConsumerState<SnakeControllerPage> {
  static const int defaultInputPort = 5010;

  final GameSession _session = GameSession(game: 'snake');
  Timer? _stateTimer;
  int _inputPort = defaultInputPort;
  int _seq = 1;
  RawDatagramSocket? _socket;

  bool _connecting = true;
  bool _live = false;
  bool _handlingPop = false;
  bool _exitDespiteLeaveError = false;
  bool _alive = true;
  bool _haveColor = false;
  String? _error;
  String _status = 'joining';
  int _length = 0;
  int _score = 0;
  double _respawnIn = 0;
  int _regionW = 90;
  int _regionH = 50;
  Color _color = Colors.white;
  late int _gamemode;
  bool _lockLabel = false;

  bool get _modern => _gamemode == 1;

  String get _modeName => _modern ? 'modern' : 'classic';

  @override
  void initState() {
    super.initState();
    _gamemode = widget.gamemode;
    _lockLabel = widget.modeLocked;
    _connect();
  }

  @override
  void dispose() {
    _session.closing = true;
    _session.stop();
    _stateTimer?.cancel();
    _socket?.close();
    _session.leave(_host());
    super.dispose();
  }

  String _host() => ref.read(fppIpProvider);

  Future<void> _connect() async {
    setState(() {
      _connecting = true;
      _live = false;
      _error = null;
      _status = 'joining';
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
    try {
      _socket?.close();
      _socket = await RawDatagramSocket.bind(InternetAddress.anyIPv4, 0);
    } catch (e) {
      _socket = null;
      if (!mounted) return;
      setState(() {
        _connecting = false;
        _error = 'Could not open the steering socket: $e';
      });
      return;
    }
    final error = await _session.join(_host(), gamemode: widget.gamemode);
    if (!mounted || _session.closing) {
      if (error == null) await _session.leave(_host());
      return;
    }
    if (error != null) {
      setState(() {
        _connecting = false;
        _live = false;
        _error = error;
        _status = 'join failed';
      });
      return;
    }
    final joinedPort = _session.inputPort;
    if (joinedPort != null) _inputPort = joinedPort;
    final assigned = _session.assignedGamemode;
    if (assigned != null) _gamemode = assigned;
    if (widget.modeLocked || (_session.modeLocked && assigned != null && assigned != widget.gamemode)) {
      _lockLabel = true;
    }
    await _loadPlayRegion();
    if (!mounted || _session.closing) return;
    setState(() {
      _connecting = false;
      _live = true;
      _error = null;
      _status = 'alive';
    });
    _session.startHeartbeat(_host(), (message) {
      if (mounted && _live) setState(() => _error = message);
    });
    _stateTimer?.cancel();
    _stateTimer = Timer.periodic(const Duration(milliseconds: 500), (_) => _refresh());
    _refresh();
  }

  /// Read the rectangle the wall will use. `effective` is the snake override
  /// or the shared rect. If that route is missing, the wall plays on the
  /// full 90×50 frame and this stays at that size.
  Future<void> _loadPlayRegion() async {
    try {
      final data = await ApiService(host: _host()).getPlayRegion(game: 'snake');
      Map? rect;
      final effective = data['effective'];
      if (effective is Map) {
        rect = effective;
      } else {
        final games = data['games'];
        if (games is Map && games['snake'] is Map) {
          rect = games['snake'] as Map;
        } else {
          rect = data;
        }
      }
      final w = (rect['w'] as num?)?.toInt();
      final h = (rect['h'] as num?)?.toInt();
      if (w == null || h == null || w <= 0 || h <= 0 || !mounted) return;
      setState(() {
        _regionW = w;
        _regionH = h;
      });
    } catch (_) {
      // No play-region backend yet.
    }
  }

  Future<void> _refresh() async {
    final data = await _session.fetchState(_host());
    if (!mounted || data == null || _session.closing) return;
    final port = data['input_port'];
    Color next = _color;
    var have = _haveColor;
    final raw = data['color'];
    if (raw is List && raw.length >= 3) {
      next = Color.fromARGB(
        255,
        (raw[0] as num).toInt().clamp(0, 255),
        (raw[1] as num).toInt().clamp(0, 255),
        (raw[2] as num).toInt().clamp(0, 255),
      );
      have = true;
    }
    final alive = data['alive'] == true || data['snake_status'] == 'alive';
    setState(() {
      _score = (data['score'] as num?)?.toInt() ?? _score;
      _length = (data['length'] as num?)?.toInt() ?? _length;
      _alive = alive;
      _status = (data['snake_status'] as String?) ?? (alive ? 'alive' : 'respawning');
      _respawnIn = (data['respawn_in'] as num?)?.toDouble() ?? 0;
      _color = next;
      _haveColor = have;
      if (port is int) _inputPort = port;
      if (port is num) _inputPort = port.toInt();
      final serverMode = data['mode'];
      if (serverMode == 'modern') _gamemode = 1;
      if (serverMode == 'classic') _gamemode = 0;
      if (data['mode_locked'] == true && _gamemode != widget.gamemode) _lockLabel = true;
    });
  }

  void _sendInput({String? dir, double? heading}) {
    final socket = _socket;
    final id = _session.playerId;
    if (socket == null || id == null || !_live) return;
    final payload = <String, dynamic>{
      'v': 1,
      'id': id,
      'seq': _seq++,
      'mode': _modeName,
      if (dir != null) 'dir': dir,
      if (heading != null) 'h': heading,
    };
    try {
      socket.send(utf8.encode(jsonEncode(payload)), InternetAddress(_host()), _inputPort);
    } catch (e) {
      if (mounted) setState(() => _error = 'Steering send failed: $e');
    }
  }

  Future<void> _leaveAndPop() async {
    if (_handlingPop) return;
    _handlingPop = true;
    try {
      if (_exitDespiteLeaveError) {
        _session.closing = true;
        _session.stop();
        _stateTimer?.cancel();
        _socket?.close();
        if (mounted) Navigator.of(context).pop();
        return;
      }
      _session.closing = true;
      _session.stop();
      _stateTimer?.cancel();
      _socket?.close();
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
        try {
          _socket = await RawDatagramSocket.bind(InternetAddress.anyIPv4, 0);
        } catch (_) {}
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
          title: Text(_live ? 'Snake · ${_modern ? 'Modern' : 'Classic'}' : 'Snake'),
          centerTitle: true,
          backgroundColor: const Color(0xFF1B3A1B),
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
              if (_lockLabel) ...[
                const SizedBox(height: 12),
                _lockedModeLabel(),
              ],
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

  Widget _lockedModeLabel() {
    final name = _modern ? 'Modern' : 'Classic';
    return Text(
      'Mode: $name (locked by first player)',
      textAlign: TextAlign.center,
      style: const TextStyle(color: Colors.white54, fontSize: 13),
    );
  }

  Widget _buildLive() {
    final accent = _haveColor ? _color : Colors.lightGreenAccent;
    final label = _alive ? 'Alive' : 'Respawning';
    final wait = !_alive && _respawnIn > 0 ? ' · ${_respawnIn.toStringAsFixed(1)}s' : '';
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
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
          child: Row(
            children: [
              Container(
                width: 28,
                height: 28,
                decoration: BoxDecoration(
                  color: _haveColor ? _color : Colors.white24,
                  shape: BoxShape.circle,
                  border: Border.all(color: Colors.white24),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Text(
                  '$label · $_status$wait',
                  style: const TextStyle(color: Colors.white, fontSize: 16),
                ),
              ),
              Text(
                'Len $_length   $_score',
                style: const TextStyle(color: Colors.white70, fontSize: 16),
              ),
            ],
          ),
        ),
        Padding(
          padding: const EdgeInsets.only(bottom: 4),
          child: Text(
            'Wall region $_regionW×$_regionH px',
            style: const TextStyle(color: Colors.white38, fontSize: 13),
          ),
        ),
        if (_lockLabel) _lockedModeLabel(),
        Expanded(
          child: _FloatingJoystick(
            modern: _modern,
            accent: accent,
            onHeading: (heading) => _sendInput(heading: heading),
            onDirection: (dir) => _sendInput(dir: dir),
          ),
        ),
      ],
    );
  }
}

class _FloatingJoystick extends StatefulWidget {
  final bool modern;
  final Color accent;
  final ValueChanged<double> onHeading;
  final ValueChanged<String> onDirection;

  const _FloatingJoystick({
    required this.modern,
    required this.accent,
    required this.onHeading,
    required this.onDirection,
  });

  @override
  State<_FloatingJoystick> createState() => _FloatingJoystickState();
}

class _FloatingJoystickState extends State<_FloatingJoystick> {
  /// Outer ring, max drag, knob, and dead zone all grow by this factor.
  /// Previous sizes, before the scale: radius 72, knob 46, dead zone 14, stroke 3.
  static const double kJoystickScale = 1.6;
  static const double _radius = 72 * kJoystickScale;
  static const double _knobSize = 46 * kJoystickScale;
  static const double _deadzone = 14 * kJoystickScale;
  static const double _ringStroke = 3 * kJoystickScale;

  Offset? _anchor;
  Offset? _knob;

  double _clampSpan(double value, double low, double high) {
    if (high < low) {
      return (low + high) / 2;
    }
    return value.clamp(low, high);
  }

  /// Keep the whole ring inside the joystick box, including the safe area.
  Offset _fitRing(Offset desired, double width, double height, EdgeInsets safe) {
    return Offset(
      _clampSpan(desired.dx, safe.left + _radius, width - safe.right - _radius),
      _clampSpan(desired.dy, safe.top + _radius, height - safe.bottom - _radius),
    );
  }

  void _start(Offset local, double width, double height, EdgeInsets safe) {
    HapticFeedback.selectionClick();
    final fitted = _fitRing(local, width, height, safe);
    setState(() {
      _anchor = fitted;
      _knob = fitted;
    });
  }

  void _move(Offset local) {
    final anchor = _anchor;
    if (anchor == null) return;
    var delta = local - anchor;
    final distance = delta.distance;
    if (distance > _radius) {
      delta = delta / distance * _radius;
    }
    setState(() => _knob = anchor + delta);
    if (distance < _deadzone) return;
    if (widget.modern) {
      // 0 = right, positive clockwise, because the wall's y grows downward.
      widget.onHeading(math.atan2(delta.dy, delta.dx));
    } else {
      final dir = delta.dx.abs() >= delta.dy.abs()
          ? (delta.dx >= 0 ? 'R' : 'L')
          : (delta.dy >= 0 ? 'D' : 'U');
      widget.onDirection(dir);
    }
  }

  void _end() {
    setState(() {
      _anchor = null;
      _knob = null;
    });
  }

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final safe = MediaQuery.paddingOf(context);
        final idle = _fitRing(
          Offset(
            constraints.maxWidth / 2,
            constraints.maxHeight - safe.bottom - _radius,
          ),
          constraints.maxWidth,
          constraints.maxHeight,
          safe,
        );
        final anchor = _anchor ?? idle;
        final knob = _knob ?? idle;
        final active = _anchor != null;
        return GestureDetector(
          behavior: HitTestBehavior.opaque,
          onPanStart: (details) => _start(
            details.localPosition,
            constraints.maxWidth,
            constraints.maxHeight,
            safe,
          ),
          onPanUpdate: (details) => _move(details.localPosition),
          onPanEnd: (_) => _end(),
          onPanCancel: _end,
          child: Stack(
            children: [
              Positioned(
                left: anchor.dx - _radius,
                top: anchor.dy - _radius,
                child: Container(
                  width: _radius * 2,
                  height: _radius * 2,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: Colors.white.withOpacity(active ? 0.08 : 0.04),
                    border: Border.all(
                      color: widget.accent.withOpacity(active ? 0.9 : 0.35),
                      width: _ringStroke,
                    ),
                  ),
                ),
              ),
              Positioned(
                left: knob.dx - _knobSize / 2,
                top: knob.dy - _knobSize / 2,
                child: Container(
                  width: _knobSize,
                  height: _knobSize,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: widget.accent.withOpacity(active ? 0.95 : 0.45),
                    boxShadow: [
                      BoxShadow(
                        color: widget.accent.withOpacity(0.45),
                        blurRadius: 16,
                      ),
                    ],
                  ),
                ),
              ),
              if (!active)
                Positioned(
                  left: 24,
                  right: 24,
                  bottom: 36,
                  child: Text(
                    widget.modern
                        ? 'Touch anywhere. The stick follows your finger at any angle.'
                        : 'Touch anywhere. Flicks snap to up, down, left, and right.',
                    textAlign: TextAlign.center,
                    style: const TextStyle(color: Colors.white38, fontSize: 13),
                  ),
                ),
            ],
          ),
        );
      },
    );
  }
}
