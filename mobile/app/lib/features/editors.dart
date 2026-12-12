import 'package:material_ui/material_ui.dart';

import '../core/api.dart';
import '../core/app_store.dart';
import '../core/models.dart';
import 'widgets.dart';

InputDecoration _lines(String label) => InputDecoration(
  labelText: label,
  helperText: 'Eine Zeile pro Eintrag',
  alignLabelWithHint: true,
);

/// Suchprofil: Region, Zielpositionen, Kenntnisse, Gehaltsziel und Ausschlüsse.
class ProfileEditor extends StatefulWidget {
  const ProfileEditor({super.key, required this.store, required this.profile});

  final AppStore store;
  final Json profile;

  @override
  State<ProfileEditor> createState() => _ProfileEditorState();
}

class _ProfileEditorState extends State<ProfileEditor> {
  late final _location = TextEditingController(
    text: str(widget.profile['location']),
  );
  late final _radius = TextEditingController(
    text: '${widget.profile['radius_km'] is num ? intOf(widget.profile['radius_km']) : 50}',
  );
  late final _roles = TextEditingController(
    text: stringList(widget.profile['roles']).join('\n'),
  );
  late final _skills = TextEditingController(
    text: stringList(widget.profile['skills']).join('\n'),
  );
  late final _salary = TextEditingController(
    text: widget.profile['salary_min'] is num
        ? '${intOf(widget.profile['salary_min'])}'
        : '',
  );
  late final _public = TextEditingController(
    text: str(widget.profile['public_service_minimum']),
  );
  late final _exclusions = TextEditingController(
    text: stringList(widget.profile['exclusions']).join('\n'),
  );
  late bool _remote = widget.profile['nationwide_remote'] == true;
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _location.dispose();
    _radius.dispose();
    _roles.dispose();
    _skills.dispose();
    _salary.dispose();
    _public.dispose();
    _exclusions.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final radius = int.tryParse(_radius.text.trim());
    final salaryText = _salary.text.trim();
    final salary = salaryText.isEmpty ? null : int.tryParse(salaryText);
    if (radius == null || radius < 0 || radius > 1000) {
      setState(() => _error = 'Der Umkreis muss eine Zahl in Kilometern sein.');
      return;
    }
    if (salaryText.isNotEmpty && (salary == null || salary < 0)) {
      setState(() => _error = 'Das Gehaltsziel muss eine Zahl in Euro sein.');
      return;
    }
    // Felder, die die App nicht kennt, bleiben erhalten.
    final data = <String, dynamic>{
      ...widget.profile,
      'location': _location.text.trim(),
      'radius_km': radius,
      'nationwide_remote': _remote,
      'roles': linesOf(_roles.text),
      'skills': linesOf(_skills.text),
      'salary_min': salary,
      'public_service_minimum': _public.text.trim(),
      'exclusions': linesOf(_exclusions.text),
    };
    setState(() {
      _busy = true;
      _error = null;
    });
    final navigator = Navigator.of(context);
    try {
      await widget.store.guard((api) => api.saveProfile(data));
      navigator.pop(true);
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _busy = false;
          _error = e.message;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) => EditorScaffold(
    title: 'Suchprofil',
    onSave: _save,
    busy: _busy,
    error: _error,
    children: [
      TextField(
        controller: _location,
        decoration: const InputDecoration(labelText: 'Ort oder Region'),
      ),
      TextField(
        controller: _radius,
        keyboardType: TextInputType.number,
        decoration: const InputDecoration(labelText: 'Umkreis in km'),
      ),
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text('Bundesweite Remote-Jobs'),
        value: _remote,
        onChanged: (value) => setState(() => _remote = value),
      ),
      TextField(
        controller: _roles,
        minLines: 3,
        maxLines: 8,
        decoration: _lines('Zielpositionen'),
      ),
      TextField(
        controller: _skills,
        minLines: 3,
        maxLines: 8,
        decoration: _lines('Kenntnisse'),
      ),
      TextField(
        controller: _salary,
        keyboardType: TextInputType.number,
        decoration: const InputDecoration(
          labelText: 'Gehaltsziel in Euro pro Jahr (optional)',
        ),
      ),
      TextField(
        controller: _public,
        decoration: const InputDecoration(
          labelText: 'Mindest-Entgeltgruppe im öffentlichen Dienst (optional)',
        ),
      ),
      TextField(
        controller: _exclusions,
        minLines: 2,
        maxLines: 8,
        decoration: _lines('Ausschlüsse'),
      ),
    ],
  );
}

