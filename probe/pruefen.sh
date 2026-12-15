set -uo pipefail
export JOBRADAR_DB_PATH=/tmp/j.db JOBRADAR_WEB_PASSWORD=probe-passwort ANDROID_AVD_HOME="$HOME/.android/avd"; mkdir -p "$ANDROID_AVD_HOME"
P=de.uekala.jobradar.jobradar_mobile
export PATH="$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator:$ANDROID_HOME/cmdline-tools/latest/bin:$PATH"
echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' | sudo tee /etc/udev/rules.d/99-kvm.rules >/dev/null
sudo udevadm control --reload-rules; sudo udevadm trigger --name-match=kvm
I="system-images;android-35;default;x86_64"
yes | sdkmanager --install emulator platform-tools "$I" >/dev/null 2>&1
echo no | avdmanager create avd -n probe -k "$I" -d pixel_6 >/dev/null
/tmp/v/bin/python probe/server.py > probe/aus/server.txt 2>&1 & SERVER=$!
emulator -avd probe -no-window -no-audio -no-boot-anim -gpu swiftshader_indirect -no-snapshot > probe/aus/emulator.txt 2>&1 & EMU=$!
sleep 20; kill -0 $EMU || { cat probe/aus/emulator.txt; exit 1; }
timeout 400 adb wait-for-device shell 'while [ "$(getprop sys.boot_completed)" != 1 ]; do sleep 2; done'; sleep 15
adb install -r mobile/app/build/app/outputs/flutter-apk/app-debug.apk; adb shell pm grant $P android.permission.POST_NOTIFICATIONS
A=http://127.0.0.1:8099; J='-s -H Content-Type:application/json'
S=$(curl $J -u jobradar:$JOBRADAR_WEB_PASSWORD -d '{"server_url":"http://10.0.2.2:8099"}' $A/api/pairing | python3 -c 'import json,sys;print(json.load(sys.stdin)["pairing_secret"])')
D=$(curl $J -d "{\"pairing_secret\":\"$S\",\"device_name\":\"Probe\"}" $A/api/pair | python3 -c 'import json,sys;print(json.load(sys.stdin)["token"])')
K=$(curl $J -X PUT -H "Authorization: Bearer $D" -d '{"enabled":true}' $A/api/notices | python3 -c 'import json,sys;print(json.load(sys.stdin)["token"])')
cat > /tmp/m.xml <<X
<?xml version='1.0' encoding='utf-8' standalone='yes' ?>
<map><string name="urls">http://10.0.2.2:9&#10;http://10.0.2.2:8099</string><string name="token">$K</string><long name="after" value="0" /><string name="texts">{&quot;app&quot;:&quot;Jobradar&quot;,&quot;locked&quot;:&quot;Neue Mitteilung&quot;,&quot;channels&quot;:{&quot;jobs&quot;:&quot;Neue Stellen&quot;,&quot;problems&quot;:&quot;Suchlauf fehlgeschlagen&quot;}}</string></map>
X
adb push /tmp/m.xml /data/local/tmp/m.xml >/dev/null; adb shell chmod 644 /data/local/tmp/m.xml
adb shell "run-as $P sh -c 'mkdir -p shared_prefs && cat /data/local/tmp/m.xml > shared_prefs/mitteilungen.xml'"
zeige() { adb shell dumpsys notification --noredact | grep -E 'NotificationRecord.*jobradar|android.(title|text)=' | sort -u | cut -c1-200 | head -20; }
stand() { adb shell "run-as $P cat shared_prefs/mitteilungen.xml" | grep -E 'after|token' | sed 's/>[A-Za-z0-9_-]\{30,\}</>***</'; }
auftraege() { adb shell dumpsys jobscheduler $P | grep -E "JOB #.*$P|PERIODIC" | sort -u | head; }
echo "== 1 App starten, Auftrag wird eingetragen"
adb shell am start -W -n $P/.MainActivity >/dev/null; sleep 25; adb exec-out screencap -p > probe/aus/1-app.png; auftraege
echo "== 2 App beendet, zwei Meldungen liegen bereit"
/tmp/v/bin/python probe/melden.py 2; /tmp/v/bin/python probe/melden.py 1
adb shell input keyevent HOME; sleep 3; adb shell am kill $P; sleep 2; echo "Prozess: [$(adb shell pidof $P)]"
adb shell cmd jobscheduler run -f $P 4711; sleep 25; zeige; stand; echo "-- früher nachsehen:"; auftraege
adb shell cmd statusbar expand-notifications; sleep 4; adb exec-out screencap -p > probe/aus/2-mitteilungen.png; adb shell cmd statusbar collapse
echo "== 3 ohne Anstoß: der frühere Abruf kommt von selbst"
/tmp/v/bin/python probe/melden.py 0; adb shell am kill $P; sleep 150; zeige; stand
echo "== 4 entkoppelt: 401 mit Kopf schaltet aus"
curl $J -X DELETE -H "Authorization: Bearer $D" $A/api/session
adb shell cmd jobscheduler run -f $P 4711; sleep 20; echo "Stand: [$(stand)]"; auftraege
echo "== Abstürze"; timeout 60 adb logcat -d | grep -E 'FATAL|AndroidRuntime.*(Exception|Error)' | head
grep -E 'notices' probe/aus/server.txt | head -20
kill $SERVER $EMU; adb kill-server; sleep 3; kill -9 $EMU 2>/dev/null; exit 0
