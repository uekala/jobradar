import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// Mitteilungen, die das Handy selbst beim Server abholt und anzeigt.
///
/// Den Abruf im Hintergrund macht `Mitteilungen.kt` auf der Android-Seite, auch
/// wenn die App zu ist. Er benutzt einen eigenen Schlüssel, der beim Server
/// nichts außer Mitteilungen lesen darf.
class PhoneNotices {
  PhoneNotices({bool? supported})
    : supported =
          supported ??
          (Platform.isAndroid &&
              !Platform.environment.containsKey('FLUTTER_TEST'));

  static const channel = MethodChannel('jobradar/mitteilungen');

  /// Feste Texte der Android-Seite. Jede Art hat ihren eigenen Kanal und lässt
  /// sich in den Einstellungen von Android einzeln abschalten.
  static const _texts = <String, Object>{
    'app': 'Jobradar',
    'locked': 'Neue Mitteilung',
    'onTitle': 'Benachrichtigungen sind an',
    'onText': 'Ab jetzt meldet sich Jobradar hier.',
    'channels': <String, String>{
      'jobs': 'Neue Stellen',
      'problems': 'Suchlauf fehlgeschlagen',
    },
  };

  final bool supported;

  /// Ob dieses Handy sich selbst meldet.
  final ValueNotifier<bool> on = ValueNotifier(false);

  Future<T?> _call<T>(String method, [Map<String, Object?>? arguments]) async {
    if (!supported) return null;
    try {
      return await channel.invokeMethod<T>(method, arguments);
    } on PlatformException {
      return null;
    } on MissingPluginException {
      return null;
    }
  }

  Future<void> load() async {
    on.value = await _call<bool>('isOn') ?? false;
  }

  /// Fragt bei Android nach der Erlaubnis; ohne Antwort gilt sie als verweigert.
  Future<bool> askPermission() async =>
      await _call<bool>('askPermission') ?? false;

  Future<void> turnOn({
    required String url,
    required String token,
    required int after,
  }) async {
    await _call<void>('turnOn', {
      'urls': [url],
      'token': token,
      'after': after,
      'texts': _texts,
    });
    await load();
  }

  Future<void> turnOff() async {
    await _call<void>('turnOff');
    await load();
  }

  Future<void> setUrl(String url) => _call<void>('setUrls', {
    'urls': [url],
  });

  Future<void> openSettings() => _call<void>('openSettings');

  /// Ruft [onTarget] mit der Seite auf, zu der eine angetippte Mitteilung führt,
  /// beim Start der App und während sie läuft.
  Future<void> listen(void Function(String target) onTarget) async {
    if (!supported) return;
    Future<void> take() async {
      final target = await _call<String>('takeTarget');
      if (target != null && target.isNotEmpty) onTarget(target);
    }

    channel.setMethodCallHandler((call) async {
      if (call.method == 'opened') await take();
    });
    await take();
  }

  /// Gegenstück zu [listen].
  void stopListening() {
    if (supported) channel.setMethodCallHandler(null);
  }
}
