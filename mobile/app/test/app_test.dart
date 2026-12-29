import 'package:flutter_test/flutter_test.dart';
import 'package:jobradar_mobile/core/api.dart';
import 'package:jobradar_mobile/core/app_store.dart';
import 'package:jobradar_mobile/core/models.dart';
import 'package:jobradar_mobile/core/session_store.dart';
import 'package:jobradar_mobile/main.dart';
import 'package:material_ui/material_ui.dart';

/// Server im Speicher mit den Aufrufen, die die App braucht.
class FakeApi implements JobradarApi {
  FakeApi(this.items);

  final List<Json> items;
  Json profileData = <String, dynamic>{'location': 'Krefeld', 'radius_km': 50};
  final List<Json> ruleItems = <Json>[];
  final List<Json> sourceItems = <Json>[];
  int searches = 0;
  bool unpaired = false;
  bool loggedOut = false;
  final noticeCalls = <bool>[];

  void _check() {
    if (unpaired) {
      throw const ApiException('Dieses Handy ist nicht mehr gekoppelt.', status: 401);
    }
  }

  Json _find(String id) => items.firstWhere((job) => job['id'] == id);

  @override
  Future<Json> pair(String pairingSecret, String deviceName) async =>
      <String, dynamic>{'token': 'token', 'device_id': 'd1'};

  @override
  Future<Json> overview() async {
    _check();
    final counts = <String, dynamic>{};
    for (final job in items) {
      final status = str(job['status']);
      counts[status] = intOf(counts[status]) + 1;
    }
    return <String, dynamic>{
      'jobs_total': items.length,
      'jobs_by_status': counts,
      'average_score': 61.5,
      'latest_run': null,
    };
  }

  @override
  Future<List<Json>> jobs(String sort) async {
    _check();
    return [
      for (final job in items)
        if (job['hidden'] == null) Map<String, dynamic>.from(job),
    ];
  }

  @override
  Future<List<Json>> hiddenJobs(String sort) async {
    _check();
    return [
      for (final job in items)
        if (job['hidden'] != null) Map<String, dynamic>.from(job),
    ];
  }

  @override
  Future<List<Json>> jobsWithStatus(String status) async {
    _check();
    return [
      for (final job in items)
        if (job['status'] == status) Map<String, dynamic>.from(job),
    ];
  }

  @override
  Future<Json> job(String id) async {
    _check();
    return <String, dynamic>{
      ..._find(id),
      'score_breakdown': [
        <String, dynamic>{
          'label': 'Zielposition im Titel',
          'points': 30,
          'detail': 'Systemadministrator',
        },
      ],
      'status_history': <dynamic>[],
    };
  }

  @override
  Future<Json> updateJob(String id, {String? status, String? notes}) async {
    _check();
    final job = _find(id);
    if (status != null) {
      job['status'] = status;
      job['status_changed_at'] = DateTime.now().toUtc().toIso8601String();
      // Wie am Server: Ausgeblendet ist nur, was den Status „neu“ hat.
      job['hidden'] = status == 'neu' ? job['reason'] : null;
    }
    if (notes != null) job['notes'] = notes;
    return job;
  }

  @override
  Future<Json> runSearch() async {
    _check();
    searches++;
    final fresh = <String, dynamic>{
      'id': 'neu-$searches',
      'title': 'Plattform-Ingenieur',
      'company': 'Rechenzentrum',
      'location': 'Duisburg',
      'score': 77,
      'status': 'neu',
    };
    items.add(fresh);
    return <String, dynamic>{
      'run': <String, dynamic>{'status': 'success'},
      'errors': <dynamic>[],
      'new_jobs': [fresh],
    };
  }

  @override
  Future<List<Json>> runs() async => <Json>[];

  @override
  Future<Json> schedule() async => <String, dynamic>{'search_time': '06:30'};

  @override
  Future<Json> profile() async {
    _check();
    return profileData;
  }

  @override
  Future<void> saveProfile(Json data) async {
    profileData = data;
  }

  @override
  Future<List<Json>> rules() async => ruleItems;

  @override
  Future<void> saveRule(String id, Json data) async {
    ruleItems
      ..removeWhere((rule) => rule['id'] == id)
      ..add(<String, dynamic>{'id': id, 'data': data});
  }

  @override
  Future<void> deleteRule(String id) async {
    ruleItems.removeWhere((rule) => rule['id'] == id);
  }

  @override
  Future<Json> sources() async => <String, dynamic>{
    'items': sourceItems,
    'supported': ['arbeitsagentur', 'karriere-nrw'],
  };

  @override
  Future<void> saveSource(String id, Json payload) async {
    sourceItems
      ..removeWhere((source) => source['id'] == id)
      ..add(<String, dynamic>{
        ...payload,
        'id': id,
        'searchable': payload['source_type'] == 'api',
      });
  }

  @override
  Future<void> deleteSource(String id) async {
    sourceItems.removeWhere((source) => source['id'] == id);
  }

