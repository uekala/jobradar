import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jobradar_mobile/core/api.dart';
import 'package:jobradar_mobile/core/app_store.dart';
import 'package:jobradar_mobile/core/phone_notices.dart';
import 'package:jobradar_mobile/core/session_store.dart';
import 'package:jobradar_mobile/main.dart';
import 'package:material_ui/material_ui.dart';

import 'app_test.dart' show FakeApi, sampleJobs, session;

/// Die Android-Seite, nachgestellt.
class _Phone {
  _Phone(WidgetTester tester, {this.allowed = true, this.target}) {
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(PhoneNotices.channel, (call) async {
      calls.add(call);
      switch (call.method) {
        case 'isOn':
          return on;
        case 'askPermission':
          return allowed;
        case 'takeTarget':
          final value = target;
          target = null;
          return value;
        case 'turnOn':
          on = true;
        case 'turnOff':
          on = false;
      }
      return null;
    });
    addTearDown(
      () => messenger.setMockMethodCallHandler(PhoneNotices.channel, null),
    );
  }

  final bool allowed;
  String? target;
  bool on = false;
  final calls = <MethodCall>[];

  Iterable<MethodCall> named(String method) =>
      calls.where((call) => call.method == method);
}

class _OldServer extends FakeApi {
  _OldServer() : super(sampleJobs());

  @override
  Future<Map<String, dynamic>> switchNotices(bool enabled) async =>
      throw const ApiException('Not Found', status: 404);
}

Future<AppStore> _start(WidgetTester tester, FakeApi api) async {
  tester.view.physicalSize = const Size(800, 3000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final store = AppStore(
    sessionStore: InMemorySessionStore(session),
    apiFactory: (_, _) => api,
    notices: PhoneNotices(supported: true),
  );
  await tester.pumpWidget(JobradarApp(store: store));
  await tester.pumpAndSettle();
  return store;
}

Future<void> _toggle(WidgetTester tester) async {
  await tester.tap(find.byType(SwitchListTile));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('das Handy übernimmt und gibt wieder ab', (tester) async {
    final phone = _Phone(tester);
    final api = FakeApi(sampleJobs());
    final store = await _start(tester, api);
    await tester.tap(find.byIcon(Icons.tune));
    await tester.pumpAndSettle();
    await _toggle(tester);
    expect(phone.on, isTrue);
    final sent = phone.named('turnOn').single.arguments as Map;
    expect(sent['urls'], [session.serverUrl]);
    expect(sent['token'], 'n-token');
    expect(sent['after'], 7);
    await tester.tap(find.text('Arten und Töne'));
    expect(phone.named('openSettings'), hasLength(1));

    await store.changeServerUrl('http://anders:8096');
    expect(
      (phone.named('setUrls').single.arguments as Map)['urls'],
      ['http://anders:8096'],
    );
    await tester.pumpAndSettle();
    await _toggle(tester);
    expect(phone.on, isFalse);
    expect(api.noticeCalls, [true, false]);
  });

  testWidgets('ohne Erlaubnis oder mit altem Server bleibt es aus', (
    tester,
  ) async {
    final phone = _Phone(tester, allowed: false);
    final api = FakeApi(sampleJobs());
    await _start(tester, api);
    await tester.tap(find.byIcon(Icons.tune));
    await tester.pumpAndSettle();
    await _toggle(tester);
    expect(phone.on, isFalse);
    expect(api.noticeCalls, isEmpty);

    await tester.pumpWidget(const SizedBox());
    final second = _Phone(tester);
    await _start(tester, _OldServer());
    await tester.tap(find.byIcon(Icons.tune));
    await tester.pumpAndSettle();
    await _toggle(tester);
    expect(second.on, isFalse);
    expect(find.textContaining('0.11.0'), findsOneWidget);
  });

  testWidgets('ein Tipp auf die Mitteilung öffnet die Stelle', (tester) async {
    _Phone(tester, target: 'job:b');
    await _start(tester, FakeApi(sampleJobs()));
    expect(find.text('Zielposition im Titel'), findsOneWidget);
    expect(find.text('Account Manager'), findsWidgets);
  });

  testWidgets('mit der Kopplung enden die Mitteilungen', (tester) async {
    final phone = _Phone(tester)..on = true;
    final store = await _start(tester, FakeApi(sampleJobs()));
    expect(store.notices.on.value, isTrue);
    await store.unpair();
    await tester.pumpAndSettle();
    expect(phone.on, isFalse);
  });
}
