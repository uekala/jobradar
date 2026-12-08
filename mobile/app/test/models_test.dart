import 'package:flutter_test/flutter_test.dart';
import 'package:jobradar_mobile/core/models.dart';

void main() {
  final jobs = <Json>[
    <String, dynamic>{
      'id': 'a',
      'title': 'Systemadministrator Linux',
      'company': 'Stadtwerke',
      'location': 'Krefeld',
      'score': 82,
      'status': 'neu',
    },
    <String, dynamic>{
      'id': 'b',
      'title': 'Account Manager',
      'company': 'Beispiel AG',
      'location': 'Köln',
      'score': 41,
      'status': 'verworfen',
    },
    <String, dynamic>{
      'id': 'c',
      'title': 'IT-Infrastruktur',
      'company': null,
      'location': 'Düsseldorf',
      'score': null,
      'status': 'neu',
    },
  ];

  test('filtert nach Text, Status und Mindest-Score', () {
    expect(filterJobs(jobs), hasLength(3));
    expect(filterJobs(jobs, query: 'köln').single['id'], 'b');
    expect(filterJobs(jobs, query: ' STADTWERKE ').single['id'], 'a');
    expect(filterJobs(jobs, status: 'neu'), hasLength(2));
    expect(filterJobs(jobs, status: 'neu', minScore: 55).single['id'], 'a');
    expect(filterJobs(jobs, query: 'gibt es nicht'), isEmpty);
  });

  test('jeder Status hat Schnellknöpfe mit bekanntem Ziel', () {
    for (final status in statusNames.keys) {
      final steps = nextSteps[status];
      expect(steps, isNotNull, reason: status);
      for (final step in steps!) {
        expect(statusNames.containsKey(step.status), isTrue);
        expect(step.status, isNot(status));
      }
    }
  });

  test('bildet technische IDs wie die Weboberfläche', () {
    expect(slug('  Linux Erfahrung '), 'linux-erfahrung');
    expect(slug('Öffentlicher Dienst & Größe'), 'oeffentlicher-dienst-groesse');
    expect(slug('!!!'), '');
  });

  test('markiert Bewerbungen nach 14 Tagen ohne Antwort', () {
    final now = DateTime.utc(2026, 12, 20, 12);
    Json job(String status, String at) => <String, dynamic>{
      'status': status,
      'status_changed_at': at,
    };
    expect(isStale(job('beworben', '2026-12-01T10:00:00+00:00'), now), isTrue);
    expect(isStale(job('beworben', '2026-12-10T10:00:00+00:00'), now), isFalse);
    expect(isStale(job('gemerkt', '2026-11-01T10:00:00+00:00'), now), isFalse);
    expect(isStale(<String, dynamic>{'status': 'beworben'}, now), isFalse);
  });

  test('liest Listen und Zahlen nachsichtig', () {
    expect(stringList(['a', ' b ', '', 3, null]), ['a', 'b']);
    expect(stringList('kein Array'), isEmpty);
    expect(linesOf('eins\n\n  zwei \n'), ['eins', 'zwei']);
    expect(intOf('12'), 12);
    expect(intOf(null, 7), 7);
    expect(intOrNull(49.6), 50);
    expect(intOrNull('49'), isNull);
    expect(deDate(null), '–');
  });

  test('fasst einen Suchlauf zusammen', () {
    expect(
      runSummary(<String, dynamic>{
        'status': 'partial',
        'jobs_found': 44,
        'jobs_new': 5,
      }),
      'Teilweise erfolgreich · 44 gefunden, 5 neu',
    );
    expect(
      statusCount(<String, dynamic>{
        'jobs_by_status': <String, dynamic>{'neu': 92},
      }, 'neu'),
      92,
    );
    expect(statusCount(<String, dynamic>{}, 'neu'), 0);
  });
}