  @override
  Future<Json> switchNotices(bool enabled) async {
    _check();
    noticeCalls.add(enabled);
    return <String, dynamic>{
      'enabled': enabled,
      if (enabled) ...{'token': 'n-token', 'after': 7},
    };
  }

  @override
  Future<void> logout() async {
    loggedOut = true;
  }
}

/// Drückt einen Knopf unabhängig davon, ob er gerade im Bild liegt.
Future<void> press(WidgetTester tester, String label) async {
  final button = find.ancestor(
    of: find.text(label),
    matching: find.byWidgetPredicate((widget) => widget is ButtonStyleButton),
  );
  tester.widget<ButtonStyleButton>(button.first).onPressed!();
  await tester.pumpAndSettle();
}

const session = Session(
  serverUrl: 'http://tower.example.ts.net:8096',
  token: 'token',
  deviceName: 'Testhandy',
);

List<Json> sampleJobs() => <Json>[
  <String, dynamic>{
    'id': 'a',
    'title': 'Systemadministrator Linux',
    'company': 'Stadtwerke',
    'location': 'Krefeld',
    'source': 'arbeitsagentur',
    'score': 82,
    'status': 'neu',
    'notes': '',
  },
  <String, dynamic>{
    'id': 'b',
    'title': 'Account Manager',
    'company': 'Beispiel AG',
    'location': 'Köln',
    'source': 'arbeitsagentur',
    'score': 41,
    'status': 'neu',
    'notes': '',
  },
];

Future<AppStore> start(WidgetTester tester, FakeApi api) async {
  final store = AppStore(
    sessionStore: InMemorySessionStore(session),
    apiFactory: (_, _) => api,
  );
  await tester.pumpWidget(JobradarApp(store: store));
  await tester.pumpAndSettle();
  return store;
}

