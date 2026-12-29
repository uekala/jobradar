# Änderungen der Handy-App

## 1.2.0

- **Ausgeblendetes ansehen.** Der Statusfilter hat die Auswahl „Ausgeblendet“. Jede Karte nennt den Grund: „Anzeige offline“, „Doppelte Anzeige“ oder „Unter den Mindestpunkten“. „Merken“ holt eine Stelle zurück in die Liste. Braucht Jobradar 0.12.0 oder neuer auf dem Server.
- Gemerkte und beworbene Stellen zeigen ebenfalls, wenn die Anzeige offline ist (ab Server 0.13.0).
- **Bewerbungsfrist** in Liste, Bewerbungen und Einzelansicht, in den letzten sieben Tagen hervorgehoben (ab Server 0.14.0). Eine Frist nennt bisher nur Karriere.NRW.

## 1.1.0

- **Benachrichtigungen von der App selbst**, ohne Home Assistant und ohne fremden Dienst: neue Stellen ab deiner Mindestpunktzahl und gescheiterte Suchläufe. Einschalten unter Einrichtung → Benachrichtigungen. Die App fragt dafür etwa alle 15 Minuten deinen Server, auch wenn sie zu ist.
- Ein Tipp auf die Meldung öffnet die Stelle, bei mehreren die Liste. „Arten und Töne“ führt zu den Einstellungen von Android. Auf dem Sperrbildschirm steht nur „Neue Mitteilung“.
- Braucht Jobradar 0.11.0 oder neuer auf dem Server.

## 1.0.1

- service.bund.de steht nicht mehr zur Auswahl; die Seite bietet keinen RSS-Feed mehr an.

## 1.0.0

- Erste Fassung für Android. Die App koppelt sich per QR-Code mit dem eigenständigen Jobradar (ab Version 0.9.0, Einrichtung → Handy-App) und bekommt ein eigenes Token; das Passwort der Oberfläche steht nie auf dem Handy.
- **Stellen:** Liste mit Suche, Filter nach Status und Mindest-Score, Sortierung und Schnellknöpfen („Merken“, „Verwerfen“ …) mit „Rückgängig“. Die Detailseite zeigt, wie sich der Match-Score zusammensetzt, den Verlauf, Notizen und öffnet die Originalanzeige.
- **Bewerbungen:** Gemerkt, Beworben und Absage mit Datum; Bewerbungen ohne Antwort seit 14 Tagen sind markiert.
- **Suche:** Kennzahlen, „Suche starten“ mit den neu gefundenen Stellen und die letzten Suchläufe mit Fehlern.
- **Einrichtung:** Suchprofil, Suchquellen und Bewertungsregeln bearbeiten, Serveradresse ändern, Kopplung aufheben.
