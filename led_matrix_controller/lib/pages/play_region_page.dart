import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../providers/app_state.dart';
import '../services/api_service.dart';

/// Choose where every wall game draws on the 90×50 wall. The Pi stores it.
///
/// [game] opens that game's region (`tetris`, `pong`, `life`, `snake`,
/// `invaders`). Null keeps the shared region.
class PlayRegionPage extends ConsumerStatefulWidget {
  const PlayRegionPage({super.key, this.game});

  final String? game;

  @override
  ConsumerState<PlayRegionPage> createState() => _PlayRegionPageState();
}

class _PlayRegionPageState extends ConsumerState<PlayRegionPage> {
  static const int wallW = 90;
  static const int wallH = 50;
  static const int minW = 20;
  static const int minH = 16;

  static const Map<String, Map<String, int>> _fallbackPresets = {
    'full': {'x': 0, 'y': 0, 'w': 90, 'h': 50},
    'centered': {'x': 15, 'y': 8, 'w': 60, 'h': 34},
    'left': {'x': 0, 'y': 0, 'w': 45, 'h': 50},
    'right': {'x': 45, 'y': 0, 'w': 45, 'h': 50},
    'top': {'x': 0, 'y': 0, 'w': 90, 'h': 25},
    'bottom': {'x': 0, 'y': 25, 'w': 90, 'h': 25},
  };

  final _x = TextEditingController(text: '0');
  final _y = TextEditingController(text: '0');
  final _w = TextEditingController(text: '90');
  final _h = TextEditingController(text: '50');

  Map<String, Map<String, int>> _presets = Map.of(_fallbackPresets);
  Map<String, int> _shared = {'x': 0, 'y': 0, 'w': 90, 'h': 50};
  Map<String, Map<String, int>> _overrides = {};
  String _target = 'shared';
  bool _loading = true;
  bool _saving = false;
  bool _showOnWall = false;
  String? _error;
  String? _saved;
  Timer? _previewTimer;

  static const _gameTargets = {'tetris', 'pong', 'life', 'snake', 'invaders'};

  @override
  void initState() {
    super.initState();
    final game = widget.game;
    if (game != null && _gameTargets.contains(game)) {
      _target = game;
    }
    _load();
  }

  @override
  void dispose() {
    _previewTimer?.cancel();
    final host = _showOnWall ? ref.read(fppIpProvider) : null;
    _x.dispose();
    _y.dispose();
    _w.dispose();
    _h.dispose();
    if (host != null) {
      ApiService(host: host).stopPlayRegionPreview();
    }
    super.dispose();
  }

