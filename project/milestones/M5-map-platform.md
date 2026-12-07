# M5: Map platform, audio and environment (client side)

- Status: in progress
- Updated: 2026-12-07
- Target: not set
- Repos: client, backend

## Goal

Maps, their audio, music and environment rules work on the client as the map declares them.

## Done when

- [ ] Map music, splash sounds, saved sound levels and the out-of-bounds warning work in a match.
- [ ] Each issue below is verified in game where it affects gameplay, and closed.

## Issues

- [ ] #39 Bug (still present): saved sound levels not applied on join; sounds play at max until Settings is opened
- [ ] #85 Per-map music hook: play the track named in the map's music field
- [ ] #273 Map list: show map author credit on hover
- [ ] #279 Maps list: friendly names with game, source version and version columns
- [ ] #86 Splash sounds by armor, speed and exit, plus lava (client side of backend #60)
- [ ] #96 Client: out-of-bounds warning and grace countdown (host + client)
- [ ] #102 Map soundtrack helper is blocked by antivirus (hidden PowerShell -EncodedCommand)
- [ ] #137 Converted T2 drafts: switch baked interior lighting with generator power (regression)
- [x] #152 Resolve Environmental and Music packs independently with retail fallback
- [ ] #184 Retire stale Starter map-cache downloads while preserving local files and active sessions
- [ ] #192 Lobby map list misses newly downloaded maps until the client restarts
- [ ] #244 Map downloads leave the cloud store when it is slow; fall back to the host only when it is down
- [ ] #212 Show other players' Light Spinfusor skins in matches (backend #137)

## Progress log

