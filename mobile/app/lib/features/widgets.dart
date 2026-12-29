import 'package:material_ui/material_ui.dart';

import '../core/app_store.dart';
import '../core/models.dart';
import 'job_detail_page.dart';

/// Farbe des Punktestands: ab 70 grün, ab 55 blau, darunter zurückhaltend.
Color scoreColor(BuildContext context, int? score) {
  final colors = Theme.of(context).colorScheme;
  if (score == null) return colors.outline;
  if (score >= 70) return Colors.green.shade600;
  if (score >= 55) return colors.primary;
  return colors.outline;
}

class ScoreBadge extends StatelessWidget {
  const ScoreBadge(this.score, {super.key});

  final int? score;

  @override
  Widget build(BuildContext context) {
    final color = scoreColor(context, score);
    return Semantics(
      label: score == null ? 'Ohne Bewertung' : '$score Match-Punkte',
      child: Container(
        width: 46,
        padding: const EdgeInsets.symmetric(vertical: 6),
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: color.withValues(alpha: 0.14),
          borderRadius: BorderRadius.circular(10),
        ),
        child: ExcludeSemantics(
          child: Text(
            score?.toString() ?? '–',
            style: TextStyle(color: color, fontWeight: FontWeight.w700),
          ),
        ),
      ),
    );
  }
}

class InfoCard extends StatelessWidget {
  const InfoCard(this.text, {super.key});

  final String text;

  @override
  Widget build(BuildContext context) => Card(
    margin: EdgeInsets.zero,
    child: Padding(
      padding: const EdgeInsets.all(14),
      child: Text(text, style: Theme.of(context).textTheme.bodyMedium),
    ),
  );
}

class StatCard extends StatelessWidget {
  const StatCard({super.key, required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    return Card(
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(label, style: text.bodySmall),
            const SizedBox(height: 4),
            Text(value, style: text.headlineSmall),
          ],
        ),
      ),
    );
  }
}

class SectionTitle extends StatelessWidget {
  const SectionTitle(this.text, {super.key, this.trailing});

  final String text;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: 8, bottom: 8),
    child: Row(
      children: [
        Expanded(
          child: Text(text, style: Theme.of(context).textTheme.titleMedium),
        ),
        ?trailing,
      ],
    ),
  );
}

Future<bool> confirm(
  BuildContext context,
  String question, {
  String action = 'Löschen',
}) async {
  final result = await showDialog<bool>(
    context: context,
    builder: (context) => AlertDialog(
      content: Text(question),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(false),
          child: const Text('Abbrechen'),
        ),
        FilledButton(
          onPressed: () => Navigator.of(context).pop(true),
          child: Text(action),
        ),
      ],
    ),
  );
  return result ?? false;
}

Future<T?> openPage<T>(BuildContext context, Widget page) =>
    Navigator.of(context).push<T>(
      MaterialPageRoute<T>(builder: (_) => page, fullscreenDialog: true),
    );

void showMessage(BuildContext context, String text, {SnackBarAction? action}) {
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(text), action: action));
}

Widget dropdown<T>({
  required String label,
  required T value,
  required Map<T, String> options,
  required ValueChanged<T> onChanged,
}) => DropdownButtonFormField<T>(
  initialValue: value,
  isExpanded: true,
  decoration: InputDecoration(labelText: label),
  items: [
    for (final option in options.entries)
      DropdownMenuItem<T>(
        value: option.key,
        child: Text(option.value, overflow: TextOverflow.ellipsis),
      ),
  ],
  onChanged: (selected) {
    if (selected != null) onChanged(selected);
  },
);

class EditorScaffold extends StatelessWidget {
  const EditorScaffold({
    super.key,
    required this.title,
    required this.onSave,
    required this.children,
    this.error,
    this.busy = false,
  });

  final String title;
  final VoidCallback onSave;
  final List<Widget> children;
  final String? error;
  final bool busy;

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(
      title: Text(title),
      actions: [
        TextButton(
          onPressed: busy ? null : onSave,
          child: const Text('Speichern'),
        ),
      ],
    ),
    body: SafeArea(
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (error != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 14),
              child: Text(
                error!,
                style: TextStyle(color: Theme.of(context).colorScheme.error),
              ),
            ),
          for (final child in children)
            Padding(padding: const EdgeInsets.only(bottom: 14), child: child),
        ],
      ),
    ),
  );
}