/// Eine Suchquelle: angebunden (wird abgefragt) oder eigene Merkliste mit Link.
class SourceEditor extends StatefulWidget {
  const SourceEditor({
    super.key,
    required this.store,
    required this.existingIds,
    this.source,
  });

  final AppStore store;
  final List<String> existingIds;

  /// Null legt eine neue eigene Quelle an.
  final Json? source;

  @override
  State<SourceEditor> createState() => _SourceEditorState();
}

class _SourceEditorState extends State<SourceEditor> {
  static const _types = <String, String>{
    'web': 'Webseite',
    'api': 'API',
    'email': 'E-Mail',
    'manual': 'Manuell',
  };

  late final Json _source = widget.source ?? <String, dynamic>{};
  late final _name = TextEditingController(text: str(_source['name']));
  late final _url = TextEditingController(text: str(_source['base_url']));
  late final _queries = TextEditingController(
    text: stringList(_source['queries']).join('\n'),
  );
  late String _type = _types.containsKey(_source['source_type'])
      ? str(_source['source_type'])
      : 'web';
  late bool _enabled = _source['enabled'] != false;
  bool _busy = false;
  String? _error;

  bool get _isNew => widget.source == null;

  bool get _searchable => _source['searchable'] == true;

  @override
  void dispose() {
    _name.dispose();
    _url.dispose();
    _queries.dispose();
    super.dispose();
  }

  Json _payload() => <String, dynamic>{
    'name': _name.text.trim(),
    'source_type': _type,
    'base_url': _url.text.trim().isEmpty ? null : _url.text.trim(),
    'enabled': _enabled,
    'queries': linesOf(_queries.text),
    'config': jsonOf(_source['config']),
  };

  Future<void> _save() async {
    final id = _isNew ? slug(_name.text) : str(_source['id']);
    if (id.isEmpty) {
      setState(() => _error = 'Bitte einen Namen eingeben.');
      return;
    }
    if (_isNew && widget.existingIds.contains(id)) {
      setState(
        () => _error =
            'Es gibt schon eine Quelle mit der ID „$id“. Bitte einen anderen Namen wählen.',
      );
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    final navigator = Navigator.of(context);
    try {
      await widget.store.guard((api) => api.saveSource(id, _payload()));
      navigator.pop(true);
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _busy = false;
          _error = e.message;
        });
      }
    }
  }

  Future<void> _delete() async {
    final navigator = Navigator.of(context);
    final ok = await confirm(
      context,
      'Quelle „${str(_source['name'])}“ löschen? Die gefundenen Stellen bleiben erhalten.',
    );
    if (!ok) return;
    try {
      await widget.store.guard(
        (api) => api.deleteSource(str(_source['id'])),
      );
      navigator.pop(true);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  @override
  Widget build(BuildContext context) => EditorScaffold(
    title: _isNew ? 'Eigene Quelle' : 'Quelle bearbeiten',
    onSave: _save,
    busy: _busy,
    error: _error,
    children: [
      if (!_searchable)
        const InfoCard(
          'Eigene Quellen fragt Jobradar nicht selbst ab. Sie sind eine Merkliste mit Link. Automatisch durchsucht werden Arbeitsagentur, Karriere.NRW und service.bund.de.',
        ),
      TextField(
        controller: _name,
        maxLength: 200,
        decoration: const InputDecoration(labelText: 'Name', counterText: ''),
      ),
      if (!_searchable)
        dropdown<String>(
          label: 'Quellentyp',
          value: _type,
          options: _types,
          onChanged: (value) => setState(() => _type = value),
        ),
      TextField(
        controller: _url,
        keyboardType: TextInputType.url,
        autocorrect: false,
        decoration: const InputDecoration(labelText: 'Adresse (https://…)'),
      ),
      TextField(
        controller: _queries,
        minLines: 3,
        maxLines: 8,
        decoration: InputDecoration(
          labelText: 'Suchbegriffe',
          helperText: _searchable
              ? 'Eine Zeile pro Begriff. Leer nimmt die Zielpositionen aus dem Suchprofil.'
              : 'Eine Zeile pro Begriff',
          helperMaxLines: 2,
          alignLabelWithHint: true,
        ),
      ),
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text('Quelle aktiv'),
        value: _enabled,
        onChanged: (value) => setState(() => _enabled = value),
      ),
      if (!_isNew)
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton.icon(
            onPressed: _busy ? null : _delete,
            icon: const Icon(Icons.delete_outline),
            label: const Text('Quelle löschen'),
          ),
        ),
    ],
  );
}

/// Eine Bewertungsregel: Begriffe, die Treffer auf- oder abwerten oder aussortieren.
class RuleEditor extends StatefulWidget {
  const RuleEditor({
    super.key,
    required this.store,
    required this.existingIds,
    this.rule,
  });

