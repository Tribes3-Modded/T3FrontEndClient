# Complete player releases

Players download the complete Windows ZIP from the repository's Releases section. It contains the launcher/runtime and all authored map payloads required by its map catalog. Native TRIBES 3 maps still come from the player's own matching Steam installation. The source-code ZIP is for development.

The first GitHub player release is `windows-2026.11.04-r5`, retaining the existing complete Windows r5 artifact. It is a playtest prerelease because multiplayer join and loadout-menu defects remain open. Publishing it does not deploy a server fix.

## Install steps on every release page

Every client release page and the client README carry complete, separate steps for Windows and Linux. Linux includes the install command in a copy box, the Steam launch option line, and the steps to paste it (Steam Setup, Copy Launch Option, the game's Properties, Launch Options) and to force Proton.

## Verify before publishing

Use a fresh read-only `map_catalog.verified_catalog(host_package)` result from the intended server. Save an object containing `verified_map_catalog` and `host_manifest_sha256` outside Git. Then run:

```powershell
python tools/verify_player_release.py --archive <complete-client.zip> --server-catalog <verified-server-catalog.json> --output <verification-output>
```

The verifier checks ZIP framing and inventory, streams SHA-256 over every member, checks packaged Python syntax, rejects original-game archives and private keys, and compares every map fingerprint with the server. Its fingerprint format is tested against the existing directory verifier. It also writes `VERIFICATION.json` and `MAP-CATALOG.json`; publish these alongside the archive and its SHA-256 checksum file.

Release assets must each remain below GitHub's 2 GiB limit. If a future complete client exceeds that, design and verify a versioned installer/map-pack download before changing the player instructions; do not silently omit maps.

## Source and artifact provenance

The r5 ZIP was built before these repositories were created. Its embedded `RELEASE-INFO.json` and package manifest retain its original build identity. The Git tag records this distribution/verification setup, not a claim that the old ZIP was rebuilt byte-for-byte from the tag. `DISTRIBUTION-PROVENANCE.json` records the archive digest, its original package-manifest digest and the corresponding frontend/backend source references.

Later releases should record the exact source commits used to build their packages. Update shared runtime/catalog files and both repositories' shared-contracts.json together. Verify all selected map hashes against the target server again for each release. Keep download links pinned to a verified release rather than an unverified development branch.

## Install maps and sound packs from a ZIP

Connect to the server you plan to play on, then choose **Settings → Install maps and sound packs from ZIP**. Keep the ZIP intact. Starter checks maps against the connected server's manifests and sound packs against the current channel's Store manifests. It saves the verified files in the usual caches and refreshes the Maps page. Use **Maps → Download selected** to get a map version missing from the ZIP. Sound packs missing from the ZIP still download normally when a map requests them.

The picker accepts existing host exports with `map-catalog.json` and hash-named `map-downloads/<sha256>.asset` entries. A combined ZIP also includes `sound-pack-catalog.json`, for example `{"format":1,"soundpacks":{"T2-ENV":"2026.12.11.001"}}`. Put each pack file, including `pack.json`, in the same hash-named directory. The archive catalog only names the offered pack versions. The Store index and its pinned manifests supply the expected file hashes. Locally installed versions are retained when a different release is offered.

## Building a current complete release

`tools/build_player_release.py` takes an externally retained base archive and its exact SHA256, a fresh verified server catalog, the paired backend checkout, and a fresh output directory outside the source checkout. It retains cooked content, map-fingerprint runtime and bundled binary bytes from the verified base. Canonical client source overlays and updated instructions are inventoried; `SOURCE-INFO.json` records their hashes and exact source commits. Both selected checkouts must be clean and committed before building, and remain unchanged during the build.

Run the complete archive verifier above afterward. A published client release does not deploy the server. Keep unresolved multiplayer/loadout and cold-preparation limitations explicit in playtest release notes.

## Versioned releases

Since T3BackEndServer#190 the Starter is released with the host as one version across all five repositories (`YYYY.MM.DD.NNN`; test releases `test-v…`, stable `v…`), built by `tools/publish_release.py` in T3BackEndServer. Each release's notes list its merged pull requests and source commits.

- `test-v2026.12.02.001` (Dec 2, 2026): built from this repository at `0f65e77`; run on the test servers GameServer01, nrt1 and pao1, then promoted to `production` for the stable release `v2026.12.02.001`.

### Stable and Beta

Players choose the channel in Starter **Settings → Release channel** (#154). Stable is the default.

| Channel | Servers listed and joined | Client release | Content index the servers read |
|---|---|---|---|
| Stable | production (atl1, nrt1, fra1 today) | newest `v…` release | `index/production.json` |
| Beta | test (GameServer01 and pao1 today) | newest `test-v…` pre-release | `index/test.json` |

pao1 is the Linux test (Beta) server. It has limited disk space, so it runs only a subset of the test index.

Beta is opt-in: a Stable install contains only Stable and never downloads anything from the test channel. The first time a player chooses Beta, Starter installs the files of the newest `test-v…` pre-release that the shared store does not already have, then restarts into it. After that both releases stay installed. Switching between them is instant and downloads only when that channel has a newer release; if GitHub cannot be reached, the installed release is used. The choice is kept as `channel` beside `tag` in the install's `release-selection.json`, and Settings shows both versions (for example "Stable v2026.12.02.002 / Beta test-v2026.12.02.001 (current)"). A server's announced release moves the install only within the chosen channel: a stable server never moves a Beta install back to Stable, and a test server never moves a Stable one. Maps, settings and the player key are shared. The server picker shows the channel, for example "Beta: test servers". The client never reads a content index itself: it gets its maps from the server it joins, and each server reads its own channel's index. A Starter built from source has no `RELEASE.json`, so it has no channel and cannot switch. The optional local server list for developers (#195) is a separate setting.
