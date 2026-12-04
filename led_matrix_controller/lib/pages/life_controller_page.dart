import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../providers/app_state.dart';
import '../services/game_session.dart';
import '../widgets/game_control_button.dart';

/// 45x25 cells, each one 2x2 lights on the 90x50 wall.
const int lifeCols = 45;
const int lifeRows = 25;

class LifeControllerPage extends ConsumerStatefulWidget {
  const LifeControllerPage({super.key});

  @override
  ConsumerState<LifeControllerPage> createState() => _LifeControllerPageState();
}

class _LifeControllerPageState extends ConsumerState<LifeControllerPage> {
  final GameSession _session = GameSession(game: 'life');
  Timer? _stateTimer;

  bool _connecting = true;
  bool _live = false;
  bool _running = false;
  bool _pointerDown = false;
  bool _speedDragging = false;
  bool _handlingPop = false;
  bool _exitDespiteLeaveError = false;
  String? _error;
  double _speed = 6;
  DateTime? _ignorePollUntil;
  final Set<int> _stroke = {};
  List<List<bool>> _cells = List.generate(lifeRows, (_) => List.filled(lifeCols, false));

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
    _stateTimer = Timer.periodic(const Duration(milliseconds: 300), (_) => _refresh());
    _refresh();
  }

  Future<void> _refresh() async {
    final data = await _session.fetchState(_host());
    if (!mounted || data == null || _session.closing) return;
    final holdGrid = _pointerDown ||
        (_ignorePollUntil != null && DateTime.now().isBefore(_ignorePollUntil!));
    setState(() {
      _running = data['running'] == true;
      if (!_speedDragging && data['speed'] is num) {
        _speed = (data['speed'] as num).toDouble().clamp(1, 12);
      }
      if (!holdGrid) _applyGrid(data['grid']);
    });
  }

  void _applyGrid(Object? grid) {
    if (grid is! List || grid.isEmpty) return;
    final rows = <List<bool>>[];
    for (final row in grid) {
      final text = row.toString();
      rows.add([for (final ch in text.split('')) ch == '1']);
    }
    if (rows.isEmpty || rows.first.isEmpty) return;
    _cells = rows;
  }

  void _paint(Offset local, Size size) {
    if (_running || size.width <= 0 || size.height <= 0 || _cells.isEmpty) return;
    final rows = _cells.length;
    final cols = _cells.first.length;
    final x = (local.dx / size.width * cols).floor();
    final y = (local.dy / size.height * rows).floor();
    if (x < 0 || y < 0 || x >= cols || y >= rows) return;
    if (!_stroke.add(y * cols + x)) return;
    setState(() => _cells[y][x] = !_cells[y][x]);
    _ignorePollUntil = DateTime.now().add(const Duration(milliseconds: 450));
    _session.command(_host(), 'TOGGLE', {'x': x, 'y': y});
  }

  Future<void> _send(String cmd, [Map<String, dynamic>? extra]) async {
    final error = await _session.command(_host(), cmd, extra);
    if (!mounted) return;
    if (error != null) setState(() => _error = error);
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
          title: const Text('Life'),
          centerTitle: true,
          backgroundColor: Colors.teal[900],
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
                  color: Colors.tealAccent,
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
        Expanded(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(12, 12, 12, 8),
            child: LayoutBuilder(
              builder: (context, constraints) {
                final cell = constraints.maxWidth / lifeCols;
                final gridHeight = cell * lifeRows;
                final height = gridHeight < constraints.maxHeight ? gridHeight : constraints.maxHeight;
                final width = height / lifeRows * lifeCols;
                return Center(
                  child: SizedBox(
                    width: width,
                    height: height,
                    child: Listener(
                      behavior: HitTestBehavior.opaque,
                      onPointerDown: (event) {
                        _pointerDown = true;
                        _stroke.clear();
                        _paint(event.localPosition, Size(width, height));
                      },
                      onPointerMove: (event) => _paint(event.localPosition, Size(width, height)),
                      onPointerUp: (_) {
                        _pointerDown = false;
                        _stroke.clear();
                      },
                      onPointerCancel: (_) {
                        _pointerDown = false;
                        _stroke.clear();
                      },
                      child: CustomPaint(
                        painter: _LifeGridPainter(cells: _cells, editing: !_running),
                        child: const SizedBox.expand(),
                      ),
                    ),
                  ),
                );
              },
            ),
          ),
        ),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 8),
          child: Row(
            children: [
              const SizedBox(width: 8),
              const Icon(Icons.speed, color: Colors.white54, size: 20),
              Expanded(
                child: Slider(
                  min: 1,
                  max: 12,
                  divisions: 11,
                  value: _speed,
                  label: '${_speed.round()}/s',
                  onChanged: (value) => setState(() {
                    _speedDragging = true;
                    _speed = value;
                  }),
                  onChangeEnd: (value) {
                    _speedDragging = false;
                    _send('SPEED', {'speed': value});
                  },
                ),
              ),
              SizedBox(
                width: 36,
                child: Text(
                  '${_speed.round()}',
                  style: const TextStyle(color: Colors.white70),
                ),
              ),
            ],
          ),
        ),
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 0, 12, 12),
          child: GridView.count(
            crossAxisCount: 2,
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            mainAxisSpacing: 10,
            crossAxisSpacing: 10,
            childAspectRatio: 2.5,
            children: [
              GameControlButton(
                icon: _running ? Icons.pause : Icons.play_arrow,
                label: _running ? 'Pause' : 'Start',
                color: _running ? Colors.deepPurpleAccent : Colors.lightGreen,
                onPressed: () => _send(_running ? 'PAUSE' : 'START'),
              ),
              GameControlButton(
                icon: Icons.skip_next,
                label: 'Step',
                color: Colors.cyan,
                onPressed: () => _send('STEP'),
              ),
              GameControlButton(
                icon: Icons.delete_outline,
                label: 'Clear',
                color: Colors.orange,
                onPressed: () {
                  setState(() {
                    _running = false;
                    _cells = List.generate(
                      _cells.length,
                      (_) => List.filled(_cells.first.length, false),
                    );
                  });
                  _send('CLEAR');
                },
              ),
              GameControlButton(
                icon: Icons.shuffle,
                label: 'Random',
                color: Colors.pinkAccent,
                onPressed: () => _send('RANDOM'),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class _LifeGridPainter extends CustomPainter {
  _LifeGridPainter({required this.cells, required this.editing});

  final List<List<bool>> cells;
  final bool editing;

  @override
  void paint(Canvas canvas, Size size) {
    if (cells.isEmpty || cells.first.isEmpty) return;
    final rows = cells.length;
    final cols = cells.first.length;
    final cellW = size.width / cols;
    final cellH = size.height / rows;
    final dead = Paint()..color = editing ? const Color(0xFF1C1C1C) : const Color(0xFF050505);
    final live = Paint()..color = const Color(0xFF00D2FF);
    for (var y = 0; y < rows; y++) {
      for (var x = 0; x < cols && x < cells[y].length; x++) {
        canvas.drawRect(
          Rect.fromLTWH(x * cellW, y * cellH, cellW, cellH),
          cells[y][x] ? live : dead,
        );
      }
    }
  }

  @override
  bool shouldRepaint(covariant _LifeGridPainter oldDelegate) => true;
}
