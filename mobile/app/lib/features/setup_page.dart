import 'package:material_ui/material_ui.dart';

import '../core/api.dart';
import '../core/app_store.dart';
import '../core/models.dart';
import 'editors.dart';
import 'widgets.dart';

const appVersion = String.fromEnvironment(
  'JOBRADAR_VERSION',
  defaultValue: 'Entwicklung',
);

/// Die Quellen, die Jobradar selbst abfragen kann.
const knownSources = <String, String>{
  'arbeitsagentur': 'Arbeitsagentur',
  'karriere-nrw': 'Karriere.NRW',
};

/// Suchprofil, Quellen, Regeln und die Verbindung zum Server.
class SetupPage extends StatefulWidget {
  const SetupPage({super.key, required this.store});

  final AppStore store;

  @override
  State<SetupPage> createState() => _SetupPageState();
}

class _SetupPageState extends State<SetupPage> {
  Json _profile = <String, dynamic>{};
  List<Json> _sources = <Json>[];
  List<Json> _rules = <Json>[];
  bool _loaded = false;
  bool _noticesBusy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final profile = await widget.store.guard((api) => api.profile());
      final sources = await widget.store.guard((api) => api.sources());
      final rules = await widget.store.guard((api) => api.rules());
      if (!mounted) return;
      setState(() {
        _profile = profile;
        _sources = jsonList(sources['items']);
        _rules = rules;
        _loaded = true;
        _error = null;
      });
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  Future<void> _edit(Widget page) async {
    final changed = await openPage<bool>(context, page);
    if (changed ?? false) await _load();
  }

