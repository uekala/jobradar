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

  test('nennt die Bewerbungsfrist nach Kalendertagen', () {
    Json due(String? date, [String status = 'neu']) => <String, dynamic>{
      'application_deadline': date,
      'status': status,
    };
    final now = DateTime(2027, 1, 12, 23, 30);
    expect(deadlineText(due('2027-01-31'), now), 'Frist: 31.01.2027');
    expect(deadlineText(due('2027-01-13'), now), 'Frist: 13.01.2027 (morgen)');
    // Der letzte Tag zählt noch.
    expect(deadlineText(due('2027-01-12'), now), 'Frist: 12.01.2027 (heute)');
    expect(
      deadlineText(due('2027-01-11'), now),
      'Frist abgelaufen am 11.01.2027',
    );
    expect(deadlineText(due(null), now), '');
    expect(deadlineText(due('bald'), now), '');
    expect(deadlineText(<String, dynamic>{}, now), '');
    // Über die Zeitumstellung hinweg.
    expect(deadlineDays(due('2027-03-29'), DateTime(2027, 3, 27, 12)), 2);

    expect(isDeadlineSoon(due('2027-01-19'), now), isTrue);
    expect(isDeadlineSoon(due('2027-01-20'), now), isFalse);
    expect(isDeadlineSoon(due('2027-01-11'), now), isFalse);
    expect(isDeadlineSoon(due('2027-01-13', 'gemerkt'), now), isTrue);
    expect(isDeadlineSoon(due('2027-01-13', 'beworben'), now), isFalse);
  });

  test('nennt den Grund, warum eine Stelle ausgeblendet ist', () {
    String note(String? hidden, [String? offline]) => visibilityNote(
      <String, dynamic>{'hidden': hidden, 'offline_at': offline},
    );
    expect(note(null), '');
    expect(note('dublette'), 'Doppelte Anzeige');
    expect(note('punkte'), 'Unter den Mindestpunkten');
    expect(note('offline', '2026-12-20T05:00:00Z'), 'Anzeige offline');
    expect(note(null, '2026-12-20T05:00:00Z'), 'Anzeige offline');
    expect(note('künftig'), 'Ausgeblendet');
    expect(visibilityNote(<String, dynamic>{}), '');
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
