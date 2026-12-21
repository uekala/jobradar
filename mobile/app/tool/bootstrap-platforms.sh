#!/usr/bin/env bash
set -euo pipefail

if ! command -v flutter >/dev/null 2>&1; then
  echo "Flutter SDK nicht gefunden. Installiere zuerst den Flutter Stable Channel." >&2
  exit 1
fi

if [[ -d android ]]; then
  echo "Android-Projektdateien existieren bereits. Bootstrap wird aus Sicherheitsgründen abgebrochen." >&2
  echo "Prüfe die vorhandenen Plattformdateien und führe flutter create nicht erneut darüber aus." >&2
  exit 1
fi

flutter create \
  --project-name jobradar_mobile \
  --org de.uekala.jobradar \
  --platforms android \
  .

python3 - <<'PY'
from pathlib import Path
import re

android = Path("android/app/src/main")
manifest_path = android / "AndroidManifest.xml"
manifest = manifest_path.read_text(encoding="utf-8")
manifest, replacements = re.subn(
    r'android:icon="[^"]+"',
    'android:icon="@mipmap/ic_launcher"',
    manifest,
    count=1,
)
if replacements != 1:
    raise SystemExit("Das Standard-App-Icon in AndroidManifest.xml wurde nicht gefunden.")
manifest, replacements = re.subn(
    r'android:label="[^"]+"',
    'android:label="Jobradar"',
    manifest,
    count=1,
)
if replacements != 1:
    raise SystemExit("Der App-Name in AndroidManifest.xml wurde nicht gefunden.")
manifest_path.write_text(manifest, encoding="utf-8")

# App-Zeichen: die Lupe aus der Weboberfläche.
MARK = """    <!-- Glas -->
    <path
        android:strokeColor="{main}"
        android:strokeWidth="7"
        android:pathData="M49,35 a14,14 0 1 1 -0.1,0 Z" />
    <!-- Griff -->
    <path
        android:strokeColor="{main}"
        android:strokeWidth="8"
        android:strokeLineCap="round"
        android:pathData="M59.5,59.5 L73,73" />
"""
VECTOR = """<?xml version="1.0" encoding="utf-8"?>
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="108dp"
    android:height="108dp"
    android:viewportWidth="108"
    android:viewportHeight="108">
{mark}</vector>
"""

drawable = android / "res/drawable"
drawable.mkdir(parents=True, exist_ok=True)
(drawable / "ic_launcher_foreground.xml").write_text(
    VECTOR.format(mark=MARK.format(main="#071522")), encoding="utf-8")
# Einfarbige Fassung für die thematischen Symbole ab Android 13.
(drawable / "ic_launcher_monochrome.xml").write_text(
    VECTOR.format(mark=MARK.format(main="#FFFFFF")), encoding="utf-8")
(drawable / "ic_launcher_background.xml").write_text("""<?xml version="1.0" encoding="utf-8"?>
<shape xmlns:android="http://schemas.android.com/apk/res/android" android:shape="rectangle">
    <gradient
        android:angle="315"
        android:startColor="#76B4FF"
        android:endColor="#6CE0BA" />
</shape>
""", encoding="utf-8")

adaptive = """<?xml version="1.0" encoding="utf-8"?>
<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@drawable/ic_launcher_background" />
    <foreground android:drawable="@drawable/ic_launcher_foreground" />
    <monochrome android:drawable="@drawable/ic_launcher_monochrome" />
</adaptive-icon>
"""
resource_dir = android / "res" / "mipmap-anydpi-v26"
resource_dir.mkdir(parents=True, exist_ok=True)
(resource_dir / "ic_launcher.xml").write_text(adaptive, encoding="utf-8")
(resource_dir / "ic_launcher_round.xml").write_text(adaptive, encoding="utf-8")
PY

python3 "$(dirname "${BASH_SOURCE[0]}")/configure-android-manifest.py"
python3 "$(dirname "${BASH_SOURCE[0]}")/configure-android-notices.py"

echo "Android-Projektdateien wurden erstellt."
echo "Nächster Schritt: flutter pub get && flutter test"