  ApiService _api() => ApiService(host: ref.read(fppIpProvider));

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final openedFor = widget.game;
      final data = await _api().getPlayRegion(
        game: openedFor != null && _gameTargets.contains(openedFor) ? openedFor : null,
      );
      if (!mounted) return;
      final presets = _readPresets(data['presets']);
      final shared = _readRect(data) ?? _shared;
      final overrides = <String, Map<String, int>>{};
      final games = data['games'];
      if (games is Map) {
        games.forEach((key, value) {
          final rect = _readRect(value);
          if (rect != null) overrides[key.toString()] = rect;
        });
      }
      setState(() {
        if (presets.isNotEmpty) _presets = presets;
        _shared = shared;
        _overrides = overrides;
        _loading = false;
      });
      _showTarget(_target);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _error = 'Could not load the play region: $e';
      });
    }
  }

  Map<String, Map<String, int>> _readPresets(Object? raw) {
    final out = <String, Map<String, int>>{};
    if (raw is! Map) return out;
    raw.forEach((key, value) {
      final rect = _readRect(value);
      if (rect != null) out[key.toString()] = rect;
    });
    return out;
  }

  Map<String, int>? _readRect(Object? raw) {
    if (raw is! Map) return null;
    final x = (raw['x'] as num?)?.toInt();
    final y = (raw['y'] as num?)?.toInt();
    final w = (raw['w'] as num?)?.toInt();
    final h = (raw['h'] as num?)?.toInt();
    if (x == null || y == null || w == null || h == null) return null;
    return {'x': x, 'y': y, 'w': w, 'h': h};
  }

  void _showTarget(String target) {
    final rect = target == 'shared' ? _shared : (_overrides[target] ?? _shared);
    _applyRect(rect, notify: true);
  }

  void _applyRect(Map<String, int> rect, {bool notify = true}) {
    _x.text = '${rect['x']}';
    _y.text = '${rect['y']}';
    _w.text = '${rect['w']}';
    _h.text = '${rect['h']}';
    if (notify && mounted) setState(() {});
    _schedulePreview();
  }

  Map<String, int>? _currentRect() {
    final x = int.tryParse(_x.text.trim());
    final y = int.tryParse(_y.text.trim());
    final w = int.tryParse(_w.text.trim());
    final h = int.tryParse(_h.text.trim());
    if (x == null || y == null || w == null || h == null) return null;
    return {'x': x, 'y': y, 'w': w, 'h': h};
  }

  String? _validate(Map<String, int>? rect) {
    if (rect == null) return 'Enter whole numbers for x, y, width, and height.';
    final x = rect['x']!;
    final y = rect['y']!;
    final w = rect['w']!;
    final h = rect['h']!;
    if (w <= 0 || h <= 0) return 'Play region is empty.';
    if (w < minW || h < minH) return 'Play region is too small (minimum $minW×$minH).';
    if (x < 0 || y < 0 || x + w > wallW || y + h > wallH) {
      return 'Play region does not fit inside the $wallW×$wallH wall.';
    }
    return null;
  }

  Future<void> _save({bool clear = false}) async {
    final rect = _currentRect();
    final problem = clear ? null : _validate(rect);
    if (problem != null) {
      setState(() {
        _error = problem;
        _saved = null;
      });
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
      _saved = null;
    });
    try {
      final data = await _api().savePlayRegion(
        clear ? <String, dynamic>{} : Map<String, dynamic>.from(rect!),
        game: _target == 'shared' ? null : _target,
        clear: clear,
      );
      if (!mounted) return;
      final shared = _readRect(data) ?? _shared;
      final overrides = <String, Map<String, int>>{};
      final games = data['games'];
      if (games is Map) {
        games.forEach((key, value) {
          final parsed = _readRect(value);
          if (parsed != null) overrides[key.toString()] = parsed;
        });
      }
      setState(() {
        _shared = shared;
        _overrides = overrides;
        _saving = false;
        _saved = clear ? 'Using the shared region.' : 'Saved on the wall.';
      });
      if (clear) _applyRect(shared);
      _schedulePreview();
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _error = '$e';
      });
    }
  }

  void _schedulePreview() {
    if (!_showOnWall) return;
    _previewTimer?.cancel();
    _previewTimer = Timer(const Duration(milliseconds: 250), () {
      unawaited(_pushPreview());
    });
  }

  Future<void> _pushPreview() async {
    if (!_showOnWall || !mounted) return;
    final rect = _currentRect();
    final problem = _validate(rect);
    if (problem != null) return;
    try {
      await _api().previewPlayRegion(Map<String, dynamic>.from(rect!));
    } catch (e) {
      if (!mounted) return;
      setState(() => _error = '$e');
    }
  }

  Future<void> _setShowOnWall(bool value) async {
    setState(() {
      _showOnWall = value;
      _error = null;
    });
    if (!value) {
      _previewTimer?.cancel();
      try {
        await _api().stopPlayRegionPreview();
      } catch (e) {
        if (mounted) setState(() => _error = '$e');
      }
      return;
    }
    await _pushPreview();
  }

  @override
  Widget build(BuildContext context) {
    final rect = _currentRect();
    final problem = _validate(rect);
    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        title: Text(_title),
        centerTitle: true,
        backgroundColor: Colors.blue[900],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              padding: const EdgeInsets.fromLTRB(16, 16, 16, 32),
              children: [
                const Text(
                  'Games draw inside this rectangle. The rest of the 90×50 wall stays dark.',
                  style: TextStyle(color: Colors.white70, fontSize: 15),
                ),
                const SizedBox(height: 16),
                AspectRatio(
                  aspectRatio: wallW / wallH,
                  child: CustomPaint(
                    painter: _WallRegionPainter(rect: problem == null ? rect : null),
                    child: const SizedBox.expand(),
                  ),
                ),
                const SizedBox(height: 8),
                Text(
                  problem ?? 'x ${rect!['x']}  y ${rect['y']}  ${rect['w']}×${rect['h']}',
                  style: TextStyle(color: problem == null ? Colors.white54 : Colors.orangeAccent),
                ),
                const SizedBox(height: 16),
                DropdownButtonFormField<String>(
                  initialValue: _target,
                  dropdownColor: const Color(0xFF1C2430),
                  decoration: const InputDecoration(
                    labelText: 'Applies to',
                    labelStyle: TextStyle(color: Colors.white70),
                  ),
                  items: const [
                    DropdownMenuItem(value: 'shared', child: Text('All games')),
                    DropdownMenuItem(value: 'tetris', child: Text('Tetris only')),
                    DropdownMenuItem(value: 'pong', child: Text('Pong only')),
                    DropdownMenuItem(value: 'life', child: Text('Life only')),
                    DropdownMenuItem(value: 'snake', child: Text('Snake only')),
                    DropdownMenuItem(value: 'invaders', child: Text('Invaders only')),
                  ],
                  onChanged: (value) {
                    if (value == null) return;
                    setState(() => _target = value);
                    _showTarget(value);
                  },
                ),
                if (_target != 'shared')
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Text(
                      _overrides.containsKey(_target)
                          ? 'This game has its own region.'
                          : 'This game is using the shared region.',
                      style: const TextStyle(color: Colors.white54),
                    ),
                  ),
                const SizedBox(height: 12),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    for (final entry in _presetOrder)
                      if (_presets.containsKey(entry.$1))
                        ActionChip(
                          label: Text(entry.$2),
                          onPressed: () {
                            _applyRect(_presets[entry.$1]!);
                            _save();
                          },
                        ),
                  ],
                ),
                const SizedBox(height: 16),
                Row(
                  children: [
                    _numberField('X', _x),
                    const SizedBox(width: 8),
                    _numberField('Y', _y),
                    const SizedBox(width: 8),
                    _numberField('Width', _w),
                    const SizedBox(width: 8),
                    _numberField('Height', _h),
                  ],
                ),
                const SizedBox(height: 16),
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Show on the wall'),
                  subtitle: const Text(
                    'A dim outline while you adjust. Turns the wall back off when you leave.',
                    style: TextStyle(color: Colors.white54),
                  ),
                  value: _showOnWall,
                  onChanged: _saving ? null : _setShowOnWall,
                ),
                if (_error != null) ...[
                  const SizedBox(height: 8),
                  Text(_error!, style: const TextStyle(color: Colors.orangeAccent)),
                ],
                if (_saved != null) ...[
                  const SizedBox(height: 8),
                  Text(_saved!, style: const TextStyle(color: Colors.lightGreenAccent)),
                ],
                const SizedBox(height: 16),
                SizedBox(
                  height: 52,
                  child: FilledButton(
                    onPressed: _saving ? null : () => _save(),
                    child: Text(_saving ? 'Saving…' : (_target == 'shared' ? 'Save for all games' : 'Save for this game')),
                  ),
                ),
                if (_target != 'shared' && _overrides.containsKey(_target)) ...[
                  const SizedBox(height: 8),
                  TextButton(
                    onPressed: _saving ? null : () => _save(clear: true),
                    child: const Text('Use the shared region'),
                  ),
                ],
              ],
            ),
    );
  }

  String get _title {
    switch (widget.game) {
      case 'tetris':
        return 'Tetris play region';
      case 'pong':
        return 'Pong play region';
      case 'life':
        return 'Life play region';
      case 'snake':
        return 'Snake play region';
      case 'invaders':
        return 'Invaders play region';
      default:
        return 'Play region';
    }
  }

  static const _presetOrder = <(String, String)>[
    ('full', 'Full'),
    ('centered', 'Centered'),
    ('left', 'Left'),
    ('right', 'Right'),
    ('top', 'Top'),
    ('bottom', 'Bottom'),
  ];

  Widget _numberField(String label, TextEditingController controller) {
    return Expanded(
      child: TextField(
        controller: controller,
        keyboardType: TextInputType.number,
        inputFormatters: [FilteringTextInputFormatter.digitsOnly],
        style: const TextStyle(color: Colors.white),
        decoration: InputDecoration(
          labelText: label,
          labelStyle: const TextStyle(color: Colors.white54),
          isDense: true,
        ),
        onChanged: (_) {
          setState(() {
            _saved = null;
          });
          _schedulePreview();
        },
      ),
    );
  }
}

