import 'dart:convert';

/// Prüft die Serveradresse: http oder https, ohne Pfad, Abfrage oder Zugangsdaten.
///
/// Jobradar läuft im Heimnetz oder hinter dem eigenen VPN oft ohne Zertifikat,
/// deshalb ist auch http erlaubt.
String normalizeServerUrl(String value) {
  final uri = Uri.tryParse(value.trim());
  final scheme = uri?.scheme.toLowerCase();
  if (uri == null ||
      (scheme != 'http' && scheme != 'https') ||
      uri.host.isEmpty ||
      uri.userInfo.isNotEmpty ||
      uri.hasQuery ||
      uri.hasFragment ||
      (uri.path.isNotEmpty && uri.path != '/')) {
    throw const FormatException(
      'Die Serveradresse muss mit http:// oder https:// beginnen und darf keinen Pfad haben.',
    );
  }
  return uri.origin;
}

/// Einmaliger Kopplungscode aus der Jobradar-Oberfläche (Einrichtung → Handy-App).
class PairingPayload {
  const PairingPayload({required this.serverUrl, required this.pairingSecret});

  static const type = 'jobradar-pairing';
  static const version = 1;

  final String serverUrl;
  final String pairingSecret;

  factory PairingPayload.fromRawValue(String rawValue) {
    dynamic decoded;
    try {
      decoded = jsonDecode(rawValue.trim());
    } on FormatException {
      throw const FormatException('Das ist kein Jobradar-Kopplungscode.');
    }
    if (decoded is! Map ||
        decoded['type'] != type ||
        decoded['version'] != version) {
      throw const FormatException(
        'Dieser Code wird von Jobradar nicht unterstützt.',
      );
    }
    final serverUrl = decoded['server_url'];
    final secret = decoded['pairing_secret'];
    if (serverUrl is! String ||
        secret is! String ||
        !RegExp(r'^[A-Za-z0-9_-]{43,128}$').hasMatch(secret)) {
      throw const FormatException(
        'Der Kopplungscode ist unvollständig oder ungültig.',
      );
    }
    return PairingPayload(
      serverUrl: normalizeServerUrl(serverUrl),
      pairingSecret: secret,
    );
  }
}
