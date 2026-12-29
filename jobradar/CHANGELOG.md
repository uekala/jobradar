# Änderungen der Jobradar-App

## 0.14.0

- **Bewerbungsfrist.** Nennt Karriere.NRW eine Frist, steht sie in der Liste, unter „Bewerbungen“ und in der Einzelansicht. In den letzten sieben Tagen ist sie bei neuen und gemerkten Stellen hervorgehoben, danach heißt es „Frist abgelaufen“. Der letzte Tag zählt noch mit. Ausgeblendet oder anders bewertet wird deswegen nichts.
- **Behoben: Karriere.NRW lieferte keine Stellen mehr.** Die Schnittstelle wurde umgebaut, jede Suche ergab null Treffer, und der Suchlauf meldete trotzdem „Erfolgreich“. Jobradar nutzt jetzt die neuen Suchfelder und liest alle Seiten; eine unerwartete Antwort steht als Fehler im Suchlauf.
- Schon gespeicherte Stellen von Karriere.NRW bekommen ihre Frist beim ersten Start aus den gespeicherten Daten. Die übrigen Quellen liefern keine.
- Schnittstelle: neues Feld `application_deadline` (JJJJ-MM-TT) in `GET /api/jobs` und in der Einzelansicht, auch je gleicher Anzeige; `POST /api/jobs` nimmt es an. Datenbankschema 9; vor der Umstellung entsteht wie immer ein Backup.

## 0.13.0

- **Abgelaufene Anzeigen verschwinden aus der Liste.** Nach jedem Suchlauf prüft Jobradar bis zu 40 gespeicherte Stellen der Arbeitsagentur, die nicht mehr in den Treffern standen. Ist eine Anzeige nicht mehr online, steht die Stelle unter „Ausgeblendet“ mit dem Vermerk „Anzeige offline“. Gelöscht wird nichts.
- Gemerktes, Beworbenes und Entschiedenes bleibt sichtbar; Gemerktes bekommt nur den Vermerk. Taucht eine Anzeige wieder auf, steht die Stelle wieder in der Liste.
- Gibt es dieselbe Stelle mehrfach, vertritt eine Anzeige die Gruppe, die noch online ist.
- Ein Fehler bei dieser Prüfung ändert das Ergebnis des Suchlaufs nicht.
- Schnittstelle: neues Feld `offline_at`, neuer Grund `offline` in `hidden`. Datenbankschema 8; vor der Umstellung entsteht wie immer ein Backup.

## 0.12.2

- Behoben: Ließ sich die Beschreibung einer neuen Stelle der Arbeitsagentur einmal nicht laden, blieb die Stelle dauerhaft ohne Beschreibung und mit zu wenig Punkten. Der Abruf wird jetzt beim nächsten Suchlauf nachgeholt, solange die Anzeige in den Treffern steht.
- Behoben: Scheiterten bei der Arbeitsagentur einzelne Suchbegriffe oder Beschreibungen, meldete der Suchlauf trotzdem „Erfolgreich“. Er heißt dann „Teilweise erfolgreich“ und nennt den Grund.
- Behoben: Bei Karriere.NRW verwarf ein einzelner Fehler alle Treffer der Quelle. Betroffene Stellen werden jetzt übersprungen und im Suchlauf genannt.
- Arbeitsagentur: Je Suchbegriff werden bis zu 150 statt 50 Treffer gelesen.
- Behoben: Ein durch einen Neustart unterbrochener Suchlauf blieb für immer auf „Läuft“ stehen. Er gilt jetzt als fehlgeschlagen.
- Schnittstelle: `PATCH /api/jobs/{id}` mit `null` in einem Feld ändert dieses Feld nicht mehr; `status: null` neben einer Notiz ergab bisher einen Serverfehler.

## 0.12.1

- Neues Basis-Image mit Python 3.14.11 und aktuellen Debian-Paketen: schließt bekannte Lücken in OpenSSL, glibc und weiteren Systembibliotheken. An den Funktionen ändert sich nichts.

## 0.12.0

