"""Exercise the release shell helpers without Docker, Trivy or registry access."""

import hashlib
import json
import os
import subprocess
import tarfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

TOOLS = Path(__file__).resolve().parents[1] / "tools"


class ReleaseAutomationTests(unittest.TestCase):
    """Validate fail-closed checks on scan results and checked image artifacts."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.env = dict(os.environ, PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}")

    def fake(self, name, script):
        path = self.bin / name
        path.write_text(f"#!/usr/bin/env bash\nset -euo pipefail\n{script}\n")
        path.chmod(0o755)

    def run_tool(self, tool, *args):
        return subprocess.run(
            [str(TOOLS / tool), *args], env=self.env, text=True, capture_output=True, check=False
        )

    def test_ci_build_planning_requires_a_known_documentation_only_diff(self):
        self.env["GIT_AUTHOR_NAME"] = self.env["GIT_COMMITTER_NAME"] = "Offline test"
        self.env["GIT_AUTHOR_EMAIL"] = self.env["GIT_COMMITTER_EMAIL"] = "test@example.invalid"
        self.env["GIT_CONFIG_NOSYSTEM"] = "1"
        self.env["GIT_CONFIG_GLOBAL"] = "/dev/null"
        self.env["GIT_TEMPLATE_DIR"] = str(self.bin)
        self.env["GIT_DIR"] = str(self.root / ".git")
        self.env["GIT_WORK_TREE"] = str(self.root)

        def git(*args):
            return subprocess.check_output(["git", *args], env=self.env, text=True).strip()

        def commit(path):
            file = self.root / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("Fixture\n")
            git("add", "--", path)
            git("commit", "-m", path)
            return git("rev-parse", "HEAD")

        git("init", "--quiet")
        base = commit("README.md")
        docs = commit("docs/user guide.md")
        code = commit(".github/actions/image/action.yml")
        for left, right, expected in (
            (base, docs, "false"),
            (base, code, "true"),
            (docs, docs, "true"),
            ("0" * 40, docs, "true"),
            (code, docs, "true"),
        ):
            with self.subTest(base=left, head=right):
                result = self.run_tool("ci_image_required.sh", left, right)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), expected)

    def make_layout(self, arch):
        layout = self.root / f"layout-{arch}"
        blobs = layout / "blobs" / "sha256"
        blobs.mkdir(parents=True)
        manifest = json.dumps({"architecture": arch}).encode()
        checksum = hashlib.sha256(manifest).hexdigest()
        (blobs / checksum).write_bytes(manifest)
        descriptor = {
            "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "platform": {"os": "linux", "architecture": arch},
            "digest": f"sha256:{checksum}",
        }
        (layout / "index.json").write_text(
            json.dumps({"schemaVersion": 2, "manifests": [descriptor]})
        )
        return layout, descriptor["digest"]

    def test_platform_and_manifest_bytes_must_match(self):
        layout, digest = self.make_layout("amd64")
        result = self.run_tool("oci_platform_digest.sh", layout, "amd64")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), digest)
        self.assertNotEqual(self.run_tool("oci_platform_digest.sh", layout, "arm64").returncode, 0)
        (layout / "blobs" / "sha256" / digest.removeprefix("sha256:")).write_text("{}")
        self.assertNotEqual(self.run_tool("oci_platform_digest.sh", layout, "amd64").returncode, 0)

    def test_publish_rejects_a_mismatched_second_receipt_before_copying(self):
        for arch in ("amd64", "arm64"):
            layout, digest = self.make_layout(arch)
            platform = self.root / arch
            platform.mkdir()
            with tarfile.open(platform / "image.tar", "w") as archive:
                for entry in layout.iterdir():
                    archive.add(entry, arcname=entry.name)
            (platform / "checked-digest").write_text(digest if arch == "amd64" else "wrong")
        copied = self.root / "registry-called"
        self.env["REGISTRY_CALLED"] = str(copied)
        self.fake("skopeo", 'touch "$REGISTRY_CALLED"')
        self.fake("docker", 'touch "$REGISTRY_CALLED"')
        result = self.run_tool(
            "publish_release_image.sh", self.root, "localhost/example", "v1.0.0", "checked-test"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("checked arm64 digest", result.stderr)
        self.assertFalse(copied.exists())

    def test_full_report_and_sarif_survive_gate_failure(self):
        vulnerabilities = [
            {"VulnerabilityID": "fixed-os", "Severity": "HIGH", "Status": "fixed"},
            {"VulnerabilityID": "fixed-python", "Severity": "CRITICAL", "FixedVersion": "2"},
            {"VulnerabilityID": "unfixed", "Severity": "CRITICAL", "Status": "affected"},
            {"VulnerabilityID": "low", "Severity": "LOW", "Status": "fixed"},
        ]
        raw = self.root / "raw.json"
        raw.write_text(
            json.dumps(
                {
                    "SchemaVersion": 2,
                    "ArtifactType": "container_image",
                    "Results": [{"Vulnerabilities": vulnerabilities}],
                }
            )
        )
        self.env["RAW"] = str(raw)
        self.fake(
            "trivy",
            r"""
command=$1
shift
args=("$@")
while [[ $# -gt 0 ]]; do
  if [[ "$1" == --output ]]; then
    if [[ "$command" == image ]]; then cp "$RAW" "$2"; else cp "${args[${#args[@]}-1]}" "$2"; fi
    exit 0
  fi
  shift
done
jq -r '.Results[].Vulnerabilities[].VulnerabilityID' "${args[${#args[@]}-1]}"
exit 1
""",
        )
        report = self.root / "report"
        result = self.run_tool("scan_image.sh", report, "oci", "/test/layout")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("fixed-os", result.stdout)
        self.assertIn("fixed-python", result.stdout)
        self.assertNotIn("unfixed", result.stdout)
        self.assertEqual(report.with_suffix(".json").read_bytes(), raw.read_bytes())
        self.assertEqual(report.with_suffix(".sarif").read_bytes(), raw.read_bytes())


if __name__ == "__main__":
    unittest.main()
