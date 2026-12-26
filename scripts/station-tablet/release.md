# A release of the tablet shell (P-154 D4)

The release key never leaves the owner's disk. CI builds the release APK
unsigned and aligned (`.github/workflows/kiosk-android.yml`, job «release»:
`assembleRelease`, then `zipalign -p -f 4`, the SHA-256 in the job summary, the
file kept as the artifact `prometheya-kiosk-unsigned`); he signs it on his
laptop. The signed APK is committed as `Frontend/public/kiosk/prometheya-kiosk.apk`
with `version.json` beside it and rides the ordinary deploy.

These are his hands. The password is typed at the tool's own prompt in his own
terminal, never as an argument; the session neither runs these commands nor
reads the folder, and no password is written anywhere in this repository.

1. Once, at his word, the session puts a JDK 17 (≈ 190 MB) and Android's
   build-tools (≈ 60 MB) into `D:\android-tools\` from the vendors' own pages,
   checksums compared — `keytool` lives in the JDK, so a JDK is needed either
   way; nothing is installed system-wide and `PATH` is not touched.
2. The key:
   `D:\android-tools\jdk-17\bin\keytool -genkeypair -v -keystore D:\prometheya-keys\prometheya-kiosk.jks -storetype PKCS12 -alias kiosk -keyalg RSA -keysize 4096 -validity 10950 -dname "CN=Prometheya Kiosk, O=Svarog, C=UA"`.
   `D:\prometheya-keys\` holds the `.jks` and nothing else; the APKs pass through
   `D:\prometheya-release\`, the one folder the session touches. Both are outside
   the repository and outside every synced folder. The
   password goes into his own password manager on the spot: a lost password is
   a lost key.
3. The second copy of the `.jks` on a stick that leaves the laptop's bag.
4. A release, in his own PowerShell window (the password is asked at the prompt, and the app's own
   terminal may show it). Java is on no `PATH` here, so first, in the same window:
   `$env:JAVA_HOME = "D:\android-tools\jdk-17"`; without it `apksigner` ends with «JAVA_HOME is not
   set». Then
   `D:\android-tools\build-tools\<версія>\apksigner sign --ks D:\prometheya-keys\prometheya-kiosk.jks --ks-key-alias kiosk --out D:\prometheya-release\prometheya-kiosk.apk D:\prometheya-release\prometheya-kiosk-unsigned.apk`,
   then `apksigner verify --print-certs D:\prometheya-release\prometheya-kiosk.apk`.
   The session puts the unsigned file into `D:\prometheya-release\` before and takes the signed
   one after.
5. Once: he compares the SHA-256 line that `verify` printed with the one the
   session reads from the signed file; from then on it lives in
   `kiosk-android/release-cert.sha256` and
   `scripts/station-tablet/check_release.py` refuses any APK signed by another
   key before it is committed. The same script writes `version.json` (the
   version code from `aapt2 dump badging`; the hash of the signed file).

**Every release has a higher number.** Raise `versionCode` (and `versionName`) in
`kiosk-android/app/build.gradle.kts` before the unsigned build: a tablet takes only a
higher one, so `check_release.py` refuses a changed APK that carries the committed number
or a lower one.

The session's half of a release, after step 4:

    python scripts/station-tablet/apk_signing.py D:/prometheya-release/prometheya-kiosk.apk
    python scripts/station-tablet/check_release.py D:/prometheya-release/prometheya-kiosk.apk
    # then commit Frontend/public/kiosk/prometheya-kiosk.apk and version.json together

Until `kiosk-android/release-cert.sha256` exists, `check_release.py` refuses
every APK with that reason; that is expected, not a fault.

The provisioning QR is made from the same signed APK:
`python scripts/station-tablet/make_provisioning_qr.py --apk <signed.apk> --no-wifi`
(the session may run that one; with Wi-Fi it is his, see the script's header).
