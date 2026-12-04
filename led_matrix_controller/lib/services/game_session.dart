import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:uuid/uuid.dart';

/// Join / heartbeat / leave for a wall game. The server drops the session
/// after 15s without a heartbeat, so the phone pings every 3s.
class GameSession {
  GameSession({required this.game});

  static const Duration timeout = Duration(seconds: 5);

  final String game;
  String? playerId;
  int playerIndex = 0;
  String? side;
  String? team;
  String? paddle;
  String? lastJoinMessage;
  int? inputPort;
  int? assignedGamemode;
  bool modeLocked = false;
  bool closing = false;
  Timer? _heartbeat;

  Future<void> ensurePlayerId() async {
    final prefs = await SharedPreferences.getInstance();
    var playerId = prefs.getString('player_id');
    if (playerId == null || playerId.isEmpty) {
      playerId = const Uuid().v4();
      await prefs.setString('player_id', playerId);
    }
    this.playerId = playerId;
  }

  Future<String?> join(String host, {int gamemode = 0, String? side, String? team}) async {
    final id = playerId;
    if (id == null) return 'No player id';
    final requested = _normalizeTeam(team ?? side);
    try {
      final response = await http
          .post(
            Uri.parse('http://$host:5000/api/game/join'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode({
              'player_id': id,
              'phone_id': 'Phone',
              'game': game,
              'gamemode_selection': gamemode,
              if (requested != null) 'side': requested,
              if (requested == 'red' || requested == 'blue') 'team': requested,
            }),
          )
          .timeout(timeout);
      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        if (data is Map && data['player_index'] is int) {
          playerIndex = data['player_index'] as int;
        } else if (data is Map && data['player_index'] is num) {
          playerIndex = (data['player_index'] as num).toInt();
        }
        final assigned = data is Map ? (data['team'] ?? data['side'])?.toString() : null;
        final normalized = _normalizeTeam(assigned);
        if (game == 'pong') {
          this.team = normalized ?? (playerIndex < 2 ? 'red' : 'blue');
          this.side = this.team;
          final paddle = data is Map ? data['paddle'] : null;
          if (paddle == 'top' || paddle == 'bottom') {
            this.paddle = paddle as String;
          } else {
            this.paddle = playerIndex.isEven ? 'top' : 'bottom';
          }
        } else if (assigned == 'left' || assigned == 'right') {
          this.side = assigned;
        } else if (playerIndex <= 0) {
          this.side = 'left';
        } else {
          this.side = 'right';
        }
        final message = data is Map ? data['message'] : null;
        lastJoinMessage = message is String && message.trim().isNotEmpty ? message.trim() : null;
        final port = data is Map ? data['input_port'] : null;
        if (port is int) {
          inputPort = port;
        } else if (port is num) {
          inputPort = port.toInt();
        }
        if (data is Map) {
          final mode = data['gamemode_selection'];
          if (mode is num) assignedGamemode = mode.toInt();
          if (data['mode_locked'] == true) {
            modeLocked = true;
            final lockedMode = data['locked_mode'];
            if (lockedMode is num) assignedGamemode = lockedMode.toInt();
          }
        }
        return null;
      }
      // 403 is full, 409 is another game already on the wall. Show that text.
      return _errorText(response, 'Could not join $game');
    } catch (e) {
      return 'Could not join $game: $e';
    }
  }

  String? _normalizeTeam(String? value) {
    switch (value) {
      case 'red':
      case 'left':
        return 'red';
      case 'blue':
      case 'right':
        return 'blue';
      default:
        return null;
    }
  }

  void startHeartbeat(String host, void Function(String message) onError) {
    _heartbeat?.cancel();
    unawaited(_ping(host, onError));
    _heartbeat = Timer.periodic(const Duration(seconds: 3), (_) {
      unawaited(_ping(host, onError));
    });
  }

  Future<void> _ping(String host, void Function(String message) onError) async {
    if (closing || playerId == null) return;
    try {
      final response = await http
          .post(
            Uri.parse('http://$host:5000/api/game/heartbeat'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode({'player_id': playerId}),
          )
          .timeout(timeout);
      if (closing) return;
      if (response.statusCode != 200) {
        onError(_errorText(response, 'Lost contact with the wall'));
      }
    } catch (e) {
      if (!closing) onError('Lost contact with the wall: $e');
    }
  }

  Future<String?> command(String host, String cmd, [Map<String, dynamic>? extra]) async {
    final id = playerId;
    if (closing || id == null) return 'Not connected';
    try {
      final body = <String, dynamic>{'player_id': id, 'cmd': cmd};
      if (extra != null) body.addAll(extra);
      final response = await http
          .post(
            Uri.parse('http://$host:5000/api/game/heartbeat'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode(body),
          )
          .timeout(timeout);
      if (response.statusCode == 200) return null;
      return _errorText(response, 'Command failed');
    } catch (e) {
      return 'Command failed: $e';
    }
  }

  Future<Map<String, dynamic>?> fetchState(String host) async {
    final id = playerId;
    if (closing || id == null) return null;
    try {
      final response = await http
          .get(Uri.parse('http://$host:5000/api/game/state?game=$game&player_id=$id'))
          .timeout(timeout);
      if (response.statusCode != 200) return null;
      final data = jsonDecode(response.body);
      if (data is Map<String, dynamic>) return data;
      if (data is Map) return Map<String, dynamic>.from(data);
    } catch (_) {}
    return null;
  }

  Future<bool> leave(String host) async {
    final id = playerId;
    if (id == null) return true;
    try {
      final response = await http
          .post(
            Uri.parse('http://$host:5000/api/game/leave'),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode({'player_id': id}),
          )
          .timeout(timeout);
      return response.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  void stop() {
    _heartbeat?.cancel();
    _heartbeat = null;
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
}