/// Setzt den Status und bietet in der Meldung „Rückgängig“ an.
Future<void> changeStatus(
  BuildContext context,
  AppStore store,
  Json job,
  NextStep step,
) async {
  final id = str(job['id']);
  final messenger = ScaffoldMessenger.of(context);
  final previous = await store.setStatus(id, step.status);
  if (previous == null) return;
  messenger
    ..hideCurrentSnackBar()
    ..showSnackBar(
      SnackBar(
        content: Text(
          '${statusNames[step.status] ?? step.status}: ${str(job['title'])}',
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
        ),
        action: previous.isEmpty
            ? null
            : SnackBarAction(
                label: 'Rückgängig',
                onPressed: () => store.setStatus(id, previous),
              ),
      ),
    );
}

/// Die Schnellknöpfe einer Stelle: die nächsten sinnvollen Schritte.
class QuickActions extends StatelessWidget {
  const QuickActions({super.key, required this.store, required this.job});

  final AppStore store;
  final Json job;

  @override
  Widget build(BuildContext context) {
    final steps = nextSteps[str(job['status'])] ?? const <NextStep>[];
    if (steps.isEmpty) return const SizedBox.shrink();
    return Wrap(
      spacing: 8,
      children: [
        for (final step in steps)
          OutlinedButton(
            style: OutlinedButton.styleFrom(
              visualDensity: VisualDensity.compact,
            ),
            onPressed: store.loading
                ? null
                : () => changeStatus(context, store, job, step),
            child: Text(step.label),
          ),
      ],
    );
  }
}

/// Eine Stelle in einer Liste, mit Punktestand und Schnellknöpfen.
class JobCard extends StatelessWidget {
  const JobCard({
    super.key,
    required this.store,
    required this.job,
    this.footer,
    this.warn = false,
  });

  final AppStore store;
  final Json job;

  /// Zusätzliche Zeile, etwa „Beworben am …“.
  final String? footer;

  /// Hebt die Zusatzzeile hervor.
  final bool warn;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = theme.textTheme.bodySmall?.copyWith(
      color: theme.colorScheme.onSurfaceVariant,
    );
    final company = str(job['company']);
    final now = DateTime.now();
    final note = visibilityNote(job);
    final deadline = deadlineText(job, now);
    final details = <String>[
      if (str(job['location']).isNotEmpty) str(job['location']),
      if (str(job['source']).isNotEmpty) str(job['source']),
      statusNames[str(job['status'])] ?? str(job['status']),
      if (note.isNotEmpty) note,
    ];
    return Card(
      margin: EdgeInsets.zero,
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: () => openPage<void>(
          context,
          JobDetailPage(store: store, jobId: str(job['id'])),
        ),
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 12, 14, 8),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          str(job['title']),
                          style: theme.textTheme.titleSmall,
                        ),
                        const SizedBox(height: 2),
                        Text(
                          company.isEmpty ? 'Unternehmen unbekannt' : company,
                          style: theme.textTheme.bodyMedium,
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 10),
                  ScoreBadge(intOrNull(job['score'])),
                ],
              ),
              const SizedBox(height: 6),
              Text(details.join(' · '), style: muted),
              if (deadline.isNotEmpty) ...[
                const SizedBox(height: 2),
                Text(
                  deadline,
                  style: isDeadlineSoon(job, now)
                      ? muted?.copyWith(
                          color: theme.colorScheme.error,
                          fontWeight: FontWeight.w600,
                        )
                      : muted,
                ),
              ],
              if (footer != null) ...[
                const SizedBox(height: 2),
                Text(
                  footer!,
                  style: warn
                      ? muted?.copyWith(color: theme.colorScheme.error)
                      : muted,
                ),
              ],
              const SizedBox(height: 4),
              QuickActions(store: store, job: job),
            ],
          ),
        ),
      ),
    );
  }
}
