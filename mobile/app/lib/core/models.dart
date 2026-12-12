/// Hilfen rund um die Daten des Jobradar-Servers. Die App hält sie als
/// einfache JSON-Abbildungen, wie die Schnittstelle sie liefert.
typedef Json = Map<String, dynamic>;

const statusNames = <String, String>{
  'neu': 'Neu',
  'gemerkt': 'Gemerkt',
  'beworben': 'Beworben',
  'absage': 'Absage',
  'verworfen': 'Verworfen',
};

/// Ein Schnellknopf: Zielstatus und Beschriftung.
class NextStep {
  const NextStep(this.status, this.label);

  final String status;
  final String label;
}

/// Die nächsten Schritte je Status, wie in der Weboberfläche.
const nextSteps = <String, List<NextStep>>{
  'neu': [NextStep('gemerkt', 'Merken'), NextStep('verworfen', 'Verwerfen')],
  'gemerkt': [
    NextStep('beworben', 'Beworben'),
    NextStep('verworfen', 'Verwerfen'),
  ],
  'beworben': [
    NextStep('absage', 'Absage'),
    NextStep('gemerkt', 'Zurück zu Gemerkt'),
  ],
  'absage': [NextStep('beworben', 'Wieder offen')],
  'verworfen': [NextStep('neu', 'Wiederherstellen')],
};

const sortNames = <String, String>{
  'score': 'Beste Treffer zuerst',
  'neu': 'Neueste zuerst',
  'gesehen': 'Zuletzt gesehen',
  'ort': 'Ort A–Z',
};

const pipelineStatuses = <String>['gemerkt', 'beworben', 'absage'];

/// Ab so vielen Tagen ohne Antwort ist eine Bewerbung markiert.
const staleApplicationDays = 14;

String str(dynamic value) => value is String ? value : '';

int intOf(dynamic value, [int fallback = 0]) {
  if (value is int) return value;
  if (value is num) return value.round();
  if (value is String) return int.tryParse(value.trim()) ?? fallback;
  return fallback;
}

int? intOrNull(dynamic value) {
  if (value is int) return value;
  if (value is num) return value.round();
  return null;
}

Json jsonOf(dynamic value) =>
    value is Map ? Map<String, dynamic>.from(value) : <String, dynamic>{};

List<Json> jsonList(dynamic value) => <Json>[
  if (value is List)
    for (final item in value)
      if (item is Map) Map<String, dynamic>.from(item),
];

List<String> stringList(dynamic value) => <String>[
  if (value is List)
    for (final item in value)
      if (item is String && item.trim().isNotEmpty) item.trim(),
];

/// Eine Zeile pro Eintrag, leere Zeilen fallen weg.
List<String> linesOf(String text) => <String>[
  for (final line in text.split('\n'))
    if (line.trim().isNotEmpty) line.trim(),
];

DateTime? parseTime(dynamic value) {
  if (value is! String || value.isEmpty) return null;
  return DateTime.tryParse(value)?.toLocal();
}

String _two(int value) => value.toString().padLeft(2, '0');

/// `TT.MM.JJJJ` oder ein Strich, wenn nichts bekannt ist.
String deDate(dynamic value) {
  final time = parseTime(value);
  if (time == null) return '–';
  return '${_two(time.day)}.${_two(time.month)}.${time.year}';
}

String deDateTime(dynamic value) {
  final time = parseTime(value);
  if (time == null) return '–';
  return '${deDate(value)}, ${_two(time.hour)}:${_two(time.minute)} Uhr';
}

/// Volle Tage seit dem Zeitpunkt, null ohne Zeitpunkt.
int? daysSince(dynamic value, DateTime now) {
  final time = parseTime(value);
  if (time == null) return null;
  final days = now.difference(time).inDays;
  return days < 0 ? 0 : days;
}

/// Zeitpunkt der letzten Statusänderung einer Stelle.
dynamic statusTime(Json job) => job['status_changed_at'] ?? job['updated_at'];

/// Wahr, wenn eine Bewerbung seit [staleApplicationDays] Tagen ohne Antwort ist.
bool isStale(Json job, DateTime now) {
  if (job['status'] != 'beworben') return false;
  final days = daysSince(statusTime(job), now);
  return days != null && days >= staleApplicationDays;
}

/// Filtert wie die Weboberfläche: Text in Titel, Firma oder Ort, Status, Mindest-Score.
List<Json> filterJobs(
  List<Json> jobs, {
  String query = '',
  String status = '',
  int minScore = 0,
}) {
  final needle = query.trim().toLowerCase();
  return <Json>[
    for (final job in jobs)
      if ((status.isEmpty || job['status'] == status) &&
          (minScore == 0 || intOf(job['score']) >= minScore) &&
          (needle.isEmpty ||
              '${str(job['title'])} ${str(job['company'])} ${str(job['location'])}'
                  .toLowerCase()
                  .contains(needle)))
        job,
  ];
}

/// Technische ID aus einem Namen, mit umgeschriebenen Umlauten.
String slug(String text) {
  final lowered = text
      .trim()
      .toLowerCase()
      .replaceAll('ä', 'ae')
      .replaceAll('ö', 'oe')
      .replaceAll('ü', 'ue')
      .replaceAll('ß', 'ss');
  return lowered
      .replaceAll(RegExp(r'[^a-z0-9_-]+'), '-')
      .replaceAll(RegExp(r'^-+|-+$'), '');
}

/// Zählung je Status aus der Übersicht.
int statusCount(Json overview, String status) =>
    intOf(jsonOf(overview['jobs_by_status'])[status]);

/// Kurzer Text zum Ergebnis eines Suchlaufs.
String runSummary(Json run) {
  final status = str(run['status']);
  final found = intOf(run['jobs_found']);
  final fresh = intOf(run['jobs_new']);
  final label = switch (status) {
    'success' => 'Erfolgreich',
    'partial' => 'Teilweise erfolgreich',
    'failed' => 'Fehlgeschlagen',
    'running' => 'Läuft',
    _ => status.isEmpty ? 'Unbekannt' : status,
  };
  return '$label · $found gefunden, $fresh neu';
}
