# M3: Combat, abilities, movement and spawns (client side)

- Status: in progress
- Updated: 2026-11-30
- Target: not set
- Repos: client, backend

## Goal

Weapons, abilities and movement feel right on the client at real latencies.

## Done when

- [ ] Projectile inheritance and ability cues behave as configured at the tested latencies.
- [ ] Each issue below is verified in game where it affects gameplay, and closed.

## Issues

- [ ] #41 Projectile inheritance setting missing on many weapons; add per-loadout inheritance presets
- [ ] #45 Discussion: free character orientation on all axes (not locked to the horizon), like Rocket League
- [ ] #60 Blink cues play twice and can precede arrival at high ping

## Progress log

- 2026-11-27: Milestone created when the client adopted the backend's milestone structure; lists the open client issues for M3.
- 2026-11-30: On issue-16-weapon-picker (backend #16), send saved Starter selections through the original native weapon inventory. The November 25 contributor kit on Katabatic reported 18 unique weapons and confirmed the Heavy Bolt Launcher in slot 1 on the spawned Heavy player. Public match and Ubuntu native rollout verification are pending.
- 2026-11-30: On issue-16-weapon-picker, applied a locally selected Light Spinfusor body and chamber finish through the owned player runtime. The Windows contributor kit on retail Katabatic confirmed the stock weapon request and Gilded Fang material assignment after spawn. Live and Linux gameplay remain pending.
- 2026-11-30: PR #176 adds the brighter Gilded Fang Night Finish and Glem Red Vanguard. A Windows contributor-kit match on stock Katabatic applied and rendered both first-person finishes.
