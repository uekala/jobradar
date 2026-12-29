import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'models.dart';

class ApiException implements Exception {
  const ApiException(this.message, {this.status});

  final String message;
  final int? status;

  @override
  String toString() => message;
}

abstract interface class JobradarApi {
  Future<Json> pair(String pairingSecret, String deviceName);

  Future<Json> overview();

  /// Alle Stellen in Kurzform, in der gewünschten Sortierung.
  Future<List<Json>> jobs(String sort);

  /// Was der Server ausgeblendet hat, in Kurzform. Leer bei Servern vor 0.12.0.
  Future<List<Json>> hiddenJobs(String sort);

  /// Stellen eines Status, zuletzt geänderte zuerst.
  Future<List<Json>> jobsWithStatus(String status);

  Future<Json> job(String id);

  Future<Json> updateJob(String id, {String? status, String? notes});

  /// Startet einen Suchlauf und wartet auf sein Ende.
  Future<Json> runSearch();

  Future<List<Json>> runs();

  Future<Json> schedule();

  Future<Json> profile();

  Future<void> saveProfile(Json data);

  Future<List<Json>> rules();

  Future<void> saveRule(String id, Json data);

  Future<void> deleteRule(String id);

  /// `items` und `supported` wie von der Schnittstelle geliefert.
  Future<Json> sources();

  Future<void> saveSource(String id, Json payload);

  Future<void> deleteSource(String id);

  /// Schaltet die Mitteilungen dieses Handys am Server ein oder aus. Beim
  /// Einschalten kommen `token` und `after` für den Abruf im Hintergrund zurück.
  Future<Json> switchNotices(bool enabled);

  Future<void> logout();
}

/// Spricht mit dem Jobradar-Server. Weiterleitungen werden nicht verfolgt.
class HttpJobradarApi implements JobradarApi {
  HttpJobradarApi({required this.serverUrl, this.token}) {
    _client.connectionTimeout = _timeout;
  }

  static const _timeout = Duration(seconds: 15);

  /// Ein Suchlauf fragt alle Quellen nacheinander ab und dauert einige Minuten.
  static const _searchTimeout = Duration(minutes: 10);

  static const _pageSize = 200;

  final String serverUrl;
  final String? token;
  final HttpClient _client = HttpClient();

  @override
  Future<Json> pair(String pairingSecret, String deviceName) async => jsonOf(
    await _send(
      'POST',
      '/api/pair',
      body: <String, dynamic>{
        'pairing_secret': pairingSecret,
        'device_name': deviceName,
      },
    ),
  );

  @override
  Future<Json> overview() async => jsonOf(await _send('GET', '/api/overview'));

  @override
  Future<List<Json>> jobs(String sort) => _allJobs(sort);

  @override
  Future<List<Json>> hiddenJobs(String sort) async => <Json>[
    // Ältere Server kennen den Parameter nicht und liefern einfach alles.
    for (final job in await _allJobs(sort, hidden: true))
      if (str(job['hidden']).isNotEmpty) job,
  ];

  Future<List<Json>> _allJobs(String sort, {bool hidden = false}) async {
    final all = <Json>[];
    for (var offset = 0; offset < 5000; offset += _pageSize) {
      final page = jsonOf(
        await _send(
          'GET',
          '/api/jobs?compact=true&limit=$_pageSize&offset=$offset&sort=${Uri.encodeQueryComponent(sort)}${hidden ? '&hidden=true' : ''}',
        ),
      );
      final items = jsonList(page['items']);
      all.addAll(items);
      if (items.length < _pageSize || all.length >= intOf(page['total'])) {
        break;
      }
    }
    return all;
  }

  @override
  Future<List<Json>> jobsWithStatus(String status) async {
    final page = jsonOf(
      await _send(
        'GET',
        '/api/jobs?limit=$_pageSize&sort=status&status=${Uri.encodeQueryComponent(status)}',
      ),
    );
    return jsonList(page['items']);
  }

  @override
  Future<Json> job(String id) async =>
      jsonOf(await _send('GET', '/api/jobs/${Uri.encodeComponent(id)}'));

