# M9: Bots and training tools

- Status: in progress
- Updated: 2026-12-22
- Target: not set
- Repos: client

## Goal

Bot training and replay tools run reliably on contributors' machines. Client only; the backend has no M9.

## Done when

- [ ] Training runs resume, save and replay without crashes or stalls.
- [ ] Each issue below is verified in game where it affects gameplay, and closed.

## Issues

- [ ] #109 Bot training crashes saving mirrored match after checkpoint restore
- [ ] #111 Train sustained bot flight with game and public flight telemetry
- [ ] #114 Torment 22v2 trainer stalls on native spawn collision after resume
- [ ] #115 Add playable 3D bot route replay with terrain overlays

## Progress log

- 2026-11-27: Milestone created when the client adopted the backend's milestone structure; lists the open client issues for M9.
- 2026-12-22: T3BackEndServer#984 (dev/t24085) Default new practice to retail Katabatic, preserve historical identity and check the map retirement transition. Native training pending.
