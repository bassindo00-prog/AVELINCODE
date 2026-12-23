"""Android Builder: Kotlin/Java Gradle scaffolding, APK/AAB builds, tests, and secure keystore handling."""
from __future__ import annotations

import asyncio
import glob
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from avelin.builder.env_check import find_android_sdk, find_java_home

CREATE_NO_WINDOW = 0x08000000


@dataclass
class BuildResult:
    ok: bool
    exit_code: int
    duration: float
    task: str
    outputs: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    log: str = ""


def scaffold_android_project(dest_dir: str, app_name: str, package_id: str, language: str = "kotlin") -> str:
    """Scaffolds a real Gradle Android project (Kotlin or Java) with local.properties if SDK exists."""
    root = Path(dest_dir)
    pkg_path = Path(*package_id.split("."))
    src_dir = root / "app" / "src" / "main" / ("kotlin" if language == "kotlin" else "java") / pkg_path
    res_dir = root / "app" / "src" / "main" / "res" / "values"
    src_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)

    (root / "settings.gradle.kts").write_text(
        f'pluginManagement {{\n    repositories {{\n        google()\n        mavenCentral()\n        gradlePluginPortal()\n    }}\n}}\n'
        f'dependencyResolutionManagement {{\n    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)\n'
        f'    repositories {{\n        google()\n        mavenCentral()\n    }}\n}}\n'
        f'rootProject.name = "{app_name}"\ninclude(":app")\n',
        encoding="utf-8",
    )

    kotlin_plugin = '    id("org.jetbrains.kotlin.android") version "1.9.24" apply false\n' if language == "kotlin" else ""
    (root / "build.gradle.kts").write_text(
        f'plugins {{\n    id("com.android.application") version "8.5.0" apply false\n{kotlin_plugin}}}\n',
        encoding="utf-8",
    )

    (root / "gradle.properties").write_text(
        "org.gradle.jvmargs=-Xmx2048m -Dfile.encoding=UTF-8\nandroid.useAndroidX=true\nandroid.nonTransitiveRClass=true\n",
        encoding="utf-8",
    )

    sdk = find_android_sdk()
    if sdk:
        escaped = sdk.replace("\\", "\\\\").replace(":", "\\:")
        (root / "local.properties").write_text(f"sdk.dir={escaped}\n", encoding="utf-8")

    app_plugins = '    id("com.android.application")\n' + ('    id("org.jetbrains.kotlin.android")\n' if language == "kotlin" else "")
    kotlin_opts = '    kotlinOptions { jvmTarget = "17" }\n' if language == "kotlin" else ""
    (root / "app" / "build.gradle.kts").write_text(
        f'plugins {{\n{app_plugins}}}\n\n'
        f'android {{\n'
        f'    namespace = "{package_id}"\n'
        f'    compileSdk = 34\n\n'
        f'    defaultConfig {{\n'
        f'        applicationId = "{package_id}"\n'
        f'        minSdk = 24\n'
        f'        targetSdk = 34\n'
        f'        versionCode = 1\n'
        f'        versionName = "1.0"\n'
        f'    }}\n\n'
        f'    buildTypes {{\n'
        f'        release {{\n'
        f'            isMinifyEnabled = false\n'
        f'        }}\n'
        f'    }}\n'
        f'    compileOptions {{\n'
        f'        sourceCompatibility = JavaVersion.VERSION_17\n'
        f'        targetCompatibility = JavaVersion.VERSION_17\n'
        f'    }}\n'
        f'{kotlin_opts}}}\n\n'
        f'dependencies {{\n'
        f'    implementation("androidx.appcompat:appcompat:1.7.0")\n'
        f'    implementation("com.google.android.material:material:1.12.0")\n'
        f'    testImplementation("junit:junit:4.13.2")\n'
        f'}}\n',
        encoding="utf-8",
    )

    (root / "app" / "src" / "main" / "AndroidManifest.xml").write_text(
        f'<?xml version="1.0" encoding="utf-8"?>\n'
        f'<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n'
        f'    <application android:label="{app_name}" android:theme="@style/Theme.Material3.DayNight.NoActionBar">\n'
        f'        <activity android:name=".MainActivity" android:exported="true">\n'
        f'            <intent-filter>\n'
        f'                <action android:name="android.intent.action.MAIN" />\n'
        f'                <category android:name="android.intent.category.LAUNCHER" />\n'
        f'            </intent-filter>\n'
        f'        </activity>\n'
        f'    </application>\n'
        f'</manifest>\n',
        encoding="utf-8",
    )

    if language == "kotlin":
        (src_dir / "MainActivity.kt").write_text(
            f'package {package_id}\n\n'
            f'import android.os.Bundle\nimport android.widget.TextView\nimport androidx.appcompat.app.AppCompatActivity\n\n'
            f'class MainActivity : AppCompatActivity() {{\n'
            f'    override fun onCreate(savedInstanceState: Bundle?) {{\n'
            f'        super.onCreate(savedInstanceState)\n'
            f'        val tv = TextView(this)\n'
            f'        tv.text = "Hello from {app_name}"\n'
            f'        tv.textSize = 22f\n'
            f'        setContentView(tv)\n'
            f'    }}\n'
            f'}}\n',
            encoding="utf-8",
        )
    else:
        (src_dir / "MainActivity.java").write_text(
            f'package {package_id};\n\n'
            f'import android.os.Bundle;\nimport android.widget.TextView;\nimport androidx.appcompat.app.AppCompatActivity;\n\n'
            f'public class MainActivity extends AppCompatActivity {{\n'
            f'    @Override protected void onCreate(Bundle savedInstanceState) {{\n'
            f'        super.onCreate(savedInstanceState);\n'
            f'        TextView tv = new TextView(this);\n'
            f'        tv.setText("Hello from {app_name}");\n'
            f'        tv.setTextSize(22f);\n'
            f'        setContentView(tv);\n'
            f'    }}\n'
            f'}}\n',
            encoding="utf-8",
        )

    return str(root)


