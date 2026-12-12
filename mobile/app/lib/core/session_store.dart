import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';

class Session {
  const Session({
    required this.serverUrl,
    required this.token,
    required this.deviceName,
  });

  /// Adresse, unter der das Handy den Jobradar erreicht.
  final String serverUrl;
  final String token;
  final String deviceName;

  Session withServerUrl(String value) =>
      Session(serverUrl: value, token: token, deviceName: deviceName);

  String toStoredJson() => jsonEncode(<String, String>{
    'server_url': serverUrl,
    'token': token,
    'device_name': deviceName,
  });

  static Session? fromStoredJson(String encoded) {
    try {
      final data = jsonDecode(encoded);
      if (data is! Map) return null;
      final serverUrl = data['server_url'];
      final token = data['token'];
      if (serverUrl is! String || token is! String || token.isEmpty) {
        return null;
      }
      final name = data['device_name'];
      return Session(
        serverUrl: serverUrl,
        token: token,
        deviceName: name is String ? name : '',
      );
    } on FormatException {
      return null;
    }
  }
}

abstract interface class SessionStore {
  Future<Session?> read();

  Future<void> write(Session session);

  Future<void> clear();
}

/// Legt Serveradresse und Gerätetoken im Schlüsselspeicher des Handys ab.
class SecureSessionStore implements SessionStore {
  SecureSessionStore({FlutterSecureStorage? storage})
    : _storage = storage ?? const FlutterSecureStorage();

  static const _key = 'jobradar.mobile.session.v1';

  final FlutterSecureStorage _storage;

  @override
  Future<Session?> read() async {
    final encoded = await _storage.read(key: _key);
    if (encoded == null) return null;
    return Session.fromStoredJson(encoded);
  }

  @override
  Future<void> write(Session session) =>
      _storage.write(key: _key, value: session.toStoredJson());

  @override
  Future<void> clear() => _storage.delete(key: _key);
}

/// Für Tests.
class InMemorySessionStore implements SessionStore {
  InMemorySessionStore([this._session]);

  Session? _session;

  @override
  Future<Session?> read() async => _session;

  @override
  Future<void> write(Session session) async {
    _session = session;
  }

  @override
  Future<void> clear() async {
    _session = null;
  }
}