  @override
  Future<Json> updateJob(String id, {String? status, String? notes}) async =>
      jsonOf(
        await _send(
          'PATCH',
          '/api/jobs/${Uri.encodeComponent(id)}',
          body: <String, dynamic>{'status': ?status, 'notes': ?notes},
        ),
      );

  @override
  Future<Json> runSearch() async => jsonOf(
    await _send('POST', '/api/search/run', timeout: _searchTimeout),
  );

  @override
  Future<List<Json>> runs() async =>
      jsonList(jsonOf(await _send('GET', '/api/runs?limit=10'))['items']);

  @override
  Future<Json> schedule() async => jsonOf(await _send('GET', '/api/schedule'));

  @override
  Future<Json> profile() async =>
      jsonOf(jsonOf(await _send('GET', '/api/profile'))['data']);

  @override
  Future<void> saveProfile(Json data) async {
    await _send('PUT', '/api/profile', body: <String, dynamic>{'data': data});
  }

  @override
  Future<List<Json>> rules() async =>
      jsonList(jsonOf(await _send('GET', '/api/rules'))['items']);

  @override
  Future<void> saveRule(String id, Json data) async {
    await _send(
      'PUT',
      '/api/rules/${Uri.encodeComponent(id)}',
      body: <String, dynamic>{'data': data},
    );
  }

  @override
  Future<void> deleteRule(String id) async {
    await _send('DELETE', '/api/rules/${Uri.encodeComponent(id)}');
  }

  @override
  Future<Json> sources() async => jsonOf(await _send('GET', '/api/sources'));

  @override
  Future<void> saveSource(String id, Json payload) async {
    await _send(
      'PUT',
      '/api/sources/${Uri.encodeComponent(id)}',
      body: payload,
    );
  }

  @override
  Future<void> deleteSource(String id) async {
    await _send('DELETE', '/api/sources/${Uri.encodeComponent(id)}');
  }

  @override
  Future<Json> switchNotices(bool enabled) async => jsonOf(
    await _send(
      'PUT',
      '/api/notices',
      body: <String, dynamic>{'enabled': enabled},
    ),
  );

  @override
  Future<void> logout() async {
    await _send('DELETE', '/api/session');
  }

  Future<dynamic> _send(
    String method,
    String path, {
    Json? body,
    Duration timeout = _timeout,
  }) async {
    try {
      final request = await _client
          .openUrl(method, Uri.parse('$serverUrl$path'))
          .timeout(_timeout);
      request
        ..followRedirects = false
        ..headers.set(HttpHeaders.acceptHeader, 'application/json');
      final bearer = token;
      if (bearer != null) {
        request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $bearer');
      }
      if (body != null) {
        // Feste Länge statt Übertragung in Stücken: Das versteht jeder Server.
        final bytes = utf8.encode(jsonEncode(body));
        request.headers.contentType = ContentType.json;
        request.contentLength = bytes.length;
        request.add(bytes);
      }
      final response = await request.close().timeout(timeout);
      final text = await utf8.decoder.bind(response).join().timeout(timeout);
      dynamic decoded;
      try {
        decoded = text.isEmpty ? null : jsonDecode(text);
      } on FormatException {
        decoded = null;
      }
      final status = response.statusCode;
      if (status == 401) {
        throw const ApiException(
          'Dieses Handy ist nicht mehr gekoppelt.',
          status: 401,
        );
      }
      if (status < 200 || status >= 300) {
        final detail = decoded is Map ? decoded['detail'] : null;
        throw ApiException(
          detail is String && detail.isNotEmpty
              ? detail
              : 'Der Server hat mit Fehler $status geantwortet.',
          status: status,
        );
      }
      return decoded;
    } on SocketException {
      throw const ApiException(
        'Jobradar ist nicht erreichbar. Prüfe die Verbindung, zum Beispiel das VPN.',
      );
    } on TlsException {
      throw const ApiException(
        'Das Zertifikat des Servers konnte nicht geprüft werden.',
      );
    } on TimeoutException {
      throw const ApiException('Jobradar antwortet nicht.');
    } on HttpException {
      throw const ApiException('Die Verbindung wurde unterbrochen.');
    }
  }
}