void main() {
  testWidgets('ohne Kopplung erscheint der Kopplungsbildschirm', (tester) async {
    final store = AppStore(sessionStore: InMemorySessionStore());
    await tester.pumpWidget(JobradarApp(store: store));
    await tester.pumpAndSettle();
    expect(find.text('QR-Code scannen'), findsOneWidget);
  });

  testWidgets('gekoppelt zeigt die Liste neue Stellen mit Schnellknöpfen', (
    tester,
  ) async {
    final api = FakeApi(sampleJobs());
    await start(tester, api);
    expect(find.text('Systemadministrator Linux'), findsOneWidget);
    expect(find.text('Account Manager'), findsOneWidget);
    expect(find.text('2 Treffer'), findsOneWidget);
    expect(find.text('82'), findsOneWidget);

    // „Merken“ setzt den Status; die Stelle verlässt die Liste der neuen.
    await press(tester, 'Merken');
    expect(api.items.first['status'], 'gemerkt');
    expect(find.text('Systemadministrator Linux'), findsNothing);
    expect(find.text('1 Treffer'), findsOneWidget);

    // „Rückgängig“ holt sie zurück.
    await tester.tap(find.text('Rückgängig'));
    await tester.pumpAndSettle();
    expect(api.items.first['status'], 'neu');
    expect(find.text('Systemadministrator Linux'), findsOneWidget);
  });

  testWidgets('die Suche im Kopf filtert die Liste', (tester) async {
    await start(tester, FakeApi(sampleJobs()));
    await tester.enterText(find.byType(TextField).first, 'köln');
    await tester.pumpAndSettle();
    expect(find.text('Account Manager'), findsOneWidget);
    expect(find.text('Systemadministrator Linux'), findsNothing);
    expect(find.text('1 Treffer'), findsOneWidget);
  });

  testWidgets('Ausgeblendetes steht nur im eigenen Filter und lässt sich merken', (
    tester,
  ) async {
    final jobs = sampleJobs();
    jobs.last['reason'] = jobs.last['hidden'] = 'offline';
    jobs.last['offline_at'] = '2026-12-20T05:00:00+00:00';
    final api = FakeApi(jobs);
    await start(tester, api);
    expect(find.text('Account Manager'), findsNothing);

    await tester.tap(find.text('Neu').first);
    await tester.pumpAndSettle();
    await tester.tap(find.text('Ausgeblendet (1)').last);
    await tester.pumpAndSettle();
    expect(find.text('Account Manager'), findsOneWidget);
    expect(find.textContaining('Neu · Anzeige offline'), findsOneWidget);
    expect(find.text('Systemadministrator Linux'), findsNothing);

    await press(tester, 'Merken');
    expect(api.items.last['status'], 'gemerkt');
    expect(find.text('Nichts ausgeblendet.'), findsOneWidget);

    // Der vorherige Status ist auch bei ausgeblendeten Stellen bekannt.
    await tester.tap(find.text('Rückgängig'));
    await tester.pumpAndSettle();
    expect(api.items.last['status'], 'neu');
    expect(find.text('Account Manager'), findsOneWidget);
  });

  testWidgets('Frist und Offline-Vermerk stehen bei Gemerktem und im Detail', (
    tester,
  ) async {
    final jobs = sampleJobs();
    jobs.first['status'] = 'gemerkt';
    jobs.first['offline_at'] = '2026-12-20T12:00:00+00:00';
    jobs.first['application_deadline'] = '2020-01-31';
    await start(tester, FakeApi(jobs));
    await tester.tap(find.byIcon(Icons.assignment_turned_in_outlined));
    await tester.pumpAndSettle();
    expect(find.textContaining('Gemerkt · Anzeige offline'), findsOneWidget);
    expect(find.text('Frist abgelaufen am 31.01.2020'), findsOneWidget);

    await tester.tap(find.text('Systemadministrator Linux'));
    await tester.pumpAndSettle();
    expect(
      find.textContaining('Anzeige offline, festgestellt am 20.12.2026'),
      findsOneWidget,
    );
    expect(find.text('Frist abgelaufen am 31.01.2020'), findsOneWidget);
  });

  testWidgets('Bewerbungen zeigen Gemerktes und führen zum nächsten Schritt', (
    tester,
  ) async {
    final jobs = sampleJobs();
    jobs.first['status'] = 'gemerkt';
    jobs.first['status_changed_at'] = '2026-12-01T10:00:00+00:00';
    final api = FakeApi(jobs);
    await start(tester, api);
    await tester.tap(find.byIcon(Icons.assignment_turned_in_outlined));
    await tester.pumpAndSettle();
    expect(find.text('Gemerkt (1)'), findsOneWidget);
    expect(find.text('Systemadministrator Linux'), findsOneWidget);
    expect(find.textContaining('Gemerkt am 01.12.2026'), findsOneWidget);

    await press(tester, 'Beworben');
    expect(api.items.first['status'], 'beworben');
    expect(find.text('Beworben (1)'), findsOneWidget);
    expect(find.text('Gemerkt (0)'), findsOneWidget);
  });

  testWidgets('die Detailseite zeigt die Bewertung und speichert Notizen', (
    tester,
  ) async {
    final api = FakeApi(sampleJobs());
    await start(tester, api);
    await tester.tap(find.text('Systemadministrator Linux'));
    await tester.pumpAndSettle();
    expect(find.text('Zielposition im Titel'), findsOneWidget);
    expect(find.text('+30 Pkt.'), findsOneWidget);

    await tester.enterText(find.byType(TextField).first, 'Am Montag anrufen');
    await tester.pumpAndSettle();
    await press(tester, 'Speichern');
    expect(api.items.first['notes'], 'Am Montag anrufen');
    expect(find.text('Stelle'), findsNothing);
  });

  testWidgets('ein Suchlauf zeigt die neuen Stellen', (tester) async {
    final api = FakeApi(sampleJobs());
    await start(tester, api);
    await tester.tap(find.byIcon(Icons.travel_explore));
    await tester.pumpAndSettle();
    expect(find.text('Täglicher Suchlauf um 06:30 Uhr.'), findsOneWidget);

    await press(tester, 'Suche starten');
    expect(api.searches, 1);
    expect(find.text('Suchlauf beendet: 1 neue Stelle'), findsOneWidget);
    expect(find.text('Plattform-Ingenieur'), findsOneWidget);
  });

  testWidgets('die Einrichtung legt eine Regel an', (tester) async {
    final api = FakeApi(sampleJobs());
    await start(tester, api);
    await tester.tap(find.byIcon(Icons.tune));
    await tester.pumpAndSettle();
    expect(find.textContaining('Krefeld'), findsOneWidget);
    // Die Regeln stehen unter Suchprofil und Quellen, also erst dorthin blättern.
    await tester.scrollUntilVisible(
      find.text('Noch keine Bewertungsregeln angelegt.'),
      200,
      scrollable: find.byType(Scrollable).first,
    );
    expect(find.text('Noch keine Bewertungsregeln angelegt.'), findsOneWidget);

    await press(tester, 'Regel hinzufügen');
    await tester.enterText(find.byType(TextField).at(0), 'Linux Erfahrung');
    await tester.enterText(find.byType(TextField).at(1), 'linux\nrhel');
    await press(tester, 'Speichern');
    expect(api.ruleItems.single['id'], 'linux-erfahrung');
    final data = jsonOf(api.ruleItems.single['data']);
    expect(data['terms'], ['linux', 'rhel']);
    expect(data['weight'], 10);
    expect(data.containsKey('scope'), isFalse);
    expect(find.text('Linux Erfahrung'), findsOneWidget);
  });

  testWidgets('eine entzogene Kopplung führt zurück zum Koppeln', (
    tester,
  ) async {
    final api = FakeApi(sampleJobs());
    final store = await start(tester, api);
    api.unpaired = true;
    await store.refresh();
    await tester.pumpAndSettle();
    expect(store.paired, isFalse);
    expect(find.text('QR-Code scannen'), findsOneWidget);
    expect(find.textContaining('Die Kopplung gilt nicht mehr'), findsOneWidget);
  });
}
