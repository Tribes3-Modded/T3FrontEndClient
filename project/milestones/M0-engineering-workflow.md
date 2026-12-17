# M0: Engineering workflow, releases and repository hygiene

- Status: in progress
- Updated: 2026-12-14
- Target: not set
- Repos: client, backend

## Goal

Client changes reach players only through reviewed, explained commits and verified Starter releases, and no release drops work that players already had.

## Done when

- [ ] Starter releases are built from `main` only, with every feature players had either on `main` or recorded as intentionally removed.
- [ ] Commit explanations, milestones and CI checks match T3BackEndServer.
- [ ] Each issue below is verified in game where it affects gameplay, and closed.

## Issues

- [ ] #121 Starter r95 regression: features from unmerged branches missing (skins, Phoenix artwork, map queue, lobby codes, Steam lookup, retail import, armor viewer)
- [ ] #159 Bake the Phoenix Rising icon set into the Starter, host and Map Tool builds

## Progress log

- 2026-11-27: Milestone created when the client adopted the backend's milestone structure; lists the open client issues for M0.
- 2026-11-29: Re-applied client workflow and hook setup lost in the Nov 25 rollback on dev/aoakeley (PR #138): milestone/commit-explanation structure, LF hook scripts, and branch-only commit checks. Logged so the M0 tracker check passes; no runtime code change.
- 2026-11-29: Tracking only, no change: dev/aoakeley's earlier M0 commits reached main and test in #138's squash merge (499d26a), so their original hashes still show on the branch. Recorded so the milestone check passes for PR #155.
- 2026-11-29: Flow rules from T3BackEndServer#177 adopted (dev/aoakeley): AGENTS.md replaces 'Main is protected' and topic-branch deletion with 'Shared branches are protected' (dev -> test -> production -> main), 'Releases' and 'Branches are never deleted', text identical in all four repos; merge with merge commits, not squash; deploy-game-server skill and pointers updated. Rule tests pass.
- 2026-11-29: Added #159 (Phoenix Rising icon set for the Starter, host and Map Tool builds; ships with the full Starter release #151). Tracking only.
- 2026-12-04: On dev/aoakeley: tools/project_milestones.py gains sync-github (ported from the backend), so the client's milestones now show on GitHub. Ran it: 8 GitHub milestones (M0-M9) created and 72 listed issues assigned; a second dry run changes nothing. No Project board by default (--project names one). AGENTS.md rule 6 and project/README.md say to run it after every milestone change. audit still lists 24 older differences between the files and GitHub.
- 2026-12-08: Refs backend #123. Verify paired manifest paths and pins before content hashes. Replace assertion-based validation with unconditional checks so optimized Python still rejects drift. Keep the Starter and backend checkers identical.
- 2026-12-09: Refs #159. Apply the approved v3 icon to the extracted Windows Starter Client Files folder on launch, preserving existing Explorer customization. No changes to the ZIP root.
- 2026-12-09: Refs #159. Let Windows Starter players create branded Stable and Test Start menu shortcuts from Settings using the existing base installation and channel arguments.
- 2026-12-14: Refs Tribes3-Modded/T3BackEndServer#625. Record the two required GitHub Actions contexts on test and their relationship to workflow job names. Verified effective rules on both repositories.
