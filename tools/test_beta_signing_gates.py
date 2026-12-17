import re
import tempfile
import unittest
import zipfile
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent

import sys

if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import generate_release_notes as grn  # noqa: E402


class BetaSigningGatesTests(unittest.TestCase):
    def test_build_gradle_prevents_release_override_and_enforces_fail_fast(self) -> None:
        gradle_text = (REPO_ROOT / "app" / "build.gradle.kts").read_text(encoding="utf-8")

        # Must fail fast with GradleException when REQUIRE_BETA_SIGNING or BETA_KEYSTORE_PATH is invalid
        self.assertIn("import org.gradle.api.GradleException", gradle_text)
        self.assertIn("REQUIRE_BETA_SIGNING", gradle_text)
        self.assertIn("BETA_KEYSTORE_PATH", gradle_text)
        self.assertIn("throw GradleException(", gradle_text)
        self.assertIn("BETA_KEYSTORE_PASSWORD is blank", gradle_text)
        self.assertIn("BETA_KEY_ALIAS is blank", gradle_text)
        self.assertIn("BETA_KEY_PASSWORD is blank", gradle_text)

        # buildTypes.release must not unconditionally assign signingConfig when hasBetaSigning is true
        self.assertIn("if (hasReleaseSigning && !hasBetaSigning)", gradle_text)
        self.assertIn("else if (!hasBetaSigning)", gradle_text)

        # productFlavors.beta and productFlavors.dev must bind to beta signingConfig when hasBetaSigning
        self.assertIn('create("beta")', gradle_text)
        self.assertIn('create("dev")', gradle_text)
        self.assertIn('signingConfigs.getByName("beta")', gradle_text)
        dev_block = re.search(
            r'create\("dev"\)\s*\{\s*dimension\s*=\s*"channel"(.*?)\n\s{8}\}',
            gradle_text,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(dev_block)
        assert dev_block is not None
        self.assertIn('signingConfigs.getByName("beta")', dev_block.group(1))
        self.assertNotIn('signingConfigs.getByName("debug")', dev_block.group(1))
        self.assertIn("if (versionNameOverride == null)", dev_block.group(1))

        # normal / F-Droid flavor rules remain intact
        self.assertIn('create("normal")', gradle_text)
        normal_block = re.search(
            r'create\("normal"\)\s*\{\s*dimension\s*=\s*"channel"(.*?)\n\s{8}\}',
            gradle_text,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(normal_block)
        assert normal_block is not None
        self.assertIn('signingConfigs.getByName("debug")', normal_block.group(1))
        self.assertIn('buildConfigField("boolean", "IS_DEV_FLAVOR", "false")', gradle_text)
        self.assertIn('buildConfigField("String", "DISTRIBUTION_FLAVOR", "\\"normal\\"")', gradle_text)

    def test_beta_release_workflow_enforces_apksigner_gate_before_upload(self) -> None:
        wf_text = (REPO_ROOT / ".github" / "workflows" / "beta_release.yml").read_text(encoding="utf-8")

        # Fail fast if secrets missing; no debug fallback
        self.assertNotIn("using debug signing fallback", wf_text)
        self.assertIn("Debug signing fallback is forbidden for beta releases", wf_text)
        self.assertIn("REQUIRE_BETA_SIGNING=true", wf_text)
        self.assertIn("-PREQUIRE_BETA_SIGNING=true", wf_text)

        # keytool + apksigner gate before release notes and upload
        self.assertIn("-storepass:env BETA_KEYSTORE_PASSWORD", wf_text)
        self.assertIn('"$APKSIGNER" verify --verbose --print-certs', wf_text)
        self.assertIn("Android Debug", wf_text)
        self.assertIn("--cert-sha256-prefix", wf_text)

        gate_idx = wf_text.index("Verify beta APK signatures with apksigner")
        notes_idx = wf_text.index("Generate SHA-256 checksums and Beta release notes")
        upload_idx = wf_text.index("Publish GitHub Beta Pre-Release")
        self.assertLess(gate_idx, notes_idx)
        self.assertLess(notes_idx, upload_idx)

    def test_resign_workflow_is_dispatch_only_and_ordered_safely(self) -> None:
        wf_text = (REPO_ROOT / ".github" / "workflows" / "resign_beta_releases.yml").read_text(encoding="utf-8")

        # Trigger ONLY on workflow_dispatch
        self.assertIn("workflow_dispatch:", wf_text)
        self.assertNotIn("\n  push:", wf_text)
        self.assertNotIn("\n  pull_request:", wf_text)
        self.assertNotIn("\n  schedule:", wf_text)
        self.assertIn("contents: write", wf_text)
        self.assertIn("dry_run:", wf_text)
        self.assertIn('default: "all"', wf_text)

        # Passwords via env, never raw CLI flags
        self.assertIn("-storepass:env BETA_KEYSTORE_PASSWORD", wf_text)
        self.assertIn('--ks-pass "env:BETA_KEYSTORE_PASSWORD"', wf_text)
        self.assertIn('--key-pass "env:BETA_KEY_PASSWORD"', wf_text)

        # zipalign before apksigner sign, and verify before upload
        strip_idx = wf_text.index("sig_pattern = re.compile(")
        zipalign_idx = wf_text.index('"$ZIPALIGN" -f -p 4')
        sign_idx = wf_text.index('"$APKSIGNER" sign')
        verify_idx = wf_text.index('"$APKSIGNER" verify --verbose --print-certs "$SIGNED_APK"')
        upload_idx = wf_text.index("gh release upload")

        self.assertLess(strip_idx, zipalign_idx)
        self.assertLess(zipalign_idx, sign_idx)
        self.assertLess(sign_idx, verify_idx)
        self.assertLess(verify_idx, upload_idx)

        # Must support skipping already-valid APKs and recomputing SHA256SUMS.txt
        self.assertIn("Skipping $APK (already signed with persistent beta cert)", wf_text)
        self.assertIn("sha256sum *.apk > SHA256SUMS.txt", wf_text)
        self.assertIn("--clobber", wf_text)

    def test_workflows_resolve_key_password_and_clean_base64(self) -> None:
        for wf_name in ("beta_release.yml", "resign_beta_releases.yml", "android_ci.yml"):
            wf_text = (REPO_ROOT / ".github" / "workflows" / wf_name).read_text(encoding="utf-8")
            self.assertIn("tr -d '[:space:]' | base64 --decode", wf_text, wf_name)
            self.assertIn("KeyStore.getInstance(ksFile, storePass)", wf_text, wf_name)
            self.assertIn("ks.getKey(alias, keyPass)", wf_text, wf_name)
            self.assertIn("ks.getKey(alias, storePass)", wf_text, wf_name)
            self.assertIn("BETA_KEY_PASSWORD=$RESOLVED_KEY_PASSWORD", wf_text, wf_name)
            self.assertIn("Failed to unlock", wf_text, wf_name)

        resign_text = (REPO_ROOT / ".github" / "workflows" / "resign_beta_releases.yml").read_text(encoding="utf-8")
        self.assertIn("retrying with BETA_KEYSTORE_PASSWORD", resign_text)
        self.assertIn('--key-pass "env:BETA_KEYSTORE_PASSWORD"', resign_text)

    def test_android_ci_dev_release_reuses_beta_keystore_and_verifies_apksigner(self) -> None:
        wf_text = (REPO_ROOT / ".github" / "workflows" / "android_ci.yml").read_text(encoding="utf-8")

        # Supports workflow_dispatch dev publish and fork-safe secret guard
        self.assertIn("publish_dev:", wf_text)
        self.assertIn("github.event_name == 'workflow_dispatch'", wf_text)
        self.assertIn("SKIP_DEV_RELEASE=true", wf_text)
        self.assertIn("Debug signing fallback is forbidden for dev releases", wf_text)

        # Drops -PbetaStamp and uses monotonic versionCode/versionName overrides
        self.assertNotIn("-PbetaStamp", wf_text)
        self.assertNotIn("BETA_STAMP", wf_text)
        self.assertIn("-PREQUIRE_BETA_SIGNING=true", wf_text)
        self.assertIn('-PversionCodeOverride="${{ env.DEV_VERSION_CODE }}"', wf_text)
        self.assertIn('-PversionNameOverride="${{ env.DEV_VERSION_NAME }}"', wf_text)
        self.assertIn("DEV_VERSION_CODE=$((1000 + ${{ github.run_number }}))", wf_text)

        # apksigner non-debug + package ID verification and cleanup before publish
        self.assertIn('"$APKSIGNER" verify --verbose --print-certs "$APK"', wf_text)
        self.assertIn("Android Debug", wf_text)
        self.assertIn("io.github.fossrevive.madhumangal.dev", wf_text)
        self.assertIn('rm -f "$RUNNER_TEMP/dev-release.jks"', wf_text)
        self.assertIn('--signed-mode "$SIGNED_MODE"', wf_text)
        self.assertNotIn("--signed-mode debug", wf_text)
        self.assertIn('--cert-sha256-prefix "$DEV_CERT_SHA256_PREFIX"', wf_text)

        verify_idx = wf_text.index("Verify dev APK signatures and package ID with apksigner")
        cleanup_idx = wf_text.index("Clean up temporary dev keystore")
        publish_idx = wf_text.index("Publish rolling dev-YYYYMMDD-HHMM and refresh dev-latest pre-releases")
        self.assertLess(verify_idx, cleanup_idx)
        self.assertLess(cleanup_idx, publish_idx)

    def test_meta_inf_strip_regex_preserves_non_signature_entries(self) -> None:
        sig_pattern = re.compile(r"^META-INF/(?:MANIFEST\.MF|[^/]+\.(?:SF|RSA|DSA|EC))$", re.IGNORECASE)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_apk = root / "in.apk"
            dst_apk = root / "out.apk"
            entries = {
                "classes.dex": b"dex",
                "META-INF/MANIFEST.MF": b"manifest",
                "META-INF/CERT.SF": b"sf",
                "META-INF/CERT.RSA": b"rsa",
                "META-INF/KEY.DSA": b"dsa",
                "META-INF/ECKEY.EC": b"ec",
                "META-INF/services/com.example.Plugin": b"svc",
                "META-INF/androidx.core_core.version": b"1.12.0",
                "META-INF/app_release.kotlin_module": b"kmod",
            }
            with zipfile.ZipFile(src_apk, "w") as zin:
                for name, data in entries.items():
                    zin.writestr(name, data)

            with zipfile.ZipFile(src_apk, "r") as zin, zipfile.ZipFile(dst_apk, "w") as zout:
                for info in zin.infolist():
                    if sig_pattern.match(info.filename):
                        continue
                    zout.writestr(info, zin.read(info.filename))

            with zipfile.ZipFile(dst_apk, "r") as zchk:
                names = set(zchk.namelist())

        self.assertEqual(
            {
                "classes.dex",
                "META-INF/services/com.example.Plugin",
                "META-INF/androidx.core_core.version",
                "META-INF/app_release.kotlin_module",
            },
            names,
        )

    def test_release_notes_includes_cert_sha256_prefix_when_provided(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            apk_dir = root / "dist"
            apk_dir.mkdir()
            (apk_dir / "Madhumangal-Beta-0.2.0-beta.1-arm64-v8a.apk").write_bytes(b"apk-data")
            out_notes = apk_dir / "RELEASE_NOTES.md"
            out_sums = apk_dir / "SHA256SUMS.txt"

            rc = grn.main([
                "--tag", "v0.2.0-beta.1",
                "--apk-dir", str(apk_dir),
                "--out-notes", str(out_notes),
                "--out-checksums", str(out_sums),
                "--signed-mode", "release",
                "--channel", "beta",
                "--cert-sha256-prefix", "0123456789abcdef",
                "--repo-root", str(root),
            ])
            self.assertEqual(0, rc)
            notes = out_notes.read_text(encoding="utf-8")
            self.assertIn("**Cert SHA-256:** `0123456789abcdef`", notes)

    def test_dev_release_notes_uses_fixed_dev_package_id_and_cert_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            apk_dir = root / "dist"
            apk_dir.mkdir()
            (apk_dir / "madhumangal-dev-arm64-v8a.apk").write_bytes(b"apk-data")
            out_notes = apk_dir / "RELEASE_NOTES.md"
            out_sums = apk_dir / "SHA256SUMS.txt"

            rc = grn.main([
                "--tag", "dev-latest",
                "--apk-dir", str(apk_dir),
                "--out-notes", str(out_notes),
                "--out-checksums", str(out_sums),
                "--signed-mode", "release",
                "--channel", "dev",
                "--cert-sha256-prefix", "fedcba9876543210",
                "--repo-root", str(root),
            ])
            self.assertEqual(0, rc)
            notes = out_notes.read_text(encoding="utf-8")
            self.assertIn("`io.github.fossrevive.madhumangal.dev`", notes)
            self.assertNotIn("dev.<stamp>", notes)
            self.assertIn("**Cert SHA-256:** `fedcba9876543210`", notes)
            self.assertIn("Release Keystore (Signed)", notes)


if __name__ == "__main__":
    unittest.main()
