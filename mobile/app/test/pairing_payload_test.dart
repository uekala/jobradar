import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:jobradar_mobile/core/pairing_payload.dart';

String code({
  Object? type = 'jobradar-pairing',
  Object? version = 1,
  Object? url = 'http://tower.example.ts.net:8096',
  Object? secret = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQ_-',
}) => jsonEncode(<String, Object?>{
  'type': type,
  'version': version,
  'server_url': url,
  'pairing_secret': secret,
});

void main() {
  test('liest einen gültigen Kopplungscode', () {
    final payload = PairingPayload.fromRawValue('  ${code()}\n');
    expect(payload.serverUrl, 'http://tower.example.ts.net:8096');
    expect(payload.pairingSecret, hasLength(45));
  });

  test('kürzt die Adresse auf Schema, Host und Port', () {
    final payload = PairingPayload.fromRawValue(
      code(url: 'https://Jobradar.Example.ts.net/'),
    );
    expect(payload.serverUrl, 'https://jobradar.example.ts.net');
  });

  test('lehnt fremde und unvollständige Codes ab', () {
    for (final raw in <String>[
      'kein json',
      '[]',
      code(type: 'stichtag-pairing'),
      code(version: 2),
      code(secret: 'zu-kurz'),
      code(secret: null),
      code(url: null),
    ]) {
      expect(
        () => PairingPayload.fromRawValue(raw),
        throwsFormatException,
        reason: raw,
      );
    }
  });

  test('lehnt Adressen mit Pfad, Abfrage oder Zugangsdaten ab', () {
    for (final url in <String>[
      'tower:8096',
      'ftp://tower',
      'http://tower/pfad',
      'http://nutzer:passwort@tower',
      'http://tower?x=1',
      'http://tower#teil',
    ]) {
      expect(() => normalizeServerUrl(url), throwsFormatException, reason: url);
    }
  });
}
