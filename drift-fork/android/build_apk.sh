#!/usr/bin/env bash
# Drift Fork V0.02 Type D Android horizontal APKs Ver A + Ver B.
# Side-by-side packages com.cat.driftfork.a / .b, same signing key.
set -euo pipefail
cd "$(dirname "$0")"
TC="$HOME/workspace/video-trimmer/android/toolchain"
SDK="$TC/sdk"; BT="$SDK/build-tools/34.0.0"
ANDROID_JAR="$SDK/platforms/android-34/android.jar"
export JAVA_HOME="$TC/jdk"; JAVA="$JAVA_HOME/bin/java"
mkdir -p signing
KS="signing/drift-fork.keystore"
if [ ! -f "$KS" ]; then echo "signing key missing: $KS" >&2; exit 1; fi
FILES_DIR="$HOME/workspace/goals/offline-video-editing-software-for-windows-and-android/files"
mkdir -p "$FILES_DIR"
for VER in A B; do
  LOWER=$(echo "$VER" | tr 'A-Z' 'a-z')
  rm -rf build && mkdir -p build/compiled build/classes build/dex build/gen assets build/src
  cp -r src/* build/src/
  sed -i "s/static final String ENGINE = \"A\"/static final String ENGINE = \"$VER\"/" \
    build/src/com/cat/driftfork/MainActivity.java
  sed -e "s/package=\"com.cat.driftfork\"/package=\"com.cat.driftfork.$LOWER\"/" \
      -e "s/android:versionCode=\"1\"/android:versionCode=\"2\"/" \
      -e "s/android:versionName=\"0.01TypeD\"/android:versionName=\"0.02TypeD-Ver$VER\"/" \
      -e "s/android:label=\"Drift Fork Type D\"/android:label=\"Drift Fork Type D Ver $VER\"/" \
      AndroidManifest.xml > build/AndroidManifest.xml
  "$BT/aapt2" compile --dir res -o build/compiled/res.zip
  "$BT/aapt2" link -o build/unsigned.apk -I "$ANDROID_JAR" --manifest build/AndroidManifest.xml \
    -A assets --java build/gen --min-sdk-version 29 --target-sdk-version 34 build/compiled/res.zip
  find build/src build/gen -name '*.java' > build/sources.txt
  "$JAVA_HOME/bin/javac" -source 8 -target 8 -Xlint:-options -encoding UTF-8 \
    -classpath "$ANDROID_JAR" -d build/classes @build/sources.txt
  "$JAVA" -Xmx512m -cp "$BT/lib/d8.jar" com.android.tools.r8.D8 --release --min-api 29 \
    --lib "$ANDROID_JAR" --output build/dex $(find build/classes -name '*.class')
  cp build/unsigned.apk build/with-dex.apk
  (cd build/dex && zip -q ../with-dex.apk classes.dex)
  "$BT/zipalign" -f -p 4 build/with-dex.apk build/aligned.apk
  OUT="$FILES_DIR/Drift-Fork-V0.02-Type-D-Ver-$VER.apk"
  "$JAVA" -Xmx512m -cp "$BT/lib/apksigner.jar" com.android.apksigner.ApkSignerTool sign \
    --ks "$KS" --ks-pass pass:android --key-pass pass:android --out "$OUT" build/aligned.apk
  cp "$OUT" "Drift-Fork-V0.02-Type-D-Ver-$VER.apk"
  "$JAVA" -cp "$BT/lib/apksigner.jar" com.android.apksigner.ApkSignerTool verify --verbose "$OUT" 
  "$BT/aapt2" dump badging "$OUT" 
  ls -lh "$OUT"
done
