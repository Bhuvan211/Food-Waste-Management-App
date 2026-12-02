# Android app

The Android project is a small native WebView wrapper around the existing FastAPI/Jinja2 app. It does not duplicate or change the web app's accounts, permissions, or data.

## Build a debug APK

Requirements: Java 17 and Android SDK Platform 35. Android Gradle may install a compatible Build-Tools version automatically; Android Studio's SDK Manager can also install Platform 35.

From this directory:

```powershell
.\gradlew.bat assembleDebug
```

The installable debug APK is written to `app/build/outputs/apk/debug/app-debug.apk`. Install it on an Android device with `adb install -r app/build/outputs/apk/debug/app-debug.apk`, or copy the APK to the device and open it.

## Connect to the server

The app opens directly to the current server address `http://10.2.37.93:8000`; it no longer prompts for the LAN address on first launch. Installing this update replaces the previous default `http://192.168.0.4:8000` and any saved loopback address. The server computer and Android phone must be on the same trusted Wi-Fi, and the computer firewall must allow port 8000. This default is specific to the current network and may change if the computer receives a different IP. Use the **Server** button in the app toolbar to update the address; the app remembers the change. Sign-in and user data remain on the existing web server.

For plain HTTP, the app only accepts private-network addresses or `.local` names. HTTP does not encrypt credentials or other traffic, so use only a trusted Wi-Fi network. HTTPS server URLs are also supported. Links outside the configured server open in the device browser.
