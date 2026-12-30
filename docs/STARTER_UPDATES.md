# Publishing Community Starter updates

See [how the Starter finds and installs releases](STARTER_AUTO_UPDATES.md) for current channel and server checks.

The complete Windows r12 ZIP installs the updater. Players open the same Starter shortcut for later updates. The trusted bootstrap and public key ship with r12. The signing key lives in the release operator's Current User certificate store.

With PowerShell 7 installed, build an update from a clean source commit with `python tools/build_starter_update.py --output <outside-checkout> --certificate <thumbprint> --previous <last-signed-index> lua/client.lua`. The first update omits `--previous`. The tool carries forward every previously managed path from the current source tree. Include newly managed paths on the command line. A patch can restore a file by publishing its earlier bytes as a newer revision.

Publish `starter-file-<sha256>.bin` assets on the GitHub `starter-updates-v1` release before replacing `starter-update.json`. Reuse identical existing assets. Verify the provider digests and the public index after upload. Keep the preceding index and its referenced files available during publishing. The index expires 90 days after signing. Renew it with a new revision even when the client files are identical.

The r12 channel covers the allowlisted Python and Lua paths in `starter_update.py`. A build that changes the bootstrap, packaged Python runtime, or map fingerprint runtime still needs a complete ZIP. Compatible cooked map updates use the existing server catalog. Test updates with a disposable r12 install and preserve the `.starter-update/previous` backup when debugging startup failures.