- **Mindestpunkte wirken jetzt auch in der Liste.** Eine einzige verworfene Stelle konnte bisher fast alle anderen um 15 Punkte abwerten, weil dafür jedes Wort der Beschreibung zählte. So standen viele Stellen mit weniger Punkten in der Liste, als bei der Quelle eingestellt ist. Die Lernanpassung vergleicht jetzt nur noch Titel; gegen eine Stelle spricht ein Wort erst, wenn es in zwei verworfenen Titeln steht und nicht zu den eigenen Zielpositionen oder Kenntnissen gehört.
- Neue Stellen unter den Mindestpunkten ihrer Quelle werden ausgeblendet, nicht gelöscht. Unter „Alle Status“ gibt es dafür die Auswahl „Ausgeblendet“. Gemerktes, Beworbenes und Entschiedenes bleibt immer sichtbar.
- **Dubletten zusammengefasst.** Gleicher Titel, Arbeitgeber und Ort ergeben einen Eintrag; die übrigen Anzeigen stehen mit Link in der Einzelansicht. Eine erneut ausgeschriebene Stelle, die du schon verworfen oder beworben hast, taucht nicht wieder als neu auf. Gleiche Stellen an verschiedenen Orten bleiben getrennt.
- **Neue Bewertung.** Zielposition und Kernthemen im Titel zählen deutlich mehr als Erwähnungen in der Beschreibung. „Linux Administrator“ und „Linux-Administrator“ gelten als gleich, ebenso „System Engineer“ und „Systemingenieur“; eine Kenntnis im Titel wie bei „OpenShift Administrator“ zählt als Zielposition.
- Entgeltgruppen wie „EG 9a“, „E 11 TV-L“ und Spannen („EG 9b bis EG 11“) werden erkannt. Liegt eine Stelle eine Gruppe unter dem Ziel, kostet das 15 Punkte, darunter 30 (bisher 8).
- Gespeicherte Stellen aus Suchquellen werden beim Start, nach jedem Suchlauf und nach Änderungen an Profil oder Regeln neu bewertet. Übernommene und von Hand angelegte Stellen behalten ihre Punkte.
- Schnittstelle: `GET /api/jobs` liefert nur Sichtbares, mit `hidden=true` nur Ausgeblendetes; neu sind `hidden`, `duplicate_count` und in der Einzelansicht `duplicates`. Datenbankschema 7; vor der Umstellung entsteht wie immer ein Backup.

## 0.11.0

- **Benachrichtigungen direkt von der Handy-App.** Ist der Schalter in der App an (Einrichtung → Benachrichtigungen, ab App 1.1.0), zeigt sie neue Stellen und gescheiterte Suchläufe selbst. Home Assistant und ein fremder Dienst sind nicht beteiligt. Solange ein Handy selbst meldet, schickt Jobradar dasselbe nicht mehr an `notify_service`; hat sich drei Tage keines gemeldet, übernimmt wieder Home Assistant. Es gilt weiter `notify_min_score`.
- Neue Schnittstellen: `PUT /api/notices` und `GET /api/notices/new` mit eigenem Schlüssel je Handy, der nur Mitteilungen lesen darf. Datenbankschema 6 (Tabellen `notices`, `notice_phones`); vor der Umstellung entsteht wie immer ein Backup.

## 0.10.0

- **Neue Quelle Adzuna.** Stellen aus vielen Börsen, gesucht mit deinen Begriffen im Umkreis aus dem Suchprofil. Nötig ist ein kostenloser Schlüssel von developer.adzuna.com, einzutragen unter Einrichtung → „Adzuna hinzufügen“. Adzuna liefert nur einen Ausschnitt der Beschreibung; von Adzuna geschätzte Gehälter zählen nicht.
- **Neue Quelle Personio.** Offene Stellen einzelner Firmen, deren Karriereseite bei Personio liegt: Firmen unter Einrichtung → „Personio hinzufügen“ eintragen. Übernommen wird, was einen Suchbegriff im Titel hat.
- Gibt es eine Stelle von Adzuna oder Personio schon aus einer anderen Quelle (gleicher Titel, Arbeitgeber und Ort), legt Jobradar keine zweite an. Adzuna kommt im Suchlauf als letzte Quelle an die Reihe, damit das Original gewinnt.
- Der App-Key verlässt den Dienst nicht: Schnittstelle und Oberfläche zeigen ihn nur als `***`.
- Scheitert bei diesen Quellen ein einzelner Suchbegriff oder eine Firma, nennt der Suchlauf das, und die übrigen Treffer bleiben.

