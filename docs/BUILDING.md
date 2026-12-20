# Building and checking the bridge

Use the [published-image quick start](../README.md#quick-start) for normal
installation. The commands below are for building a custom image, running native
diagnostics and checking source changes. Run them from the repository root.

## Build a local image

```sh
./tools/build_image.sh
docker compose --env-file smab.env -f compose.dev.yml run --rm sma-mqtt-bridge --check-config
```

The deployment and development Compose files are standalone and share runtime
settings.
[compose.dev.yml](../compose.dev.yml) builds [resources/sma-mqtt-bridge/Dockerfile](../resources/sma-mqtt-bridge/Dockerfile);
[compose.yml](../compose.yml) pulls the GHCR image. The normal
network uses `app-nw` for Modbus, local HTTP and portal traffic. Linux Home Manager
UDP multicast has a separate [network variant](CONFIGURATION.md#compose-network-variants).

Compose reads `smab.env` as the service environment file and `.env` for
interpolation. Explicit `--env-file smab.env` invocations remain supported.
See [configuration](CONFIGURATION.md#compose-usage) for the distinction.

## Native Python and offline tests

Use Python 3.15 to match the current image and CI. Python 3.14 remains compatible
with the runtime tests. The separately copied Linux resource recorder supports
Python 3.9+.

```sh
python3.15 -m venv .venv
.venv/bin/python -m pip install --requirement resources/sma-mqtt-bridge/requirements.txt
(cd resources/sma-mqtt-bridge && ../../.venv/bin/python -m sma_mqtt_bridge --check-config)
./tests/test-check.sh
```

The Python CLI reads process environment variables, not `smab.env`. Supply needed
settings through the process environment for native checks; it does not rewrite
private configuration. Offline tests use deterministic fixtures and local test
servers without SMA-device or external-broker access. Local server tests require
permission to bind loopback sockets in restricted environments.

To run only the offline tests, use `./tests/test-check.sh`. It creates `.venv`
when missing, preferring Python 3.15, then 3.14, then a compatible `python3`.
It installs missing or mismatched dependencies from `resources/sma-mqtt-bridge/requirements.txt`
and reuses matching packages. Initial setup and dependency updates require internet
access; subsequent checks run offline. An existing `.venv` must use Python 3.14+.
No activation or manual package installation is needed for this command.

## Lint checks

```sh
./tests/linter-check.sh
python3.15 tests/compose_check.py
```

The script creates `.lint-venv` when missing (preferring `python3.15`, then
`python3.14`, then `python3`, requiring Python 3.14+), installs Python tools
when their versions differ from the CI pins, and prepares the pinned native
linters in `.lint-tools`. Existing matching tools are reused. Initial setup and
dependency updates require internet access. On macOS, install the pinned Hadolint
on PATH first (the installer reports the required version); no macOS release
binary is provided upstream. Use Python 3.15 to match CI. Creating
the Python 3.15 lint environment needs a C++ compiler to build the pinned
`pyjson5` helper. The application runtime image needs no compiler.

All public text files receive text hygiene and applicable language checks.
JPEG screenshot assets receive signature/end-marker checks and are inspected
visually before inclusion.
Ruff uses E4/E7/E9/F/I and the correctness rules in [ruff.toml](../ruff.toml):
B006/B008 (shared defaults), B012 (exception suppression in finally), B018/B032
(discarded expressions or accidental annotations), B020/B023 (loop bindings),
B025 (duplicate handlers), RUF006 (unreferenced asyncio tasks), and RUF100 (stale
noqa suppressions). Broad style/modernization families remain opt-in. See the
[rule reference](https://docs.astral.sh/ruff/rules/), especially
[loop callbacks](https://docs.astral.sh/ruff/rules/function-uses-loop-variable/)
and [async task references](https://docs.astral.sh/ruff/rules/asyncio-dangling-task/).

Python formatting uses a 100-column target, double quotes and four-space
indentation. Pylint checks errors/fatal diagnostics. Widget export parity and
local Markdown file links are checked. Links into private records are rejected;
heading anchors and external URLs are outside the automated link check.

To apply only import ordering and formatting with the pinned Ruff:

```sh
.lint-venv/bin/ruff check --select I --fix resources/sma-mqtt-bridge tests tools
.lint-venv/bin/ruff format resources/sma-mqtt-bridge tests tools
```

The command prepares local tool directories but never fixes source files.

## Generated files

See [diagnostic and maintenance tools](TOOLS.md) for the complete helper inventory,
including host resource sampling, the synthetic benchmark and mapping/query tools.

```sh
.venv/bin/python tools/export_topic_catalog.py --check
.venv/bin/python tools/export_openhab_widget.py --check
```

Omit `--check` to regenerate the topic catalog or all manual MainUI widget imports
after a source change. Edit only the canonical files under
`openHAB/yaml/widgets/`; see the [MainUI import guide](../openHAB/mainui/README.md).
The topic exporter is a documentation generator under `tools/`; tests also check
its output for drift.

## CI and image publication

[CI](../.github/workflows/ci.yml) runs on main-branch pushes and pull requests.
It checks Compose parity, runs offline tests and verifies changed commits with
redacted secret scanning. The image matrix runs unless the verified diff contains
only documentation. The `CI required` job summarizes the planned checks.
Release automation checks run separately on the runner, where Git, Bash and jq
are available. The runtime regression suite also runs in each platform image;
release automation checks are outside that suite and need no tools in the image.
The [release workflow](../.github/workflows/release.yml) requires successful main
CI for the exact tagged commit before building the release images. It accepts only
the latest push run and attempt of `ci.yml` on the default branch, including its
successful `CI required` job. If CI has not registered or is queued/running, planning
waits up to 45 minutes with 30-second polling (55-minute job timeout). Failed,
cancelled, skipped or unverifiable CI and API errors block the release.

CI and release scan each platform once with Trivy. The full JSON and SARIF
reports include findings without fixes and remain available as workflow artifacts
for seven days, including after a failed gate. HIGH and CRITICAL vulnerabilities
with a fix block the workflow. A scan or report error also blocks the workflow.

The release workflow tests and scans separate Linux amd64 and arm64 OCI
archives. It copies the checked manifests by digest and verifies the combined
index before assigning version tags. Major and minor tags advance within their
own release lines, and only the newest stable version receives `latest`.
Rerun a failed release-notes job to reuse the verified manifest digest from the
completed publication job.

The [security workflow](../.github/workflows/security.yml) scans both published
platforms and Git history weekly. In addition, the release workflow refreshes the
numerically highest stable `vMAJOR.MINOR.PATCH` tag every Monday at 04:45 UTC
(05:45 CET / 06:45 CEST). Prereleases and malformed tags are excluded. Without a
stable tag, no build or publication runs. Both architectures use the same selected
commit, embedded version and OCI revision; default-branch application changes are
excluded. Scheduled and manual refreshes pull the current base and disable the
build cache, rerunning OS and Python package installation even if the base digest
has not changed. The exact-commit CI gate, smoke tests, Trivy and checked-digest
publication apply to refreshes too. The schedule uses the workflow on the default
branch, so it can refresh an existing tag without adding a new workflow to that tag.

Scheduled refreshes do not create or edit GitHub Releases. Existing release notes
continue to describe the first publication; the current source commit and published
index digest are recorded in the workflow summary. Publishing a refreshed image
does not update running containers; follow the [update instructions](UPDATING.md).

To refresh packages for an explicitly selected stable tag that contains the current
release workflow and `resources/sma-mqtt-bridge/` context, dispatch a rebuild with
`gh workflow run release.yml --ref vX.Y.Z`, substituting the target Git tag.
The dispatch publishes the checked replacement for that version and preserves the
existing release notes. Each new version gets its own build because the runtime
reports the version embedded in the image.

After publication, the workflow creates a GitHub Release with changes since the
previous reachable stable tag, including direct commits, plus versioned
setup/update links and the published index digest.
Existing release entries are preserved so reruns do not overwrite edited notes.
The release-notes job alone receives repository-content write permission; builds
retain read-only repository access. It does not create a tag or deploy a service.

Run the local release automation tests with Git, Bash, jq and Python 3.14 or later:

```sh
.venv/bin/python -m unittest -v tests.check_release_plan
.venv/bin/python tests/check_release_automation.py
```

Preview notes locally for an existing tag without publishing:

```sh
.venv/bin/python tools/create_release_notes.py --tag vX.Y.Z --output /tmp/smab-release-notes.md
```

Replace `vX.Y.Z` with the actual stable tag. This requires Git history/tags and
generates a local file only. Future release automation applies after the workflow
change is present in the tagged commit; earlier tags do not acquire it retroactively.

The [Dockerfile](../resources/sma-mqtt-bridge/Dockerfile) uses the official `python:3.15-slim-trixie`
tag without a patch-version or digest pin. New builds follow stable 3.15 patches
and Debian Trixie image updates while retaining the slim variant. The build helper,
development Compose build and CI/release builds pull the current base; unchanged
layers can still use Docker's build cache. The Dockerfile applies Debian package
updates to pick up fixes released after the base image build. Use an uncached
build to refresh that layer when the base digest remains the same.
CI also resolves the latest stable
3.15 interpreter. A later build of the same checkout can therefore use a newer
base image. Record the resulting image digest when an exact artifact is needed.

Existing images and running containers do not change automatically. Rebuild and
replace the container to apply base-image updates. Updating the upstream tag alone
does not trigger CI or publish a new bridge image. A new Python feature line or
Debian variant requires a deliberate update; verify official tags and exclude
prereleases. Publishing new commits/tags is explicit release work. Local builds
and checks do not publish or deploy automatically.

## Build versions and dependencies

Local Python calls derive their version from Git. A clean stable tag reports its
release version; later commits or tracked edits report a dev version with commit
identity and an optional dirty suffix. `tools/build_image.sh` embeds that version
without sending Git or private files to Docker. Plain Compose/Docker builds without
`SMAB_BUILD_VERSION` report `0.0.0+unknown`. Release builds receive the version from
the stable tag and verify the CLI output before publication. An embedded image
version takes precedence over local Git.

The runtime image removes build-only `pip` and its `ensurepip` bootstrap copy after
installing and validating pinned dependencies. Change dependencies by rebuilding
the image; package installation inside a running container is unsupported.

## Repository layout

| Location | Contents |
| --- | --- |
| `resources/sma-mqtt-bridge/sma_mqtt_bridge/` | Python runtime package |
| `resources/sma-mqtt-bridge/profiles/` | Bundled inverter, Home Manager and BYD profiles |
| `resources/sma-mqtt-bridge/translate/` | Bundled English/German discovery labels |
| `resources/sma-mqtt-bridge/requirements.txt` | Pinned runtime dependencies |
| `docs/` | Current setup, configuration, operation and extension guides |
| `openHAB/` | MainUI widget sources, generated import and setup guides |
| `translate/` | Host translation template |
| `tests/`, `tools/` | Offline checks, lint/Compose tooling and exporters |

The build context is `resources/sma-mqtt-bridge/`; its runtime inputs are copied
into `/app`. The Dockerfile and ignore rules stay outside the runtime filesystem.
Compose files, examples, configuration, tests and documentation remain outside it.
Root `smab.env`, `data/` and private records stay outside Git and Docker inputs.
