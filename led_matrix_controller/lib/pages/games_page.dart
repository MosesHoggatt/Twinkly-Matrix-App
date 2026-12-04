import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import '../providers/app_state.dart';
import '../services/api_service.dart';
import 'invaders_controller_page.dart';
import 'life_controller_page.dart';
import 'play_region_page.dart';
import 'pong_controller_page.dart';
import 'snake_controller_page.dart';
import 'tetris_controller_page.dart';

class GamesPage extends ConsumerWidget {
  const GamesPage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Games'),
        centerTitle: true,
      ),
      body: ListView(
        padding: const EdgeInsets.all(24),
        children: [
          const SizedBox(height: 24),
          const Text(
            'Select a Game',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 24, fontWeight: FontWeight.bold),
          ),
          const SizedBox(height: 40),
          _GameRow(
            label: 'Tetris',
            icon: Icons.grid_4x4,
            onPressed: () => _launchTetris(context, ref),
            onSettings: () => _openSettings(context, ref, game: 'tetris', label: 'Tetris'),
          ),
          const SizedBox(height: 16),
          _GameRow(
            label: 'Pong',
            icon: Icons.sports_tennis,
            onPressed: () => _open(context, const PongControllerPage()),
            onSettings: () => _openSettings(context, ref, game: 'pong', label: 'Pong'),
          ),
          const SizedBox(height: 16),
          _GameRow(
            label: 'Life',
            icon: Icons.grid_on,
            onPressed: () => _open(context, const LifeControllerPage()),
            onSettings: () => _openSettings(context, ref, game: 'life', label: 'Life'),
          ),
          const SizedBox(height: 16),
          _GameRow(
            label: 'Snake',
            icon: Icons.gesture,
            onPressed: () => _launchSnake(context, ref),
            onSettings: () => _openSettings(context, ref, game: 'snake', label: 'Snake'),
          ),
          const SizedBox(height: 16),
          _GameRow(
            label: 'Invaders',
            icon: Icons.rocket_launch,
            onPressed: () => _open(context, const InvadersControllerPage()),
            onSettings: () => _openSettings(context, ref, game: 'invaders', label: 'Invaders'),
          ),
        ],
      ),
    );
  }

  void _open(BuildContext context, Widget page) {
    Navigator.of(context).push(MaterialPageRoute(builder: (_) => page));
  }

  Future<void> _openSettings(
    BuildContext context,
    WidgetRef ref, {
    required String game,
    required String label,
  }) async {
    final hasMode = game == 'tetris' || game == 'snake';
    if (!hasMode) {
      if (!context.mounted) return;
      Navigator.of(context).push(
        MaterialPageRoute(builder: (_) => PlayRegionPage(game: game)),
      );
      return;
    }
    final choice = await showDialog<String>(
      context: context,
      builder: (dialogContext) {
        return AlertDialog(
          title: Text('$label settings'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              ListTile(
                leading: const Icon(Icons.crop_free),
                title: const Text('Play region'),
                onTap: () => Navigator.pop(dialogContext, 'region'),
              ),
              if (hasMode)
                ListTile(
                  leading: const Icon(Icons.tune),
                  title: const Text('Mode'),
                  onTap: () => Navigator.pop(dialogContext, 'mode'),
                ),
            ],
          ),
        );
      },
    );
    if (!context.mounted || choice == null) return;
    if (choice == 'region') {
      Navigator.of(context).push(
        MaterialPageRoute(builder: (_) => PlayRegionPage(game: game)),
      );
    } else if (choice == 'mode' && game == 'tetris') {
      await _launchTetris(context, ref);
    } else if (choice == 'mode' && game == 'snake') {
      await _launchSnake(context, ref);
    }
  }

  Future<void> _launchTetris(BuildContext context, WidgetRef ref) async {
    if (!context.mounted) return;

    // Show mode selection dialog
    final selectedMode = await showDialog<int>(
      context: context,
      builder: (BuildContext context) {
        return AlertDialog(
          title: const Text('Select Tetris Mode'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Text('Choose your preferred Tetris mode:'),
              const SizedBox(height: 32),
              SizedBox(
                width: double.maxFinite,
                child: Column(
                  children: [
                    _ModeOption(
                      title: 'Classic',
                      description: 'Original NES-style Tetris',
                      modeIndex: 0,
                      color: Colors.cyan,
                      onTap: () => Navigator.pop(context, 0),
                    ),
                    const SizedBox(height: 16),
                    _ModeOption(
                      title: 'Modern',
                      description: 'Tetris Worlds Marathon rules',
                      modeIndex: 1,
                      color: Colors.lime,
                      onTap: () => Navigator.pop(context, 1),
                    ),
                  ],
                ),
              ),
            ],
          ),
        );
      },
    );

    if (selectedMode != null && context.mounted) {
      Navigator.of(context).push(
        MaterialPageRoute(
          builder: (context) => TetrisControllerPage(gamemode: selectedMode),
        ),
      );
    }
  }

  Future<void> _launchSnake(BuildContext context, WidgetRef ref) async {
    if (!context.mounted) return;
    final locked = await _snakeLockedMode(ref);
    if (!context.mounted) return;
    if (locked != null) {
      Navigator.of(context).push(
        MaterialPageRoute(
          builder: (context) => SnakeControllerPage(gamemode: locked, modeLocked: true),
        ),
      );
      return;
    }
    final selectedMode = await showDialog<int>(
      context: context,
      builder: (BuildContext context) {
        return AlertDialog(
          title: const Text('Select Snake Mode'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              _ModeOption(
                title: 'Classic',
                description: 'Right-angle turns. One queued turn. Joystick snaps to 4 directions.',
                modeIndex: 0,
                color: Colors.lightGreen,
                onTap: () => Navigator.pop(context, 0),
              ),
              const SizedBox(height: 16),
              _ModeOption(
                title: 'Modern',
                description: 'Steer at any angle. The heading follows your finger.',
                modeIndex: 1,
                color: Colors.orange,
                onTap: () => Navigator.pop(context, 1),
              ),
            ],
          ),
        );
      },
    );
    if (selectedMode != null && context.mounted) {
      Navigator.of(context).push(
        MaterialPageRoute(
          builder: (context) => SnakeControllerPage(gamemode: selectedMode),
        ),
      );
    }
  }

  /// Status before the picker. Null means the first player still chooses.
  Future<int?> _snakeLockedMode(WidgetRef ref) async {
    try {
      final host = ref.read(fppIpProvider);
      final status = await ApiService(host: host).getGameStatus('snake');
      final count = (status['player_count'] as num?)?.toInt() ?? 0;
      final raw = status['locked_mode'];
      if (status['mode_locked'] == true && count > 0 && raw is num) {
        return raw.toInt();
      }
    } catch (_) {
      // No status yet: keep the Classic / Modern picker.
    }
    return null;
  }
}