## 0.9.3

- **service.bund.de entfernt.** Die Seite ist im Dezember 2026 neu gestartet und bietet den RSS-Feed, den Jobradar gelesen hat, nicht mehr an; jeder Suchlauf endete deshalb mit „HTTP 404“. Eine eingerichtete Quelle wird beim Start einmalig ausgeschaltet und steht danach mit Link in der Merkliste. Gespeicherte Stellen bleiben.

## 0.9.2

- Das Image bringt eine Container-Prüfung mit (`HEALTHCHECK` auf `/api/health`, alle 60 Sekunden). Docker und Unraid zeigen den Container damit als „healthy“ oder „unhealthy“; als Home-Assistant-App startet der Watchdog sie neu, wenn die Prüfung dreimal hintereinander scheitert. Der gleichlautende Eintrag in `deploy/standalone/docker-compose.yml` entfällt.

## 0.9.1

- Behoben: Stellen, deren ID einen Schrägstrich enthält (manche Referenznummern der Arbeitsagentur, z. B. `13319-905225/1_7948CS-S`), ließen sich nicht öffnen, merken oder verwerfen. Die Handy-App meldete „Not Found“. Die Schnittstellen für Stellen, Regeln und Quellen nehmen die ID jetzt auch mit Schrägstrich an.

## 0.9.0

- **Handy-App koppeln.** Im eigenständigen Betrieb (Docker) gibt es unter Einrichtung die Karte „Handy-App“: „Handy koppeln“ zeigt einen QR-Code, den die Android-App scannt. Der Code gilt zehn Minuten und nur einmal.
- Jedes Handy bekommt ein eigenes Token statt des Passworts der Oberfläche. Gespeichert wird nur dessen Hash; in der Liste der gekoppelten Geräte lässt es sich mit „Entfernen“ entziehen.
- Neue Schnittstellen: `POST /api/pairing`, `POST /api/pair`, `GET /api/devices`, `DELETE /api/devices/{id}`, `DELETE /api/session`. `/api/meta` nennt mit `pairing`, ob die Kopplung angeboten wird.
- Datenbankschema 5 (Tabelle `devices`); vor der Umstellung entsteht wie immer ein Backup.
- Mit dieser Version ausgeliefert: helles Farbschema, wenn das Gerät hell eingestellt ist, und Rückfragen im eigenen Fenster statt im Browserdialog.

## 0.8.5

- Regeln und eigene Quellen löschen ohne Rückfrage: Der Eintrag ist sofort weg, die Meldung „… gelöscht“ hat acht Sekunden lang den Knopf „Rückgängig“, der ihn unverändert wieder anlegt. Bisher fragte ein Browserfenster „wirklich löschen?“, zurückholen ließ sich danach nichts.
- Tastatur: In einem geöffneten Fenster (Stelle, Quelle, Regel, Suchprofil) bleibt die Tab-Taste im Fenster. Bisher wanderte der Fokus nach dem letzten Knopf auf die Seite dahinter.

## 0.8.4

- Handy: Das Suchfeld über der Stellenliste nimmt die ganze Breite ein, Status und Score stehen nebeneinander darunter, die Sortierung in einer eigenen Zeile. Bisher teilte sich das Suchfeld die Zeile mit dem Status-Filter, und sein Hinweistext war abgeschnitten.
- Behoben (seit 0.8.2): Auf dem Handy ragte das Statusschild „Letzter Suchlauf fehlgeschlagen“ über den rechten Rand, die Seite ließ sich dann seitlich verschieben. Passt das Schild nicht neben den Namen, rutscht es jetzt in eine eigene Zeile.
- Bildschirmfotos in der README zeigen den aktuellen Stand (Reiter, Schnellknöpfe, Sortierung).

## 0.8.3

