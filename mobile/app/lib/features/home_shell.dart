import 'package:material_ui/material_ui.dart';

import '../core/app_store.dart';
import 'applications_page.dart';
import 'job_detail_page.dart';
import 'jobs_page.dart';
import 'search_page.dart';
import 'setup_page.dart';
import 'widgets.dart';

class HomeShell extends StatefulWidget {
  const HomeShell({super.key, required this.store});

  final AppStore store;

  @override
  State<HomeShell> createState() => _HomeShellState();
}

class _HomeShellState extends State<HomeShell> {
  static const _titles = ['Stellen', 'Bewerbungen', 'Suche', 'Einrichtung'];

  int _index = 0;

  @override
  void initState() {
    super.initState();
    widget.store.notices.listen(_openTarget);
  }

  @override
  void dispose() {
    widget.store.notices.stopListening();
    super.dispose();
  }

  /// Öffnet, worum es in der angetippten Mitteilung geht.
  void _openTarget(String target) {
    if (!mounted) return;
    // Eine offene Unterseite läge sonst über dem Ziel.
    Navigator.of(context).popUntil((route) => route.isFirst);
    setState(() => _index = target == 'search' ? 2 : 0);
    if (target.startsWith('job:')) {
      openPage<void>(
        context,
        JobDetailPage(store: widget.store, jobId: target.substring(4)),
      );
    }
  }

  Widget _page() {
    final store = widget.store;
    switch (_index) {
      case 0:
        return JobsPage(store: store);
      case 1:
        return ApplicationsPage(store: store);
      case 2:
        return SearchPage(store: store);
      default:
        return SetupPage(store: store);
    }
  }

  @override
  Widget build(BuildContext context) {
    final store = widget.store;
    final colors = Theme.of(context).colorScheme;
    final error = store.error;
    final open = store.pipelineCount;
    // Zurück-Taste: erst zu „Stellen“, dann wie gewohnt aus der App.
    return PopScope(
      canPop: _index == 0,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) setState(() => _index = 0);
      },
      child: Scaffold(
        appBar: AppBar(
          title: Text(_titles[_index]),
          actions: [
            IconButton(
              tooltip: 'Neu laden',
              onPressed: store.loading ? null : store.refresh,
              icon: const Icon(Icons.refresh),
            ),
          ],
          bottom: store.loading || store.searching
              ? const PreferredSize(
                  preferredSize: Size.fromHeight(3),
                  child: LinearProgressIndicator(),
                )
              : null,
        ),
        body: Column(
          children: [
            if (error != null)
              Material(
                color: colors.errorContainer,
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(16, 8, 4, 8),
                  child: Row(
                    children: [
                      Expanded(
                        child: Text(
                          error,
                          style: TextStyle(color: colors.onErrorContainer),
                        ),
                      ),
                      IconButton(
                        tooltip: 'Hinweis schließen',
                        onPressed: store.clearError,
                        icon: const Icon(Icons.close),
                      ),
                    ],
                  ),
                ),
              ),
            Expanded(
              child: store.loadedOnce || _index == 3
                  ? _page()
                  : Center(
                      child: store.loading
                          ? const CircularProgressIndicator()
                          : const Padding(
                              padding: EdgeInsets.all(24),
                              child: Text(
                                'Die Daten konnten noch nicht geladen werden. Tippe oben auf Neu laden.',
                                textAlign: TextAlign.center,
                              ),
                            ),
                    ),
            ),
          ],
        ),
        bottomNavigationBar: NavigationBar(
          selectedIndex: _index,
          onDestinationSelected: (index) => setState(() => _index = index),
          destinations: [
            const NavigationDestination(
              icon: Icon(Icons.work_outline),
              label: 'Stellen',
            ),
            NavigationDestination(
              icon: Badge(
                isLabelVisible: open > 0,
                label: Text('$open'),
                child: const Icon(Icons.assignment_turned_in_outlined),
              ),
              label: 'Bewerbungen',
            ),
            const NavigationDestination(
              icon: Icon(Icons.travel_explore),
              label: 'Suche',
            ),
            const NavigationDestination(
              icon: Icon(Icons.tune),
              label: 'Einrichtung',
            ),
          ],
        ),
      ),
    );
  }
}