class _GameRow extends StatelessWidget {
  final String label;
  final IconData icon;
  final VoidCallback onPressed;
  final VoidCallback onSettings;

  const _GameRow({
    required this.label,
    required this.icon,
    required this.onPressed,
    required this.onSettings,
  });

  @override
  Widget build(BuildContext context) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.center,
      children: [
        Expanded(
          child: _GameButton(
            label: label,
            icon: icon,
            onPressed: onPressed,
          ),
        ),
        const SizedBox(width: 12),
        SizedBox(
          width: 80,
          height: 80,
          child: ElevatedButton(
            onPressed: onSettings,
            style: ElevatedButton.styleFrom(
              backgroundColor: Colors.blue,
              padding: EdgeInsets.zero,
              minimumSize: Size.zero,
              tapTargetSize: MaterialTapTargetSize.shrinkWrap,
            ),
            child: const Icon(Icons.settings, color: Colors.white, size: 28),
          ),
        ),
      ],
    );
  }
}

class _GameButton extends StatelessWidget {
  final String label;
  final IconData icon;
  final VoidCallback onPressed;

  const _GameButton({
    required this.label,
    required this.icon,
    required this.onPressed,
  });

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: double.infinity,
      child: ElevatedButton(
        onPressed: onPressed,
        style: ElevatedButton.styleFrom(
          backgroundColor: Colors.blue,
          padding: const EdgeInsets.symmetric(horizontal: 40, vertical: 24),
          minimumSize: const Size.fromHeight(80),
          tapTargetSize: MaterialTapTargetSize.shrinkWrap,
        ),
        child: Row(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(icon, color: Colors.white, size: 32),
            const SizedBox(width: 16),
            Text(
              label,
              style: const TextStyle(color: Colors.white, fontSize: 22),
            ),
          ],
        ),
      ),
    );
  }
}

class _ModeOption extends StatefulWidget {
  final String title;
  final String description;
  final int modeIndex;
  final Color color;
  final VoidCallback onTap;

  const _ModeOption({
    required this.title,
    required this.description,
    required this.modeIndex,
    required this.color,
    required this.onTap,
  });

  @override
  State<_ModeOption> createState() => _ModeOptionState();
}

class _ModeOptionState extends State<_ModeOption> {
  bool _isHovered = false;

  @override
  Widget build(BuildContext context) {
    return MouseRegion(
      onEnter: (_) => setState(() => _isHovered = true),
      onExit: (_) => setState(() => _isHovered = false),
      child: GestureDetector(
        onTap: widget.onTap,
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 200),
          width: double.infinity,
          padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
          decoration: BoxDecoration(
            color: widget.color.withOpacity(_isHovered ? 0.15 : 0.08),
            border: Border.all(
              color: widget.color,
              width: _isHovered ? 3 : 2,
            ),
            borderRadius: BorderRadius.circular(12),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                widget.title,
                style: TextStyle(
                  fontSize: 18,
                  fontWeight: FontWeight.bold,
                  color: widget.color,
                ),
              ),
              const SizedBox(height: 6),
              Text(
                widget.description,
                style: TextStyle(
                  fontSize: 13,
                  color: Colors.grey[400],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}