- Eigene Quellen sind als Merkliste gekennzeichnet: In der Liste steht „Merkliste – wird nicht automatisch abgefragt“ statt „Aktiv“, dazu ein Link „Öffnen“ zur hinterlegten Adresse. Beim Anlegen und Bearbeiten sagt ein Hinweis, dass Jobradar nur Arbeitsagentur, Karriere.NRW und service.bund.de selbst durchsucht. Der Knopf heißt jetzt „+ Eigene Quelle“.
- „Suche starten“ und die ersten Schritte zählen nur noch Quellen, die Jobradar abfragen kann. Ist nur eine eigene Quelle eingeschaltet, entsteht kein leerer Suchlauf mehr.
- Der Typ einer angebundenen Quelle lässt sich beim Bearbeiten nicht mehr ändern; bisher hörte Jobradar danach stillschweigend auf, sie abzufragen.
- `/api/sources` nennt je Quelle `searchable` und die Liste der angebundenen Quellen (`supported`).

## 0.8.2

- Erste Schritte: Ohne Stellen zeigt die Liste drei Schritte mit Knöpfen (Suchprofil ausfüllen, Quelle einschalten, Suche starten) und hakt Erledigtes ab. Findet ein Suchlauf nichts, steht dort, was mehr Treffer bringt.
- „Suche starten“ ohne eingeschaltete Quelle legt keinen leeren Suchlauf mehr an, sondern führt zur Einrichtung. Start, Ergebnis und Fehler eines Suchlaufs erscheinen zusätzlich als Meldung am unteren Rand.
- Einrichtung: Das Suchprofil steht vor den Suchquellen, weil die Quellen seine Begriffe verwenden.
- Quellen und Regeln: Der Name genügt, die technische ID wird daraus gebildet (Umlaute werden umgeschrieben). Eine neue Quelle oder Regel überschreibt keine vorhandene mit gleicher ID mehr.
- Die Liste lädt alle Stellen statt nur der ersten 200; Suche und Filter erfassen damit die ganze Datenbank.
- Schneller: Die Liste holt nur noch die angezeigten Felder (`/api/jobs?compact=true`, ohne Beschreibung und Rohdaten), und Antworten werden komprimiert übertragen.
- Das Suchfeld passt mit seinem Hinweistext auf schmale Handys, das Statusschild oben bricht nicht mehr um, und Meldungen am unteren Rand nutzen auf dem Handy die volle Breite.

## 0.8.1

- Reiter „Stellen / Bewerbungen / Einrichtung“ passen auch auf Handys mit 320 px Breite.
- Screenreader: Die Filter „Status“ und „Mindest-Score“ und das Dateifeld beim Import haben eine Beschriftung.
- Eigenes Symbol im Browser-Tab.

## 0.8.0

- **Bewerbungen.** Neue Ansicht mit drei Spalten Gemerkt, Beworben und Absage, jeweils mit Datum. Bewerbungen ohne Antwort seit 14 Tagen sind markiert.
- **Schnellknöpfe.** An jeder Stelle stehen die nächsten Schritte („Merken“, „Beworben“, „Verwerfen“ …). Sie wirken sofort, eine Meldung bietet „Rückgängig“.
- **Statusverlauf.** Jeder Statuswechsel wird mit Datum festgehalten und im Stellenfenster angezeigt.
- **Sortierung.** Beste Treffer, Neueste, Zuletzt gesehen oder Ort A–Z; die Wahl bleibt gespeichert.
- **Einrichtung.** Suchquellen, Suchprofil, Bewertungsregeln und Datenübernahme liegen jetzt in einem eigenen Reiter statt in der Seitenleiste.

## 0.7.1

- **Bedienung.** Fenster schließen mit Escape und Klick daneben, der Fokus springt ins erste Eingabefeld und danach zurück. Stellenkarten lassen sich mit Tab und Enter öffnen.
- Meldungen erscheinen unten als kurze Einblendung statt als Browser-Hinweis, Fehler rot.
- Der Status oben zeigt „Keine Verbindung“ oder „Letzter Suchlauf fehlgeschlagen“ statt immer „System bereit“; die Begrüßung folgt der Tageszeit.
- Leere Liste: Hinweis auf Quelle und Suchlauf, bei aktiven Filtern „Filter zurücksetzen“. Ladefehler mit „Erneut versuchen“.
- „… hinzufügen“ verschwindet, sobald die Quelle eingerichtet ist. Der überholte Hinweis „Score-Berechnung folgt separat“ ist weg.