Versioned Windows and Linux Starters carry the same seven shared fingerprint inputs as the host release
(T3BackEndServer#218). Update the paired `map_runtime` hashes in both repositories whenever one of those
files changes. The release builders check those pins and keep the legacy updater's packaged behavior.

For weather changes, include the managed `client.py` path. The signer embeds
the current `lua/weather.lua` bytes in that payload so older full ZIPs receive
the same runtime without adding a new path to their update allowlist. An
update that manages `community_transport.py` includes the companion launch
files because that transport advertises support for match weather.

## Windows Direct Starter

The Direct package builder installs the signed updater. Players switch once to a group ZIP with the host-backed updater. After that, they open `Start Direct Starter.bat` as usual. The launcher downloads updates over HTTPS from the host in its invitation. It verifies them with the same release signing key as the regular Starter. The friend host also serves compatible maps.

Build Direct updates with `--channel windows-direct-r12-v1`. When supplying `--previous`, use the last signed Direct index. The Direct channel also accepts `direct_client.py` and `direct_network.py` from `experimental/direct-hosting/src`. Coordinate any direct protocol changes with the host release.

Publish the signed artifacts to `operator/direct-local/starter-updates` on the friend host. Upload and verify the content files first, then replace `starter-update.json` atomically using a temporary file in that directory. Keep the previous index and its content files available during the change. The running host serves the new index on the next request. Keep the private signing key on the release operator's machine.

For weather changes, include the managed `client.py` path. The signer embeds
the current `lua/weather.lua` bytes in that payload so older full ZIPs receive
the same runtime without adding a new path to their update allowlist. An
update that manages `community_transport.py` includes the companion launch
files because that transport advertises support for match weather.
For the public Direct feed, qualify the candidate update on a copy of the
current installer with a fresh device profile before publishing. Use a host
that advertises per-session map sync and has a catalog with more than 10,000
cooked files. Confirm Starter opens, the Maps list loads, and entering a match
verifies and prepares the selected map through per-session sync. A valid
signature and a higher revision alone do not test this. Follow
[issue #89](https://github.com/Tribes3-Modded/T3FrontEndClient/issues/89) for
the per-session runtime reconciliation with `main`.

Before replacing the live Direct index, exercise the candidate launcher
against the previous signed build. Check skin selection and the Phoenix
backdrop, queueing and cancelling map downloads, pasting a lobby code,
Steam name lookup, first-launch retail import and opening a textured
armor model. Also exercise the current Local Play and lobby rules controls.
Record the results on the release issue and preserve the current feed if
a released control disappears. See
[issue #121](https://github.com/Tribes3-Modded/T3FrontEndClient/issues/121).

## Bridge to versioned releases (the last Direct revision)

Old Direct Starters (r105, r106) cannot become a release Starter through a normal update: the signed feed may
replace only the allowlisted files and add none. The bridge revision (#179) moves them instead. It is built
from the files the feed already publishes, not from the current source:

- every published file stays byte-identical except `direct_client.py`;
- `direct_client.py` keeps its published bytes and gets `starter_bridge.py` appended, with `release_contract.py`
  and `release_installs.py` inside it as source text, and its `main` wrapped.

What a player sees: on the next start the old Starter says it is updating, installs the newest stable release
beside its own files (files already on disk are reused), and starts it. Later starts hand over at once. If the
move fails, the old Starter opens as before and offers the download page.

**Build**, from a clean commit, with the previous signed Direct index and the files it lists in one folder
(`starter-update.json` and each `starter-file-<sha256>.bin`, fetched from the host's
`/api/direct-starter-updates/`):

```powershell
python tools/build_starter_update.py --channel windows-direct-r12-v1 --previous <folder>/starter-update.json --bridge <folder> --output <outside-checkout> --certificate <thumbprint>
```

Use `--unsigned` in place of `--certificate` to write the same files with `unsigned-payload.json` for
checking. An unsigned build cannot be published.

**Check before publishing**, on a copy of the current full ZIP with a fresh device profile:

1. The old updater accepts the revision and only `direct_client.py` and `package-manifest.json` change.
2. The first start installs `releases/<newest stable tag>` and starts it; `release-selection.json` names it.
3. A second start hands over without downloading.
4. With the network blocked, the old Starter still opens and offers the download page.

**Publish** like any Direct revision: upload the changed content file to
`operator/direct-local/starter-updates` on the host, then replace `starter-update.json`.

**When:** together with the production server's move to a versioned release. A release Starter signs in by
player key, which the production server accepts only once it runs a versioned release, so publishing the
bridge earlier would move players to a Starter that cannot join yet.

**Afterwards** the old feed must stay published while old Starters still exist: a later Direct revision built
from current source would replace the bridged `direct_client.py`. Renew the same index when it expires
(a signed index is valid for 90 days) instead of building a new revision.

## Windows HTTPS certificate errors

If Starter reports an expired certificate during an update or sign-in, check
**Settings → Time & language → Date & time**, select **Sync now**, and run
Windows Update to refresh the trusted roots. Close Starter completely and
reopen it.

For one affected player, trusting Let's Encrypt's **ISRG Root X1** restored
sign-in. If support confirms this root is missing and Windows Update does
not restore it, use the [official ISRG Root X1 download](https://letsencrypt.org/certs/isrgrootx1.der).
Before importing it, run `Get-FileHash .\isrgrootx1.der -Algorithm SHA256`
from the download folder. The hash should be
`96bcec06264976f37460779acf28c5a7cfe8a3c0aae11a8ffcee05c0bddf08c6`.
On a personal Windows PC, use **Install Certificate → Local Machine →
Trusted Root Certification Authorities**, then close and reopen Starter.
On a managed PC, ask the administrator to restore the trusted root.

If the error persists, share the certificate error lines from
`%LOCALAPPDATA%\Tribes3DirectStarter\launcher.log` with support.

## Ubuntu Direct Starter updates

Build the Windows Direct index first. Build the Linux update from the same
clean Starter commit. The Linux revision increments its own signed index.
The Linux launcher also records the paired Windows source revision.

\`\`\`powershell
python tools/build_starter_update.py --channel linux-direct-v1 --previous <last-linux-index> --windows-index <paired-windows-index> --output <outside-checkout> --certificate <thumbprint>
\`\`\`

The Linux feed retains its cumulative managed inventory and splits larger
files into verified chunks accepted by the installed updater. Verify each
changed file against the existing Linux installer and run the Ubuntu launch
and signed-update tests before publishing. Publish the content blobs before
replacing \`starter-linux-update.json\`.

## Full Windows Clan Wars ZIP

Use the full Windows Direct Starter ZIP as the base when reissuing the download
with its existing maps. Pin its SHA-256 from a verified release receipt.

```powershell
python tools/windows_starter_release.py build --base "<verified full ZIP>" --base-sha256 <sha256> --output "<new full ZIP>"
python tools/windows_starter_release.py verify "<new full ZIP>"
```

The builder uses the host in the packaged invitation. It verifies the current
signed index and embeds its files and revision before first launch. It checks
the feed again after writing the ZIP and rejects the build if the live revision
changed during packaging. The Windows/Proton wrapper performs the same
revision and managed-file check before finalizing its ZIP.

Run the verify command again immediately before sharing a ZIP. Extract that
exact archive and run the top-level BAT with a fresh device profile. Confirm
the bundled revision, private lobby and Live Matches access, and the live map
catalog using the packaged client. On hosts that advertise per-map sync,
check that the client reads the catalog and prepares the selected map through
that path. Include the archive name, hash, revision, and qualification result
in the release notes. Use the verified archive as the download players see
when they install for the first time.

## Map-declared music

A map can set `music = {track = "t2-desert"}` in its verified `objectives.lua`.
Use `music = {playlist = "t1", first = 8}` to play the existing T1 playlist
starting at track 8. The client selects a track when gameplay starts and
releases it at match end or travel.

For cooked music and liquid sounds, use the shared sound pack format in
[backend PR #99](https://github.com/Tribes3-Modded/T3BackEndServer/pull/99).
In a full client package, keep the Map Tool's directory layout under
`Client Files/sound-packs/`. Put the metadata files in the verified client
inventory.

- Game pack files live at `sound-packs/<SET>/pack.json`.
- Per-map overrides live at `sound-packs/maps/<MapId>/override.json`.

Place the cooked sound assets in the package inventory alongside the verified manifests.
For a level that relies on Starter to create placed ambient emitters, set
`"ambient_playback": "runtime"` in the map's override. Maps with cooked ambient actors can
leave the field unset. The runtime matches a map's own verified override, the selected
pack, then the default pack, while keeping the existing liquid and music fallback routes.

Use `music = {track = "music.match"}` in `objectives.lua` to select the
match binding. The client resolves the map override, the selected `sound_set`
pack, and the T3 fallback pack in that order. A map may also declare a music
event ID exported by the Map Tool. A single-wave event and its loop wrapper
can play directly. Cook more elaborate graphs into a Sound Cue and link the
cue with an `asset` binding. The cooked Sound Cue or Sound Wave must route its
base output to `MUS_Game_Submix`. Set looping on the cooked asset for continuous
music.

The signed Windows Direct feed can also resolve the legacy MP3 tracks by
their existing SHA-256 addresses. The signed builder embeds their addresses
and the player code, and updates the Python entry and Lua template together.

## Light Spinfusor skin library

Windows Direct Starter can equip a first-person Light Spinfusor finish from the
private weapon library. Open **Armor → Weapons**, select **Open weapon library**
and choose the folder containing `catalog.json`, `models/`, and `skins/`.
Choose a skin under **Light Spinfusor → First person** and select **Equip for
next match**. Selecting the retail Light Spinfusor again clears the skin.
The ten-finish edition includes Gilded Fang Night Finish and Glem Red Vanguard.
Existing eight-finish companion libraries remain usable.

For a complete local test package, place the same private library at
`weapon-library/` in the Windows Direct Starter package directory. The signed
updates deliver the picker and runtime code. Keep the preview meshes and the
cooked companion files out of source control. The client verifies the entire
cook against the pinned digest, stages the matching material folder only into
the owned game session, then removes it after the game stops. Missing or changed
files fall back to the stock finish. The first-person ammo display continues
to use the retail material.

On hosts that support shared weapon finishes, both the player and the viewer
need an installed, verified private companion pack to see the custom finish.
Starter checks the complete pack and can use another installed copy if a
preferred library fails verification. A legacy pack displays the finishes it
contains and uses the retail finish for unavailable choices.

### Holiday Showdown champions

Extract the organizer's private ZIP so that `ChampionWeaponSkins/` is
inside the selected weapon-library folder. Starter detects the pack when
you open **Armor → Weapons**. If you do not have a library configured,
select the parent of `ChampionWeaponSkins/` using **Open weapon library**.

Choose **First person** and the champion variant for the Light Spinfusor,
Thumper, or Mortar Launcher, then select **Equip for next match**. The
current starting loadout keeps one custom weapon finish. Removing the ZIP's
extracted folder or selecting the stock weapon restores the stock finish.

Champion finishes are shown in the winner’s own first-person view.

## Windows HTTPS trust bundle

Windows Starter uses Windows trust first. A certificate verification failure during a
handshake can try the bundled public roots once on a new connection. Both attempts
verify the server name and the complete certificate chain. Local hosts supplied
with an explicit TLS context keep that context. Linux continues to use system trust.

The Windows release and signed bridge build from the same reviewed snapshot in
`third_party/certifi/`. Before cutting a release, check the current [Certifi release
on PyPI](https://pypi.org/project/certifi/) and review any trust changes in a PR.
Copy `certifi/cacert.pem` and the accompanying license from the verified wheel,
then record its version and SHA-256. The snapshot in this revision is
`certifi-2026.11.20-py3-none-any.whl`, SHA-256
`7422df25243767b9877031a2248cb14d09ddac9beee846f4cef3d5c9191d488f`.

If an older Starter fails TLS before it can download the signed bridge, use a
browser to download the verified Windows installer for the release that includes
this fix. Launch that installer to receive the bundled roots.
