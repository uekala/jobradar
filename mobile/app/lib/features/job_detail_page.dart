import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../core/api.dart';
import '../core/app_store.dart';
import '../core/models.dart';
import 'widgets.dart';

/// Eine Stelle mit Bewertung, Verlauf, Status und Notiz.
class JobDetailPage extends StatefulWidget {
  const JobDetailPage({super.key, required this.store, required this.jobId});

  final AppStore store;
  final String jobId;

  @override
  State<JobDetailPage> createState() => _JobDetailPageState();
}

class _JobDetailPageState extends State<JobDetailPage> {
  final _notes = TextEditingController();
  Json? _job;
  String? _error;
  String _status = 'neu';
  bool _saving = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _notes.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final job = await widget.store.guard((api) => api.job(widget.jobId));
      if (!mounted) return;
      setState(() {
        _job = job;
        _status = statusNames.containsKey(job['status'])
            ? str(job['status'])
            : 'neu';
        _notes.text = str(job['notes']);
        _error = null;
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  Future<void> _save() async {
    final job = _job;
    if (job == null) return;
    setState(() => _saving = true);
    final navigator = Navigator.of(context);
    final ok = await widget.store.saveJob(
      widget.jobId,
      status: _status == job['status'] ? null : _status,
      notes: _notes.text == str(job['notes']) ? null : _notes.text,
    );
    if (!mounted) return;
    setState(() => _saving = false);
    if (ok) {
      navigator.pop();
    } else {
      setState(() => _error = widget.store.error ?? 'Speichern fehlgeschlagen.');
    }
  }

  bool get _changed {
    final job = _job;
    return job != null &&
        (_status != job['status'] || _notes.text != str(job['notes']));
  }

  Future<void> _open(String url) async {
    final uri = Uri.tryParse(url);
    final messenger = ScaffoldMessenger.of(context);
    var opened = false;
    if (uri != null && (uri.scheme == 'http' || uri.scheme == 'https')) {
      try {
        opened = await launchUrl(uri, mode: LaunchMode.externalApplication);
      } on Object {
        opened = false;
      }
    }
    if (!opened) {
      messenger.showSnackBar(
        const SnackBar(
          content: Text('Die Anzeige ließ sich nicht öffnen.'),
        ),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final job = _job;
    // Ungespeicherte Notizen gehen nicht kommentarlos verloren.
    return PopScope(
      canPop: !_changed,
      onPopInvokedWithResult: (didPop, _) async {
        if (didPop) return;
        final navigator = Navigator.of(context);
        final discard = await confirm(
          context,
          'Änderungen an dieser Stelle verwerfen?',
          action: 'Verwerfen',
        );
        if (discard) navigator.pop();
      },
      child: _scaffold(context, job),
    );
  }

  Widget _scaffold(BuildContext context, Json? job) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Stelle'),
        actions: [
          if (job != null)
            TextButton(
              onPressed: _saving || !_changed ? null : _save,
              child: const Text('Speichern'),
            ),
        ],
      ),
      body: SafeArea(
        child: job == null
            ? Center(
                child: _error == null
                    ? const CircularProgressIndicator()
                    : Padding(
                        padding: const EdgeInsets.all(24),
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(_error!, textAlign: TextAlign.center),
                            const SizedBox(height: 12),
                            OutlinedButton(
                              onPressed: _load,
                              child: const Text('Erneut versuchen'),
                            ),
                          ],
                        ),
                      ),
              )
            : _content(context, job),
      ),
    );
  }

  Widget _content(BuildContext context, Json job) {
    final theme = Theme.of(context);
    final company = str(job['company']);
    final url = str(job['url']);
    final score = intOrNull(job['score']);
    final now = DateTime.now();
    final note = visibilityNote(job);
    final deadline = deadlineText(job, now);
    final meta = <String>[
      if (str(job['location']).isNotEmpty) str(job['location']),
      if (str(job['source']).isNotEmpty) str(job['source']),
      if (str(job['remote_type']).isNotEmpty) str(job['remote_type']),
      'Erstmals gesehen ${deDate(job['first_seen_at'])}',
      if (str(job['offline_at']).isNotEmpty)
        '$note, festgestellt am ${deDate(job['offline_at'])}'
      else if (note.isNotEmpty)
        note,
    ];
    final factors = jsonList(job['score_breakdown']);
    final history = jsonList(job['status_history']);
    final imported = job['imported'] is Map ? jsonOf(job['imported']) : null;
    final homeoffice = imported?['homeoffice'];
    final importedRows = <(String, String)>[
      if (imported != null) ...[
        ('Passt, weil', str(imported['why'])),
        ('Aber', str(imported['concerns'])),
        ('Gehalt', str(imported['salary'])),
        (
          'Homeoffice',
          homeoffice == true
              ? 'ja'
              : homeoffice == false
              ? 'nein'
              : '',
        ),
        ('Veröffentlicht', str(imported['published'])),
      ],
    ].where((row) => row.$2.isNotEmpty).toList();
    return ListView(
      padding: const EdgeInsets.all(16),
      children: [
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(str(job['title']), style: theme.textTheme.titleLarge),
                  const SizedBox(height: 4),
                  Text(
                    company.isEmpty ? 'Unternehmen unbekannt' : company,
                    style: theme.textTheme.bodyLarge,
                  ),
                ],
              ),
            ),
            const SizedBox(width: 12),
            ScoreBadge(score),
          ],
        ),
        const SizedBox(height: 8),
        Text(meta.join(' · '), style: theme.textTheme.bodySmall),
        if (deadline.isNotEmpty) ...[
          const SizedBox(height: 8),
          Text(
            deadline,
            style: isDeadlineSoon(job, now)
                ? TextStyle(
                    color: theme.colorScheme.error,
                    fontWeight: FontWeight.w600,
                  )
                : null,
          ),
        ],
        if (url.isNotEmpty) ...[
          const SizedBox(height: 12),
          Align(
            alignment: Alignment.centerLeft,
            child: OutlinedButton.icon(
              onPressed: () => _open(url),
              icon: const Icon(Icons.open_in_new),
              label: const Text('Originalanzeige öffnen'),
            ),
          ),
        ],
        if (_error != null) ...[
          const SizedBox(height: 12),
          Text(_error!, style: TextStyle(color: theme.colorScheme.error)),
        ],
        const SizedBox(height: 16),
        dropdown<String>(
          label: 'Status',
          value: _status,
          options: statusNames,
          onChanged: (value) => setState(() => _status = value),
        ),
        const SizedBox(height: 14),
        TextField(
          controller: _notes,
          onChanged: (_) => setState(() {}),
          minLines: 3,
          maxLines: 10,
          maxLength: 10000,
          decoration: const InputDecoration(
            labelText: 'Notizen',
            alignLabelWithHint: true,
            counterText: '',
          ),
        ),
        const SizedBox(height: 8),
        const SectionTitle('So setzt sich der Match-Score zusammen'),
        if (factors.isEmpty)
          const InfoCard('Keine Bewertungsdetails verfügbar.')
        else
          Card(
            margin: EdgeInsets.zero,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(14, 6, 14, 6),
              child: Column(
                children: [
                  for (final factor in factors)
                    _Factor(
                      label: str(factor['label']),
                      points: intOf(factor['points']),
                      detail: str(factor['detail']),
                    ),
                ],
              ),
            ),
          ),
        if (importedRows.isNotEmpty) ...[
          const SizedBox(height: 8),
          const SectionTitle('Bisherige Einschätzung'),
          Card(
            margin: EdgeInsets.zero,
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  for (final row in importedRows) ...[
                    Text(row.$1, style: theme.textTheme.labelMedium),
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: Text(row.$2),
                    ),
                  ],
                ],
              ),
            ),
          ),
        ],
        if (history.isNotEmpty) ...[
          const SizedBox(height: 8),
          const SectionTitle('Verlauf'),
          for (final event in history)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: Text(
                '${statusNames[str(event['status'])] ?? str(event['status'])} · ${deDate(event['at'])}',
              ),
            ),
        ],
        if (str(job['description']).isNotEmpty) ...[
          const SizedBox(height: 8),
          const SectionTitle('Beschreibung'),
          SelectableText(str(job['description'])),
        ],
      ],
    );
  }
}

class _Factor extends StatelessWidget {
  const _Factor({
    required this.label,
    required this.points,
    required this.detail,
  });

  final String label;
  final int points;
  final String detail;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(child: Text(label)),
              Text(
                '${points > 0 ? '+' : ''}$points Pkt.',
                style: const TextStyle(fontWeight: FontWeight.w700),
              ),
            ],
          ),
          if (detail.isNotEmpty)
            Text(
              detail,
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
        ],
      ),
    );
  }
}
