import 'package:flutter/foundation.dart';

import 'api.dart';
import 'models.dart';
import 'pairing_payload.dart';
import 'phone_notices.dart';
import 'session_store.dart';

typedef ApiFactory = JobradarApi Function(String serverUrl, String? token);

/// Hält Kopplung, Stellen und Übersicht und reicht Änderungen an den Server weiter.
class AppStore extends ChangeNotifier {
  AppStore({
    required this.sessionStore,
    ApiFactory? apiFactory,
    PhoneNotices? notices,
  }) : notices = notices ?? PhoneNotices(),
       _apiFactory =
           apiFactory ??
           ((serverUrl, token) =>
               HttpJobradarApi(serverUrl: serverUrl, token: token));

  final SessionStore sessionStore;

  /// Mitteilungen, die dieses Handy selbst zeigt.
  final PhoneNotices notices;
  final ApiFactory _apiFactory;

  Session? session;
  bool ready = false;
  bool loading = false;
  bool loadedOnce = false;
  String? error;

  /// Hinweis auf dem Kopplungsbildschirm, etwa nach einer entzogenen Kopplung.
  String? pairingNotice;

  Json overview = <String, dynamic>{};
  List<Json> jobs = <Json>[];

  /// Vom Server ausgeblendet: offline, doppelt oder unter den Mindestpunkten.
  List<Json> hiddenJobs = <Json>[];
  String sort = 'score';

  /// Gemerkt, Beworben und Absage, jeweils zuletzt geänderte zuerst.
  Map<String, List<Json>> pipeline = <String, List<Json>>{};

  bool searching = false;

  /// Ergebnis des letzten in der App gestarteten Suchlaufs.
  Json? lastSearch;

  JobradarApi? _api;

  bool get paired => session != null;

  /// Zugriff auf die Schnittstelle für die Einrichtungsseiten.
  JobradarApi get api {
    final current = session!;
    return _api ??= _apiFactory(current.serverUrl, current.token);
  }

  int get pipelineCount =>
      (pipeline['gemerkt']?.length ?? 0) + (pipeline['beworben']?.length ?? 0);

  Future<void> init() async {
    try {
      session = await sessionStore.read();
    } on Object {
      session = null;
    }
    await notices.load();
    ready = true;
    notifyListeners();
    if (paired) await refresh();
  }

  /// Beim Zurückkehren in die App den Stand auffrischen.
  Future<void> resume() async {
    if (paired && !loading && !searching) await refresh();
  }

  Future<void> pair(PairingPayload payload, String deviceName) async {
    final client = _apiFactory(payload.serverUrl, null);
    final result = await client.pair(payload.pairingSecret, deviceName);
    final token = result['token'];
    if (token is! String || token.isEmpty) {
      throw const ApiException('Der Server hat kein Token geliefert.');
    }
    final created = Session(
      serverUrl: payload.serverUrl,
      token: token,
      deviceName: deviceName,
    );
    await sessionStore.write(created);
    session = created;
    _api = null;
    pairingNotice = null;
    notifyListeners();
    await refresh();
  }

  /// Trägt eine andere Adresse für denselben Server ein.
  Future<void> changeServerUrl(String value) async {
    final current = session;
    if (current == null) return;
    final updated = current.withServerUrl(normalizeServerUrl(value));
    await sessionStore.write(updated);
    session = updated;
    _api = null;
    await notices.setUrl(updated.serverUrl);
    notifyListeners();
    await refresh();
  }

  /// Schaltet die Mitteilungen dieses Handys um. Gibt einen Hinweis zurück, wenn
  /// es nicht geklappt hat.
  Future<String?> setNotices(bool enabled) async {
    final current = session;
    if (current == null) return null;
    try {
      final answer = await guard((api) => api.switchNotices(enabled));
      if (enabled) {
        await notices.turnOn(
          url: current.serverUrl,
          token: str(answer['token']),
          after: intOf(answer['after']),
        );
      } else {
        await notices.turnOff();
      }
      return null;
    } on ApiException catch (e) {
      return e.status == 404 || e.status == 405
          ? 'Dieser Jobradar-Server kann das noch nicht. Aktualisiere ihn auf 0.11.0 oder neuer.'
          : e.message;
    }
  }