  Future<void> _addKnown(String id, String name) async {
    final messenger = ScaffoldMessenger.of(context);
    try {
      await widget.store.guard(
        (api) => api.saveSource(id, <String, dynamic>{
          'name': name,
          'source_type': 'api',
          'base_url': null,
          'enabled': true,
          'queries': <String>[],
          'config': <String, dynamic>{},
        }),
      );
      await _load();
    } on ApiException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.message)));
    }
  }

  Future<void> _changeAddress() async {
    final store = widget.store;
    final controller = TextEditingController(text: store.session?.serverUrl);
    final value = await showDialog<String>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Serveradresse'),
        content: TextField(
          controller: controller,
          keyboardType: TextInputType.url,
          autocorrect: false,
          decoration: const InputDecoration(
            labelText: 'Adresse',
            helperText: 'Zum Beispiel http://server:8096',
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(),
            child: const Text('Abbrechen'),
          ),
          FilledButton(
            onPressed: () => Navigator.of(context).pop(controller.text),
            child: const Text('Übernehmen'),
          ),
        ],
      ),
    );
    if (value == null || !mounted) return;
    final messenger = ScaffoldMessenger.of(context);
    try {
      await store.changeServerUrl(value);
      await _load();
    } on FormatException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(e.message.toString())));
    }
  }

  Future<void> _setNotices(bool value) async {
    final notices = widget.store.notices;
    final messenger = ScaffoldMessenger.of(context);
    setState(() => _noticesBusy = true);
    try {
      if (value && !await notices.askPermission()) {
        messenger.showSnackBar(
          SnackBar(
            content: const Text(
              'Android erlaubt Jobradar keine Benachrichtigungen.',
            ),
            action: SnackBarAction(
              label: 'Einstellungen',
              onPressed: notices.openSettings,
            ),
          ),
        );
        return;
      }
      final problem = await widget.store.setNotices(value);
      if (problem != null) {
        messenger.showSnackBar(SnackBar(content: Text(problem)));
      }
    } finally {
      if (mounted) setState(() => _noticesBusy = false);
    }
  }

  Widget _noticesCard() {
    final notices = widget.store.notices;
    return ValueListenableBuilder<bool>(
      valueListenable: notices.on,
      builder: (context, on, _) => Card(
        margin: EdgeInsets.zero,
        child: Column(
          children: [
            SwitchListTile(
              title: const Text('Dieses Handy meldet sich selbst'),
              subtitle: Text(
                on
                    ? 'Neue Stellen kommen von dieser App, nicht aus Home Assistant. Sie sieht etwa alle 15 Minuten nach.'
                    : 'Neue Stellen und gescheiterte Suchläufe direkt von dieser App',
              ),
              value: on,
              onChanged: _noticesBusy ? null : _setNotices,
            ),
            if (on)
              ListTile(
                title: const Text('Arten und Töne'),
                subtitle: const Text('In den Einstellungen von Android'),
                trailing: const Icon(Icons.open_in_new),
                onTap: notices.openSettings,
              ),
          ],
        ),
      ),
    );
  }

  Future<void> _unpair() async {
    final ok = await confirm(
      context,
      'Kopplung aufheben? Die Daten bleiben auf dem Server, dieses Handy braucht danach einen neuen Kopplungscode.',
      action: 'Entkoppeln',
    );
    if (ok) await widget.store.unpair();
  }

  String _profileSummary() {
    final location = str(_profile['location']);
    final radius = _profile['radius_km'] is num ? _profile['radius_km'] : 50;
    final salary = _profile['salary_min'];
    return [
      location.isEmpty ? 'Keine Region festgelegt' : location,
      'Umkreis: $radius km',
      _profile['nationwide_remote'] == true
          ? 'Bundesweite Remote-Jobs aktiv'
          : 'Nur regionale Suche',
      '${stringList(_profile['roles']).length} Zielpositionen · ${stringList(_profile['skills']).length} Kenntnisse',
      salary is num
          ? 'Gehaltsziel: ${salary.round()} €'
          : 'Gehaltsziel: nicht festgelegt',
    ].join('\n');
  }

  String _sourceLine(Json source) {
    if (source['searchable'] != true) {
      return 'Merkliste – wird nicht automatisch abgefragt';
    }
    return source['enabled'] == true ? 'Aktiv' : 'Pausiert';
  }

  String _ruleLine(Json data) {
    const categories = <String, String>{
      'positive': 'Positiv',
      'negative': 'Negativ',
      'exclude': 'Ausschluss',
    };
    return [
      categories[str(data['category'])] ?? 'Regel',
      data['enabled'] == false ? 'Pausiert' : 'Aktiv',
      'Gewicht ${intOf(data['weight'])}',
      if (data['scope'] == 'title') 'nur Titel',
    ].join(' · ');
  }

  @override
  Widget build(BuildContext context) {
    final store = widget.store;
    final theme = Theme.of(context);
    final session = store.session;
    final missing = <MapEntry<String, String>>[
      for (final known in knownSources.entries)
        if (!_sources.any((source) => source['id'] == known.key)) known,
    ];
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(12),
        children: [
          if (_error != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Text(
                _error!,
                style: TextStyle(color: theme.colorScheme.error),
              ),
            ),
          if (!_loaded && _error == null)
            const Padding(
              padding: EdgeInsets.all(24),
              child: Center(child: CircularProgressIndicator()),
            ),
          if (_loaded) ...[
            SectionTitle(
              'Suchprofil',
              trailing: TextButton(
                onPressed: () =>
                    _edit(ProfileEditor(store: store, profile: _profile)),
                child: const Text('Bearbeiten'),
              ),
            ),
            InfoCard(_profileSummary()),
            const SizedBox(height: 12),
            SectionTitle(
              'Suchquellen',
              trailing: TextButton(
                onPressed: () => _edit(
                  SourceEditor(
                    store: store,
                    existingIds: [for (final s in _sources) str(s['id'])],
                  ),
                ),
                child: const Text('Eigene Quelle'),
              ),
            ),
            if (_sources.isEmpty)
              const InfoCard('Noch keine Quellen angelegt.'),
            for (final source in _sources)
              Card(
                margin: const EdgeInsets.only(bottom: 8),
                child: ListTile(
                  title: Text(str(source['name'])),
                  subtitle: Text(_sourceLine(source)),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => _edit(
                    SourceEditor(
                      store: store,
                      source: source,
                      existingIds: [for (final s in _sources) str(s['id'])],
                    ),
                  ),
                ),
              ),
            if (missing.isNotEmpty)
              Wrap(
                spacing: 8,
                children: [
                  for (final known in missing)
                    OutlinedButton.icon(
                      onPressed: () => _addKnown(known.key, known.value),
                      icon: const Icon(Icons.add),
                      label: Text(known.value),
                    ),
                ],
              ),
            const SizedBox(height: 12),
            SectionTitle(
              'Bewertungsregeln',
              trailing: TextButton(
                onPressed: () => _edit(
                  RuleEditor(
                    store: store,
                    existingIds: [for (final r in _rules) str(r['id'])],
                  ),
                ),
                child: const Text('Regel hinzufügen'),
              ),
            ),
            if (_rules.isEmpty)
              const InfoCard('Noch keine Bewertungsregeln angelegt.'),
            for (final rule in _rules)
              Card(
                margin: const EdgeInsets.only(bottom: 8),
                child: ListTile(
                  title: Text(
                    str(jsonOf(rule['data'])['name']).isEmpty
                        ? str(rule['id'])
                        : str(jsonOf(rule['data'])['name']),
                  ),
                  subtitle: Text(_ruleLine(jsonOf(rule['data']))),
                  trailing: const Icon(Icons.chevron_right),
                  onTap: () => _edit(
                    RuleEditor(
                      store: store,
                      rule: rule,
                      existingIds: [for (final r in _rules) str(r['id'])],
                    ),
                  ),
                ),
              ),
            Text(
              'Regeln wirken beim nächsten Suchlauf auf den Match-Score.',
              style: theme.textTheme.bodySmall,
            ),
            const SizedBox(height: 12),
          ],
          if (store.notices.supported) ...[
            const SectionTitle('Benachrichtigungen'),
            _noticesCard(),
            const SizedBox(height: 12),
          ],
          const SectionTitle('Verbindung'),
          Card(
            margin: EdgeInsets.zero,
            child: Column(
              children: [
                ListTile(
                  title: const Text('Serveradresse'),
                  subtitle: Text(session?.serverUrl ?? ''),
                  trailing: const Icon(Icons.edit_outlined),
                  onTap: _changeAddress,
                ),
                ListTile(
                  title: const Text('Dieses Handy'),
                  subtitle: Text(
                    (session?.deviceName ?? '').isEmpty
                        ? 'Handy'
                        : session!.deviceName,
                  ),
                ),
                ListTile(
                  title: const Text('Kopplung aufheben'),
                  leading: const Icon(Icons.link_off),
                  onTap: _unpair,
                ),
              ],
            ),
          ),
          const SizedBox(height: 12),
          Text(
            'Jobradar-App $appVersion',
            style: theme.textTheme.bodySmall,
            textAlign: TextAlign.center,
          ),
        ],
      ),
    );
  }
}
