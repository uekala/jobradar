import 'package:material_ui/material_ui.dart';

import '../core/api.dart';
import '../core/app_store.dart';
import '../core/models.dart';
import 'job_detail_page.dart';
import 'widgets.dart';

/// Kennzahlen, Suchlauf starten und die letzten Läufe.
class SearchPage extends StatefulWidget {
  const SearchPage({super.key, required this.store});

  final AppStore store;

  @override
  State<SearchPage> createState() => _SearchPageState();
}

class _SearchPageState extends State<SearchPage> {
  List<Json> _runs = <Json>[];
  Json _schedule = <String, dynamic>{};

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final runs = await widget.store.guard((api) => api.runs());
      final schedule = await widget.store.guard((api) => api.schedule());
      if (!mounted) return;
      setState(() {
        _runs = runs;
        _schedule = schedule;
      });
    } on ApiException {
      // Die Übersicht oben zeigt den letzten Lauf auch ohne diese Liste.
    }
  }

  Future<void> _refresh() async {
    await widget.store.refresh();
    await _load();
  }

  Future<void> _run() async {
    await widget.store.runSearch();
    await _load();
  }

  @override
  Widget build(BuildContext context) {
    final store = widget.store;
    final theme = Theme.of(context);
    final overview = store.overview;
    final latest = overview['latest_run'] is Map
        ? jsonOf(overview['latest_run'])
        : null;
    final average = overview['average_score'];
    final result = store.lastSearch;
    final newJobs = result == null
        ? const <Json>[]
        : jsonList(result['new_jobs']);
    final errors = result == null
        ? const <String>[]
        : stringList(result['errors']);
    final time = str(_schedule['search_time']);
    return RefreshIndicator(
      onRefresh: _refresh,
      child: ListView(
        padding: const EdgeInsets.all(12),
        children: [
          Row(
            children: [
              Expanded(
                child: StatCard(
                  label: 'Alle Stellen',
                  value: '${intOf(overview['jobs_total'])}',
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: StatCard(
                  label: 'Neu',
                  value: '${statusCount(overview, 'neu')}',
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              Expanded(
                child: StatCard(
                  label: 'Gemerkt',
                  value: '${statusCount(overview, 'gemerkt')}',
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: StatCard(
                  label: 'Ø Match-Score',
                  value: average is num ? average.toStringAsFixed(1) : '–',
                ),
              ),
            ],
          ),
          const SizedBox(height: 16),
          FilledButton.icon(
            onPressed: store.searching ? null : _run,
            icon: const Icon(Icons.travel_explore),
            label: Text(store.searching ? 'Suche läuft …' : 'Suche starten'),
          ),
          const SizedBox(height: 6),
          Text(
            store.searching
                ? 'Jobradar fragt alle eingeschalteten Quellen ab. Das dauert ein paar Minuten; die App kann offen bleiben.'
                : time.isEmpty
                ? 'Der tägliche Suchlauf ist ausgeschaltet.'
                : 'Täglicher Suchlauf um $time Uhr.',
            style: theme.textTheme.bodySmall,
          ),
          if (result != null) ...[
            const SizedBox(height: 16),
            SectionTitle(
              newJobs.isEmpty
                  ? 'Suchlauf beendet: keine neuen Stellen'
                  : newJobs.length == 1
                  ? 'Suchlauf beendet: 1 neue Stelle'
                  : 'Suchlauf beendet: ${newJobs.length} neue Stellen',
            ),
            for (final job in newJobs)
              Card(
                margin: const EdgeInsets.only(bottom: 8),
                child: ListTile(
                  title: Text(str(job['title'])),
                  subtitle: Text(
                    [
                      str(job['company']),
                      str(job['location']),
                    ].where((part) => part.isNotEmpty).join(' · '),
                  ),
                  trailing: ScoreBadge(intOrNull(job['score'])),
                  onTap: () => openPage<void>(
                    context,
                    JobDetailPage(store: store, jobId: str(job['id'])),
                  ),
                ),
              ),
            if (errors.isNotEmpty)
              Text(
                'Fehler: ${errors.join('; ')}',
                style: TextStyle(color: theme.colorScheme.error),
              ),
          ],
          const SizedBox(height: 16),
          const SectionTitle('Letzter Suchlauf'),
          if (latest == null)
            const InfoCard('Noch keine Suchläufe erfasst.')
          else
            _RunCard(latest),
          if (_runs.length > 1) ...[
            const SizedBox(height: 16),
            const SectionTitle('Frühere Läufe'),
            for (final run in _runs.skip(1))
              Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: _RunCard(run),
              ),
          ],
        ],
      ),
    );
  }
}

class _RunCard extends StatelessWidget {
  const _RunCard(this.run);

  final Json run;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final failed = run['status'] == 'failed' || run['status'] == 'partial';
    final errors = str(run['error_summary']);
    final sources = str(run['sources']);
    return Card(
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              deDateTime(run['started_at']),
              style: theme.textTheme.titleSmall,
            ),
            const SizedBox(height: 2),
            Text(
              runSummary(run),
              style: failed
                  ? TextStyle(color: theme.colorScheme.error)
                  : null,
            ),
            if (sources.isNotEmpty)
              Text(sources, style: theme.textTheme.bodySmall),
            if (errors.isNotEmpty) ...[
              const SizedBox(height: 4),
              Text(errors, style: theme.textTheme.bodySmall),
            ],
          ],
        ),
      ),
    );
  }
}
