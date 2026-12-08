import 'package:material_ui/material_ui.dart';

import 'core/app_store.dart';
import 'core/session_store.dart';
import 'features/home_shell.dart';
import 'features/pairing_page.dart';

void main() {
  WidgetsFlutterBinding.ensureInitialized();
  runApp(JobradarApp(store: AppStore(sessionStore: SecureSessionStore())));
}

ThemeData buildTheme(Brightness brightness) => ThemeData(
  useMaterial3: true,
  colorScheme: ColorScheme.fromSeed(
    seedColor: const Color(0xFF2863A8),
    brightness: brightness,
  ),
  inputDecorationTheme: const InputDecorationTheme(
    border: OutlineInputBorder(),
  ),
);

class JobradarApp extends StatefulWidget {
  const JobradarApp({super.key, required this.store});

  final AppStore store;

  @override
  State<JobradarApp> createState() => _JobradarAppState();
}

class _JobradarAppState extends State<JobradarApp>
    with WidgetsBindingObserver {
  final _navigator = GlobalKey<NavigatorState>();
  bool _wasPaired = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    widget.store.addListener(_onStore);
    widget.store.init();
  }

  @override
  void dispose() {
    widget.store.removeListener(_onStore);
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  /// Endet die Kopplung, während eine Unterseite offen ist, schließt sie sich,
  /// damit der Kopplungsbildschirm sichtbar wird.
  void _onStore() {
    final paired = widget.store.paired;
    if (_wasPaired && !paired) {
      _navigator.currentState?.popUntil((route) => route.isFirst);
    }
    _wasPaired = paired;
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) widget.store.resume();
  }

  @override
  Widget build(BuildContext context) {
    final store = widget.store;
    return MaterialApp(
      title: 'Jobradar',
      navigatorKey: _navigator,
      debugShowCheckedModeBanner: false,
      theme: buildTheme(Brightness.light),
      darkTheme: buildTheme(Brightness.dark),
      locale: const Locale('de'),
      supportedLocales: const [Locale('de')],
      localizationsDelegates: GlobalMaterialLocalizations.delegates,
      home: ListenableBuilder(
        listenable: store,
        builder: (context, _) {
          if (!store.ready) {
            return const Scaffold(
              body: Center(child: CircularProgressIndicator()),
            );
          }
          if (!store.paired) return PairingPage(store: store);
          return HomeShell(store: store);
        },
      ),
    );
  }
}