  Future<void> unpair() async {
    try {
      await api.logout();
    } on ApiException {
      // Ohne Verbindung bleibt das Token auf dem Server; es lässt sich dort entfernen.
    }
    await _forget();
    notifyListeners();
  }

  Future<void> _forget({String? notice}) async {
    await sessionStore.clear();
    // Mit der Kopplung endet am Server auch der Schlüssel für Mitteilungen.
    await notices.turnOff();
    session = null;
    _api = null;
    overview = <String, dynamic>{};
    jobs = <Json>[];
    hiddenJobs = <Json>[];
    pipeline = <String, List<Json>>{};
    lastSearch = null;
    loadedOnce = false;
    error = null;
    pairingNotice = notice;
  }

  /// Wahr, wenn der Fehler die Kopplung beendet hat.
  Future<bool> _handle(ApiException e) async {
    if (e.status == 401) {
      await _forget(
        notice:
            'Die Kopplung gilt nicht mehr. Erzeuge in Jobradar unter Einrichtung → Handy-App einen neuen Code.',
      );
      return true;
    }
    error = e.message;
    return false;
  }

  Future<void> refresh() async {
    if (!paired || loading) return;
    loading = true;
    notifyListeners();
    try {
      final client = api;
      final results = await Future.wait<dynamic>([
        client.overview(),
        client.jobs(sort),
        client.hiddenJobs(sort),
        for (final status in pipelineStatuses) client.jobsWithStatus(status),
      ]);
      overview = results[0] as Json;
      jobs = results[1] as List<Json>;
      hiddenJobs = results[2] as List<Json>;
      pipeline = <String, List<Json>>{
        for (var i = 0; i < pipelineStatuses.length; i++)
          pipelineStatuses[i]: results[i + 3] as List<Json>,
      };
      loadedOnce = true;
      error = null;
    } on ApiException catch (e) {
      await _handle(e);
    } finally {
      loading = false;
      notifyListeners();
    }
  }

  Future<void> setSort(String value) async {
    if (value == sort) return;
    sort = value;
    await refresh();
  }

  void clearError() {
    error = null;
    notifyListeners();
  }

  /// Setzt den Status einer Stelle. Gibt den vorherigen Status zurück, wenn es
  /// geklappt hat, sonst null.
  Future<String?> setStatus(String id, String status) async {
    if (!paired) return null;
    String? previous;
    for (final job in <Json>[
      ...jobs,
      ...hiddenJobs,
      ...pipeline.values.expand((e) => e),
    ]) {
      if (job['id'] == id) previous = str(job['status']);
    }
    try {
      await api.updateJob(id, status: status);
    } on ApiException catch (e) {
      await _handle(e);
      notifyListeners();
      return null;
    }
    // Der Server rechnet nach einer Rückmeldung die Punkte ähnlicher Stellen neu.
    await refresh();
    return previous ?? '';
  }

  /// Speichert Status und Notiz aus der Detailansicht.
  Future<bool> saveJob(String id, {String? status, String? notes}) async {
    if (!paired) return false;
    try {
      await api.updateJob(id, status: status, notes: notes);
    } on ApiException catch (e) {
      await _handle(e);
      notifyListeners();
      return false;
    }
    await refresh();
    return true;
  }

  /// Startet einen Suchlauf und lädt danach alles neu.
  Future<void> runSearch() async {
    if (!paired || searching) return;
    searching = true;
    error = null;
    notifyListeners();
    try {
      lastSearch = await api.runSearch();
    } on ApiException catch (e) {
      final gone = await _handle(e);
      if (!gone && e.status == 409) {
        error = 'Es läuft bereits ein Suchlauf. Lade in ein paar Minuten neu.';
      }
    } finally {
      searching = false;
      notifyListeners();
    }
    await refresh();
  }

  /// Führt einen Aufruf der Einrichtungsseiten aus und fängt eine beendete
  /// Kopplung ab. Andere Fehler gehen an den Aufrufer.
  Future<T> guard<T>(Future<T> Function(JobradarApi api) action) async {
    try {
      return await action(api);
    } on ApiException catch (e) {
      if (e.status == 401) {
        await _handle(e);
        notifyListeners();
      }
      rethrow;
    }
  }
}
