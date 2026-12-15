#!/usr/bin/env python3
"""Das von `flutter create` erzeugte Android-Projekt für eigene Mitteilungen vorbereiten.

* Legt ``Mitteilungen.kt`` neben die MainActivity: Sie fragt den Server regelmäßig im
  Hintergrund und zeigt die Mitteilungen an, ohne fremden Dienst und ohne Plugin.
* Verbindet die MainActivity damit.
* Trägt Berechtigungen und den Auftrag in das Manifest ein und legt das Symbol an.

Das Skript ist idempotent und scheitert laut,
wenn sich die Vorlage auf eine Weise geändert hat, die es nicht versteht.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parent / "android" / "Mitteilungen.kt"
DEFAULT_MAIN = Path("android/app/src/main")
PERMISSIONS = (
    "android.permission.POST_NOTIFICATIONS",
    # Der Auftrag wartet auf ein Netz und überlebt einen Neustart des Handys.
    "android.permission.ACCESS_NETWORK_STATE",
    "android.permission.RECEIVE_BOOT_COMPLETED",
)
SERVICE = (
    "        <service\n"
    '            android:name=".MitteilungenJob"\n'
    '            android:exported="false"\n'
    '            android:permission="android.permission.BIND_JOB_SERVICE"/>\n'
)
BODY = """
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        Mitteilungen.attach(this, flutterEngine.dartExecutor.binaryMessenger)
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        Mitteilungen.permissionAnswered(requestCode, grantResults)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        Mitteilungen.opened(intent)
    }
}
"""
IMPORTS = ("import android.content.Intent", "import io.flutter.embedding.engine.FlutterEngine")
# Die Lupe der App, einfarbig und ohne den Rand des App-Symbols.
ICON = """<?xml version="1.0" encoding="utf-8"?>
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="24dp"
    android:height="24dp"
    android:viewportWidth="52"
    android:viewportHeight="52">
    <group android:translateX="-28" android:translateY="-28">
        <path
            android:strokeColor="#FFFFFF"
            android:strokeWidth="7"
            android:pathData="M49,35 a14,14 0 1 1 -0.1,0 Z" />
        <path
            android:strokeColor="#FFFFFF"
            android:strokeWidth="8"
            android:strokeLineCap="round"
            android:pathData="M59.5,59.5 L73,73" />
    </group>
</vector>
"""


class NoticesSetupError(RuntimeError):
    """Das Android-Projekt sieht nicht aus wie erwartet."""


def package_of(code: str) -> str:
    found = re.search(r"^package\s+([\w.]+)", code, re.MULTILINE)
    if found is None:
        raise NoticesSetupError("MainActivity.kt nennt kein Paket.")
    return found.group(1)


def connected(code: str) -> str:
    """MainActivity.kt mit der Verbindung zu den Mitteilungen."""
    if "Mitteilungen.attach" in code:
        return code
    if "configureFlutterEngine" in code or not re.search(r"class MainActivity\s*:\s*FlutterActivity\(\)", code):
        raise NoticesSetupError("MainActivity.kt hat eine unerwartete Form.")
    # Die Vorlage von Flutter hat eine leere Klasse ohne Klammern.
    end = code.rstrip()
    code = (end[:-1].rstrip() if end.endswith("}") else end + " {") + "\n" + BODY.lstrip("\n")
    opening = re.search(r"^import .*$", code, re.MULTILINE)
    if opening is None:
        raise NoticesSetupError("MainActivity.kt hat keine Importe.")
    missing = "".join(line + "\n" for line in IMPORTS if line not in code)
    return code[: opening.start()] + missing + code[opening.start() :]


def manifest_with_job(manifest: str) -> str:
    """Das Manifest mit den Berechtigungen und dem Auftrag."""
    opening = re.search(r"<manifest\b[^>]*>", manifest, re.DOTALL)
    if opening is None or manifest.count("</application>") != 1:
        raise NoticesSetupError("AndroidManifest.xml hat eine unerwartete Form.")
    missing = [p for p in PERMISSIONS if f'android:name="{p}"' not in manifest]
    lines = "".join(f'\n    <uses-permission android:name="{p}"/>' for p in missing)
    manifest = manifest[: opening.end()] + lines + manifest[opening.end() :]
    if ".MitteilungenJob" not in manifest:
        end = manifest.rfind("\n", 0, manifest.index("</application>")) + 1
        manifest = manifest[:end] + SERVICE + manifest[end:]
    return manifest


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else DEFAULT_MAIN
    try:
        activities = list(root.rglob("MainActivity.kt"))
        if len(activities) != 1:
            raise NoticesSetupError(f"Erwartet genau eine MainActivity.kt, gefunden: {len(activities)}.")
        code = activities[0].read_text(encoding="utf-8")
        activity = connected(code)
        manifest_path = root / "AndroidManifest.xml"
        if not manifest_path.is_file():
            raise NoticesSetupError(f"Manifest nicht gefunden: {manifest_path}")
        manifest = manifest_with_job(manifest_path.read_text(encoding="utf-8"))
        source = SOURCE.read_text(encoding="utf-8").replace("__PACKAGE__", package_of(code))
    except NoticesSetupError as error:
        print(f"Mitteilungen nicht vorbereitet: {error}", file=sys.stderr)
        return 1
    activities[0].write_text(activity, encoding="utf-8")
    activities[0].with_name("Mitteilungen.kt").write_text(source, encoding="utf-8")
    manifest_path.write_text(manifest, encoding="utf-8")
    drawable = root / "res" / "drawable"
    drawable.mkdir(parents=True, exist_ok=True)
    (drawable / "ic_mitteilung.xml").write_text(ICON, encoding="utf-8")
    print("Android: Mitteilungen im Hintergrund vorbereitet.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