def create_keystore(keystore_path: str, alias: str, store_pass: str, key_pass: str, dname: str = "CN=AvelinCode,O=Dev,C=US") -> None:
    """Creates a release keystore via JDK keytool. Never logs passwords."""
    jh = find_java_home()
    keytool = os.path.join(jh, "bin", "keytool.exe") if jh else shutil.which("keytool")
    if not keytool or not os.path.isfile(keytool):
        raise FileNotFoundError("JDK keytool not found. Install Java JDK 17+.")
    os.makedirs(os.path.dirname(keystore_path) or ".", exist_ok=True)
    proc = subprocess.run(
        [keytool, "-genkeypair", "-v", "-keystore", keystore_path, "-alias", alias,
         "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
         "-storepass", store_pass, "-keypass", key_pass, "-dname", dname],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=CREATE_NO_WINDOW,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"keytool failed (exit {proc.returncode}): {(proc.stderr or proc.stdout)[:400]}")


async def run_android_build(
    project_dir: str,
    task: str,
    on_log: Optional[Callable[[str], None]] = None,
    signing_env: Optional[dict[str, str]] = None,
) -> BuildResult:
    """Runs a real Gradle Android build task (assembleDebug, assembleRelease, bundleRelease, clean, testDebugUnitTest)."""
    start = time.time()
    gradlew = os.path.join(project_dir, "gradlew.bat")
    gradle_cmd = gradlew if os.path.isfile(gradlew) else shutil.which("gradle")
    if not gradle_cmd:
        msg = "Neither gradlew.bat nor global gradle was found. Install Gradle or add Gradle wrapper to the project."
        if on_log:
            on_log(msg + "\n")
        return BuildResult(False, -1, 0.0, task, errors=[msg], log=msg)

    env = dict(os.environ)
    sdk = find_android_sdk()
    if sdk:
        env["ANDROID_HOME"] = sdk
        env["ANDROID_SDK_ROOT"] = sdk
    jh = find_java_home()
    if jh:
        env["JAVA_HOME"] = jh
    if signing_env:
        # Pass keystore credentials via env vars only — NEVER echo to logs!
        env.update(signing_env)

    args = [gradle_cmd] + task.split() + ["--console=plain"]
    if on_log:
        on_log(f"$ {os.path.basename(gradle_cmd)} {task}\n")

    proc = await asyncio.create_subprocess_exec(
        *args, cwd=project_dir,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        env=env, creationflags=CREATE_NO_WINDOW,
    )
    lines: list[str] = []
    errors: list[str] = []
    warnings: list[str] = []
    assert proc.stdout
    while True:
        raw = await proc.stdout.readline()
        if not raw:
            break
        line = raw.decode("utf-8", errors="replace")
        # Redact any accidental password echo
        if signing_env:
            for v in signing_env.values():
                if v and len(v) >= 4:
                    line = line.replace(v, "********")
        lines.append(line)
        if on_log:
            on_log(line)
        low = line.lower()
        if "error:" in low or "failure:" in low or low.startswith("e: "):
            errors.append(line.strip()[:240])
        elif "warning:" in low or low.startswith("w: "):
            warnings.append(line.strip()[:240])

    code = await proc.wait()
    dur = time.time() - start

    outputs: list[str] = []
    for pat in ("**/build/outputs/apk/**/*.apk", "**/build/outputs/bundle/**/*.aab"):
        outputs.extend(glob.glob(os.path.join(project_dir, pat), recursive=True))

    return BuildResult(
        ok=(code == 0),
        exit_code=code,
        duration=dur,
        task=task,
        outputs=sorted(set(outputs)),
        errors=errors[:50],
        warnings=warnings[:50],
        log="".join(lines),
    )
