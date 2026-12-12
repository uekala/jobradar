import 'package:material_ui/material_ui.dart';

import '../core/app_store.dart';
import '../core/models.dart';
import 'widgets.dart';

/// Gemerkt, Beworben und Absage mit Datum; Bewerbungen ohne Antwort sind markiert.
class ApplicationsPage extends StatefulWidget {
  const ApplicationsPage({super.key, required this.store, this.clock});

  final AppStore store;

  /// Für Tests.
  final DateTime Function()? clock;

  @override
  State<ApplicationsPage> createState() => _ApplicationsPageState();
}

class _ApplicationsPageState extends State<ApplicationsPage> {
  static const _empty = <String, String>{
    'gemerkt':
        'Noch nichts gemerkt. In „Stellen“ mit „Merken“ hierher holen.',
    'beworben': 'Noch keine Bewerbung eingetragen.',
    'absage': 'Keine Absagen.',
  };

  String _status = 'gemerkt';

  @override
  Widget build(BuildContext context) {
    final store = widget.store;
    final now = (widget.clock ?? DateTime.now)();
    final items = store.pipeline[_status] ?? const <Json>[];
    final label = statusNames[_status] ?? _status;
    return RefreshIndicator(
      onRefresh: store.refresh,
      child: ListView(
        padding: const EdgeInsets.all(12),
        children: [
          SegmentedButton<String>(
            showSelectedIcon: false,
            segments: [
              for (final status in pipelineStatuses)
                ButtonSegment<String>(
                  value: status,
                  label: Text(
                    '${statusNames[status]} (${store.pipeline[status]?.length ?? 0})',
                  ),
                ),
            ],
            selected: <String>{_status},
            onSelectionChanged: (selection) =>
                setState(() => _status = selection.first),
          ),
          const SizedBox(height: 12),
          if (items.isEmpty) InfoCard(_empty[_status] ?? 'Keine Einträge.'),
          for (final job in items)
            Padding(
              padding: const EdgeInsets.only(bottom: 10),
              child: JobCard(
                key: ValueKey<String>(str(job['id'])),
                store: store,
                job: job,
                footer: isStale(job, now)
                    ? '$label am ${deDate(statusTime(job))} · seit ${daysSince(statusTime(job), now)} Tagen ohne Antwort'
                    : '$label am ${deDate(statusTime(job))}',
                warn: isStale(job, now),
              ),
            ),
        ],
      ),
    );
  }
}