## 0.7.0

- **service.bund.de als Quelle.** Stellen von Bund, Ländern und Kommunen aus dem RSS-Feed von service.bund.de, wie in der bisherigen Home-Assistant-Integration. Eine Abfrage je Suchbegriff mit 30 Sekunden Pause; einrichten über „service.bund.de hinzufügen“. Die Seite schließt ihren Suchpfad in der robots.txt für automatische Abrufe aus, deshalb fragt Jobradar vor dem Einrichten nach.
- **Einrichtungsdatei.** Liegt beim Start `data/einrichtung.json` vor, übernimmt Jobradar daraus Suchprofil, Quellen und Bewertungsregeln einmal und benennt die Datei danach um. Anleitung unter `deploy/standalone`.
- **Regeln nur im Titel.** Bewertungsregeln können nur den Titel durchsuchen („Nur im Titel suchen“). So werten Begriffe wie „Junior“ oder „Praktikum“ keine passende Stelle ab, nur weil sie in der Beschreibung vorkommen.

## 0.6.0

- **Eigenständiger Betrieb.** Jobradar läuft auch ohne Home Assistant OS als gewöhnlicher Docker-Container, zum Beispiel auf Unraid. Fertiges Image für amd64 und arm64 unter `ghcr.io/uekala/jobradar`, Anleitung unter `deploy/standalone`.
- **Eigene Anmeldung.** Mit `JOBRADAR_WEB_PASSWORD` fragen Oberfläche und API nach Benutzername und Passwort. Nach fünf falschen Anmeldungen ist die Adresse fünf Minuten gesperrt, und schreibende Anfragen von fremden Seiten werden abgelehnt. Als Home-Assistant-App meldet weiterhin Home Assistant an.
- **Meldungen ohne Supervisor.** Im eigenständigen Betrieb gehen die Benachrichtigungen über `HA_URL` und `HA_TOKEN` an Home Assistant.
- Uhrzeit, Benachrichtigungsdienst und Mindestpunktzahl lassen sich auch als Umgebungsvariablen setzen (`JOBRADAR_SEARCH_TIME`, `JOBRADAR_NOTIFY_SERVICE`, `JOBRADAR_NOTIFY_MIN_SCORE`).

## 0.5.1

- **Korrektur:** Die Seitenleiste des Dashboards war breiter als vorgesehen und lief über den rechten Rand; auf dem Handy war die Seite seitlich verschiebbar und die Punkte der Stellen abgeschnitten. Kopfzeilen mit mehreren Knöpfen brechen jetzt um.
- Der letzte Suchlauf zeigt seinen Status auf Deutsch („Erfolgreich“ statt „success“).

## 0.5.0

- **Arbeitsagentur als Quelle.** Jobradar sucht jetzt direkt in der Jobbörse der Bundesagentur für Arbeit: im Umkreis und, wenn im Suchprofil gewählt, bundesweit nach Stellen mit Homeoffice. Gehalt, Homeoffice und die Beschreibung kommen aus der Anzeige. Einrichten über „Arbeitsagentur hinzufügen“ im Dashboard.
- **Täglicher Suchlauf.** Die App sucht einmal am Tag von selbst, ab der Uhrzeit aus der Konfiguration (Standard 06:30 Uhr). War die App zu dieser Zeit aus, holt sie den Lauf am selben Tag nach.
- **Meldung neuer Stellen.** Nach dem täglichen Lauf meldet Jobradar neue Stellen ab einer einstellbaren Punktzahl über einen Benachrichtigungsdienst von Home Assistant, mit den drei besten Treffern. Ein fehlgeschlagener Lauf wird ebenfalls gemeldet. Dafür braucht die App Zugriff auf die Home-Assistant-Schnittstelle.
- Dieselbe Anzeige wird nicht doppelt angelegt, auch wenn sie aus dem bisherigen Jobradar unter einer anderen Kennung übernommen wurde. Status, Notiz und Punkte übernommener Stellen bleiben bei einem Suchlauf unverändert.
- Quellen können eine Mindestpunktzahl haben (`min_score`); neue Stellen darunter werden nicht aufgenommen.
- Es läuft immer nur ein Suchlauf gleichzeitig.
- **Korrektur:** Beim Bearbeiten einer Quelle im Dashboard gingen ihre Einstellungen verloren.
- Die Datenübernahme nimmt den Export auch als eingefügten Text an. Die bisherige Übersichtsseite hat dafür die Schaltfläche „Export kopieren“.
- Neue Schnittstelle `GET /api/schedule`.

