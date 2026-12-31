#!/usr/bin/env bash
# Build news-pod.apk with only aapt2 / javac / d8 / zipalign / apksigner (no Gradle).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
ANDROID_HOME="${ANDROID_HOME:-$HOME/android-sdk}"
BUILD_TOOLS_VERSION="${BUILD_TOOLS_VERSION:-34.0.0}"
BT="$ANDROID_HOME/build-tools/$BUILD_TOOLS_VERSION"
PLATFORM_JAR="$ANDROID_HOME/platforms/android-34/android.jar"
OUT="$ROOT/dist/news-pod.apk"
BUILD="$ROOT/build/android"
KEYSTORE="$HERE/keystore/pod.p12"
KS_PASS="android"
KEY_ALIAS="pod"

if [ ! -f "$PLATFORM_JAR" ]; then
  echo "Android platform not found: $PLATFORM_JAR (set ANDROID_HOME)" >&2
  exit 1
fi

if [ ! -f "$KEYSTORE" ]; then
  mkdir -p "$(dirname "$KEYSTORE")"
  keytool -genkeypair -v -keystore "$KEYSTORE" -storetype PKCS12 \
    -alias "$KEY_ALIAS" -keyalg RSA -keysize 2048 -validity 10000 \
    -storepass "$KS_PASS" -keypass "$KS_PASS" \
    -dname "CN=AI Pod, O=Personal, C=CN" >/dev/null 2>&1
fi

rm -rf "$BUILD"
mkdir -p "$BUILD/gen" "$BUILD/classes" "$BUILD/dex" "$ROOT/dist"

"$BT/aapt2" compile --dir "$HERE/res" -o "$BUILD/res.zip"
"$BT/aapt2" link -o "$BUILD/base.apk" \
  -I "$PLATFORM_JAR" \
  --manifest "$HERE/AndroidManifest.xml" \
  --java "$BUILD/gen" \
  --min-sdk-version 21 --target-sdk-version 34 \
  --version-code 1 --version-name "1.0" \
  "$BUILD/res.zip"

find "$BUILD/gen" "$HERE/src" -name '*.java' > "$BUILD/sources.txt"
javac -J-Xmx512m --release 8 -encoding UTF-8 -cp "$PLATFORM_JAR" -d "$BUILD/classes" @"$BUILD/sources.txt"

find "$BUILD/classes" -name '*.class' > "$BUILD/classes.txt"
"$BT/d8" --release --min-api 21 --lib "$PLATFORM_JAR" \
  --output "$BUILD/dex" $(cat "$BUILD/classes.txt")

cp "$BUILD/base.apk" "$BUILD/unaligned.apk"
(cd "$BUILD/dex" && zip -q "$BUILD/unaligned.apk" classes.dex)

"$BT/zipalign" -f 4 "$BUILD/unaligned.apk" "$BUILD/aligned.apk"
"$BT/apksigner" sign --ks "$KEYSTORE" --ks-pass "pass:$KS_PASS" --key-pass "pass:$KS_PASS" \
  --ks-key-alias "$KEY_ALIAS" --out "$OUT" "$BUILD/aligned.apk"

echo "Built: $OUT"
"$BT/apksigner" verify --verbose "$OUT" | head -3