- 2026-11-27: Milestone created when the client adopted the backend's milestone structure; lists the open client issues for M5.
- 2026-11-28: Restore tagged power-loss alarm blinking and reapply saved sound sliders at startup. Lua fixtures passed for timed alarms, initial travel, and settings mixer retries.
- 2026-11-29: Client #137 on dev/aoakeley: ported archived 84dab9f, 6c109d1 and d2ae42f so converted T2 drafts switch baked interior lighting with generator power. Lighting fixtures and the full client suite pass; in-game check on DraftT2007 pending.
- 2026-11-29: dev/aoakeley map downloads wait and retry on HTTP 429 as on 503, honouring Retry-After (1-10 seconds), so a first download of a large converted draft no longer stops at the host's per-player request limit (T3BackEndServer#171). Map sync tests and the full client suite pass. Live check on a first Katabatic draft download is pending.
- 2026-11-29: For backend issue #90, added verified per-map audio lookup for music, liquids and opt-in placed ambience. Pack selection, fallback and ambient cleanup passed fixtures. Other native event categories and in-game audio remain pending.
- 2026-11-29: Paired with backend #189 on issue-86-stock-audio-fallback: Starter selects explicitly authored, verified packs and falls back to retail T3 audio, including for liquid playback. Map overrides and verified T2 timing remain supported. The Starter suite passed with 420 tests run and 17 skipped, and all 37 Direct Hosting tests passed. Native audio and publication are pending.
- 2026-11-29: Tracking only, no change: dev/aoakeley's earlier M5 commits reached main and test in #138's squash merge (499d26a), so their original hashes still show on the branch. Recorded so the milestone check passes for PR #155.
- 2026-11-29: Tracking only, no change: dev/aoakeley commits for M5 reached test in #155's squash merge (243436d), so their hashes still show on the branch. Merging this PR with a merge commit ends that.
- 2026-11-29: Tracking only, no change: earlier M5 commits on dev/aoakeley reached test through squash merges (#155, #158); merging PR #161 with a merge commit makes them part of test's history so this stops recurring.
- 2026-12-01: #102 replaces the external PowerShell soundtrack helper with native Windows playback. Existing match controls, verified track downloads and stock music fallback are retained. An AVG-equipped in-game run remains pending.
- 2026-12-01: #152 resolves verified ENV and MUS descriptors separately, preserves map overrides and combined libraries, and looks up authored playlist IDs while retaining the Windows soundtrack route. Store delivery and an in-match check remain pending.
- 2026-12-01: Frontend #86 reuses exact-package Unreal registration for loose liquid cues and map ambience. The existing match music path and missing-asset fallback passed Lua fixtures. Sound-pack delivery and native playback remain pending.
- 2026-12-01: T3BackEndServer#171 follow-up. The Starter makes a final request after the last busy wait. With a two-second Retry-After, this lands at the existing 60-second host request-window boundary. Local host/Starter TLS verification passed. A clean large-map download on the test server remains pending.
- 2026-12-01: Client #192 on dev/t24085 refreshes the connected host map catalog alongside the Maps download index. The regression fixture reproduces the stale picker and covers host recovery and selection preservation. GameServer01 Starter verification remains pending.
- 2026-12-01: For backend #60, a selected verified Ascend environment pack leaves unbound water splash entry and exit silent. Valid map override cues, splash visuals, and retail fallback for unavailable packs are preserved. The local fixture covers absent and unavailable cues. Native playback and the remaining T2 event categories are pending.
- 2026-12-01: For T3BackEndServer#60, dev/t24085 plays independent T2 jet and bubble loops for living, submerged pawns. The existing pack's bindings and the playback lifecycle passed local tests. A native match on a map that selects T2 audio remains a player check.
- 2026-12-01: For backend #60, apply selected Ascend splash silence to both authored liquids and geometry-detected water. Collision and non-colliding planes keep their splash visuals, and valid overrides still play. Native Ascend playback remains pending.
- 2026-12-02: Map Tool T2 drafts keep their top-level sound_set, liquids and music when the client reads the layout from editor_layout (dev/aoakeley). Quagmire T2 v004 (DraftT2047) on GameServer01 fell back to retail sounds and had no splashes (SOUND_SET_FALLBACK requested=none). Test added; client suite and peer contracts pass. Splashes not yet heard in game.
- 2026-12-02: Starter sound pack downloader (backend #117, client #152; dev/aoakeley): a map whose objectives ask for a source set (sound_set="T2") makes the Starter fetch that set's released ENV/MUS packs from the advertised content store, from its own channel index (test for Beta, production for Stable), once per set and version, with size and SHA-256 checks. Staging mounts the cooked files and puts pack.json beside the session for the sound catalog. Any missing or failed pack still falls back to retail T3. The client map check (#173) already ignores content/Community/SoundPacks. Unit tests, full suite and peer contracts pass. Not yet heard in game: Quagmire T2 v004 on GameServer01 should show varied splashes and no used=retail_T3.
- 2026-12-02: Sound pack receipts are keyed by the release manifest's SHA-256 (backend #117; dev/aoakeley, DeadManWalking's decision): a manifest verified for either channel is reused by the other with no download, while each channel's index still selects its version. Per-channel receipts from older Starters still count and move to the shared receipt on first read; staging still re-hashes cached files. Unit tests (cross-channel reuse, separate versions, old receipts), full suite and peer contracts pass. A live Stable sync reused test-verified T2 packs with no download. Not heard in game yet.
- 2026-12-02: For T3BackEndServer#137, the Starter renders allowed third-person Light Spinfusor finishes only for a current match and with a verified companion pack. Weapon swaps, respawn, duplicate player IDs, missing packs, and stock fallback passed local coverage. The offline native renderer applied and restored a finish without changing the ammo display. A match with two admitted players remains a player check.
- 2026-12-02: For T3BackEndServer#137, prefer installed libraries with more finishes on a sharing-capable host, fall back across hash-verified local copies, and publish only the finish present in the mounted pack. A compatible older pack still shows its available finishes. Private companion distribution stays separate. Connected peer verification remains a player check.
- 2026-12-02: Client #192: refresh host map choices after a successful download queue, including when an older catalog request is still in flight. The Windows Dev .005 picker and current test 2481d6e reproduced the stale result. The current Tk Starter and paired backend, connected over private loopback TLS, verified a downloaded map appeared in the creation picker after a stale reply and in an open setup lobby after the next host state poll. A store-only map stayed out of the picker. GameServer01 player verification is pending.
- 2026-12-02: For Starter #89, keep a failed local map scan eligible for retry on the same verified index. The Maps panel retries after five seconds, or immediately on Refresh. The Windows Tk regression fixture and private loopback TLS replay confirmed that a temporary permission error recovers using the same verified index without restarting or losing row selection. The Windows suite ran 615 tests with 18 skips, 50 Direct Hosting and 50 Ubuntu map-sync and launch-worker tests passed, and all 19 paired source contracts passed. GameServer01 player verification is pending.
- 2026-12-03: Backend #332 on dev/t24085: Starter skips the measured quiet lead-in of the two released T2 water-exit waves, gated on the verified cooked audio and metadata digests. Armor and speed selection are preserved. Verified with the released pack, source and Lua tests, and native spawned audio in isolated Katabatic. The decoded onset is about 5 ms after the configured start. Visual-to-audio timing in a networked match remains a player check.
- 2026-12-03: Starter #184 on dev/t24085 tracks verified store-owned map files and reclaims superseded or oldest managed downloads while idle. Windows and Linux cache fixtures cover replacement, custom and shared files, low disk space, and native slot protection. Published Starter verification remains pending.
- 2026-12-03: Opened #244: slow store downloads must retry instead of switching to the host; not started.
- 2026-12-03: #244 on dev/aoakeley: a slow or cut-off store download is retried and resumes with a Range request; only a refused/missing store or 7 empty tries in a row count as a miss. Unit tests pass; not yet tested with many clients or shipped in a Starter.
- 2026-12-03: Starter join re-reads the server map catalog once when a match uses a map added after the Starter connected (atl1, Dec 4: 'did not provide a valid map version' until restart). community_transport.py mirrored to the backend with the shared contract hash. Client and backend suites pass; not yet released.
- 2026-12-04: dev/aoakeley: the map list accepts any short game tag (TA, TV and later games), so a new tag from a host no longer makes the Starter reject every map. Must release before the host sends TA/TV. Unit and paired source checks pass; not yet seen in a Starter.
- 2026-12-04: #152 verified in game: Quagmire T2 v004 (DraftT2047) on GameServer01 plays the T2 splashes from the store-downloaded T2-ENV pack (#210, #211; test only, reaches Stable with the next promotion). #86 stays open until armor and exit differences are confirmed.
- 2026-12-04: T3BackEndServer#376 TA conduits client side (dev/aoakeley, PR into test; host side T3BackEndServer#378 merged): client.lua runs the shared runtime-fixes/lift_zones.lua on the local pawn so predicted jet energy matches the host refund; client_entry.py carries objectives.lua lift_zones onto the map row; module added to release, desktop and Starter update lists. Unit tests only; not run in game; waiting on a Stonehenge TA export with lift zones.
- 2026-12-05: Starter prefers compressed store copies (T3BackEndServer#279) on dev/aoakeley: map_sync asks for files/<sha>.gz for files of 64 KiB or more, unpacks it with a size cap and the SHA-256 check, and falls back to the plain file; stops asking after 8 misses. Shared store_transfer.py added to the Starter packages and contracts; an older Starter without it keeps plain downloads. Unit tests and check_source --peer pass; not yet tried in game.
- 2026-12-05: Map credits (#273): tools/build_credits.py writes CREDITS.md (667 custom T1/T2 maps, 117 without a named author) and a draft map-credit issue template, on dev/aoakeley; statement wording awaits approval, credit reader waits for the credit.json format.
- 2026-12-05: Map credits (#273): Starter shows each map's credit on hover in the Maps panel and under the lobby map chooser (capabilities mapInfo), and a Details view with the full map-info.json from the host's map-info request; shared map_info.py added. Unit tests only, on dev/aoakeley; not run against a host serving mapInfo.
- 2026-12-05: Map credits (#273): approved statement now opens CREDITS.md and the Starter's About page, with links to CREDITS.md and the map-credit issue form; author credits cleaned (edited-by form, no dates or e-mail addresses). Unit tests only, uncommitted on dev/aoakeley.
- 2026-12-05: Refs #273: add a searchable Map makers directory under About using all 667 bundled community map records and the current server's validated map credits. Original author and editor names are preserved, and unknown authors remain labeled. Verified classic and fullscreen About behavior, search, credit display, and versioned package inventory locally. Dev release and player verification are pending.
- 2026-12-06: Maps list (#279): the Starter's Maps panel shows friendly name, game, source version and listing version columns, sortable, with a search box that matches the friendly name or the raw id. It reads the host's new capabilities mapListing (name, game, source_version, store version; mapListingVersion 1), falling back to the id without its author key, game tag and version suffix. Unit and Tk tests only, uncommitted on dev/aoakeley; not run against a host serving mapListing.
- 2026-12-07: 2026-12-07: community_maps.py contract mirrored from the backend: boundary flag_rule accepts throw_home (T3BackEndServer#112). dev/aoakeley. Unit tests pass (test_starter_tls needs cryptography locally); no client behaviour change.
