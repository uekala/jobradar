import 'package:material_ui/material_ui.dart';

import '../core/app_store.dart';
import '../core/models.dart';
import 'widgets.dart';

/// Alle Stellen mit Suche, Filtern und Schnellknöpfen.
class JobsPage extends StatefulWidget {
  const JobsPage({super.key, required this.store});

  final AppStore store;

  @override
  State<JobsPage> createState() => _JobsPageState();
}

class _JobsPageState extends State<JobsPage> {
  final _search = TextEditingController();
  String _status = 'neu';
  int _minScore = 0;

  @override
  void dispose() {
    _search.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final store = widget.store;
    final hidden = _status == hiddenFilter;
    final shown = filterJobs(
      hidden ? store.hiddenJobs : store.jobs,
      query: _search.text,
      status: hidden ? '' : _status,
      minScore: _minScore,
    );
    final filtered =
        _search.text.trim().isNotEmpty || _status.isNotEmpty || _minScore > 0;
    return RefreshIndicator(
      onRefresh: store.refresh,
      child: ListView.separated(
        padding: const EdgeInsets.all(12),
        // Kopf mit Suche und Filtern, darunter die Treffer oder ein Hinweis.
        itemCount: shown.isEmpty ? 2 : shown.length + 1,
        separatorBuilder: (_, _) => const SizedBox(height: 10),
        itemBuilder: (context, index) {
          if (index == 0) return _filters(context, shown.length);
          if (shown.isEmpty) {
            return InfoCard(
              hidden && store.hiddenJobs.isEmpty
                  ? 'Nichts ausgeblendet.'
                  : !hidden && store.jobs.isEmpty
                  ? 'Noch keine Stellen. Starte unter „Suche“ einen Suchlauf; Suchprofil und Quellen richtest du unter „Einrichtung“ ein.'
                  : filtered
                  ? 'Keine Stelle passt zu Suche und Filtern.'
                  : 'Keine Stellen.',
            );
          }
          final job = shown[index - 1];
          return JobCard(
            key: ValueKey<String>(str(job['id'])),
            store: store,
            job: job,
          );
        },
      ),
    );
  }

  Widget _filters(BuildContext context, int count) {
    final store = widget.store;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        TextField(
          controller: _search,
          onChanged: (_) => setState(() {}),
          textInputAction: TextInputAction.search,
          decoration: InputDecoration(
            labelText: 'Position, Firma oder Ort',
            prefixIcon: const Icon(Icons.search),
            suffixIcon: _search.text.isEmpty
                ? null
                : IconButton(
                    tooltip: 'Suche leeren',
                    onPressed: () => setState(_search.clear),
                    icon: const Icon(Icons.clear),
                  ),
          ),
        ),
        const SizedBox(height: 10),
        Row(
          children: [
            Expanded(
              child: dropdown<String>(
                label: 'Status',
                value: _status,
                options: <String, String>{
                  '': 'Alle Status',
                  ...statusNames,
                  hiddenFilter: 'Ausgeblendet (${store.hiddenJobs.length})',
                },
                onChanged: (value) => setState(() => _status = value),
              ),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: dropdown<int>(
                label: 'Score',
                value: _minScore,
                options: const <int, String>{
                  0: 'Alle Scores',
                  55: 'Ab 55 Punkten',
                  70: 'Ab 70 Punkten',
                  85: 'Ab 85 Punkten',
                },
                onChanged: (value) => setState(() => _minScore = value),
              ),
            ),
          ],
        ),
        const SizedBox(height: 10),
        dropdown<String>(
          label: 'Sortierung',
          value: store.sort,
          options: sortNames,
          onChanged: store.setSort,
        ),
        const SizedBox(height: 8),
        Text(
          count == 1 ? '1 Treffer' : '$count Treffer',
          style: Theme.of(context).textTheme.bodySmall,
        ),
      ],
    );
  }
}
