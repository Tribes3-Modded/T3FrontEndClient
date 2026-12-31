# Launch Phoenix Rising without keeping a terminal open

## Versioned Phoenix Rising Linux Starter

A Linux build is named `Phoenix-Rising-Starter-Linux.run` (Stable) or
`Phoenix-Rising-Starter-Linux-Dev.run` (Beta). It installs a native Linux
Starter and uses the player's existing Steam and Proton to launch the game.
Use an x86-64 Linux desktop or Steam Deck in Desktop Mode. Keep the previous
installation until the new build joins a match.

### Build from the release plan

Run from the pinned frontend source used for the Windows build. Use Python
3.12 or newer. The inputs are the Windows ZIP and its published SHA-256,
the full frontend SHA from that ZIP's `SOURCE-INFO.json`, and the approved
portable Linux Python/Tk tarball and its SHA-256. Keep the tarball outside Git.
Maps, the server catalogue, and the downloaded-content settings come from the
verified Windows ZIP. The adapter needs no separate catalogue, private
configuration, store credentials, or update feed.

The current portable runtime is pinned to SHA-256
`f2d2199eb25880e07863b391cf7124e7ffa1338b0d65600dfcec117c4223a7fb`.
For the first integration, download the
[Stable .002 Linux installer](https://drive.google.com/file/d/1xRKlFSoFpNUwUgr1gbs3vqt1QZbhBCkG/view)
and verify its SHA-256
`87c38bab11338ad27c6dbad7a8ef245600b3ef6b60b03a9d98334667bc3680cd`.
The self-extracting file also has a ZIP directory. Extract just the pinned
runtime without running the installer.

```sh
python -c 'from pathlib import Path; from zipfile import ZipFile; Path("Linux-Python-x86_64.tar.gz").write_bytes(ZipFile("Install-Phoenix-Rising-Linux-2026.12.02.002-Candidate.run").read("Linux Python.tar.gz"))'
python tools/build_linux_starter_release.py \
  --windows-zip Phoenix-Rising-Starter-Windows-Dev.zip \
  --windows-sha256 143b0b274f60086c9732b8b71020691a1ab28c93febf32ea9deb846b856e5dd4 \
  --runtime Linux-Python-x86_64.tar.gz \
  --runtime-sha256 f2d2199eb25880e07863b391cf7124e7ffa1338b0d65600dfcec117c4223a7fb \
  --frontend-sha 4e5dad9f2984740ac09225a68ff8ed946ba7f034 \
  --output linux-release
```

These Windows inputs identify test-v2026.12.02.008. That older tag predates this
adapter, so a post-built .008 Linux candidate carries the Linux packaging and
startup changes alongside that verified .008 client. Subsequent release builds
use both builders from the same pinned source. The backend publication step
attaches the resulting `.run` and includes its SHA-256 in the release totals.

For an update release, pass `--created` with the UTC timestamp from the release
plan and `--store` with the same HTTPS store URL as the Windows build. The
builder writes `linux-client-manifest.json` and `linux-starter-install.json`.
Every manifest row maps to an identically named ZIP member inside the `.run`,
including `package-manifest.json`.

Upload those members by hash and publish the exact manifest bytes under
`clients/linux-starter/<version>.json`. Attach `linux-starter-install.json` to
the matching GitHub release after verifying the manifest in the store. The
Linux Starter uses that record to select its platform and verify the file
hashes before setting the active release.

### Install, update and verify

1. Verify the published installer SHA-256. Run `sh <installer>.run --verify`
   and check the file count and release. Inspect the installed
   `linux-support.json` for the release tag, frontend SHA, Windows archive
   digest, and portable runtime digest.
2. Use `sh <installer>.run --install-only` for a clean installation without
   starting the UI. Open `Start Phoenix Rising Linux.sh`. In **Steam Setup**,
   copy the launch option, force a Proton version for TRIBES 3: Rivals, and
   paste the entire option including `%command%`. Repeat this when changing
   install directories.
3. Join a match under real Steam/Proton. For #218, cover an affected nested
   filesystem, leave the match, then switch listed servers and verify the new
   window can refresh and join without a stale callback. Dev .008 lists the
   test environment. Exercise Tokyo (nrt1) on a matching Stable build
   when available. Exercise Palo Alto (pao1) on a matching Beta build:
   pao1 is the Linux test (Beta) server and, with limited disk space,
   runs only a subset of the test index. Installer verification alone leaves
   `gameplay_qualified` false.
4. Install a Linux build that supports in-app updates. Open **Settings →
   Release channel** to switch between Stable and Beta. You can reuse the same
   Steam launch option across updates and channel switches. Leave active
   matches before switching. Starter can offer the release announced by a
   server in your current channel. The older signed Linux feed serves legacy
   installers.

## Legacy native Linux preview


These steps are for the native Linux preview. For your first run, execute the
installer in a terminal so you can see setup and startup output.

```sh
sh "$HOME/Downloads/Install-Clan-Wars-Ubuntu-Native-Preview-7-r75.run"
```

Complete **Steam Setup** in Starter and keep the launch option it gives you in
Steam. The installer prints the folder it installed to.

## Run detached from a terminal

After the first launch works, run the installed launcher in its own session.
Use your actual installation folder if it differs from the example.

```sh
launcher="$HOME/Games/Clan Wars Ubuntu Preview 7 r75/Start Clan Wars Ubuntu.sh"
setsid -f /bin/sh "$launcher" </dev/null >/dev/null 2>&1
```

You can close the terminal once the launcher opens.

## Add an application menu shortcut

Create the applications directory and save the following as
`phoenix-rising.desktop` in that directory.

```sh
mkdir -p "${XDG_DATA_HOME:-$HOME/.local/share}/applications"
```

```ini
[Desktop Entry]
Type=Application
Name=Phoenix Rising
Exec=/bin/sh "/home/you/Games/Clan Wars Ubuntu Preview 7 r75/Start Clan Wars Ubuntu.sh"
Terminal=false
Categories=Game;
```

Replace the quoted example with the full path to your installed
`Start Clan Wars Ubuntu.sh`. Keep the double quotes around the path. Desktop
entries need an absolute path, including your actual user name.

Open **Phoenix Rising** from the application menu. To add a desktop icon, copy
the shortcut to your desktop and use your desktop environment’s **Allow
Launching** or trust option if prompted. These launch methods use standard
Linux desktop facilities, including on Steam Deck in Desktop Mode.

## Troubleshooting

If the window fails to open, run the installed launcher again in a terminal
to see the startup output.

```sh
/bin/sh "$HOME/Games/Clan Wars Ubuntu Preview 7 r75/Start Clan Wars Ubuntu.sh"
```

For a game launch failure, use the log path shown in Starter. With the default
data location, look under `~/.local/share/ClanWarsUbuntuStarter/joins/` for
the attempt’s `proton.log`, or under
`~/.local/share/Tribes3CommunityStarter/linux-launches/` for its `bridge.log`.
If your session sets `XDG_DATA_HOME`, use that directory in place of
`~/.local/share`. Steam Snap stores its game-side logs under
`~/snap/steam/common/.local/share/`.

See the [freedesktop Desktop Entry specification](https://specifications.freedesktop.org/desktop-entry/latest/exec-variables.html)
and the [util-linux setsid manual](https://man7.org/linux/man-pages/man1/setsid.1.html)
for launcher syntax.
