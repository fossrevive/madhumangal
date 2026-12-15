---
name: android-verify
description: Runs static gates, F-Droid compliance checks, Android unit tests, and debug APK verification.
---
# Android Build & Gate Verification (`android-verify`)

Run relevant gates before any commit or push (for Tier-0/1 script/doc changes, static + Python tests suffice):

1. **Static & Compliance Gates (Fast, always run):**
```powershell
python tools/check_static_gates.py
python tools/check_fdroid_compliance.py
```
2. **Python Tooling Tests (When editing `tools/`):**
```powershell
python -m unittest discover -s tools -p "test_*.py"
```
3. **Android Unit Tests & Debug APK (Tier-2 / Kotlin changes):**
```powershell
$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
.\gradlew.bat testNormalDebugUnitTest assembleNormalDebug -q --no-daemon
Get-ChildItem app\build\outputs\apk\normal\debug\*.apk | Select-Object Name, Length, LastWriteTime
```
*(Requires initialized `libs/madhu-contract` submodule: `git submodule update --init --recursive`.)*
