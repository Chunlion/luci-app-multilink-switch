# Release runbook

This document describes the release path for the current package line. It is
documentation only: reading it does not create or move a tag, create a release,
or change device configuration.

## Version and tag policy

| Identifier | Package metadata | Meaning |
| --- | --- | --- |
| `v0.1.0` | `PKG_VERSION=0.1.0`, `PKG_RELEASE=1` | Historical package/tag. Keep it immutable; do not overwrite or move it. |
| `v0.1.0-r3` | `PKG_VERSION=0.1.0`, `PKG_RELEASE=3` | Current release candidate. The source tag must be created by the maintainer before the release workflow is run. |

The release workflow accepts **only** the exact tag `v0.1.0-r3`. It resolves
the tag to a commit, checks out that commit, and re-checks the tag before
creating anything. It never creates or moves a tag. A release already present
for that tag is treated as an error rather than being replaced.

## 1. Pre-create and verify the source tag

Choose and review the exact commit that should be released. The maintainer
creates the tag outside the workflow, for example:

```sh
git fetch origin
git switch main
git pull --ff-only
git tag -a v0.1.0-r3 <reviewed-commit> -m "campus-dualwan v0.1.0-r3"
git push origin v0.1.0-r3
```

A lightweight tag is also accepted. Before starting the workflow, verify that
the remote tag resolves to the reviewed commit:

```sh
git fetch origin tag v0.1.0-r3
git rev-parse v0.1.0-r3^{commit}
```

Do not reuse `v0.1.0` for the `PKG_RELEASE=3` package, and do not create
`v0.1.0-r3` until the source commit and `Makefile` metadata have been
reviewed.

## 2. Run the draft-release workflow

1. Open **Actions → Draft release (manual and tag-gated)**.
2. Choose **Run workflow**.
3. Enter exactly `v0.1.0-r3` in the tag input.
4. Wait for `prepare`, both SDK package jobs, `bundle`, and
   `draft-release` to finish successfully.
5. Review the resulting GitHub **draft** release and its archive. Publishing is
   a separate human action.

The workflow builds both supported SDK targets, `24.10.7` (IPK) and
`25.12.2` (APK), then creates one deterministic archive. It refuses a
different input tag, a tag whose commit cannot be resolved, metadata that is
not `0.1.0-3`, or an existing release for `v0.1.0-r3`.

## 3. Artifact and BUILDINFO checks

Each SDK payload must contain exactly one package, a `BUILDINFO` file, and
the expected package format. The workflow validates that `BUILDINFO` agrees
with:

- the resolved source commit;
- `PKG_VERSION` and `PKG_RELEASE` in `Makefile`;
- the source commit timestamp used as `SOURCE_DATE_EPOCH`;
- the package filename, size, and SHA-256.

The final bundle also contains `RELEASE-MANIFEST` and `SHA256SUMS`. Check
these files and the package names before publishing. A green job proves the
recorded build inputs and artifact integrity; it does not prove that every
runtime path works on a router.

## 4. CI and real-device boundaries

The normal **Test and build** workflow runs shell/JavaScript syntax checks,
unit tests, deterministic package builds, and BUILDINFO validation for both
SDKs. ucode syntax and the target-router MIPS RPC smoke test are optional capabilities:
they are skipped when the runner fixtures/tools are not configured. The
Playwright BrowserView job runs only after a manual dispatch with
`browser_tests=true`; a normal push or pull request does not run it.

CI and the draft release are not substitutes for hardware acceptance. Before
publishing, test the actual supported router and both uplinks where applicable, with a rollback path:

- install, enable, disable, upgrade, and remove the package;
- verify LuCI pages and rpcd authentication/ready/status behavior;
- exercise both WAN/USB identity modes and the expected quarantine/restore
  behavior;
- verify uplink authentication portal login, DNS/DHCP, routing, IPv6-PD/NAT66, and any
  hardware-offload expectations;
- capture logs and the tested firmware/configuration for the release record.

Only after the draft contents and the real-device checklist are reviewed should
a maintainer publish the release. This document does not authorize publication
or claim hardware coverage that has not been observed.
