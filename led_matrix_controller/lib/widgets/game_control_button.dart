import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

/// Rounded, thumb-sized control used by every game controller page.
///
/// Pass [size] for a square key with the label underneath (Tetris). Leave
/// [size] null to fill the parent with the icon and label side by side.
/// Hold, release, and auto-repeat match the Tetris soft-drop timing.
class GameControlButton extends StatefulWidget {
  final IconData icon;
  final String label;
  final Color color;
  final VoidCallback? onPressed;
  final VoidCallback? onHeld;
  final VoidCallback? onReleased;
  final bool enableAutoRepeat;
  final double? size;
  final double labelSize;

  const GameControlButton({
    super.key,
    required this.icon,
    required this.label,
    required this.color,
    this.onPressed,
    this.onHeld,
    this.onReleased,
    this.enableAutoRepeat = false,
    this.size,
    this.labelSize = 14,
  });

  @override
  State<GameControlButton> createState() => _GameControlButtonState();
}

class _GameControlButtonState extends State<GameControlButton> {
  bool _isPressed = false;
  bool _isActuallyPressed = false;
  bool _hasHandledPress = false;
  Timer? _feedbackTimer;
  Timer? _holdTimer;
  Timer? _autoRepeatTimer;

  bool get _enabled => widget.onPressed != null || widget.onHeld != null;

  void _handlePressStart() {
    if (!_enabled || _hasHandledPress) return;
    _hasHandledPress = true;

    _feedbackTimer?.cancel();
    _holdTimer?.cancel();
    _autoRepeatTimer?.cancel();

    _isActuallyPressed = true;
    HapticFeedback.selectionClick();
    setState(() => _isPressed = true);

    // A 300ms hold is one hard drop. Do not also fire onPressed for that gesture.
    if (widget.onHeld != null) {
      _holdTimer = Timer(const Duration(milliseconds: 300), () {
        if (mounted && _isActuallyPressed) {
          _autoRepeatTimer?.cancel();
          widget.onHeld!();
        }
      });
    } else {
      widget.onPressed?.call();
    }

    // Left/right, and Classic down, repeat onPressed (0.125s delay, then every 50ms).
    // Skip this while a hard-drop hold can still win, so a long press does not
    // also stream MOVE_DOWN.
    if (widget.enableAutoRepeat && widget.onHeld == null) {
      _autoRepeatTimer = Timer(const Duration(milliseconds: 125), () {
        if (mounted && _isActuallyPressed) {
          _autoRepeatTimer?.cancel();
          _autoRepeatTimer = Timer.periodic(const Duration(milliseconds: 50), (_) {
            if (mounted && _isActuallyPressed) {
              widget.onPressed?.call();
            } else {
              _autoRepeatTimer?.cancel();
            }
          });
        }
      });
    }

    _feedbackTimer = Timer(const Duration(milliseconds: 150), () {
      if (mounted && !_isActuallyPressed) {
        setState(() => _isPressed = false);
      }
    });
  }

  void _handlePressEnd() {
    if (!_hasHandledPress && !_isActuallyPressed) return;
    final shouldFireOnPressed = widget.onHeld != null && (_holdTimer?.isActive ?? false);

    _holdTimer?.cancel();
    _autoRepeatTimer?.cancel();

    _isActuallyPressed = false;
    _hasHandledPress = false;

    if (shouldFireOnPressed) {
      widget.onPressed?.call();
    }
    widget.onReleased?.call();

    if (!(_feedbackTimer?.isActive ?? false)) {
      setState(() => _isPressed = false);
    }
  }

  @override
  void dispose() {
    _feedbackTimer?.cancel();
    _holdTimer?.cancel();
    _autoRepeatTimer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final face = _enabled
        ? GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTapDown: (_) => _handlePressStart(),
            onTapUp: (_) => _handlePressEnd(),
            onTapCancel: _handlePressEnd,
            onLongPressStart: (_) => _handlePressStart(),
            onLongPressEnd: (_) => _handlePressEnd(),
            child: widget.size == null ? _wideFace() : _squareFace(),
          )
        : Opacity(opacity: 0.45, child: widget.size == null ? _wideFace() : _squareFace());

    return face;
  }

  Widget _squareFace() {
    final side = widget.size!;
    final radius = (side * 0.22).clamp(12.0, 22.0);
    return SizedBox(
      width: side,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          _plate(
            width: side,
            height: side,
            radius: radius,
            iconSize: side * 0.42,
            beside: false,
          ),
          const SizedBox(height: 2),
          SizedBox(
            width: side,
            height: widget.labelSize + 2,
            child: FittedBox(
              fit: BoxFit.scaleDown,
              child: Text(
                widget.label,
                maxLines: 1,
                textAlign: TextAlign.center,
                style: TextStyle(
                  color: _ink,
                  fontSize: widget.labelSize,
                  fontWeight: FontWeight.w700,
                  height: 1,
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _wideFace() {
    return SizedBox.expand(
      child: _plate(
        width: double.infinity,
        height: double.infinity,
        radius: 16,
        iconSize: 26,
        beside: true,
      ),
    );
  }

  Widget _plate({
    required double width,
    required double height,
    required double radius,
    required double iconSize,
    required bool beside,
  }) {
    final fill = _isPressed
        ? Color.lerp(widget.color, Colors.white, 0.28)!
        : widget.color;
    final child = beside
        ? Row(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Icon(widget.icon, color: _ink, size: iconSize),
              const SizedBox(width: 8),
              Flexible(
                child: Text(
                  widget.label,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    color: _ink,
                    fontSize: widget.labelSize.clamp(14.0, 18.0).toDouble(),
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
            ],
          )
        : Icon(widget.icon, color: _ink, size: iconSize);

    return AnimatedScale(
      scale: _isPressed ? 0.96 : 1,
      duration: const Duration(milliseconds: 80),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 80),
        width: width,
        height: height,
        alignment: Alignment.center,
        padding: beside ? const EdgeInsets.symmetric(horizontal: 12) : EdgeInsets.zero,
        decoration: BoxDecoration(
          color: fill,
          borderRadius: BorderRadius.circular(radius),
          border: Border.all(
            color: _isPressed ? Colors.white : Colors.white.withValues(alpha: 0.35),
            width: _isPressed ? 3 : 2,
          ),
          boxShadow: [
            BoxShadow(
              color: widget.color.withValues(alpha: _isPressed ? 0.25 : 0.55),
              blurRadius: _isPressed ? 4 : 14,
              offset: Offset(0, _isPressed ? 1 : 5),
            ),
          ],
        ),
        child: child,
      ),
    );
  }

  Color get _ink => widget.color.computeLuminance() > 0.72 ? Colors.black : Colors.white;
}
