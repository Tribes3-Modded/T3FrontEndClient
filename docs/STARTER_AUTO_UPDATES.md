# How the Starter finds and installs releases

**Publishing can change what players install before any server changes.**
A channel lookup asks GitHub Releases for the newest eligible version. A
server check asks for the exact client tag announced by that server, even
when it is older. Neither path reads Git branches or commits.

## What triggers a switch?

| Player action | What happens on Windows |
| --- | --- |
| Start the retail menu | When the selected server and running client identify different releases in the same channel, the Starter asks before switching. Accepting shows “Updating to …” in the Starting window and relaunches for that server. If the update fails, the current release can start. A normal launch does not guarantee a search for the newest GitHub tag. |
| Join a server | Matching client tags need no switch. If the requested tag belongs to another channel, Settings is where the player changes channel. The server cannot override a saved channel. |
| Switch in Settings | The Starter looks up the requested channel, keeps an intact local release if at least as new as the listed tag, or installs or repairs the requested release. It saves the selection once ready. |
| Launch with `--channel stable` or `--channel test` | The shortcut prefers the newest intact local copy in that channel. If none exists, the saved Starter handles installation. `PHOENIX_STARTER_CHANNEL` carries the override through restarts for that launch. The saved choice in `release-selection.json` stays intact. |

Trace the [Windows entry point](../branding/clan_wars_windows.pyw),
[pre-game check and confirmation](../phoenix_retail_start.py), [relaunch and error handling](../phoenix_unreal_start.py),
[desktop join and Settings](../desktop_launcher.py) and [server comparison](../code_sets.py).
For a legacy server without release metadata, `needed_code_set` can request
Latest Stable from a running Beta build. The desktop channel check still
applies. The pre-game check skips missing metadata.

## Which releases are visible?

| Player choice | Internal channel | Eligible published tag | Server role | Store index |
| --- | --- | --- | --- | --- |
| Stable | `stable` | `v…`, excluding prereleases | `production` | `index/production.json` |
| Beta | `test` | `test-v…`, including prereleases | `test` | `index/test.json` |

[Release discovery](../release_channel.py) reads the
[frontend Releases API](https://api.github.com/repos/Tribes3-Modded/T3FrontEndClient/releases?per_page=100)
newest first, up to five pages of 100. It stops at a short page or when
both channels have candidates. It ignores drafts and malformed tags and
chooses the highest parsed version among the rows read. A prerelease flag
alone cannot turn a Stable tag into a Beta tag.

- If a later page fails, the rows already read still count. If a successful
  listing yields no Stable tag, Windows tries GitHub Latest. Beta has no
  equivalent fallback.
- If the listing is unavailable or rate-limited, or the download fails,
  the Windows channel switch can reuse the newest intact local copy in
  that channel. Without one it reports the failure. An offline switch is
  therefore no proof of publication.
- [Linux discovery](../linux_release.py) requires a
  `linux-starter-install.json` asset. Strict switches surface errors even
  with a cached copy. The ordinary fallback can use a local release.

The server supplies the playable map list. The separate archive preload
path in [map_sync.py](../map_sync.py) reads the channel index directly
for deferred maps. The index does not select Starter code.

## What authorizes downloaded files?

1. [The installer](../release_installs.py) fetches `starter-install.json`
   from the frontend GitHub release over HTTPS. [Redirect handling](../starter_update.py)
   allows only GitHub and its approved asset hosts. A server supplies a
   release choice, never the install record.
2. The record must match the requested tag and installer channel and
   pass the issue-time check. It names an HTTPS store, a manifest path
   and `manifestSha256`. Store requests reject redirects.
3. The installer checks the manifest digest and validates the file list,
   paths and required files. It checks file sizes and SHA-256 hashes
   before using downloaded objects. The trust chain runs from the
   GitHub record through the manifest to each object's bytes.
4. Matching bytes can be reused from existing installs. Missing objects
   go into `objects/<sha256>`. Each `releases/<tag>/` is a complete tree
   assembled with hard links where supported and copies otherwise.
   Stable and Beta can coexist. Avoid editing linked files in place
   because another release may share those bytes.

## Release operator checks

Before exposing a new tag, verify that its store objects and manifest are
available and that the matching platform records ship with the release.
Check the published record through the player download path. Then compare
the selected tag with the client tag announced by each target server.
For example, a player who installs a new Stable version from Settings
while production still advertises the previous one may be asked to switch
back on join. Track deployment separately in the
[production runbook discussion](https://github.com/Tribes3-Modded/T3BackEndServer/issues/1501).

Older r12 and Direct installations still need the [signed updater](STARTER_UPDATES.md).
The operator signs `starter-update.json` with the code-signing certificate.
Publish payloads first on the `starter-updates-v1` release or the Direct
friend host. Renew the index within 90 days even when the files have not
changed. Keep the feed available for old clients to reach the one-time
Direct bridge to versioned releases (#179).

See [complete player releases](PLAYER-RELEASES.md), [tag parsing](../release_contract.py)
and [the architecture request](https://github.com/Tribes3-Modded/T3FrontEndClient/issues/1042).

