import 'package:material_ui/material_ui.dart';

/// Das Jobradar-Zeichen: die Lupe aus der Weboberfläche.
class AppLogo extends StatelessWidget {
  const AppLogo({super.key, this.size = 64});

  final double size;

  @override
  Widget build(BuildContext context) => SizedBox(
    width: size,
    height: size,
    child: CustomPaint(painter: _LogoPainter()),
  );
}

class _LogoPainter extends CustomPainter {
  @override
  void paint(Canvas canvas, Size size) {
    canvas.scale(size.width / 64, size.height / 64);
    const box = Rect.fromLTWH(0, 0, 64, 64);
    canvas.drawRRect(
      RRect.fromRectAndRadius(box, const Radius.circular(18)),
      Paint()
        ..shader = const LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [Color(0xFF76B4FF), Color(0xFF6CE0BA)],
        ).createShader(box),
    );
    const ink = Color(0xFF071522);
    canvas.drawCircle(
      const Offset(28, 28),
      11,
      Paint()
        ..color = ink
        ..style = PaintingStyle.stroke
        ..strokeWidth = 6,
    );
    canvas.drawLine(
      const Offset(36, 36),
      const Offset(47, 47),
      Paint()
        ..color = ink
        ..style = PaintingStyle.stroke
        ..strokeWidth = 7
        ..strokeCap = StrokeCap.round,
    );
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}
