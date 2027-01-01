# Phantom Editor for Android

What the desktop app does, on a phone. It talks to Phantom on the PC over Tailscale and keeps no copy of your files:
[On your phone](../../docs/app.md#on-your-phone) says how to connect it.

Kotlin and Jetpack Compose, Material 3 Expressive, Android 13 and up.

## Build and install

Needs JDK 21 and the Android SDK (`ANDROID_HOME`, or `sdk.dir` in `local.properties`).

```bash
cd app/android
./gradlew :app:assembleRelease
adb install app/build/outputs/apk/release/app-release.apk
```

Without `keystore.properties` (`storeFile`, `storePassword`, `keyAlias`, `keyPassword`, never in git) it's signed with this computer's debug key. A build
from another computer then can't be installed over it without uninstalling first.

| Build | For |
|---|---|
| `release` | The phone. Talks to Tailscale addresses only |
| `trial` | The same small app beside it, which also takes an address in front of the code, like `10.0.2.2:8766 ABCD-EFGH-JKMN` |
| `debug` | The same, quick to build |

## Files

| Path | What |
|---|---|
| `net/` | The signed line to the PC, and whether Tailscale is connected |
| `data/` | What the PC says (`Model.kt`), kept fresh and changed (`Store.kt`), what he types (`Drafts.kt`), the script in lines (`Script.kt`) |
| `ui/` | One file per screen. `Pieces.kt` has the shared pieces, `App.kt` the frame, `Player.kt` the videos |
| `LookIn.kt` | The look for news every 15 minutes |

## Tests and pictures

```bash
./gradlew :app:testDebugUnitTest
PHANTOM_APP_PHONE_AT=127.0.0.1:8766 phantom app serve --demo --port 8799   # in another terminal
./screens.sh ~/shots "today | dark | /today" "ideas | light | /ideas | As a list"
```

`screens.sh` pairs the app with the demo engine and saves pictures of any screen, without a phone. Taps go after the route, `up` scrolls.

`icons.py` takes an icon from Material Symbols into `res/drawable`. Only the ones in use are in the app.