class _WallRegionPainter extends CustomPainter {
  _WallRegionPainter({required this.rect});

  final Map<String, int>? rect;

  @override
  void paint(Canvas canvas, Size size) {
    final wall = RRect.fromRectAndRadius(Offset.zero & size, const Radius.circular(8));
    canvas.drawRRect(wall, Paint()..color = const Color(0xFF141A22));
    canvas.drawRRect(
      wall,
      Paint()
        ..color = const Color(0xFF3D4C5C)
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2,
    );
    final selected = rect;
    if (selected == null) return;
    final scaleX = size.width / _PlayRegionPageState.wallW;
    final scaleY = size.height / _PlayRegionPageState.wallH;
    final box = Rect.fromLTWH(
      selected['x']! * scaleX,
      selected['y']! * scaleY,
      selected['w']! * scaleX,
      selected['h']! * scaleY,
    );
    canvas.drawRect(box, Paint()..color = const Color(0x663AA0FF));
    canvas.drawRect(
      box,
      Paint()
        ..color = const Color(0xFF7EC8FF)
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2,
    );
  }

  @override
  bool shouldRepaint(covariant _WallRegionPainter oldDelegate) {
    final a = rect;
    final b = oldDelegate.rect;
    if (a == null || b == null) return a != b;
    return a['x'] != b['x'] || a['y'] != b['y'] || a['w'] != b['w'] || a['h'] != b['h'];
  }
}