## 0.4.0

- **Datenübernahme.** Im Dashboard unter „Datenübernahme“ lässt sich der Export des bisherigen Jobradars einlesen. Zuerst läuft immer ein Probelauf mit Bericht; übernommen wird erst nach Bestätigung und nur, wenn der Probelauf fehlerfrei ist.
- Übernommene Stellen behalten ihre ID, ihren Status, ihre Notiz und ihre Punkte. Die Detailansicht zeigt dazu die bisherige Einschätzung („Passt, weil“, „Aber“, Gehalt).
- Jedes Dokument des Exports wird zusätzlich unverändert archiviert. Ein zweiter Import derselben Datei ändert nichts.
- Neue Schnittstellen `POST /api/import` und `GET /api/imports`. Beschreibung in `docs/import.md`.
- **Korrektur:** Das Dashboard lud keine Daten und reagierte auf keine Schaltfläche, weil ein Zeichenfehler das ganze Skript ungültig machte.
- **Korrektur:** Pausierte Bewertungsregeln wurden trotzdem angewendet.
- Datenbankschema 4. Vor der Umstellung entsteht automatisch ein geprüftes Backup.

## 0.3.0

- **Tägliche Datensicherung.** Beim Start und danach stündlich prüft die App, ob das letzte Backup älter als 24 Stunden ist, und legt dann ein geprüftes Backup unter `/data/backups` an. So entstehen auch dann tägliche Backups, wenn die App wochenlang ohne Neustart läuft. Von den täglichen und manuellen Backups bleiben die 14 neuesten; Backups vor Migrationen werden nie automatisch gelöscht.
- **Backup vor jeder Migration.** Bevor eine bestehende Datenbank auf ein neues Schema gebracht wird, entsteht ein geprüftes Backup. Schlägt es fehl, läuft die Migration nicht.
- **Konsistente Home-Assistant-Backups.** Home Assistant hält die App während einer Sicherung kurz an (`backup: cold`), damit die SQLite-Datei nie mitten in einem Schreibvorgang gesichert wird.
- **Sauberes Anhalten für Cold Backups.** Beim Stoppen beendet die App eine laufende Sicherung und schließt die Datenbank, bevor sie sich beendet. Offene Anfragen bekommen höchstens 5 Sekunden, damit Home Assistant die App nie hart abbrechen muss (Standard-Wartezeit 10 Sekunden). Reste einer abgebrochenen Sicherung (`*.db.partial`) werden beim nächsten Start entfernt.
- **Prüfbarer Backup-/Restore-Test.** `tests/test_cold_backup_cycle.py` startet den Dienst mit dem Befehl aus dem Dockerfile, stoppt ihn wie Home Assistant per SIGTERM, archiviert `/data`, stellt das Archiv in ein leeres `/data` wieder her und vergleicht alle Datensätze. Ein zweiter Test stoppt die App mitten in Schreibzugriffen und prüft, dass jeder bestätigte Datensatz erhalten bleibt.
- Neue Schnittstellen `GET /api/backups` und `POST /api/backups` (räumt danach alte tägliche und manuelle Backups auf), dazu `python -m app.backup` (`create`, `list`, `verify`, `restore-to`).
- Versionsangaben in `config.yaml`, App und CHANGELOG werden per Test abgeglichen; ab 0.3.0 muss `backup: cold` gesetzt sein.
- Wiederherstellen schreibt immer in eine neue Datei; die Live-Datenbank wird nie überschrieben.

## 0.2.0

- Eigenständiger Dienst mit FastAPI, SQLite und Dashboard.