  final AppStore store;
  final List<String> existingIds;

  /// Null legt eine neue Regel an.
  final Json? rule;

  @override
  State<RuleEditor> createState() => _RuleEditorState();
}

class _RuleEditorState extends State<RuleEditor> {
  static const _categories = <String, String>{
    'positive': 'Positiv – Treffer aufwerten',
    'negative': 'Negativ – Treffer abwerten',
    'exclude': 'Ausschluss – Treffer aussortieren',
  };

  late final Json _data = jsonOf(widget.rule?['data']);
  late final _name = TextEditingController(text: str(_data['name']));
  late final _terms = TextEditingController(
    text: stringList(_data['terms']).join('\n'),
  );
  late final _weight = TextEditingController(
    text: '${_data['weight'] is num ? intOf(_data['weight']) : 10}',
  );
  late final _description = TextEditingController(
    text: str(_data['description']),
  );
  late String _category = _categories.containsKey(_data['category'])
      ? str(_data['category'])
      : 'positive';
  late bool _enabled = _data['enabled'] != false;
  late bool _titleOnly = _data['scope'] == 'title';
  bool _busy = false;
  String? _error;

  bool get _isNew => widget.rule == null;

  @override
  void dispose() {
    _name.dispose();
    _terms.dispose();
    _weight.dispose();
    _description.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final id = _isNew ? slug(_name.text) : str(widget.rule?['id']);
    final weight = int.tryParse(_weight.text.trim());
    if (id.isEmpty || weight == null || weight < -100 || weight > 100) {
      setState(
        () => _error =
            'Bitte Namen und Gewichtung prüfen (Gewichtung von -100 bis +100).',
      );
      return;
    }
    if (_isNew && widget.existingIds.contains(id)) {
      setState(
        () => _error =
            'Es gibt schon eine Regel mit der ID „$id“. Bitte einen anderen Namen wählen.',
      );
      return;
    }
    // Felder, die die App nicht kennt, bleiben erhalten.
    final data = <String, dynamic>{
      ..._data,
      'name': _name.text.trim(),
      'category': _category,
      'terms': linesOf(_terms.text),
      'weight': weight,
      'description': _description.text.trim(),
      'enabled': _enabled,
    };
    if (_titleOnly) {
      data['scope'] = 'title';
    } else {
      data.remove('scope');
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    final navigator = Navigator.of(context);
    try {
      await widget.store.guard((api) => api.saveRule(id, data));
      navigator.pop(true);
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _busy = false;
          _error = e.message;
        });
      }
    }
  }

  Future<void> _delete() async {
    final navigator = Navigator.of(context);
    final name = str(_data['name']).isEmpty
        ? str(widget.rule?['id'])
        : str(_data['name']);
    final ok = await confirm(context, 'Regel „$name“ löschen?');
    if (!ok) return;
    try {
      await widget.store.guard(
        (api) => api.deleteRule(str(widget.rule?['id'])),
      );
      navigator.pop(true);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  @override
  Widget build(BuildContext context) => EditorScaffold(
    title: _isNew ? 'Regel hinzufügen' : 'Regel bearbeiten',
    onSave: _save,
    busy: _busy,
    error: _error,
    children: [
      TextField(
        controller: _name,
        maxLength: 200,
        decoration: const InputDecoration(labelText: 'Name', counterText: ''),
      ),
      dropdown<String>(
        label: 'Regeltyp',
        value: _category,
        options: _categories,
        onChanged: (value) => setState(() => _category = value),
      ),
      TextField(
        controller: _terms,
        minLines: 3,
        maxLines: 8,
        decoration: _lines('Suchbegriffe'),
      ),
      TextField(
        controller: _weight,
        keyboardType: const TextInputType.numberWithOptions(signed: true),
        decoration: const InputDecoration(
          labelText: 'Gewichtung (-100 bis +100)',
        ),
      ),
      TextField(
        controller: _description,
        minLines: 2,
        maxLines: 5,
        decoration: const InputDecoration(
          labelText: 'Beschreibung (optional)',
          alignLabelWithHint: true,
        ),
      ),
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text('Nur im Titel suchen'),
        value: _titleOnly,
        onChanged: (value) => setState(() => _titleOnly = value),
      ),
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text('Regel aktiv'),
        value: _enabled,
        onChanged: (value) => setState(() => _enabled = value),
      ),
      if (!_isNew)
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton.icon(
            onPressed: _busy ? null : _delete,
            icon: const Icon(Icons.delete_outline),
            label: const Text('Regel löschen'),
          ),
        ),
    ],
  );
}
