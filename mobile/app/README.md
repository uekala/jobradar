# Jobradar fürs Handy

Flutter-App für Android. Sie zeigt und ändert denselben Datenstand wie die Weboberfläche des eigenständigen
Jobradar (Docker, ab Version 0.9.0). Mit der Home-Assistant-App von Jobradar funktioniert sie nicht, weil deren
Oberfläche nur über Home-Assistant-Ingress erreichbar ist.

## Koppeln

1. Jobradar im Browser öffnen, Einrichtung → Handy-App → „Handy koppeln“.
2. Die Adresse eintragen, unter der das Handy den Server erreicht, zum Beispiel `http://server:8096` oder den
   Tailscale-Namen. Unterwegs muss das Handy im selben VPN sein; die App braucht keinen öffentlichen Zugang.
3. „Code erzeugen“ und den QR-Code in der App scannen. Der Code gilt zehn Minuten und nur einmal.

Die App speichert nur Serveradresse und Gerätetoken, im Schlüsselspeicher des Handys. Das Token lässt sich in der
Weboberfläche unter Einrichtung → Handy-App mit „Entfernen“ entziehen.

Die Adresse darf `http://` sein. Im Heimnetz geht das Token dann unverschlüsselt über die Leitung, wie bisher das
Passwort der Weboberfläche; über Tailscale ist die Verbindung verschlüsselt.

## Installieren und aktualisieren

Releases der App haben den Tag `mobile-v<Version>`, die signierte APK hängt daran. In Obtainium als Quelle
`https://github.com/uekala/jobradar` eintragen und den Filter für Release-Titel leer lassen. Obtainium vergleicht den
Filter mit dem Titel („Jobradar Mobile 1.1.0“), nicht mit dem Tag; `mobile-v` würde also nichts finden. Kommen später
Releases des Dienstes dazu, `Jobradar Mobile` als Filter setzen.

## Entwickeln

```bash
cd mobile/app
bash tool/bootstrap-platforms.sh   # erzeugt android/, nur einmal
flutter pub get
flutter analyze
flutter test
flutter run
```

Der Ordner `android/` liegt nicht im Repository. `tool/bootstrap-platforms.sh` erzeugt ihn mit `flutter create`
und richtet App-Namen, App-Zeichen, HTTP-Erlaubnis und Backup-Ausschlüsse ein.

## Aufbau

| Ordner | Inhalt |
|---|---|
| `lib/core` | Kopplungscode, HTTP-Client, Sitzungsspeicher, Datenhaltung, Filter und Texte |
| `lib/features` | Bildschirme: Kopplung, Stellen, Stelle, Bewerbungen, Suche, Einrichtung |
| `test` | Tests für Kopplungscode, Filter und die wichtigsten Abläufe |
| `tool` | Erzeugt und konfiguriert den Android-Ordner: App-Zeichen, Manifest, Signatur |

## Veröffentlichen

Ein Tag `mobile-v<Version>` (passend zur Version in `pubspec.yaml`) baut eine signierte Android-APK und hängt sie
an ein GitHub-Release. Dafür müssen im Repository die Secrets `ANDROID_KEYSTORE_BASE64`,
`ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS` und `ANDROID_KEY_PASSWORD` hinterlegt sein. Ohne Tag entsteht bei
jedem Push eine Debug-APK als Artefakt des Workflows; sie eignet sich zum Testen, lässt sich aber nicht über eine
installierte Version installieren.
